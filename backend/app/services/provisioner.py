"""Provisioning state machine, quota guard, NetBox allocation, and compensating rollback."""

from __future__ import annotations

import ipaddress
import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.core.config import Settings, get_settings
from app.core.logging import reset_request_id, set_request_id
from app.core.metrics import (
    observe_operation_duration,
    record_iac_failure,
    record_request_outcome,
    set_active_allocations,
)
from app.db.session import AsyncSessionLocal, acquire_ipam_advisory_lock
from app.models.execution_log import ExecutionLog
from app.models.network_allocation import NetworkAllocation
from app.models.provisioning_request import ProvisioningRequest
from app.models.state_transition_audit import StateTransitionAudit
from app.models.user import User
from app.schemas.request import CreateProvisioningRequest
from app.services.ansible_service import AnsibleService
from app.services.netbox_client import NetBoxClient, NetBoxError

logger = logging.getLogger("netpulse.provisioner")

ACTIVE_QUOTA_STATUSES: tuple[str, ...] = (
    "PENDING",
    "VALIDATING",
    "PROVISIONING",
    "COMPLETED",
    "DEPROVISIONING",
)

ALLOWED_TRANSITIONS: dict[str | None, frozenset[str]] = {
    None: frozenset({"PENDING"}),
    "PENDING": frozenset({"VALIDATING", "FAILED"}),
    "VALIDATING": frozenset({"PROVISIONING", "FAILED"}),
    "PROVISIONING": frozenset({"COMPLETED", "FAILED"}),
    "COMPLETED": frozenset({"DEPROVISIONING"}),
    "DEPROVISIONING": frozenset({"DEPROVISIONED", "FAILED"}),
    "FAILED": frozenset({"DEPROVISIONING"}),
    "DEPROVISIONED": frozenset(),
}


class DomainError(Exception):
    """Base domain error mapped to uniform HTTP error responses."""

    status_code: int = 400
    code: str = "DOMAIN_ERROR"


class ResourceNotFoundError(DomainError):
    """Raised when a requested entity does not exist."""

    status_code = 404
    code = "RESOURCE_NOT_FOUND"


class InvalidStateTransitionError(DomainError):
    """Raised when a requested transition violates the state machine matrix."""

    status_code = 409
    code = "INVALID_STATE_TRANSITION"


class QuotaExceededError(DomainError):
    """Raised when a requester exceeds active VLAN quota."""

    status_code = 422
    code = "QUOTA_EXCEEDED"


def compute_gateway_ip(ip_prefix: str) -> str:
    """Compute the deterministic gateway IP (first usable host) of an IPv4 CIDR prefix."""
    network = ipaddress.ip_network(ip_prefix, strict=True)
    return str(next(network.hosts()))


class ProvisionerService:
    """Domain orchestrator enforcing the audited state machine and compensating rollback."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    async def validate_transition(
        self,
        session: AsyncSession,
        req: ProvisioningRequest,
        to_state: str,
    ) -> None:
        """Verify transition legality against data-model.md state matrix."""
        from_state = req.status
        allowed = ALLOWED_TRANSITIONS.get(from_state, frozenset())
        if to_state not in allowed:
            raise InvalidStateTransitionError(
                f"Transition from '{from_state}' to '{to_state}' is not permitted"
            )

        if from_state == "FAILED" and to_state == "DEPROVISIONING":
            last_failed_audit = await session.scalar(
                select(StateTransitionAudit)
                .where(
                    StateTransitionAudit.request_id == req.request_id,
                    StateTransitionAudit.to_state == "FAILED",
                )
                .order_by(StateTransitionAudit.id.desc())
                .limit(1)
            )
            if last_failed_audit is None or last_failed_audit.from_state != "DEPROVISIONING":
                raise InvalidStateTransitionError(
                    "Retry to DEPROVISIONING is only allowed when FAILED followed DEPROVISIONING"
                )

    async def record_transition(
        self,
        session: AsyncSession,
        req: ProvisioningRequest,
        to_state: str,
        *,
        actor_user: User | None = None,
        reason: str | None = None,
        from_state_override: str | None = None,
        is_initial: bool = False,
    ) -> StateTransitionAudit:
        """Apply a validated state transition and append an immutable UTC audit entry."""
        from_state = None if is_initial else (from_state_override or req.status)
        if not is_initial:
            await self.validate_transition(session, req, to_state)

        now = datetime.now(UTC)
        req.status = to_state
        req.updated_at = now

        audit = StateTransitionAudit(
            request_id=req.request_id,
            from_state=from_state,
            to_state=to_state,
            actor_user_id=actor_user.id if actor_user else None,
            actor_username=actor_user.username if actor_user else "system",
            actor_role=actor_user.role if actor_user else "system",
            vlan_id=req.vlan_id,
            ip_prefix=req.ip_prefix,
            reason=reason,
            occurred_at=now,
        )
        session.add(audit)
        return audit

    async def create_request(
        self,
        session: AsyncSession,
        requester: User,
        payload: CreateProvisioningRequest,
    ) -> ProvisioningRequest:
        """Persist a new provisioning request in PENDING with initial audit entry."""
        requires_approval = (
            payload.environment.lower() in self._settings.approval_required_environments_set
        )
        now = datetime.now(UTC)
        req = ProvisioningRequest(
            request_id=uuid.uuid4(),
            requester_id=requester.id,
            tenant=payload.tenant,
            environment=payload.environment,
            description=payload.description.strip(),
            subnet_size=payload.subnet_size,
            status="PENDING",
            rollback_status="NOT_NEEDED",
            requires_approval=requires_approval,
            created_at=now,
            updated_at=now,
        )
        session.add(req)
        await session.flush()

        await self.record_transition(
            session,
            req,
            "PENDING",
            actor_user=requester,
            reason="Provisioning request submitted",
            is_initial=True,
        )
        await session.commit()
        await session.refresh(req, attribute_names=["requester"])
        logger.info(
            "provisioning_request_created",
            extra={
                "request_id": str(req.request_id),
                "requester": requester.username,
                "tenant": req.tenant,
                "environment": req.environment,
                "subnet_size": req.subnet_size,
                "requires_approval": req.requires_approval,
            },
        )
        return req

    async def approve_request(
        self,
        session: AsyncSession,
        admin_user: User,
        request_id: uuid.UUID,
    ) -> ProvisioningRequest:
        """Mark a PENDING request as approved by sre_admin before validation."""
        req = await session.scalar(
            select(ProvisioningRequest)
            .options(selectinload(ProvisioningRequest.requester))
            .where(ProvisioningRequest.request_id == request_id)
        )
        if req is None:
            raise ResourceNotFoundError(f"Provisioning request '{request_id}' not found")
        if req.status != "PENDING":
            raise InvalidStateTransitionError(
                f"Only PENDING requests can be approved (current status: {req.status})"
            )

        now = datetime.now(UTC)
        req.requires_approval = False
        req.approved_by = admin_user.id
        req.approved_at = now
        req.updated_at = now

        audit = StateTransitionAudit(
            request_id=req.request_id,
            from_state="PENDING",
            to_state="PENDING",
            actor_user_id=admin_user.id,
            actor_username=admin_user.username,
            actor_role=admin_user.role,
            vlan_id=req.vlan_id,
            ip_prefix=req.ip_prefix,
            reason="Approved by sre_admin",
            occurred_at=now,
        )
        session.add(audit)
        await session.commit()
        await session.refresh(req, attribute_names=["requester"])
        return req

    async def run_validation_phase(
        self,
        session: AsyncSession,
        request_id: uuid.UUID,
        netbox_client: NetBoxClient,
    ) -> ProvisioningRequest:
        """Execute PENDING -> VALIDATING -> PROVISIONING (or FAILED + rollback on error)."""
        async with acquire_ipam_advisory_lock(session):
            req = await session.scalar(
                select(ProvisioningRequest)
                .options(selectinload(ProvisioningRequest.requester))
                .where(ProvisioningRequest.request_id == request_id)
            )
            if req is None:
                raise ResourceNotFoundError(f"Provisioning request '{request_id}' not found")
            if req.status != "PENDING":
                return req

            await self.record_transition(
                session,
                req,
                "VALIDATING",
                reason="Checking requester quota and reserving NetBox resources",
            )
            await session.commit()

            # Check active quota excluding the current request already in VALIDATING
            active_other_count = int(
                (
                    await session.scalar(
                        select(func.count(ProvisioningRequest.request_id)).where(
                            ProvisioningRequest.requester_id == req.requester_id,
                            ProvisioningRequest.request_id != req.request_id,
                            ProvisioningRequest.status.in_(ACTIVE_QUOTA_STATUSES),
                        )
                    )
                )
                or 0
            )
            if active_other_count >= req.requester.max_active_vlans:
                msg = (
                    f"Quota exceeded: user '{req.requester.username}' already has "
                    f"{active_other_count}/{req.requester.max_active_vlans} active segments"
                )
                req.error_message = msg
                await self.record_transition(session, req, "FAILED", reason=msg)
                await session.commit()
                record_request_outcome(
                    req.environment,
                    req.subnet_size,
                    req.requester.role,
                    "FAILED",
                )
                return req

            vlan_obj_id: int | None = None
            vlan_vid: int | None = None
            prefix_obj_id: int | None = None
            try:
                allocated_vlan = await netbox_client.allocate_vlan(
                    request_id=req.request_id,
                    tenant=req.tenant,
                    environment=req.environment,
                    description=req.description,
                )
                vlan_obj_id = allocated_vlan.object_id
                vlan_vid = allocated_vlan.vid

                allocated_prefix = await netbox_client.allocate_prefix(
                    request_id=req.request_id,
                    subnet_size=req.subnet_size,
                    netbox_vlan_object_id=vlan_obj_id,
                    tenant=req.tenant,
                    environment=req.environment,
                )
                prefix_obj_id = allocated_prefix.object_id
                gateway_ip = compute_gateway_ip(allocated_prefix.prefix)
            except NetBoxError as exc:
                record_iac_failure("netbox")
                rollback_status = "NOT_NEEDED"
                alloc_status = "ROLLED_BACK"
                if vlan_obj_id is not None:
                    try:
                        await netbox_client.release_resources(prefix_obj_id, vlan_obj_id)
                        rollback_status = "COMPLETED"
                    except NetBoxError as rb_exc:
                        record_iac_failure("rollback")
                        rollback_status = "ROLLBACK_FAILED"
                        alloc_status = "ROLLBACK_FAILED"
                        logger.critical(
                            "netbox_compensating_rollback_failed",
                            extra={
                                "request_id": str(req.request_id),
                                "vlan_object_id": vlan_obj_id,
                                "prefix_object_id": prefix_obj_id,
                                "error": str(rb_exc),
                            },
                        )

                    session.add(
                        NetworkAllocation(
                            request_id=req.request_id,
                            netbox_vlan_object_id=vlan_obj_id,
                            netbox_prefix_object_id=prefix_obj_id,
                            vlan_id=vlan_vid or 100,
                            ip_prefix=None,
                            gateway_ip=None,
                            edge_interface_name=f"eth0.{vlan_vid or 100}",
                            allocation_status=alloc_status,
                            released_at=datetime.now(UTC)
                            if alloc_status == "ROLLED_BACK"
                            else None,
                        )
                    )

                req.rollback_status = rollback_status
                req.error_message = str(exc)
                await self.record_transition(session, req, "FAILED", reason=str(exc))
                await session.commit()
                record_request_outcome(
                    req.environment,
                    req.subnet_size,
                    req.requester.role,
                    "FAILED",
                )
                return req

            now = datetime.now(UTC)
            req.vlan_id = allocated_vlan.vid
            req.ip_prefix = allocated_prefix.prefix
            req.gateway_ip = gateway_ip

            allocation = NetworkAllocation(
                request_id=req.request_id,
                netbox_vlan_object_id=allocated_vlan.object_id,
                netbox_prefix_object_id=allocated_prefix.object_id,
                vlan_id=allocated_vlan.vid,
                ip_prefix=allocated_prefix.prefix,
                gateway_ip=gateway_ip,
                edge_interface_name=f"eth0.{allocated_vlan.vid}",
                allocation_status="RESERVED",
                allocated_at=now,
            )
            session.add(allocation)
            await self.record_transition(
                session,
                req,
                "PROVISIONING",
                reason="NetBox VLAN and prefix reserved; ready for IaC execution",
            )
            await session.commit()
            return req

    async def run_provisioning_phase(
        self,
        session: AsyncSession,
        request_id: uuid.UUID,
        netbox_client: NetBoxClient,
        ansible_service: AnsibleService,
    ) -> ProvisioningRequest:
        """Execute PROVISIONING -> COMPLETED | FAILED with compensating NetBox rollback."""
        req = await session.scalar(
            select(ProvisioningRequest)
            .options(
                selectinload(ProvisioningRequest.requester),
                selectinload(ProvisioningRequest.allocation),
            )
            .where(ProvisioningRequest.request_id == request_id)
        )
        if req is None:
            raise ResourceNotFoundError(f"Provisioning request '{request_id}' not found")
        if req.status != "PROVISIONING" or req.allocation is None:
            return req

        if req.vlan_id is None or req.ip_prefix is None or req.gateway_ip is None:
            raise DomainError("Provisioning request is missing allocated network parameters")
        result = await ansible_service.run_provision_vlan(
            request_id=str(req.request_id),
            vlan_id=req.vlan_id,
            ip_prefix=req.ip_prefix,
            gateway_ip=req.gateway_ip,
            prefix_length=req.subnet_size,
            tenant=req.tenant,
            environment=req.environment,
        )

        session.add(
            ExecutionLog(
                request_id=req.request_id,
                operation_type=result.operation_type,
                playbook_name=result.playbook_name,
                runner_status=result.runner_status,
                return_code=result.return_code,
                stdout=result.stdout,
                stderr=result.stderr,
                started_at=result.started_at,
                finished_at=result.finished_at,
                duration_seconds=result.duration_seconds,
            )
        )

        if result.succeeded:
            req.allocation.allocation_status = "ACTIVE"
            req.error_message = None
            await self.record_transition(
                session,
                req,
                "COMPLETED",
                reason="Ansible provision_vlan.yml converged successfully",
            )
            await session.commit()
            observe_operation_duration("provision", "success", float(result.duration_seconds))
            record_request_outcome(
                req.environment,
                req.subnet_size,
                req.requester.role,
                "COMPLETED",
            )
            await _sync_active_allocations_gauge(session)
            return req

        observe_operation_duration("provision", "failure", float(result.duration_seconds))
        record_iac_failure("ansible")
        detail = (result.stderr or result.stdout or "Unknown Ansible error")[:300]
        error_msg = (
            f"Ansible provision_vlan.yml failed "
            f"(status={result.runner_status}, rc={result.return_code}): {detail}"
        )
        try:
            await netbox_client.release_resources(
                req.allocation.netbox_prefix_object_id,
                req.allocation.netbox_vlan_object_id,
            )
            req.rollback_status = "COMPLETED"
            req.allocation.allocation_status = "ROLLED_BACK"
            req.allocation.released_at = datetime.now(UTC)
        except NetBoxError as rb_exc:
            record_iac_failure("rollback")
            req.rollback_status = "ROLLBACK_FAILED"
            req.allocation.allocation_status = "ROLLBACK_FAILED"
            logger.critical(
                "netbox_compensating_rollback_failed",
                extra={
                    "request_id": str(req.request_id),
                    "vlan_object_id": req.allocation.netbox_vlan_object_id,
                    "prefix_object_id": req.allocation.netbox_prefix_object_id,
                    "error": str(rb_exc),
                },
            )

        req.error_message = error_msg
        await self.record_transition(session, req, "FAILED", reason=error_msg)
        await session.commit()
        record_request_outcome(
            req.environment,
            req.subnet_size,
            req.requester.role,
            "FAILED",
        )
        return req

    async def initiate_deprovision(
        self,
        session: AsyncSession,
        admin_user: User,
        request_id: uuid.UUID,
        reason: str | None = None,
    ) -> ProvisioningRequest:
        """Transition COMPLETED (or failed deprovision retry) -> DEPROVISIONING."""
        req = await session.scalar(
            select(ProvisioningRequest)
            .options(
                selectinload(ProvisioningRequest.requester),
                selectinload(ProvisioningRequest.allocation),
            )
            .where(ProvisioningRequest.request_id == request_id)
        )
        if req is None:
            raise ResourceNotFoundError(f"Provisioning request '{request_id}' not found")

        await self.record_transition(
            session,
            req,
            "DEPROVISIONING",
            actor_user=admin_user,
            reason=reason or "Deprovisioning initiated by sre_admin",
        )
        await session.commit()
        await session.refresh(req, attribute_names=["requester"])
        return req

    async def run_deprovisioning_phase(
        self,
        session: AsyncSession,
        request_id: uuid.UUID,
        netbox_client: NetBoxClient,
        ansible_service: AnsibleService,
    ) -> ProvisioningRequest:
        """Execute DEPROVISIONING -> DEPROVISIONED | FAILED (cleanup edge first, then NetBox)."""
        req = await session.scalar(
            select(ProvisioningRequest)
            .options(
                selectinload(ProvisioningRequest.requester),
                selectinload(ProvisioningRequest.allocation),
            )
            .where(ProvisioningRequest.request_id == request_id)
        )
        if req is None:
            raise ResourceNotFoundError(f"Provisioning request '{request_id}' not found")
        if req.status != "DEPROVISIONING" or req.allocation is None:
            return req

        if req.vlan_id is None or req.ip_prefix is None or req.gateway_ip is None:
            raise DomainError("Deprovisioning request is missing allocated network parameters")
        result = await ansible_service.run_deprovision_vlan(
            request_id=str(req.request_id),
            vlan_id=req.vlan_id,
            ip_prefix=req.ip_prefix,
            gateway_ip=req.gateway_ip,
        )

        session.add(
            ExecutionLog(
                request_id=req.request_id,
                operation_type=result.operation_type,
                playbook_name=result.playbook_name,
                runner_status=result.runner_status,
                return_code=result.return_code,
                stdout=result.stdout,
                stderr=result.stderr,
                started_at=result.started_at,
                finished_at=result.finished_at,
                duration_seconds=result.duration_seconds,
            )
        )

        if not result.succeeded:
            observe_operation_duration("deprovision", "failure", float(result.duration_seconds))
            record_iac_failure("ansible")
            detail = (result.stderr or result.stdout or "Unknown Ansible error")[:300]
            error_msg = (
                f"Ansible deprovision_vlan.yml failed "
                f"(status={result.runner_status}, rc={result.return_code}): {detail}"
            )
            req.error_message = error_msg
            await self.record_transition(session, req, "FAILED", reason=error_msg)
            await session.commit()
            record_request_outcome(
                req.environment,
                req.subnet_size,
                "sre_admin",
                "FAILED",
            )
            return req

        try:
            await netbox_client.release_resources(
                req.allocation.netbox_prefix_object_id,
                req.allocation.netbox_vlan_object_id,
            )
        except NetBoxError as exc:
            observe_operation_duration("deprovision", "failure", float(result.duration_seconds))
            record_iac_failure("netbox")
            error_msg = f"Edge node cleaned, but NetBox resource release failed: {exc}"
            req.error_message = error_msg
            await self.record_transition(session, req, "FAILED", reason=error_msg)
            await session.commit()
            record_request_outcome(
                req.environment,
                req.subnet_size,
                "sre_admin",
                "FAILED",
            )
            return req

        req.allocation.allocation_status = "RELEASED"
        req.allocation.released_at = datetime.now(UTC)
        req.error_message = None
        await self.record_transition(
            session,
            req,
            "DEPROVISIONED",
            reason="Edge interface cleaned and NetBox resources released",
        )
        await session.commit()
        observe_operation_duration("deprovision", "success", float(result.duration_seconds))
        record_request_outcome(
            req.environment,
            req.subnet_size,
            "sre_admin",
            "DEPROVISIONED",
        )
        await _sync_active_allocations_gauge(session)
        return req

    async def list_requests(
        self,
        session: AsyncSession,
        current_user: User,
        *,
        status_filter: str | None = None,
        tenant: str | None = None,
        requester_username: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[ProvisioningRequest], int]:
        """List requests scoped strictly to own resources for developer, global for sre_admin."""
        filters = []
        if current_user.role != "sre_admin":
            filters.append(ProvisioningRequest.requester_id == current_user.id)
        elif requester_username:
            filters.append(ProvisioningRequest.requester.has(User.username == requester_username))

        if status_filter is not None:
            filters.append(ProvisioningRequest.status == status_filter)
        if tenant:
            filters.append(ProvisioningRequest.tenant == tenant)

        total = int(
            (
                await session.scalar(
                    select(func.count(ProvisioningRequest.request_id)).where(*filters)
                )
            )
            or 0
        )

        stmt = (
            select(ProvisioningRequest)
            .options(selectinload(ProvisioningRequest.requester))
            .where(*filters)
            .order_by(ProvisioningRequest.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = list((await session.scalars(stmt)).all())
        return rows, total

    async def get_request_detail(
        self,
        session: AsyncSession,
        request_id: uuid.UUID,
    ) -> ProvisioningRequest:
        """Load a single provisioning request with allocation, transitions, and logs."""
        stmt = (
            select(ProvisioningRequest)
            .options(
                selectinload(ProvisioningRequest.requester),
                selectinload(ProvisioningRequest.allocation),
                selectinload(ProvisioningRequest.transitions),
                selectinload(ProvisioningRequest.execution_logs),
            )
            .where(ProvisioningRequest.request_id == request_id)
        )
        req = await session.scalar(stmt)
        if req is None:
            raise ResourceNotFoundError(f"Provisioning request '{request_id}' not found")
        return req


def get_netbox_client() -> NetBoxClient:
    """Create default NetBoxClient instance (overridable in tests)."""
    return NetBoxClient()


async def _sync_active_allocations_gauge(session: AsyncSession) -> None:
    count = int(
        (
            await session.scalar(
                select(func.count(NetworkAllocation.id)).where(
                    NetworkAllocation.allocation_status == "ACTIVE"
                )
            )
        )
        or 0
    )
    set_active_allocations(count)


def get_ansible_service() -> AnsibleService:
    """Create default AnsibleService instance (overridable in tests)."""
    return AnsibleService()


async def process_request_background(
    request_id: uuid.UUID,
    *,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    netbox_client: NetBoxClient | None = None,
    ansible_service: AnsibleService | None = None,
) -> None:
    """Background task running PENDING -> VALIDATING -> PROVISIONING -> COMPLETED | FAILED."""
    token = set_request_id(str(request_id))
    service = ProvisionerService()
    factory = session_factory or AsyncSessionLocal
    nb_client = netbox_client or get_netbox_client()
    ans_service = ansible_service or get_ansible_service()
    try:
        async with factory() as session:
            req = await service.run_validation_phase(session, request_id, nb_client)
            if req.status == "PROVISIONING":
                await service.run_provisioning_phase(session, request_id, nb_client, ans_service)
    except Exception:
        logger.exception(
            "background_provisioning_unhandled_error",
            extra={"request_id": str(request_id)},
        )
    finally:
        reset_request_id(token)


async def process_deprovision_background(
    request_id: uuid.UUID,
    *,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    netbox_client: NetBoxClient | None = None,
    ansible_service: AnsibleService | None = None,
) -> None:
    """Background task running DEPROVISIONING -> DEPROVISIONED | FAILED."""
    token = set_request_id(str(request_id))
    service = ProvisionerService()
    factory = session_factory or AsyncSessionLocal
    nb_client = netbox_client or get_netbox_client()
    ans_service = ansible_service or get_ansible_service()
    try:
        async with factory() as session:
            await service.run_deprovisioning_phase(session, request_id, nb_client, ans_service)
    except Exception:
        logger.exception(
            "background_deprovisioning_unhandled_error",
            extra={"request_id": str(request_id)},
        )
    finally:
        reset_request_id(token)
