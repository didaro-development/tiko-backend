"""Hashing helpers built on the standard library.

PBKDF2-HMAC-SHA256 with per-password random salt. No third-party dependency needed.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets

_ALGORITHM = "pbkdf2_sha256"
_ITERATIONS = 310_000
_SALT_BYTES = 16


def hash_password(password: str) -> str:
    salt = secrets.token_hex(_SALT_BYTES)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), _ITERATIONS
    )
    return f"{_ALGORITHM}${_ITERATIONS}${salt}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations, salt, expected = encoded.split("$", 3)
        if algorithm != _ALGORITHM:
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt), int(iterations)
        )
        return hmac.compare_digest(digest.hex(), expected)
    except (ValueError, TypeError):
        return False


_DUMMY_HASH = hash_password("tiko-constant-time-dummy-password")


def verify_dummy_password(password: str) -> bool:
    """Run a constant-time PBKDF2 check when an email is not found."""
    verify_password(password, _DUMMY_HASH)
    return False


def hash_api_key(raw_key: str) -> str:
    """Return SHA-256 hex digest for session tokens and MCP API keys."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
