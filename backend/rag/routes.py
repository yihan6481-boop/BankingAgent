"""Authenticated Knowledge Base V2 HTTP endpoints (public + tenant RLS private KB)."""

from typing import Literal, get_args

from fastapi import APIRouter, Depends, FastAPI, File, Form, UploadFile
from fastapi.responses import JSONResponse
from pydantic import Field
from starlette.concurrency import run_in_threadpool

from api.auth import require_principal
from api.secure import protocol
from contracts import StrictModel
from security.schemas import Principal
from storage.config import pg02_enabled
from storage.errors import StorageError
from storage.pg02 import current_context

from . import private_kb, service

Category = Literal[
    "transfer",
    "wealth",
    "card",
    "subscription",
    "bills",
    "payment",
    "security",
    "anti_fraud",
    "faq",
]
Scope = Literal["all", "public", "private"]
Reranker = Literal["heuristic", "ollama", "openai"]

CONTRACT_VERSION = "kb-rag-2.0"
_ALLOWED_CATEGORIES = frozenset(get_args(Category))

router = APIRouter(prefix="/api/me", dependencies=[Depends(protocol)], tags=["rag"])


class SearchRequest(StrictModel):
    query: str = Field(min_length=1, max_length=200)
    category: Category | None = None
    top_k: int = Field(4, ge=1, le=6, strict=True)
    scope: Scope = "all"
    reranker: Reranker | None = None


def _error_response(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"code": code, "message": message},
        headers={"Cache-Control": "no-store"},
    )


def _require_owner_for_private():
    if not pg02_enabled():
        return None, _error_response(503, "storage_unavailable", "私有知识库需要 PostgreSQL 存储")
    try:
        ctx = current_context()
        return ctx.owner_uuid, None
    except StorageError:
        return None, _error_response(
            503, "storage_unavailable", "私有知识库上下文或数据库连接不可用"
        )


@router.get("/kb/documents")
def list_kb_documents(
    category: Category | None = None,
    scope: Scope = "all",
    principal: Principal = Depends(require_principal),
):
    del principal
    owner_uuid = None
    if scope in {"all", "private"} and pg02_enabled():
        try:
            owner_uuid = current_context().owner_uuid
        except StorageError:
            owner_uuid = None
    try:
        docs = service.list_documents(category=category, scope=scope, owner_uuid=owner_uuid)
    except StorageError:
        if scope == "private":
            docs = []
        else:
            docs = service.list_documents(category=category, scope="public", owner_uuid=None)
    return {
        "contract_version": CONTRACT_VERSION,
        "data": {"documents": docs, "count": len(docs)},
    }


@router.get("/kb/documents/{doc_id}")
def get_kb_document(
    doc_id: str,
    principal: Principal = Depends(require_principal),
):
    del principal
    owner_uuid = None
    if pg02_enabled():
        try:
            owner_uuid = current_context().owner_uuid
        except StorageError:
            owner_uuid = None
    try:
        detail = private_kb.get_document_detail(owner_uuid, doc_id)
    except private_kb.PrivateKBError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except StorageError:
        return _error_response(503, "storage_unavailable", "知识库存储暂时不可用")
    return {"contract_version": CONTRACT_VERSION, "data": detail}


@router.post("/kb/user-documents", status_code=201)
async def upload_user_document(
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    category: str | None = Form(default="faq"),
    version: str = Form(default="1.0"),
    principal: Principal = Depends(require_principal),
):
    del principal
    owner_uuid, err = _require_owner_for_private()
    if err is not None:
        return err

    norm_category = (category or "faq").strip() or "faq"
    if norm_category not in _ALLOWED_CATEGORIES:
        return _error_response(422, "invalid_category", "不支持的知识库文档分类")

    raw = await file.read(private_kb.MAX_UPLOAD_BYTES + 1)
    if len(raw) > private_kb.MAX_UPLOAD_BYTES:
        return _error_response(413, "file_too_large", "文件大小不能超过 5 MiB")

    try:
        doc = await run_in_threadpool(
            private_kb.ingest_user_document,
            owner_uuid,
            filename=file.filename or "",
            data=raw,
            title=title,
            category=norm_category,
            version=version,
        )
    except private_kb.PrivateKBError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except StorageError:
        return _error_response(503, "storage_unavailable", "私有知识库存储暂时不可用")

    return {"contract_version": CONTRACT_VERSION, "data": {"document": doc}}


@router.delete("/kb/user-documents/{doc_id}")
def delete_user_document(
    doc_id: str,
    principal: Principal = Depends(require_principal),
):
    del principal
    owner_uuid, err = _require_owner_for_private()
    if err is not None:
        return err
    try:
        res = private_kb.delete_user_document(owner_uuid, doc_id)
    except private_kb.PrivateKBError as exc:
        return _error_response(exc.status, exc.code, exc.message)
    except StorageError:
        return _error_response(503, "storage_unavailable", "私有知识库存储暂时不可用")
    return {"contract_version": CONTRACT_VERSION, "data": res}


@router.post("/kb/search")
def search_kb(
    body: SearchRequest,
    principal: Principal = Depends(require_principal),
):
    del principal
    result = service.search(
        body.query,
        category=body.category,
        top_k=body.top_k,
        scope=body.scope,
        reranker=body.reranker,
    )
    return {"contract_version": CONTRACT_VERSION, "data": result}


def register(app: FastAPI) -> None:
    app.include_router(router)
