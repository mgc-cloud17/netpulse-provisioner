"""Audit, health, and uniform error schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

RequestStatus = Literal[
    "PENDING",
    "VALIDATING",
    "PROVISIONING",
    "COMPLETED",
    "FAILED",
    "DEPROVISIONING",
    "DEPROVISIONED",
]


class StateTransitionAuditItem(BaseModel):
    """Immutable state transition audit entry."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    request_id: uuid.UUID
    from_state: str | None = None
    to_state: RequestStatus
    actor_username: str
    actor_role: str
    vlan_id: int | None = None
    ip_prefix: str | None = None
    reason: str | None = None
    occurred_at: datetime


class AuditListResponse(BaseModel):
    """Paginated response for GET /api/v1/audit."""

    items: list[StateTransitionAuditItem]
    total: int
    limit: int
    offset: int


class HealthResponse(BaseModel):
    """Health status for backend dependencies."""

    status: Literal["ok", "degraded"]
    app_db: Literal["ok", "unavailable"]
    netbox: Literal["ok", "unavailable"]
    timestamp_utc: datetime


class ErrorResponse(BaseModel):
    """Standardized error envelope with correlation request_id."""

    detail: str
    code: str
    request_id: uuid.UUID | str
