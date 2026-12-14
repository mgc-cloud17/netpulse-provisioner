"""Shared pytest fixtures for NetPulse-Provisioner unit, integration, and contract tests."""

from __future__ import annotations

import os
import sys
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

# Inject deterministic test settings before importing backend modules
os.environ.setdefault("JWT_SECRET_KEY", "test_jwt_secret_key_minimum_32_characters_123456")
os.environ.setdefault("JWT_ALGORITHM", "HS256")
os.environ.setdefault("JWT_EXPIRE_MINUTES", "60")
os.environ.setdefault("NETBOX_URL", "http://netbox-test:8080")
os.environ.setdefault("NETBOX_API_TOKEN", "0123456789abcdef0123456789abcdef01234567")
os.environ.setdefault("NETBOX_VLAN_GROUP_SLUG", "netpulse-vlans")
os.environ.setdefault("NETBOX_PARENT_PREFIX", "10.50.0.0/16")
os.environ.setdefault("SEED_DEVELOPER_USERNAME", "dev_alice")
os.environ.setdefault("SEED_DEVELOPER_PASSWORD", "alice_test_password")
os.environ.setdefault("SEED_ADMIN_USERNAME", "sre_bob")
os.environ.setdefault("SEED_ADMIN_PASSWORD", "bob_test_password")
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings  # noqa: E402
from app.core.security import create_access_token, hash_password  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.session import get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services import provisioner as provisioner_module  # noqa: E402
from app.services.ansible_service import AnsibleExecutionResult, AnsibleService  # noqa: E402


def make_ansible_result(
    *,
    operation_type: str = "provision",
    playbook_name: str = "provision_vlan.yml",
    runner_status: str = "successful",
    return_code: int | None = 0,
    stdout: str = "PLAY RECAP target-edge-node : ok=7 changed=3 failed=0",
    stderr: str = "",
) -> AnsibleExecutionResult:
    """Build a deterministic AnsibleExecutionResult for unit and integration tests."""
    now = datetime.now(UTC)
    return AnsibleExecutionResult(
        operation_type=operation_type,  # type: ignore[arg-type]
        playbook_name=playbook_name,
        runner_status=runner_status,
        return_code=return_code,
        stdout=stdout,
        stderr=stderr,
        started_at=now,
        finished_at=now,
        duration_seconds=Decimal("0.420"),
    )


@pytest.fixture
async def db_session_factory() -> AsyncGenerator[async_sessionmaker[AsyncSession], None]:
    """Provide an isolated in-memory SQLite async sessionmaker per test."""
    get_settings.cache_clear()
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()
        get_settings.cache_clear()


@pytest.fixture
async def db_session(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncSession, None]:
    """Yield an async SQLAlchemy session bound to the per-test database."""
    async with db_session_factory() as session:
        yield session


@pytest.fixture
async def seeded_users(db_session_factory: async_sessionmaker[AsyncSession]) -> dict[str, User]:
    """Seed two developers (dev_alice, dev_charlie) and one sre_admin (sre_bob)."""
    alice = User(
        username="dev_alice",
        password_hash=hash_password("alice_test_password"),
        role="developer",
        max_active_vlans=5,
        is_active=True,
    )
    charlie = User(
        username="dev_charlie",
        password_hash=hash_password("charlie_test_password"),
        role="developer",
        max_active_vlans=5,
        is_active=True,
    )
    bob = User(
        username="sre_bob",
        password_hash=hash_password("bob_test_password"),
        role="sre_admin",
        max_active_vlans=5,
        is_active=True,
    )
    async with db_session_factory() as session:
        session.add_all([alice, charlie, bob])
        await session.commit()
        for user in (alice, charlie, bob):
            await session.refresh(user)
    return {"dev_alice": alice, "dev_charlie": charlie, "sre_bob": bob}


@pytest.fixture
def alice_headers(seeded_users: dict[str, User]) -> dict[str, str]:
    """Authorization header with a valid JWT for developer dev_alice."""
    token, _ = create_access_token(seeded_users["dev_alice"], get_settings())
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def charlie_headers(seeded_users: dict[str, User]) -> dict[str, str]:
    """Authorization header with a valid JWT for developer dev_charlie."""
    token, _ = create_access_token(seeded_users["dev_charlie"], get_settings())
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def bob_headers(seeded_users: dict[str, User]) -> dict[str, str]:
    """Authorization header with a valid JWT for sre_admin sre_bob."""
    token, _ = create_access_token(seeded_users["sre_bob"], get_settings())
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def mock_ansible_service() -> AsyncMock:
    """Mock AnsibleService returning successful convergence by default."""
    mock = AsyncMock(spec=AnsibleService)
    mock.run_provision_vlan.return_value = make_ansible_result(
        operation_type="provision",
        playbook_name="provision_vlan.yml",
    )
    mock.run_deprovision_vlan.return_value = make_ansible_result(
        operation_type="deprovision",
        playbook_name="deprovision_vlan.yml",
        stdout="PLAY RECAP target-edge-node : ok=5 changed=2 failed=0",
    )
    return mock


@pytest.fixture
async def app_client(
    db_session_factory: async_sessionmaker[AsyncSession],
    seeded_users: dict[str, User],
    mock_ansible_service: AsyncMock,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[httpx.AsyncClient, None]:
    """Async HTTP test client wired to isolated DB and mocked AnsibleService."""

    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with db_session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db
    monkeypatch.setattr(provisioner_module, "AsyncSessionLocal", db_session_factory)
    monkeypatch.setattr(
        provisioner_module,
        "get_ansible_service",
        lambda: mock_ansible_service,
    )

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            yield client
    finally:
        app.dependency_overrides.clear()
