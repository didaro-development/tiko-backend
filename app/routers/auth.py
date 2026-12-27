from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, Request, status

from ..deps import CurrentUser, extract_bearer_token
from ..schemas import (
    AuthResponse,
    ForgotRequest,
    LoginRequest,
    McpKeyCreate,
    McpKeyOut,
    MessageOut,
    RegisterRequest,
    ResendResponse,
    ResetRequest,
    UserOut,
    UserUpdate,
    VerifyRequest,
)
from ..services import (
    create_mcp_key,
    forgot_password,
    login,
    register,
    resend,
    reset_password,
    revoke_session,
    update_me,
    verify,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def register_user(payload: RegisterRequest, request: Request):
    return register(
        payload.email, payload.password, payload.name or payload.display_name or "",
        request.app.state.secret, request.app.state.token_ttl,
    )


@router.post("/login", response_model=AuthResponse)
def login_user(payload: LoginRequest, request: Request):
    return login(
        payload.email, payload.password,
        request.app.state.secret, request.app.state.token_ttl,
    )


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser):
    return UserOut(**user)


@router.patch("/me", response_model=UserOut)
def patch_me(payload: UserUpdate, user: CurrentUser):
    return update_me(user["id"], payload.name, payload.eod_review_time)


@router.post("/verify", response_model=UserOut)
def verify_email(payload: VerifyRequest, user: CurrentUser):
    return verify(user["id"], payload.code)


@router.post("/resend", response_model=ResendResponse)
@router.post("/resend-code", response_model=ResendResponse)
def resend_code(user: CurrentUser):
    code = resend(user["id"])
    return ResendResponse(
        message="If the address is valid, a new code has been sent.",
        dev_code=code,
        dev_otp=code,
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    user: CurrentUser,
    authorization: Annotated[str | None, Header()] = None,
):
    token = extract_bearer_token(authorization)
    if token:
        revoke_session(token)
    return None


@router.post("/mcp-key", response_model=McpKeyOut, status_code=status.HTTP_201_CREATED)
def issue_mcp_key(payload: McpKeyCreate, user: CurrentUser):
    return create_mcp_key(user["id"], payload.name)


@router.post("/forgot", response_model=ResendResponse)
def forgot(payload: ForgotRequest):
    code = forgot_password(payload.email)
    return ResendResponse(
        message="If that email is registered, a reset code is on its way.",
        dev_code=code,
        dev_otp=code,
    )


@router.post("/reset", response_model=MessageOut)
def reset(payload: ResetRequest):
    reset_password(payload.email, payload.code, payload.password)
    return MessageOut(message="Password updated. You can sign in now.")
