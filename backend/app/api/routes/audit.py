"""Global audit routes exclusive to sre_admin (GET /api/v1/audit)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_role
from app.db.session import get_db
from app.models.state_transition_audit import StateTransitionAudit
from app.models.user import User
from app.schemas.audit import AuditListResponse, RequestStatus, StateTransitionAuditItem

router = APIRouter(prefix="/api/v1/audit", tags=["Audit"])


@router.get("", response_model=AuditListResponse)
async def list_audit_events(
    _admin: Annotated[User, Depends(require_role("sre_admin"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    request_id: uuid.UUID | None = None,
    actor: str | None = None,
    from_state: RequestStatus | None = None,
    to_state: RequestStatus | None = None,
    from_utc: datetime | None = None,
    to_utc: datetime | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> AuditListResponse:
    """Return paginated immutable state transition audit entries for sre_admin."""
    filters = []
    if request_id is not None:
        filters.append(StateTransitionAudit.request_id == request_id)
    if actor:
        filters.append(StateTransitionAudit.actor_username == actor)
    if from_state is not None:
        filters.append(StateTransitionAudit.from_state == from_state)
    if to_state is not None:
        filters.append(StateTransitionAudit.to_state == to_state)
    if from_utc is not None:
        filters.append(StateTransitionAudit.occurred_at >= from_utc)
    if to_utc is not None:
        filters.append(StateTransitionAudit.occurred_at <= to_utc)

    count_stmt = select(func.count(StateTransitionAudit.id)).where(*filters)
    total = int((await db.scalar(count_stmt)) or 0)

    items_stmt = (
        select(StateTransitionAudit)
        .where(*filters)
        .order_by(StateTransitionAudit.occurred_at.desc(), StateTransitionAudit.id.desc())
        .limit(limit)
        .offset(offset)
    )
    rows = (await db.scalars(items_stmt)).all()
    return AuditListResponse(
        items=[StateTransitionAuditItem.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )
