"""Async SQLAlchemy engine, session provider, and PostgreSQL advisory lock helpers."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings

IPAM_ADVISORY_LOCK_KEY = "netpulse_ipam_allocation"
_fallback_ipam_lock = asyncio.Lock()


def create_engine_and_sessionmaker(
    database_url: str | None = None,
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    """Create an async SQLAlchemy engine and matching session factory."""
    url = database_url or get_settings().effective_database_url
    async_engine = create_async_engine(url, pool_pre_ping=True)
    session_factory = async_sessionmaker(
        bind=async_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    return async_engine, session_factory


engine, AsyncSessionLocal = create_engine_and_sessionmaker()


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Yield an async database session for FastAPI request handlers."""
    async with AsyncSessionLocal() as session:
        yield session


@asynccontextmanager
async def acquire_ipam_advisory_lock(session: AsyncSession) -> AsyncGenerator[None, None]:
    """Serialize IPAM quota verification and NetBox allocation across concurrent requests.

    Uses PostgreSQL transaction-level ``pg_advisory_xact_lock`` when connected to
    PostgreSQL, falling back to an in-process asyncio lock on other dialects (e.g. SQLite).
    """
    bind = session.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
            {"lock_key": IPAM_ADVISORY_LOCK_KEY},
        )
        yield
        return

    async with _fallback_ipam_lock:
        yield
