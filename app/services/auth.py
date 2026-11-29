"""Authentication, password hashing, and session management backed by PostgreSQL."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import Depends, HTTPException, Request

from app.db import get_cursor

SESSION_TTL_HOURS = 72


def hash_password(password: str, salt: str | None = None) -> str:
    """Hash a password using PBKDF2-HMAC-SHA256 with a random 16-byte salt."""
    salt_hex = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_hex.encode("utf-8"), 120_000)
    return f"pbkdf2_sha256${salt_hex}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, salt_hex, expected_hex = stored_hash.split("$", 2)
        if scheme != "pbkdf2_sha256":
            return False
        candidate = hash_password(password, salt=salt_hex)
        return hmac.compare_digest(candidate, stored_hash)
    except Exception:
        return False


def create_session(cur: Any, user_id: int) -> str:
    token = secrets.token_urlsafe(48)
    expires_at = datetime.now(timezone.utc) + timedelta(hours=SESSION_TTL_HOURS)
    cur.execute(
        """
        INSERT INTO user_sessions (token, user_id, expires_at)
        VALUES (%s, %s, %s)
        """,
        (token, user_id, expires_at),
    )
    return token


def fetch_user_profile(cur: Any, user_id: int) -> dict[str, Any] | None:
    cur.execute(
        """
        SELECT u.id, u.full_name, u.email, u.phone, u.role, u.officer_id, u.is_active, u.created_at,
               o.designation AS officer_designation, o.zone AS officer_zone,
               d.id AS department_id, d.code AS department_code, d.name AS department_name
        FROM users u
        LEFT JOIN officers o ON o.id = u.officer_id
        LEFT JOIN departments d ON d.id = o.department_id
        WHERE u.id = %s
        """,
        (user_id,),
    )
    row = cur.fetchone()
    return dict(row) if row else None


def _extract_bearer_token(request: Request) -> str | None:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return None


def get_optional_user(request: Request) -> dict[str, Any] | None:
    token = _extract_bearer_token(request)
    if not token:
        return None
    with get_cursor() as cur:
        cur.execute(
            """
            SELECT s.user_id
            FROM user_sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token = %s AND s.expires_at > NOW() AND u.is_active = TRUE
            """,
            (token,),
        )
        sess = cur.fetchone()
        if not sess:
            return None
        return fetch_user_profile(cur, sess["user_id"])


def get_current_user(user: dict[str, Any] | None = Depends(get_optional_user)) -> dict[str, Any]:
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required. Please sign in.")
    return user


def require_authority(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    if user["role"] != "AUTHORITY":
        raise HTTPException(status_code=403, detail="Authority access required for this action.")
    return user
