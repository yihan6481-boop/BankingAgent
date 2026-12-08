"""Additive bill-vision-1.0 API on the existing secure authenticated protocol."""

from api.auth import SessionID, require_principal
from fastapi import APIRouter, Depends, Request, Response, Query as HttpQuery
from fastapi.responses import FileResponse
from pathlib import Path
from lifecycle.routes import session_for
from security.schemas import Principal
from api.secure import protocol
from api.runtime import get_runtime
from .models import Revision, Edit, Confirm, Query
from .models import QueryResult
from .contracts import Envelope, Document, Documents, Version, Deleted
from image_input import VisionError, MAX_BYTES
from . import service

router = APIRouter(prefix="/api/me", dependencies=[Depends(protocol)], tags=["billvision"])


def envelope(data):
    return dict(contract_version="bill-vision-1.0", data=data)


def evict(principal, deleted=None):
    with get_runtime()._lock:
        sessions = [
            s for s in get_runtime()._sessions.values() if s.principal_id == principal.principal_id
        ]
    for session in sessions:
        with get_runtime().session_lock(session.session_id):
            reply = get_runtime().get_last_reply(session.session_id)
            if getattr(reply, "tool_name", None) in {"query_uploaded_bills", "query_data"}:
                get_runtime().set_last_reply(session.session_id, None)
            if deleted:
                session.billvision_documents = [
                    ref for ref in getattr(session, "billvision_documents", []) if ref != deleted
                ]


@router.post("/bills", response_model=Envelope[Document])
async def upload(
    session_id: SessionID, request: Request, principal: Principal = Depends(require_principal)
):
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > MAX_BYTES:
            raise VisionError("image_size_unsupported", "图片须在10MiB以内", 413)
    # Synchronous image decoding/DB work runs outside the event loop.
    from starlette.concurrency import run_in_threadpool

    value = await run_in_threadpool(service.upload, principal, bytes(data))
    with get_runtime().session_lock(session_id):
        s = session_for(session_id)
        s.billvision_documents = list(
            dict.fromkeys([*getattr(s, "billvision_documents", []), value["document_id"]])
        )
    return envelope(value)


@router.get("/bills", response_model=Envelope[Documents])
def listing(session_id: SessionID, principal: Principal = Depends(require_principal)):
    return envelope(service.list_documents(principal))


@router.post("/bills/query", response_model=Envelope[QueryResult])
def query(session_id: SessionID, body: Query, principal: Principal = Depends(require_principal)):
    return envelope(service.query(principal, body))


@router.get("/bills/{document_id}", response_model=Envelope[Document])
def detail(
    session_id: SessionID, document_id: str, principal: Principal = Depends(require_principal)
):
    return envelope(service.get(principal, document_id))


@router.get("/bills/{document_id}/image")
def image(
    session_id: SessionID, document_id: str, principal: Principal = Depends(require_principal)
):
    raw, mime = service.image(principal, document_id)
    return Response(
        raw,
        media_type=mime,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/bills/{document_id}/versions", response_model=Envelope[list[Version]])
def versions(
    session_id: SessionID, document_id: str, principal: Principal = Depends(require_principal)
):
    return envelope(service.versions(principal, document_id))


@router.post("/bills/{document_id}/select", response_model=Envelope[Document])
def select(
    session_id: SessionID, document_id: str, principal: Principal = Depends(require_principal)
):
    data = service.get(principal, document_id)
    with get_runtime().session_lock(session_id):
        s = session_for(session_id)
        s.billvision_documents = [document_id]
    return envelope(data)


@router.post("/bills/{document_id}/recognize", response_model=Envelope[Document])
def recognize(
    session_id: SessionID,
    document_id: str,
    body: Revision,
    principal: Principal = Depends(require_principal),
):
    value = service.recognize(principal, document_id, body.revision)
    evict(principal)
    return envelope(value)


@router.put("/bills/{document_id}/rows", response_model=Envelope[Document])
def edit(
    session_id: SessionID,
    document_id: str,
    body: Edit,
    principal: Principal = Depends(require_principal),
):
    value = service.edit(principal, document_id, body)
    evict(principal)
    return envelope(value)


@router.post("/bills/{document_id}/confirm", response_model=Envelope[Document])
def confirm(
    session_id: SessionID,
    document_id: str,
    body: Confirm,
    principal: Principal = Depends(require_principal),
):
    value = service.confirm(principal, document_id, body)
    evict(principal)
    return envelope(value)


@router.delete("/bills/{document_id}", response_model=Envelope[Deleted])
def delete(
    session_id: SessionID,
    document_id: str,
    revision: int = HttpQuery(ge=1),
    principal: Principal = Depends(require_principal),
):
    value = service.delete(principal, document_id, revision)
    evict(principal, document_id)
    return envelope(value)


def register_page(app):
    @app.get("/bill-vision-review", include_in_schema=False)
    def page():
        return FileResponse(
            Path(__file__).resolve().parents[2] / "manual/bill_vision_review.html",
            headers={"Cache-Control": "no-store"},
        )


def register(app):
    from fastapi.responses import JSONResponse
    from .validation import validation_error

    async def problem(request, exc):
        return JSONResponse(
            status_code=exc.status,
            content={
                "contract_version": "bill-vision-1.0",
                "error": {"code": exc.code, "message": exc.message},
            },
            headers={"Cache-Control": "no-store"},
        )

    app.add_exception_handler(VisionError, problem)
    app.state.billvision_validation = validation_error
    app.include_router(router)
    register_page(app)
