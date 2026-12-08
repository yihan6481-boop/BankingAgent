"""Authenticated structured queries over recorded financial data."""

from api.auth import SessionID, require_principal
from fastapi import Depends

from execution.sessions import session_for, session_lock
from security.schemas import Principal

from .secure import router as secure_router

from data_query import QueryBatch


@secure_router.post("/data/query")
def data_query(
    session_id: SessionID, body: QueryBatch, principal: Principal = Depends(require_principal)
):
    """Additive read-only plan API. No SQL or owner arguments are accepted."""
    from data_query import verified_execute

    with session_lock(session_id):
        from security.service import get_security_services
        from security.config import BUSINESS_TIMEZONE

        session = session_for(session_id)
        # Capture once per request; never inherit a previous chat day's cutoff.
        session.conversation_business_date = (
            get_security_services().strong_auth.now_provider().astimezone(BUSINESS_TIMEZONE).date()
        )
        return dict(
            contract_version="data-query-1", data=verified_execute(principal, body, session)
        )
