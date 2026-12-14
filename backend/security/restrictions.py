"""Persisted verification counters and account restrictions.

The clock is injectable for deterministic tests.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from .config import DEFAULT_SECURITY_CONFIG, SecurityConfig
from .db import read_connection
from .schemas import (
    Principal,
    RestrictionStatus,
)

# 真实基础设施/工具故障
INFRASTRUCTURE_ERROR_CODES = {
    "tool_execution_error",
    "tool_execution_failed",
    "service_unavailable",
    "security_fact_unavailable",
    "database_error",
    "storage_error",
    "circuit_probe_failed",
}

STRONG_AUTH_SCOPE = "strong_auth"
SUSPICIOUS_SCOPE = "suspicious"
UNAUTHENTICATED_SCOPE = "unauthenticated"


def _window_start(now: datetime, window_seconds: int) -> str:
    epoch = int(now.timestamp())
    bucket = epoch - (epoch % max(int(window_seconds), 1))
    return datetime.fromtimestamp(bucket, tz=now.tzinfo).isoformat()


class SecurityRestrictions:
    """Persistent counters, lockouts and the tool circuit breaker."""

    def __init__(self, config: SecurityConfig | None = None, now_provider=None):
        from .identity import _utcnow

        self.config = config or DEFAULT_SECURITY_CONFIG
        self.now_provider = now_provider or _utcnow

    def _now(self) -> datetime:
        value = self.now_provider()
        if not isinstance(value, datetime):
            raise TypeError("now_provider 必须返回 datetime")
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("now_provider 必须返回带时区的 datetime")
        return value.replace(microsecond=0)

    @staticmethod
    def _subject(principal: Principal | None, session_id: str | None = None) -> str:
        if principal is not None and getattr(principal, "kind", None) != "legacy_demo":
            return f"user:{int(principal.user_id)}"
        if principal is not None and principal.kind == "legacy_demo":
            return "legacy_demo"
        return f"anon:{(session_id or 'unknown')[:16]}"

    # ------------------------------------------------------------ counters
    def _record(
        self,
        scope: str,
        subject: str,
        counter_type: str,
        *,
        connection=None,
        window_seconds: int | None = None,
    ) -> int:
        now = self._now()
        window = window_seconds or self.config.strong_auth_failure_window_seconds
        bucket = _window_start(now, window)
        owns = connection is None
        if owns:
            from .db import get_connection  # local import to avoid cycles

            connection = get_connection()
        try:
            if owns:
                connection.lock_owner()
            row = connection.execute(
                "SELECT count FROM security_counters WHERE scope = %s AND "
                "scope_key = %s AND counter_type = %s AND window_started_at = %s",
                (scope, subject, counter_type, bucket),
            ).fetchone()
            if row is None:
                connection.execute(
                    """
                    INSERT INTO security_counters (
                        scope, scope_key, counter_type, window_started_at,
                        count, updated_at
                    ) VALUES (%s, %s, %s, %s, 1, %s)
                    """,
                    (scope, subject, counter_type, bucket, now.isoformat()),
                )
                count = 1
            else:
                count = int(row["count"]) + 1
                connection.execute(
                    "UPDATE security_counters SET count = %s, updated_at = %s "
                    "WHERE scope = %s AND scope_key = %s AND counter_type = %s "
                    "AND window_started_at = %s",
                    (
                        count,
                        now.isoformat(),
                        scope,
                        subject,
                        counter_type,
                        bucket,
                    ),
                )
            if owns:
                connection.commit()
            return count
        except Exception:
            if owns:
                connection.rollback()
            raise
        finally:
            if owns:
                connection.close()

    def _lock_until(self, scope: str, subject: str):
        now = self._now()
        with read_connection() as connection:
            rows = connection.execute(
                "SELECT locked_until FROM security_counters WHERE scope = %s AND "
                "scope_key = %s AND locked_until IS NOT NULL "
                "ORDER BY locked_until DESC LIMIT 1",
                (scope, subject),
            ).fetchall()
        for row in rows:
            try:
                until = datetime.fromisoformat(row["locked_until"])
            except (TypeError, ValueError):
                continue
            if until > now:
                return until
        return None

    def _set_lock(
        self, scope: str, subject: str, until: datetime, reason_code: str, connection=None
    ):
        now = self._now()
        bucket = _window_start(now, self.config.strong_auth_failure_window_seconds)
        owns = connection is None
        if owns:
            from .db import get_connection

            connection = get_connection()
        try:
            if owns:
                connection.lock_owner()
            connection.execute(
                """
                INSERT INTO security_counters (
                    scope, scope_key, counter_type, window_started_at, count,
                    locked_until, reason_code, updated_at
                ) VALUES (%s, %s, 'lock', %s, 0, %s, %s, %s)
                ON CONFLICT(owner_uuid,scope, scope_key, counter_type, window_started_at)
                DO UPDATE SET locked_until = excluded.locked_until,
                              reason_code = excluded.reason_code,
                              updated_at = excluded.updated_at
                """,
                (
                    scope,
                    subject,
                    bucket,
                    until.isoformat(),
                    reason_code,
                    now.isoformat(),
                ),
            )
            if owns:
                connection.commit()
        except Exception:
            if owns:
                connection.rollback()
            raise
        finally:
            if owns:
                connection.close()

    # ---------------------------------------------- strong auth failures
    def record_strong_auth_failure(
        self, principal: Principal | None, *, session_id: str | None = None, connection=None
    ) -> RestrictionStatus | None:
        subject = self._subject(principal, session_id)
        count = self._record(
            STRONG_AUTH_SCOPE,
            subject,
            "verification_failure",
            connection=connection,
            window_seconds=self.config.strong_auth_failure_window_seconds,
        )
        if count >= self.config.strong_auth_failure_threshold:
            until = self._now() + timedelta(seconds=self.config.strong_auth_lockout_seconds)
            self._set_lock(
                STRONG_AUTH_SCOPE,
                subject,
                until,
                "verification_failure_threshold",
                connection=connection,
            )
            return RestrictionStatus(
                kind="strong_auth_lockout",
                scope=subject,
                reason_code="verification_failure_threshold",
                active=True,
                locked_at=self._now(),
                unlock_at=until,
                retry_after_seconds=self.config.strong_auth_lockout_seconds,
                detail="强验证失败次数达到阈值",
            )
        return None

    def clear_strong_auth_failures(
        self, principal: Principal | None, *, session_id: str | None = None, connection=None
    ):
        """A *successful* verification resets the failure window."""
        subject = self._subject(principal, session_id)
        owns = connection is None
        if owns:
            from .db import get_connection

            connection = get_connection()
        try:
            if owns:
                connection.lock_owner()
            connection.execute(
                "DELETE FROM security_counters WHERE scope = %s AND scope_key = %s "
                "AND counter_type = 'verification_failure'",
                (STRONG_AUTH_SCOPE, subject),
            )
            if owns:
                connection.commit()
        finally:
            if owns:
                connection.close()

    def strong_auth_lock(
        self, principal: Principal | None, *, session_id: str | None = None
    ) -> RestrictionStatus | None:
        subject = self._subject(principal, session_id)
        until = self._lock_until(STRONG_AUTH_SCOPE, subject)
        if until is None:
            return None
        return self._restriction(
            "strong_auth_lockout", subject, until, "verification_failure_threshold"
        )

    def strong_auth_lock_for_user(self, user_id: int) -> RestrictionStatus | None:
        subject = f"user:{int(user_id)}"
        until = self._lock_until(STRONG_AUTH_SCOPE, subject)
        if until is None:
            return None
        return self._restriction(
            "strong_auth_lockout", subject, until, "verification_failure_threshold"
        )

    def _restriction(self, kind, subject, until, reason_code) -> RestrictionStatus:
        now = self._now()
        remaining = int((until - now).total_seconds())
        return RestrictionStatus(
            kind=kind,
            scope=subject,
            reason_code=reason_code,
            active=remaining > 0,
            locked_at=now,
            unlock_at=until,
            retry_after_seconds=max(remaining, 0),
        )

    # ------------------------------------------------- suspicious requests
    def suspicious_restriction(
        self, principal: Principal | None, *, session_id: str | None = None
    ) -> RestrictionStatus | None:
        subject = self._subject(principal, session_id)
        until = self._lock_until(SUSPICIOUS_SCOPE, subject)
        if until is None:
            return None
        return self._restriction(
            "suspicious_restriction", subject, until, "suspicious_threshold_reached"
        )


__all__ = [
    "INFRASTRUCTURE_ERROR_CODES",
    "SecurityRestrictions",
]
