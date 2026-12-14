"""ORM model for portal users and RBAC quotas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    String,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.provisioning_request import ProvisioningRequest
    from app.models.state_transition_audit import StateTransitionAudit


class User(Base):
    """Authenticated local user with strict RBAC role and VLAN quota."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    username: Mapped[str] = mapped_column(String(64), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    max_active_vlans: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=5,
        server_default=text("5"),
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("TRUE"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    submitted_requests: Mapped[list[ProvisioningRequest]] = relationship(
        back_populates="requester",
        foreign_keys="ProvisioningRequest.requester_id",
    )
    approved_requests: Mapped[list[ProvisioningRequest]] = relationship(
        back_populates="approver",
        foreign_keys="ProvisioningRequest.approved_by",
    )
    audit_events: Mapped[list[StateTransitionAudit]] = relationship(
        back_populates="actor_user",
        foreign_keys="StateTransitionAudit.actor_user_id",
    )

    __table_args__ = (
        CheckConstraint("role IN ('developer', 'sre_admin')", name="role_valid"),
        CheckConstraint("max_active_vlans >= 0", name="max_active_vlans_non_negative"),
        Index("ix_users_username", "username", unique=True),
        Index("ix_users_role", "role"),
    )
