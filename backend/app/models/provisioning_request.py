"""ORM model for provisioning requests and lifecycle state tracking."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.execution_log import ExecutionLog
    from app.models.network_allocation import NetworkAllocation
    from app.models.state_transition_audit import StateTransitionAudit
    from app.models.user import User


class ProvisioningRequest(Base):
    """Root entity representing a VLAN and subnet provisioning request lifecycle."""

    __tablename__ = "provisioning_requests"

    request_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    requester_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    tenant: Mapped[str] = mapped_column(String(64), nullable=False)
    environment: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    subnet_size: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="PENDING",
        server_default=text("'PENDING'"),
    )
    vlan_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ip_prefix: Mapped[str | None] = mapped_column(String(32), nullable=True)
    gateway_ip: Mapped[str | None] = mapped_column(String(32), nullable=True)
    rollback_status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="NOT_NEEDED",
        server_default=text("'NOT_NEEDED'"),
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    requires_approval: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("FALSE"),
    )
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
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

    requester: Mapped[User] = relationship(
        back_populates="submitted_requests",
        foreign_keys=[requester_id],
    )
    approver: Mapped[User | None] = relationship(
        back_populates="approved_requests",
        foreign_keys=[approved_by],
    )
    transitions: Mapped[list[StateTransitionAudit]] = relationship(
        back_populates="request",
        order_by="StateTransitionAudit.id.asc()",
    )
    execution_logs: Mapped[list[ExecutionLog]] = relationship(
        back_populates="request",
        order_by="ExecutionLog.started_at.desc()",
    )
    allocation: Mapped[NetworkAllocation | None] = relationship(
        back_populates="request",
        uselist=False,
    )

    __table_args__ = (
        CheckConstraint("length(trim(tenant)) > 0", name="tenant_not_blank"),
        CheckConstraint(
            "environment IN ('dev', 'staging', 'qa', 'prod')",
            name="environment_valid",
        ),
        CheckConstraint("length(trim(description)) > 0", name="description_not_blank"),
        CheckConstraint("subnet_size IN (24, 26)", name="subnet_size_valid"),
        CheckConstraint(
            "status IN ('PENDING', 'VALIDATING', 'PROVISIONING', 'COMPLETED', "
            "'FAILED', 'DEPROVISIONING', 'DEPROVISIONED')",
            name="status_valid",
        ),
        CheckConstraint(
            "vlan_id IS NULL OR vlan_id BETWEEN 100 AND 999",
            name="vlan_id_range",
        ),
        CheckConstraint(
            "rollback_status IN ('NOT_NEEDED', 'COMPLETED', 'ROLLBACK_FAILED')",
            name="rollback_status_valid",
        ),
        Index("ix_provisioning_requests_requester_created", "requester_id", "created_at"),
        Index("ix_provisioning_requests_status_created", "status", "created_at"),
        Index("ix_provisioning_requests_tenant_status", "tenant", "status"),
        Index(
            "uq_active_vlan_id",
            "vlan_id",
            unique=True,
            postgresql_where=text(
                "status IN ('VALIDATING', 'PROVISIONING', 'COMPLETED', 'DEPROVISIONING') "
                "AND vlan_id IS NOT NULL"
            ),
            sqlite_where=text(
                "status IN ('VALIDATING', 'PROVISIONING', 'COMPLETED', 'DEPROVISIONING') "
                "AND vlan_id IS NOT NULL"
            ),
        ),
        Index(
            "uq_active_ip_prefix",
            "ip_prefix",
            unique=True,
            postgresql_where=text(
                "status IN ('VALIDATING', 'PROVISIONING', 'COMPLETED', 'DEPROVISIONING') "
                "AND ip_prefix IS NOT NULL"
            ),
            sqlite_where=text(
                "status IN ('VALIDATING', 'PROVISIONING', 'COMPLETED', 'DEPROVISIONING') "
                "AND ip_prefix IS NOT NULL"
            ),
        ),
    )
