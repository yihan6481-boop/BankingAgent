"""Additive authenticated tools, deliberately separate from /chat."""

from api.auth import SessionID, require_principal
from fastapi import Depends
from api.secure import router
from api.runtime import get_runtime
from security.schemas import Principal
from tool_foundation import Call, run


@router.get("/tools/capabilities")
def capabilities(principal: Principal = Depends(require_principal)):
    from foundation.gateway import capabilities as describe

    return describe()


@router.post("/tools/call")
def call_tool(session_id: SessionID, body: Call, principal: Principal = Depends(require_principal)):
    with get_runtime().session_lock(session_id):
        return run(body, principal, session_id)
