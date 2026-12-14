"""Unit tests for state machine transitions and gateway IP calculation."""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.provisioning_request import ProvisioningRequest
from app.models.user import User
from app.schemas.request import CreateProvisioningRequest
from app.services.provisioner import (
    InvalidStateTransitionError,
    ProvisionerService,
    compute_gateway_ip,
)


def test_compute_gateway_ip_for_24_and_26() -> None:
    assert compute_gateway_ip("10.50.0.0/24") == "10.50.0.1"
    assert compute_gateway_ip("10.50.0.64/26") == "10.50.0.65"
    assert compute_gateway_ip("10.50.3.128/26") == "10.50.3.129"


async def test_state_machine_valid_and_invalid_transitions(
    db_session: AsyncSession,
    seeded_users: dict[str, User],
) -> None:
    svc = ProvisionerService()
    alice = seeded_users["dev_alice"]
    bob = seeded_users["sre_bob"]

    req = await svc.create_request(
        db_session,
        alice,
        CreateProvisioningRequest(
            tenant="core",
            environment="dev",
            description="State machine unit test",
            subnet_size=24,
        ),
    )
    assert req.status == "PENDING"

    # Illegal jump PENDING -> COMPLETED
    with pytest.raises(InvalidStateTransitionError):
        await svc.record_transition(db_session, req, "COMPLETED")

    # Legal forward chain PENDING -> VALIDATING -> PROVISIONING -> COMPLETED
    await svc.record_transition(db_session, req, "VALIDATING")
    await svc.record_transition(db_session, req, "PROVISIONING")
    await svc.record_transition(db_session, req, "COMPLETED")
    await db_session.commit()
    assert req.status == "COMPLETED"

    # Illegal backwards jump COMPLETED -> PENDING
    with pytest.raises(InvalidStateTransitionError):
        await svc.record_transition(db_session, req, "PENDING")

    # Decommission retry: COMPLETED -> DEPROVISIONING -> FAILED -> DEPROVISIONING -> DEPROVISIONED
    await svc.record_transition(db_session, req, "DEPROVISIONING", actor_user=bob)
    await svc.record_transition(db_session, req, "FAILED", reason="SSH timeout")
    await db_session.commit()

    # Retry from FAILED when prior state was DEPROVISIONING is allowed
    await svc.record_transition(db_session, req, "DEPROVISIONING", actor_user=bob)
    await svc.record_transition(db_session, req, "DEPROVISIONED")
    await db_session.commit()
    assert req.status == "DEPROVISIONED"

    # Terminal state DEPROVISIONED accepts no further transitions
    with pytest.raises(InvalidStateTransitionError):
        await svc.record_transition(db_session, req, "DEPROVISIONING", actor_user=bob)


async def test_failed_provisioning_cannot_retry_via_deprovision(
    db_session: AsyncSession,
    seeded_users: dict[str, User],
) -> None:
    svc = ProvisionerService()
    alice = seeded_users["dev_alice"]
    bob = seeded_users["sre_bob"]

    req: ProvisioningRequest = await svc.create_request(
        db_session,
        alice,
        CreateProvisioningRequest(
            tenant="core",
            environment="qa",
            description="Failed provisioning guard test",
            subnet_size=26,
        ),
    )
    await svc.record_transition(db_session, req, "VALIDATING")
    await svc.record_transition(db_session, req, "PROVISIONING")
    await svc.record_transition(db_session, req, "FAILED", reason="Ansible rc=2")
    await db_session.commit()

    with pytest.raises(InvalidStateTransitionError):
        await svc.record_transition(db_session, req, "DEPROVISIONING", actor_user=bob)
