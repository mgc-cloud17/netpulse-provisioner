"""Provisioning request REST endpoints."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ensure_request_access, get_current_user, require_role
from app.db.session import get_db
from app.models.provisioning_request import ProvisioningRequest
from app.models.user import User
from app.schemas.audit import RequestStatus
from app.schemas.request import (
    CreateProvisioningRequest,
    DeprovisionActionRequest,
    ExecutionLogItem,
    NetworkAllocationItem,
    ProvisioningRequestDetail,
    ProvisioningRequestListResponse,
    ProvisioningRequestSummary,
)
from app.services.provisioner import (
    ProvisionerService,
    process_deprovision_background,
    process_request_background,
)

router = APIRouter(prefix="/api/v1/requests", tags=["Requests"])


def _to_summary(req: ProvisioningRequest) -> ProvisioningRequestSummary:
    return ProvisioningRequestSummary(
        request_id=req.request_id,
        requester_id=req.requester_id,
        requester_username=req.requester.username,
        tenant=req.tenant,
        environment=req.environment,  # type: ignore[arg-type]
        description=req.description,
        subnet_size=req.subnet_size,  # type: ignore[arg-type]
        status=req.status,  # type: ignore[arg-type]
        vlan_id=req.vlan_id,
        ip_prefix=req.ip_prefix,
        gateway_ip=req.gateway_ip,
        rollback_status=req.rollback_status,  # type: ignore[arg-type]
        error_message=req.error_message,
        requires_approval=req.requires_approval,
        created_at=req.created_at,
        updated_at=req.updated_at,
    )


def _to_detail(req: ProvisioningRequest) -> ProvisioningRequestDetail:
    summary = _to_summary(req)
    allocation = (
        NetworkAllocationItem.model_validate(req.allocation) if req.allocation is not None else None
    )
    return ProvisioningRequestDetail(
        **summary.model_dump(),
        allocation=allocation,
        transitions=list(req.transitions),
        execution_logs=[ExecutionLogItem.model_validate(log) for log in req.execution_logs],
    )


@router.post(
    "",
    response_model=ProvisioningRequestSummary,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_request(
    payload: CreateProvisioningRequest,
    background_tasks: BackgroundTasks,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ProvisioningRequestSummary:
    """Submit a new VLAN/subnet provisioning request and initiate validation."""
    service = ProvisionerService()
    req = await service.create_request(db, current_user, payload)
    if not req.requires_approval:
        background_tasks.add_task(process_request_background, req.request_id)
    return _to_summary(req)


@router.get("", response_model=ProvisioningRequestListResponse)
async def list_requests(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    status_filter: Annotated[RequestStatus | None, Query(alias="status")] = None,
    tenant: str | None = None,
    requester: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> ProvisioningRequestListResponse:
    """List provisioning requests (own resources for developer; global for sre_admin)."""
    service = ProvisionerService()
    rows, total = await service.list_requests(
        db,
        current_user,
        status_filter=status_filter,
        tenant=tenant,
        requester_username=requester,
        limit=limit,
        offset=offset,
    )
    return ProvisioningRequestListResponse(
        items=[_to_summary(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{request_id}", response_model=ProvisioningRequestDetail)
async def get_request_detail(
    request_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ProvisioningRequestDetail:
    """Return full request detail, transitions, and Ansible logs enforcing RBAC."""
    service = ProvisionerService()
    req = await service.get_request_detail(db, request_id)
    ensure_request_access(req, current_user)
    return _to_detail(req)


@router.post(
    "/{request_id}/approve",
    response_model=ProvisioningRequestSummary,
    status_code=status.HTTP_202_ACCEPTED,
)
async def approve_request(
    request_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    admin_user: Annotated[User, Depends(require_role("sre_admin"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ProvisioningRequestSummary:
    """Approve a PENDING request held by environment policy (sre_admin only)."""
    service = ProvisionerService()
    req = await service.approve_request(db, admin_user, request_id)
    background_tasks.add_task(process_request_background, req.request_id)
    return _to_summary(req)


@router.post(
    "/{request_id}/deprovision",
    response_model=ProvisioningRequestSummary,
    status_code=status.HTTP_202_ACCEPTED,
)
async def deprovision_request(
    request_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    admin_user: Annotated[User, Depends(require_role("sre_admin"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    payload: DeprovisionActionRequest | None = None,
) -> ProvisioningRequestSummary:
    """Deprovision an active VLAN and release NetBox resources (sre_admin only)."""
    service = ProvisionerService()
    reason = payload.reason if payload is not None else None
    req = await service.initiate_deprovision(db, admin_user, request_id, reason=reason)
    background_tasks.add_task(process_deprovision_background, req.request_id)
    return _to_summary(req)
