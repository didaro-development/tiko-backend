"""Shared FastAPI dependencies: current user, session/API-key auth, workspace guards."""
from __future__ import annotations

import secrets
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status

from .db import connect, now_ms
from .security import hash_api_key
from .tokens import decode_token


def _secret(request: Request) -> bytes:
    return request.app.state.secret


def extract_bearer_token(authorization: str | None) -> str | None:
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    token = authorization.split(" ", 1)[1].strip()
    return token or None


def resolve_user_from_token(secret: bytes, token: str) -> dict | None:
    """Resolve an active user from either a session token or an MCP API key."""
    now = now_ms()
    token_hash = hash_api_key(token)
    with connect() as conn:
        # 1. Check MCP / API keys first
        api_key = conn.execute(
            """SELECT u.id, u.email, u.name, u.verified, u.verified_at,
                      u.eod_review_time, u.created_at
               FROM api_keys k
               JOIN users u ON u.id = k.user_id
               WHERE k.key_hash = ? AND k.revoked_at IS NULL""",
            (token_hash,),
        ).fetchone()
        if api_key:
            return dict(api_key)

        # 2. Validate signed session token against active sessions row
        payload = decode_token(secret, token)
        if not payload:
            return None
        row = conn.execute(
            """SELECT u.id, u.email, u.name, u.verified, u.verified_at,
                      u.eod_review_time, u.created_at
               FROM sessions s
               JOIN users u ON u.id = s.user_id
               WHERE s.token_hash = ?
                 AND s.user_id = ?
                 AND s.revoked_at IS NULL
                 AND s.expires_at > ?""",
            (token_hash, payload["sub"], now),
        ).fetchone()
        if row:
            return dict(row)
    return None


def current_user(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
) -> dict:
    token = extract_bearer_token(authorization)
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    user = resolve_user_from_token(_secret(request), token)
    if not user:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token")
    return user


CurrentUser = Annotated[dict, Depends(current_user)]


def require_workspace_member(conn, workspace_id: str, user_id: str, *, manage: bool = False) -> str:
    row = conn.execute(
        "SELECT role FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
        (workspace_id, user_id),
    ).fetchone()
    if not row:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workspace not found")
    role = row["role"]
    if manage and role not in ("owner", "admin"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient permissions")
    return role


require_org_member = require_workspace_member


def new_token() -> str:
    return secrets.token_urlsafe(24)
