"""Provisioning request, execution log, and network allocation schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.audit import RequestStatus, StateTransitionAuditItem

Environment = Literal["dev", "staging", "qa", "prod"]
SubnetSize = Literal[24, 26]
RollbackStatus = Literal["NOT_NEEDED", "COMPLETED", "ROLLBACK_FAILED"]
AllocationStatus = Literal["RESERVED", "ACTIVE", "ROLLED_BACK", "RELEASED", "ROLLBACK_FAILED"]


class CreateProvisioningRequest(BaseModel):
    """Input payload for POST /api/v1/requests."""

    tenant: str = Field(min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    environment: Environment
    description: str = Field(min_length=3, max_length=500)
    subnet_size: SubnetSize


class DeprovisionActionRequest(BaseModel):
    """Optional reason body for POST /api/v1/requests/{request_id}/deprovision."""

    reason: str | None = Field(default=None, max_length=500)


class ExecutionLogItem(BaseModel):
    """Serialized Ansible execution log record."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    operation_type: Literal["provision", "deprovision"]
    playbook_name: str
    runner_status: str
    return_code: int | None = None
    stdout: str
    stderr: str
    started_at: datetime
    finished_at: datetime | None = None
    duration_seconds: float | Decimal | None = None


class NetworkAllocationItem(BaseModel):
    """Serialized NetBox and edge interface allocation record."""

    model_config = ConfigDict(from_attributes=True)

    netbox_vlan_object_id: int | None = None
    netbox_prefix_object_id: int | None = None
    vlan_id: int
    ip_prefix: str | None = None
    gateway_ip: str | None = None
    edge_interface_name: str
    allocation_status: AllocationStatus
    allocated_at: datetime
    released_at: datetime | None = None


class ProvisioningRequestSummary(BaseModel):
    """Summary representation of a provisioning request."""

    model_config = ConfigDict(from_attributes=True)

    request_id: uuid.UUID
    requester_id: uuid.UUID
    requester_username: str
    tenant: str
    environment: Environment
    description: str
    subnet_size: SubnetSize
    status: RequestStatus
    vlan_id: int | None = None
    ip_prefix: str | None = None
    gateway_ip: str | None = None
    rollback_status: RollbackStatus
    error_message: str | None = None
    requires_approval: bool
    created_at: datetime
    updated_at: datetime


class ProvisioningRequestDetail(ProvisioningRequestSummary):
    """Full request detail including allocation, audit trail, and execution logs."""

    allocation: NetworkAllocationItem | None = None
    transitions: list[StateTransitionAuditItem] = Field(default_factory=list)
    execution_logs: list[ExecutionLogItem] = Field(default_factory=list)


class ProvisioningRequestListResponse(BaseModel):
    """Paginated list of provisioning requests."""

    items: list[ProvisioningRequestSummary]
    total: int
    limit: int
    offset: int
