"""ORM model for ansible-runner execution logs."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.provisioning_request import ProvisioningRequest


class ExecutionLog(Base):
    """Persisted stdout/stderr and metadata for each Ansible playbook run."""

    __tablename__ = "execution_logs"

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
    operation_type: Mapped[str] = mapped_column(String(20), nullable=False)
    playbook_name: Mapped[str] = mapped_column(String(128), nullable=False)
    runner_status: Mapped[str] = mapped_column(String(32), nullable=False)
    return_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    stdout: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="",
        server_default=text("''"),
    )
    stderr: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="",
        server_default=text("''"),
    )
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_seconds: Mapped[Decimal | None] = mapped_column(Numeric(10, 3), nullable=True)

    request: Mapped[ProvisioningRequest] = relationship(
        back_populates="execution_logs",
        foreign_keys=[request_id],
    )

    __table_args__ = (
        CheckConstraint(
            "operation_type IN ('provision', 'deprovision')",
            name="operation_type_valid",
        ),
        CheckConstraint(
            "playbook_name IN ('provision_vlan.yml', 'deprovision_vlan.yml')",
            name="playbook_name_valid",
        ),
        Index("ix_execution_logs_request_started", "request_id", "started_at"),
        Index("ix_execution_logs_playbook_rc", "playbook_name", "return_code"),
    )
