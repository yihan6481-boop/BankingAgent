"""Authenticated and public analysis reads over verified banking data."""

from api.auth import SessionID, require_principal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Header
from pydantic import Field

from analysis_models import (
    Strict,
    MonthReportArgs,
    YearReportArgs,
    AnomalyArgs,
    CompareArgs,
    SuitabilityArgs,
    AnalysisResult,
    QueryArgs,
)
from analysis_service import CATALOG, analyze
from analysis_models import ProductComparison
from execution.tool_registry import build_default_registry
from execution.tool_router import ToolRouter
from security.result_guard import contains_sensitive_result
from security.schemas import Principal
from lifecycle.store import TaskStore
from .runtime import get_runtime
from .secure_chat import run_turn
from .dialogue import view_with_turn
from dialogue.store import DialogueStore
from contracts import StrictModel
from contracts.workflow import ToolResult
from dataclasses import dataclass


class MonthlyRequest(Strict):
    tool: Literal["get_monthly_cash_flow_report"]
    arguments: MonthReportArgs


class AnnualRequest(Strict):
    tool: Literal["get_annual_cash_flow_report"]
    arguments: YearReportArgs


class ClueRequest(Strict):
    tool: Literal["get_expense_clues"]
    arguments: AnomalyArgs


class CompareRequest(Strict):
    tool: Literal["compare_wealth_products"]
    arguments: CompareArgs


class SuitabilityRequest(Strict):
    tool: Literal["explain_wealth_suitability"]
    arguments: SuitabilityArgs


class QueryRequest(Strict):
    tool: Literal["query_financial_records"]
    arguments: QueryArgs


ReadRequest = Annotated[
    MonthlyRequest
    | AnnualRequest
    | ClueRequest
    | CompareRequest
    | SuitabilityRequest
    | QueryRequest,
    Field(discriminator="tool"),
]


class ChatRequest(Strict):
    message: str = Field(min_length=1, max_length=2000)
    intent_mode: Literal["analysis", "action"] = "analysis"


class Error(Strict):
    code: Literal[
        "invalid_analysis_arguments",
        "unknown_analysis_tool",
        "principal_required",
        "card_not_found",
        "product_not_found",
        "analysis_data_unavailable",
        "analysis_snapshot_changed",
        "analysis_verification_failed",
        "purchase_fact_mismatch",
        "invalid_arguments",
        "tool_execution_error",
        "permission_denied",
        "query_authorization_required",
        "agent_failed",
        "service_unavailable",
        "query_scope_unclear",
    ]
    message: str


class Problem(Strict):
    code: Literal[
        "invalid_analysis_arguments",
        "product_not_found",
        "analysis_data_unavailable",
        "session_not_found",
        "unauthorized",
        "credential_expired",
        "session_principal_mismatch",
    ]
    message: str


class AnalysisEntry(Strict):
    step_id: str | None = None
    tool: Literal[
        "get_monthly_cash_flow_report",
        "get_annual_cash_flow_report",
        "get_expense_clues",
        "compare_wealth_products",
        "explain_wealth_suitability",
        "query_financial_records",
    ]
    result: AnalysisResult


class BusinessMessage(StrictModel):
    status: Literal["ready", "success", "failed"]
    message: str


@dataclass(frozen=True)
class AnalysisRead:
    tool_name: str
    tool_result: ToolResult

    @property
    def message(self):
        return self.tool_result.message


class Envelope(Strict):
    contract_version: Literal["analysis-1.0"] = "analysis-1.0"
    session_id: str
    analyses: list[AnalysisEntry] = Field(default_factory=list, max_length=9)
    business: BusinessMessage
    lifecycle_id: str | None = None
    revision: int | None = None
    error: Error | None = None


router = APIRouter(
    prefix="/api/me/analysis",
    tags=["analysis-1.0"],
    responses={401: {"model": Problem}, 404: {"model": Problem}, 422: {"model": Problem}},
)
public_router = APIRouter(
    prefix="/api/analysis", tags=["analysis-1.0-public"], responses={422: {"model": Problem}}
)


@public_router.post("/products/compare", response_model=ProductComparison)
def public_comparison(body: CompareArgs):
    from storage.config import pg02_enabled

    if pg02_enabled():
        from storage.application import public_comparison as pg_compare

        return pg_compare(body)
    value = analyze("compare_wealth_products", body)
    if not value["success"]:
        raise HTTPException(422, value["error_code"])
    return value["data"]


def present_analysis(session_id, session, reply=None, *, entries=(), message=None, code=None):
    entries = list(entries)
    if session.current_task and session.reply_lifecycle_id == session.lifecycle_id:
        for step in session.current_task.steps:
            if (
                step.tool_name in CATALOG
                and step.status == "completed"
                and step.result
                and step.result.success
            ):
                entries.append(
                    AnalysisEntry(
                        step_id=step.step_id, tool=step.tool_name, result=step.result.data
                    )
                )
    if reply:
        result = reply.tool_result
        message = result.message
        if result.success:
            entries.append(AnalysisEntry(tool=reply.tool_name, result=result.data))
        else:
            code = result.error_code or "service_unavailable"
    if code and code not in Error.model_fields["code"].annotation.__args__:
        code = "agent_failed"
    error = Error(code=code, message=message or code) if code else None
    record = (
        TaskStore().load(session.lifecycle_id, session.principal) if session.lifecycle_id else None
    )
    return Envelope(
        session_id=session_id,
        analyses=entries[:9],
        business=BusinessMessage(
            status="failed" if error else "success" if entries else "ready",
            message=message or "当前会话状态已同步。",
        ),
        lifecycle_id=session.lifecycle_id,
        revision=record.revision if record else None,
        error=error,
    )


def session_for(session_id):
    session = get_runtime().get_session(session_id)
    if session is None:
        raise HTTPException(404, "session_not_found")
    return session


@router.post("/read", response_model=Envelope)
def read(
    session_id: SessionID, body: ReadRequest, principal: Principal = Depends(require_principal)
):
    session = session_for(session_id)
    with get_runtime().session_lock(session_id):
        dispatch = ToolRouter(build_default_registry(include_analysis=True)).dispatch(
            body.tool, body.arguments.model_dump(mode="json"), principal=principal, session=session
        )
        reply = AnalysisRead(body.tool, dispatch.result)
        get_runtime().set_last_reply(session_id, reply)
        session.reply_lifecycle_id = None
        return present_analysis(session_id, session, reply)


@router.post("/chat", response_model=Envelope)
def chat(
    session_id: SessionID,
    body: ChatRequest,
    principal: Principal = Depends(require_principal),
    client_message_id: str | None = Header(
        default=None, alias="X-Client-Message-Id", pattern=r"^[A-Za-z0-9_-]{8,100}$"
    ),
):
    session = session_for(session_id)
    result = run_turn(
        session_id,
        body.message,
        principal,
        channel=f"analysis-{body.intent_mode}",
        client_id=client_message_id,
        allowed_tools=frozenset(CATALOG) if body.intent_mode == "analysis" else None,
    )
    if not isinstance(result, tuple):
        return result
    cid, turn = result
    view = view_with_turn(principal, session_id, cid, turn["id"])
    current = next(item for item in view["turns"] if item["id"] == turn["id"])
    entries = [
        AnalysisEntry(tool=call["name"], result=value["data"]["data"])
        for call in DialogueStore().calls(turn["id"])
        if call["name"] in CATALOG
        and (value := call.get("result"))
        and value.get("status") == "completed"
        and not contains_sensitive_result(value["data"]["data"], tool_name=call["name"])
    ]
    return present_analysis(
        session_id, session, entries=entries, message=current["answer"], code=current["error_code"]
    )


@router.get("/state", response_model=Envelope)
def state(session_id: SessionID, principal: Principal = Depends(require_principal)):
    return present_analysis(
        session_id, session_for(session_id), get_runtime().get_last_reply(session_id)
    )
