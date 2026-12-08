"""Session chat backed by the same durable dialogue engine as the main UI."""

from api.auth import SessionID, require_principal
from typing import Literal
from uuid import uuid4

from fastapi import Depends, Header
from pydantic import Field, ValidationError

from contracts import StrictModel
from contracts.workflow import ToolResult
from dialogue.business import READS
from dialogue.loop import DialogueLoop
from dialogue.store import DialogueStore
from execution.sessions import session_for
from lifecycle.views import SecureTaskResponse
from security.schemas import Principal
from security.totp import independent_protocol

from . import dialogue
from .secure import router


class SecureChatRequest(StrictModel):
    message: str = Field(min_length=1, max_length=2000)
    intent_mode: Literal["analysis", "action"] = "analysis"
    client_message_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{8,100}$")


class SecureChatResponse(StrictModel):
    contract_version: Literal["nl-1.0"] = "nl-1.0"
    action: str
    message: str
    tool_name: str | None = None
    result: ToolResult | None = None
    error_code: str | None = None
    task: SecureTaskResponse | None = None
    turn_id: str | None = None
    displays: list[dict] = Field(default_factory=list)
    context_source: Literal["uploaded", "bank"] | None = None


READ_ONLY_TOOLS = READS | {"cards_balance", "recipient_candidates", "call_result_read"}


def run_turn(session_id, message, principal, *, channel, client_id=None, allowed_tools=None):
    store = DialogueStore()
    body = dialogue.Send(client_message_id=client_id or uuid4().hex, message=message)
    cid = store.session_dialogue(principal, session_id, channel)
    token = independent_protocol.set(True)
    try:
        refusal = dialogue.message_preflight(principal, session_id, cid, body)
        if refusal is not None:
            return refusal
        from lifecycle.store import TaskError

        try:
            turn = DialogueLoop(dialogue.provider_factory(), allowed_tools=allowed_tools).run(
                principal,
                session_id,
                cid,
                body.client_message_id,
                body.message,
            )
        except TaskError as exc:
            return dialogue.message_refusal(principal, cid, body, exc)
        return cid, turn
    finally:
        independent_protocol.reset(token)


@router.post("/chat", response_model=SecureChatResponse)
def chat(
    session_id: SessionID,
    body: SecureChatRequest,
    principal: Principal = Depends(require_principal),
    client_message_id: str | None = Header(
        None, alias="X-Client-Message-Id", pattern=r"^[A-Za-z0-9_-]{8,100}$"
    ),
):
    result = run_turn(
        session_id,
        body.message,
        principal,
        channel=f"secure-{body.intent_mode}",
        client_id=body.client_message_id or client_message_id,
        allowed_tools=READ_ONLY_TOOLS if body.intent_mode == "analysis" else None,
    )
    if not isinstance(result, tuple):
        return result
    cid, turn = result
    rendered = dialogue.view_with_turn(principal, session_id, cid, turn["id"])
    current = next(item for item in rendered["turns"] if item["id"] == turn["id"])
    state = dialogue.ui_state(session_id, cid, principal)
    from dialogue.read_results import effective
    from .ui_integration import display_result

    displays = []
    source = None
    for call in DialogueStore().calls(turn["id"]):
        value = effective(call, principal, cid, turn["id"]).get("result") or {}
        if value.get("status") != "completed" or call["name"] not in READ_ONLY_TOOLS:
            continue
        payload = value.get("data") or {}
        if not isinstance(payload, dict) or payload.get("status") != "success":
            continue
        try:
            read_result = ToolResult.model_validate(
                {k: v for k, v in payload.items() if k not in {"historical", "queried_at"}}
            )
        except ValidationError:
            continue
        display = display_result(call["name"], read_result, read_result.message)
        if display is not None:
            displays.append(display.model_dump(mode="json"))
        if call["name"] == "query_uploaded_bills":
            source = "uploaded"
    session_for(session_id).conversation_turn_id = current["id"]
    return SecureChatResponse(
        action="error" if current["error_code"] else "reply",
        message=current["answer"],
        error_code=current["error_code"],
        task=state["task"],
        turn_id=current["id"],
        displays=displays,
        context_source=source,
    )
