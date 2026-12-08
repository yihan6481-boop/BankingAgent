"""Password verification and owner-scoped session operations."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timezone

from .config import SecurityConfig
from .db import read_connection, write_transaction
from .schemas import Principal, SessionBinding

PASSWORD_ALGORITHM = "pbkdf2_hmac_sha256"


class IdentityError(Exception):
    """Authentication/authorization failure with a stable code."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def hash_password(password: str, iterations: int, salt: bytes | None = None):
    """Salted PBKDF2-HMAC-SHA256.  Returns (salt_hex, hash_hex, algorithm, iters)."""
    if not isinstance(password, str) or not password:
        raise ValueError("password 必须是非空文本")
    salt_bytes = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_bytes, iterations)
    return salt_bytes.hex(), digest.hex(), PASSWORD_ALGORITHM, iterations


def verify_password(password: str, salt_hex: str, expected_hash: str, iterations: int) -> bool:
    try:
        if isinstance(password, bool) or not isinstance(password, str):
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), iterations
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), expected_hash)


class IdentityService:
    """Credential storage, login and session binding."""

    def __init__(self, config: SecurityConfig | None = None, now_provider=None):
        from .config import DEFAULT_SECURITY_CONFIG

        self.config = config or DEFAULT_SECURITY_CONFIG
        self.now_provider = now_provider or _utcnow

    # ------------------------------------------------------------------ time
    def _now(self) -> datetime:
        value = self.now_provider()
        if not isinstance(value, datetime):
            raise TypeError("now_provider 必须返回 datetime")
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("now_provider 必须返回带时区的 datetime")
        return value.replace(microsecond=0)

    def _password_hasher(self, password):
        return hash_password(password, self.config.password_hash_iterations)

    # -------------------------------------------------------------- helpers
    @staticmethod
    def _principal_from_row(row) -> Principal:
        return Principal(
            principal_id=row["principal_id"],
            user_id=row["user_id"],
            display_name=row["display_name"],
            kind=row["kind"],
            authenticated_at=datetime.fromisoformat(row["created_at"]),
            credential_id=None,
        )

    @staticmethod
    def _session_from_row(row) -> SessionBinding:
        return SessionBinding(
            session_id=row["session_id"],
            principal_id=row["principal_id"],
            user_id=row["user_id"],
            credential_id=row["credential_id"],
            protocol=row["protocol"],
            created_at=datetime.fromisoformat(row["created_at"]),
            last_seen_at=datetime.fromisoformat(row["last_seen_at"]),
            credential_expires_at=datetime.fromisoformat(row["credential_expires_at"]),
            revoked=bool(row["revoked"]),
        )

    # -------------------------------------------------------------- session
    def get_session(self, session_id) -> SessionBinding | None:
        if not isinstance(session_id, str) or not session_id:
            return None
        with read_connection() as connection:
            row = connection.execute(
                "SELECT * FROM auth_sessions WHERE session_id = %s", (session_id,)
            ).fetchone()
        return self._session_from_row(row) if row is not None else None

    def get_principal(self, principal_id) -> Principal | None:
        if not isinstance(principal_id, str) or not principal_id:
            return None
        with read_connection() as connection:
            row = connection.execute(
                "SELECT * FROM principals WHERE principal_id = %s", (principal_id,)
            ).fetchone()
        return self._principal_from_row(row) if row is not None else None

    def resolve_principal(self, session_id) -> Principal | None:
        """Server-side principal for a session; ``None`` if unusable/expired."""
        binding = self.get_session(session_id)
        if binding is None or binding.revoked:
            return None
        if binding.credential_expires_at <= self._now():
            return None
        if binding.protocol == "v2":
            with read_connection() as connection:
                active = connection.execute(
                    "SELECT 1 FROM credentials c JOIN principals p ON p.principal_id=c.principal_id "
                    "WHERE c.credential_id=%s AND c.principal_id=%s AND c.revoked=0 AND p.status='active'",
                    (binding.credential_id, binding.principal_id),
                ).fetchone()
            if active is None:
                return None
        principal = self.get_principal(binding.principal_id)
        if principal is None:
            return None
        return principal.model_copy(update={"credential_id": binding.credential_id})

    def touch_session(self, session_id):
        with write_transaction() as connection:
            connection.execute(
                "UPDATE auth_sessions SET last_seen_at = %s WHERE session_id = %s",
                (self._now().isoformat(), session_id),
            )

    def revoke_session(self, session_id):
        with write_transaction() as connection:
            connection.execute(
                "UPDATE auth_sessions SET revoked = 1 WHERE session_id = %s",
                (session_id,),
            )
            # Durable revocation also retires unconsumed proofs. Receipts and
            # lifecycle snapshots are retained for authenticated recovery.
            connection.execute(
                "UPDATE security_challenges SET status='cancelled', cancelled_at=%s "
                "WHERE session_id=%s AND status IN ('pending','verified')",
                (self._now().isoformat(), session_id),
            )
            connection.execute(
                "UPDATE security_authorizations SET consumed=1, consumed_at=%s "
                "WHERE session_id=%s AND consumed=0",
                (self._now().isoformat(), session_id),
            )

    def assert_session_owner(self, session_id, principal: Principal):
        """A session must belong to the principal that presents it."""
        binding = self.get_session(session_id)
        if binding is None:
            raise IdentityError("session_not_found", "会话不存在或后端已重启")
        if binding.revoked:
            raise IdentityError("session_revoked", "会话已失效，请重新登录")
        if binding.principal_id != principal.principal_id:
            raise IdentityError("session_principal_mismatch", "该会话不属于当前登录身份")
        if binding.credential_expires_at <= self._now():
            raise IdentityError("credential_expired", "访问凭据已过期，请重新登录")
        return binding

    def legacy_demo_principal(self):
        raise IdentityError("legacy_demo_disabled", "legacy_demo_disabled")


def assert_object_owner(row, expected_user_id: int, object_name: str):
    """Ownership check helper for a fetched business row.

    Public product catalogues are the only documented exception; everything
    else must carry ``owner_id``/``user_id`` equal to the acting principal.
    """
    if row is None:
        raise IdentityError(f"{object_name}_not_found", f"{object_name} 不存在")
    actual = None
    try:
        keys = row.keys()
    except AttributeError:
        keys = []
    for candidate in ("owner_id", "user_id"):
        if candidate in keys:
            actual = row[candidate]
            break
    if actual is None:
        raise IdentityError(f"{object_name}_ownership_unknown", "资源缺少归属信息，拒绝访问")
    if int(actual) != int(expected_user_id):
        raise IdentityError(f"{object_name}_not_found", f"{object_name} 不存在")
    return row


__all__ = [
    "IdentityError",
    "IdentityService",
    "assert_object_owner",
    "hash_password",
    "verify_password",
    "PASSWORD_ALGORITHM",
]
