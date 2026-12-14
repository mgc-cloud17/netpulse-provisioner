"""PyJWT authentication, bcrypt password hashing, and idempotent user seeding."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import bcrypt
import jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.models.user import User

logger = logging.getLogger("netpulse.security")


class TokenValidationError(Exception):
    """Raised when a JWT is missing, malformed, expired, or fails signature checks."""


def hash_password(plain_password: str) -> str:
    """Hash a plain-text password using bcrypt."""
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(plain_password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plain-text password against its stored bcrypt hash."""
    if not plain_password or not password_hash:
        return False
    try:
        return bcrypt.checkpw(
            plain_password.encode("utf-8"),
            password_hash.encode("utf-8"),
        )
    except ValueError:
        return False


def create_access_token(
    user: User,
    settings: Settings | None = None,
) -> tuple[str, int]:
    """Create a signed HS256 JWT token for the authenticated user."""
    cfg = settings or get_settings()
    if not cfg.jwt_secret_key:
        raise RuntimeError("JWT_SECRET_KEY must be configured before issuing tokens")

    now = datetime.now(UTC)
    expires_delta = timedelta(minutes=cfg.jwt_expire_minutes)
    exp = now + expires_delta
    payload: dict[str, Any] = {
        "sub": str(user.id),
        "username": user.username,
        "role": user.role,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "jti": str(uuid.uuid4()),
    }
    token = jwt.encode(payload, cfg.jwt_secret_key, algorithm=cfg.jwt_algorithm)
    return token, int(expires_delta.total_seconds())


def decode_access_token(
    token: str,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Decode and validate signature, expiration, and required claims of a JWT."""
    cfg = settings or get_settings()
    if not cfg.jwt_secret_key:
        raise TokenValidationError("JWT verification secret is not configured")

    try:
        payload = jwt.decode(
            token,
            cfg.jwt_secret_key,
            algorithms=[cfg.jwt_algorithm],
            options={"require": ["sub", "username", "role", "exp", "iat"]},
        )
    except jwt.PyJWTError as exc:
        raise TokenValidationError("Invalid or expired authentication token") from exc

    if payload.get("role") not in ("developer", "sre_admin"):
        raise TokenValidationError("Invalid role claim in authentication token")
    return payload


async def seed_initial_users(
    session: AsyncSession,
    settings: Settings | None = None,
) -> None:
    """Idempotently seed initial developer and sre_admin users from environment variables."""
    cfg = settings or get_settings()
    candidates = [
        (cfg.seed_developer_username, cfg.seed_developer_password, "developer"),
        (cfg.seed_admin_username, cfg.seed_admin_password, "sre_admin"),
    ]

    created_count = 0
    for username, raw_password, role in candidates:
        if not username or not raw_password:
            continue
        existing = await session.scalar(select(User).where(User.username == username))
        if existing is not None:
            continue
        user = User(
            username=username,
            password_hash=hash_password(raw_password),
            role=role,
            max_active_vlans=cfg.default_max_active_vlans,
            is_active=True,
        )
        session.add(user)
        created_count += 1

    if created_count > 0:
        await session.commit()
        logger.info("initial_users_seeded", extra={"created_count": created_count})
