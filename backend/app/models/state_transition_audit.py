"""ORM model for append-only state transition audit trail."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.provisioning_request import ProvisioningRequest
    from app.models.user import User


class StateTransitionAudit(Base):
    """Immutable append-only record of every state transition."""

    __tablename__ = "state_transition_audits"

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    request_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("provisioning_requests.request_id", ondelete="RESTRICT"),
        nullable=False,
    )
    from_state: Mapped[str | None] = mapped_column(String(20), nullable=True)
    to_state: Mapped[str] = mapped_column(String(20), nullable=False)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    actor_username: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_role: Mapped[str] = mapped_column(String(20), nullable=False)
    vlan_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ip_prefix: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    request: Mapped[ProvisioningRequest] = relationship(
        back_populates="transitions",
        foreign_keys=[request_id],
    )
    actor_user: Mapped[User | None] = relationship(
        back_populates="audit_events",
        foreign_keys=[actor_user_id],
    )

    __table_args__ = (
        Index("ix_state_transition_audits_request_occurred", "request_id", "occurred_at", "id"),
        Index("ix_state_transition_audits_occurred", "occurred_at"),
    )
