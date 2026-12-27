"""Signed session tokens built on the standard library.

Token format: base64url(payload_json).base64url(hmac_sha256(payload)).
The signing secret comes from TIKO_SECRET; if absent a random secret is
persisted to `.secret` next to the SQLite database so restarts do not
invalidate active tokens.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def _secret_file_path() -> Path:
    db_env = os.getenv("TIKO_DB")
    if db_env:
        return Path(db_env).resolve().parent / ".secret"
    return Path(__file__).resolve().parent.parent / "data" / ".secret"


def load_secret() -> bytes:
    secret = os.getenv("TIKO_SECRET")
    if secret:
        return secret.encode("utf-8")
    path = _secret_file_path()
    try:
        if path.is_file():
            data = path.read_bytes().strip()
            if len(data) >= 32:
                return data
        path.parent.mkdir(parents=True, exist_ok=True)
        generated = secrets.token_hex(32).encode("ascii")
        path.write_bytes(generated)
        return generated
    except OSError:
        return secrets.token_bytes(32)


def create_token(secret: bytes, subject: str, ttl_seconds: int) -> str:
    payload = {
        "sub": subject,
        "exp": int(time.time()) + ttl_seconds,
        "jti": secrets.token_hex(8),
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    signature = hmac.new(secret, raw, hashlib.sha256).digest()
    return f"{_b64encode(raw)}.{_b64encode(signature)}"


def decode_token(secret: bytes, token: str) -> dict | None:
    try:
        payload_part, signature_part = token.split(".", 1)
        raw = _b64decode(payload_part)
        signature = _b64decode(signature_part)
        expected = hmac.new(secret, raw, hashlib.sha256).digest()
        if not hmac.compare_digest(signature, expected):
            return None
        payload = json.loads(raw)
        if not isinstance(payload, dict) or payload.get("exp", 0) < time.time():
            return None
        return payload
    except (ValueError, TypeError, json.JSONDecodeError):
        return None
