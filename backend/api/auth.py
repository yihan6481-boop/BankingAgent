"""Session login, revocation, and bearer binding for authenticated routes."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from contracts.auth import LoginRequest, LoginResponse, PrincipalView
from security.identity import IdentityError
from security.schemas import Principal
from security.service import get_security_services

from execution.sessions import restore_principal
from storage.pg02 import current_context, principal_scope, verified_owned_session, verified_session

from .runtime import get_runtime

router = APIRouter(prefix="/api", tags=["session-auth"])


def problem(status_code, code, message):
    return JSONResponse(
        status_code=status_code,
        content={"code": code, "message": message},
        headers={"Cache-Control": "no-store"},
    )


async def require_principal(response: Response, authorization: str | None = Header(default=None)):
    """Bind a verified principal and owner context for the authenticated request."""
    response.headers["Cache-Control"] = "no-store"
    scheme, _, token = (authorization or "").partition(" ")
    if (
        scheme.lower() != "bearer"
        or not token
        or len(token) > 256
        or not token.isascii()
        or not all(c.isalnum() or c in "-_" for c in token)
    ):
        raise HTTPException(
            401,
            "unauthorized",
            headers={
                "WWW-Authenticate": "Bearer",
                "Cache-Control": "no-store",
            },
        )
    try:
        context, row = await run_in_threadpool(
            verified_session, token, get_security_services().now_provider()
        )
    except IdentityError as exc:
        raise HTTPException(
            401,
            exc.code,
            headers={
                "WWW-Authenticate": "Bearer",
                "Cache-Control": "no-store",
            },
        ) from None
    with principal_scope(context):
        yield restore_principal(context, row)


def authenticated_session_id(_principal: Principal = Depends(require_principal)) -> str:
    return current_context().session_id


SessionID = Annotated[str, Depends(authenticated_session_id)]


def recheck_session(session_id):
    try:
        verified_owned_session(session_id, get_security_services().now_provider())
    except IdentityError as exc:
        raise HTTPException(401, exc.code) from None


@router.post("/auth/login", response_model=LoginResponse)
def login(body: LoginRequest, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    services = get_security_services()
    if not services.config.demo_login_enabled:
        return problem(403, "unauthorized", "模拟登录已关闭")
    from security.login_limit import reserve

    source = request.client.host if request.client else "unknown"
    wait = reserve(source, body.username)
    if wait:
        response = problem(429, "suspicious_restricted", f"登录尝试过于频繁，请在 {wait} 秒后重试")
        response.headers["Retry-After"] = str(wait)
        return response
    try:
        principal, binding, token = services.identity.login(body.username, body.password)
    except IdentityError as error:
        # 认证失败按来源计数，与已认证用户的验证失败分开。
        return problem(401, "unauthorized", error.message)
    reserve(source, body.username, success=True)
    get_runtime().create_session(principal=principal, protocol="v2", session_id=binding.session_id)
    return LoginResponse(
        session_id=binding.session_id,
        access_token=token,
        principal=PrincipalView(
            principal_id=principal.principal_id,
            user_id=principal.user_id,
            display_name=principal.display_name,
            kind=principal.kind,
            session_protocol="v2",
        ),
        credential_expires_at=binding.credential_expires_at,
        credential_hint=binding.session_id[:8],
    )


@router.post("/auth/logout")
def logout(session_id: SessionID, response: Response):
    response.headers["Cache-Control"] = "no-store"
    services = get_security_services()
    with get_runtime().session_lock(session_id):
        services.identity.revoke_session(session_id)
        get_runtime().discard_session(session_id)
    return {"contract_version": "2.0", "revoked": True}
