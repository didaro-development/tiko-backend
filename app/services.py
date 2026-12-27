from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import sqlite3

from fastapi import HTTPException, status

from . import security
from .db import connect, new_id, now_ms
from .schemas import AuthResponse, McpKeyOut, UserOut
from .tokens import create_token

CODE_TTL_MS = 10 * 60 * 1000
MAX_ATTEMPTS = 5


def dev_mode() -> bool:
    return os.getenv("TIKO_DEV_OTP", os.getenv("TIKO_DEV_MODE", "0")) == "1"


def _public_user(row) -> UserOut:
    keys = row.keys()
    return UserOut(
        id=row["id"],
        email=row["email"],
        name=row["name"],
        verified=bool(row["verified"]),
        verified_at=row["verified_at"] if "verified_at" in keys else None,
        eod_review_time=row["eod_review_time"] if "eod_review_time" in keys else "21:00",
        created_at=row["created_at"],
    )


def _hash_code(user_id: str, code: str) -> str:
    return hashlib.sha256(f"{user_id}:{code}".encode("utf-8")).hexdigest()


def _issue_code(conn, user_id: str, email: str) -> str:
    code = f"{secrets.randbelow(1_000_000):06d}"
    now = now_ms()
    conn.execute(
        """INSERT INTO email_verifications (user_id, code_hash, expires_at, attempts, created_at)
           VALUES (?, ?, ?, 0, ?)
           ON CONFLICT(user_id) DO UPDATE SET
               code_hash = excluded.code_hash,
               expires_at = excluded.expires_at,
               attempts = 0,
               created_at = excluded.created_at""",
        (user_id, _hash_code(user_id, code), now + CODE_TTL_MS, now),
    )
    conn.execute(
        """INSERT INTO otp_codes (id, email, code, expires_at, used_at, created_at)
           VALUES (?, ?, ?, ?, NULL, ?)""",
        (new_id(), email, code, now + CODE_TTL_MS, now),
    )
    return code


def _create_session(conn, user_id: str, secret: bytes, ttl: int) -> str:
    token = create_token(secret, user_id, ttl)
    now = now_ms()
    conn.execute(
        """INSERT INTO sessions (id, user_id, token_hash, expires_at, revoked_at, created_at)
           VALUES (?, ?, ?, ?, NULL, ?)""",
        (new_id(), user_id, security.hash_api_key(token), now + ttl * 1000, now),
    )
    return token


def register(email: str, password: str, name: str, secret: bytes, ttl: int) -> AuthResponse:
    email = email.strip().lower()
    user_id = new_id()
    created_at = now_ms()
    try:
        with connect() as conn:
            exists = conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone()
            if exists:
                raise HTTPException(status.HTTP_409_CONFLICT, "Email is already registered")
            conn.execute(
                """INSERT INTO users (id, email, name, password_hash, verified, created_at)
                   VALUES (?, ?, ?, ?, 0, ?)""",
                (user_id, email, name.strip(), security.hash_password(password), created_at),
            )
            code = _issue_code(conn, user_id, email)
            token = _create_session(conn, user_id, secret, ttl)
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "Email is already registered") from exc
    shown = code if dev_mode() else None
    return AuthResponse(token=token, user=_public_user(row), dev_code=shown, dev_otp=shown)


def login(email: str, password: str, secret: bytes, ttl: int) -> AuthResponse:
    email = email.strip().lower()
    with connect() as conn:
        row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if not row:
            security.verify_dummy_password(password)
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
        if not security.verify_password(password, row["password_hash"]):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
        dev_code = None
        if not row["verified"]:
            dev_code = _issue_code(conn, row["id"], row["email"])
        token = _create_session(conn, row["id"], secret, ttl)
    shown = dev_code if dev_mode() else None
    return AuthResponse(token=token, user=_public_user(row), dev_code=shown, dev_otp=shown)


def revoke_session(token: str) -> None:
    token_hash = security.hash_api_key(token)
    with connect() as conn:
        conn.execute(
            "UPDATE sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
            (now_ms(), token_hash),
        )


def verify(user_id: str, code: str) -> UserOut:
    code = code.strip()
    now = now_ms()
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM email_verifications WHERE user_id = ?", (user_id,)
        ).fetchone()
        if not row or row["expires_at"] < now or row["attempts"] >= MAX_ATTEMPTS:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Code expired. Request a new one.")
        if not secrets.compare_digest(row["code_hash"], _hash_code(user_id, code)):
            conn.execute(
                "UPDATE email_verifications SET attempts = attempts + 1 WHERE user_id = ?",
                (user_id,),
            )
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "That code doesn't match. Try again.")
        conn.execute("UPDATE users SET verified = 1, verified_at = ? WHERE id = ?", (now, user_id))
        conn.execute("DELETE FROM email_verifications WHERE user_id = ?", (user_id,))
        user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        conn.execute(
            "UPDATE otp_codes SET used_at = ? WHERE email = ? AND code = ? AND used_at IS NULL",
            (now, user["email"], code),
        )
    return _public_user(user)


def resend(user_id: str) -> str | None:
    with connect() as conn:
        user = conn.execute("SELECT email, verified FROM users WHERE id = ?", (user_id,)).fetchone()
        if not user:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
        if user["verified"]:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Email is already verified")
        code = _issue_code(conn, user_id, user["email"])
    return code if dev_mode() else None


def update_me(user_id: str, name: str | None, eod_review_time: str | None) -> UserOut:
    updates = {}
    if name is not None:
        updates["name"] = name.strip()
    if eod_review_time is not None:
        updates["eod_review_time"] = eod_review_time.strip()
    with connect() as conn:
        if updates:
            assignments = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(
                f"UPDATE users SET {assignments} WHERE id = ?",
                list(updates.values()) + [user_id],
            )
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    return _public_user(row)


def create_mcp_key(user_id: str, name: str) -> McpKeyOut:
    raw_key = f"tiko_mcp_{secrets.token_urlsafe(32)}"
    key_id = new_id()
    now = now_ms()
    with connect() as conn:
        conn.execute(
            """INSERT INTO api_keys (id, user_id, name, key_hash, created_at, revoked_at)
               VALUES (?, ?, ?, ?, ?, NULL)""",
            (key_id, user_id, name.strip(), security.hash_api_key(raw_key), now),
        )
    return McpKeyOut(id=key_id, name=name.strip(), key=raw_key, created_at=now)


def _reset_hash(email: str, code: str) -> str:
    # The reset code is emailed to the user, so every caller knows it. Only a hash
    # keyed with the server secret proves the code was issued by us.
    key = os.getenv("TIKO_SECRET", "tiko-reset").encode("utf-8")
    return hmac.new(key, f"reset:{email}:{code}".encode("utf-8"), hashlib.sha256).hexdigest()


def forgot_password(email: str) -> str | None:
    email = email.strip().lower()
    with connect() as conn:
        user = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        if not user:
            return None
        code = f"{secrets.randbelow(1_000_000):06d}"
        now = now_ms()
        conn.execute(
            """INSERT INTO password_resets (email, code_hash, expires_at, attempts, created_at)
               VALUES (?, ?, ?, 0, ?)
               ON CONFLICT(email) DO UPDATE SET
                   code_hash = excluded.code_hash,
                   expires_at = excluded.expires_at,
                   attempts = 0,
                   created_at = excluded.created_at""",
            (email, _reset_hash(email, code), now + CODE_TTL_MS, now),
        )
    return code if dev_mode() else None


def reset_password(email: str, code: str, password: str) -> None:
    email = email.strip().lower()
    now = now_ms()
    with connect() as conn:
        row = conn.execute("SELECT * FROM password_resets WHERE email = ?", (email,)).fetchone()
        if not row or row["expires_at"] < now or row["attempts"] >= MAX_ATTEMPTS:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Code expired. Request a new one.")
        if not secrets.compare_digest(row["code_hash"], _reset_hash(email, code.strip())):
            conn.execute(
                "UPDATE password_resets SET attempts = attempts + 1 WHERE email = ?", (email,)
            )
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "That code doesn't match. Try again.")
        conn.execute(
            "UPDATE users SET password_hash = ?, verified = 1, verified_at = ? WHERE email = ?",
            (security.hash_password(password), now, email),
        )
        conn.execute("DELETE FROM password_resets WHERE email = ?", (email,))
        user = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        if user:
            conn.execute("UPDATE sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL", (now, user["id"]))
            conn.execute("UPDATE api_keys SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL", (now, user["id"]))
