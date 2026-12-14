from contextlib import asynccontextmanager
import os
from pathlib import Path
import secrets

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from build_info import loaded_build
from database import initialize_database
from image_input import VisionError
from lifecycle.store import TaskError
from payments import routes as payment_routes  # noqa: F401 - registers secure payment routes
from payments.errors import PaymentError
from security.config import load_security_config
from security.strong_auth import StrongAuthError
from storage.errors import StorageError
from storage.pg02 import close_store

from . import (
    analysis,
    auth,
    data_reads,  # noqa: F401 - registers routes on secure.router
    dialogue,
    mobile,  # noqa: F401 - registers routes on secure.router
    mobile_business,  # noqa: F401 - registers routes on secure.router
    payment_dialogue,  # noqa: F401 - registers routes on secure.router
    secure,
    secure_chat,  # noqa: F401 - registers routes on secure.router
    tool_foundation,  # noqa: F401 - registers routes on secure.router
    ui_integration,  # noqa: F401 - registers routes on secure.router
)
from .plugins import register_optional_plugins
from .read import router as read_router
from .runtime import get_runtime

BACKEND_VERSION = "1.0.0-rc.1"


@asynccontextmanager
async def lifespan(app: FastAPI):
    loaded_build()
    get_runtime()
    try:
        if os.getenv("BA_ENV") != "dev" or os.getenv("BA_PG_DSN") or os.getenv("DATABASE_URL"):
            initialize_database()
        yield
    finally:
        close_store()


app = FastAPI(title="Banking Agent API", version=BACKEND_VERSION, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(load_security_config().cors_allow_origins),
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Content-Type",
        "Authorization",
        "X-Client-Message-Id",
        "X-Voice-Request-Id",
        "X-Audio-Duration-Ms",
    ],
)

# Secure adapters add routes before the router is included in the application.
app.include_router(secure.router)
app.include_router(dialogue.router)
app.include_router(auth.router)
app.include_router(read_router)
app.include_router(analysis.router)
app.include_router(analysis.public_router)


@app.get("/api/health")
def health():
    from dialogue.provider import model_configured

    return {
        "status": "ok",
        "backend_version": BACKEND_VERSION,
        "llm_configured": model_configured(),
    }


def require_internal_token(x_internal_token: str | None = Header(default=None)):
    expected = os.getenv("BA_INTERNAL_TOKEN")
    if (
        expected
        and x_internal_token is not None
        and secrets.compare_digest(expected.encode(), x_internal_token.encode())
    ):
        return
    if not expected and x_internal_token is None and os.getenv("BA_ENV") == "dev":
        return
    raise HTTPException(
        401 if x_internal_token is None else 403,
        "unauthorized" if x_internal_token is None else "forbidden",
        headers={"Cache-Control": "no-store"},
    )


@app.get(
    "/internal/build-info", include_in_schema=False, dependencies=[Depends(require_internal_token)]
)
def internal_build_info():
    return JSONResponse(loaded_build(), headers={"Cache-Control": "no-store"})


def _problem_response(exc: VisionError | PaymentError):
    return JSONResponse(
        status_code=exc.status,
        content={"code": exc.code, "message": exc.message},
        headers={"Cache-Control": "no-store"},
    )


@app.exception_handler(VisionError)
async def query_problem(request: Request, exc: VisionError):
    return _problem_response(exc)


@app.exception_handler(PaymentError)
async def payment_problem(request: Request, exc: PaymentError):
    return _problem_response(exc)


@app.get(
    "/internal/storage-status",
    include_in_schema=False,
    dependencies=[Depends(require_internal_token)],
)
def internal_storage_status():
    from storage.config import pg02_enabled
    from storage.pg02 import readiness

    value = (
        readiness()
        if pg02_enabled()
        else {
            "backend": "postgres",
            "application_ready": False,
            "pg02_transfer_ready": False,
            "pg03_bill_ready": False,
            "pg04_wealth_ready": False,
        }
    )
    return JSONResponse(value, headers={"Cache-Control": "no-store"})


@app.exception_handler(StorageError)
async def storage_error_handler(request: Request, exc: StorageError):
    return auth.problem(503, "storage_unavailable", "storage_unavailable")


@app.exception_handler(StrongAuthError)
async def strong_auth_error(request: Request, exc: StrongAuthError):
    return JSONResponse(
        status_code=409,
        content={"code": exc.code, "message": exc.message},
        headers={"Cache-Control": "no-store"},
    )


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    code = str(exc.detail)
    return JSONResponse(
        status_code=exc.status_code, content={"code": code, "message": code}, headers=exc.headers
    )


@app.exception_handler(RequestValidationError)
async def request_validation_handler(request: Request, exc: RequestValidationError):
    handler = getattr(request.app.state, "billvision_validation", None)
    if handler and request.url.path.split("/")[1:4] == ["api", "me", "bills"]:
        return handler(exc)
    if request.url.path.startswith(("/api/analysis/", "/api/me/analysis/")):
        return JSONResponse(
            status_code=422,
            content={"code": "invalid_analysis_arguments", "message": "分析请求不符合严格Schema"},
        )
    return JSONResponse(
        status_code=422, content={"code": "invalid_request", "message": "请求字段不合法"}
    )


@app.exception_handler(TaskError)
async def task_error_handler(request: Request, exc: TaskError):
    return JSONResponse(
        status_code=exc.status,
        content={
            "code": exc.code,
            "message": exc.message,
            **({"message_quota": exc.quota} if hasattr(exc, "quota") else {}),
        },
    )


@app.get("/", include_in_schema=False)
def root():
    if os.getenv("BA_DEMO_SERVE_ROOT") == "1" and (_ui_dist / "index.html").is_file():
        return FileResponse(_ui_dist / "index.html")
    return {"backend_version": BACKEND_VERSION, "docs": "/docs"}


register_optional_plugins(app)

_ui_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if (_ui_dist / "index.html").is_file():
    app.mount("/ui", StaticFiles(directory=str(_ui_dist), html=True), name="integrated-ui")
