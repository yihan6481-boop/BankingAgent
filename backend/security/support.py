"""Automation pause stays authoritative when the seat channel is disabled."""

import os

from contracts.support import SupportView
from features import enabled as feature_enabled

from .payment_auth import enabled


def seat_configured():
    return feature_enabled("assistance") and bool(os.getenv("BA_SUPPORT_CREDENTIAL_FILE"))


def status(sid):
    if not enabled():
        return SupportView().model_dump()
    if seat_configured():
        from assistance.service import status as current

        return current(sid)
    from storage.pg02 import read_snapshot

    with read_snapshot() as db:
        row = db.raw.execute(
            "SELECT paused FROM mobile_security.support_requests WHERE session_id=%s",
            (sid,),
        ).fetchone()
    return dict(
        SupportView(automation_paused=bool(row and row["paused"])).model_dump(),
        support_available=False,
    )


def request(sid, paused=True):
    if not enabled() or not seat_configured():
        return status(sid)
    from assistance.service import request as start, end

    return start(sid) if paused else end(sid, resume=True)


def assert_new_automation(sid):
    if enabled() and status(sid)["automation_paused"]:
        from lifecycle.store import TaskError

        error = TaskError("automation_paused_for_support", status=409)
        error.preparation_no_task = True
        raise error


def recent_risk_context(sid):
    from assistance.risk import recent_context

    return recent_context(sid)
