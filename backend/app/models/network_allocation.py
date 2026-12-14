"""ORM model linking provisioning requests to NetBox and target-edge-node objects."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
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


class NetworkAllocation(Base):
    """Exact NetBox object IDs and target-edge-node interface mapping."""

    __tablename__ = "network_allocations"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    request_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("provisioning_requests.request_id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
    )
    netbox_vlan_object_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    netbox_prefix_object_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    vlan_id: Mapped[int] = mapped_column(Integer, nullable=False)
    ip_prefix: Mapped[str | None] = mapped_column(String(32), nullable=True)
    gateway_ip: Mapped[str | None] = mapped_column(String(32), nullable=True)
    edge_interface_name: Mapped[str] = mapped_column(String(32), nullable=False)
    allocation_status: Mapped[str] = mapped_column(String(24), nullable=False)
    allocated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    request: Mapped[ProvisioningRequest] = relationship(
        back_populates="allocation",
        foreign_keys=[request_id],
    )

    __table_args__ = (
        CheckConstraint("vlan_id BETWEEN 100 AND 999", name="vlan_id_range"),
        CheckConstraint(
            "allocation_status IN ('RESERVED', 'ACTIVE', 'ROLLED_BACK', "
            "'RELEASED', 'ROLLBACK_FAILED')",
            name="allocation_status_valid",
        ),
        Index("ix_network_allocations_status", "allocation_status"),
        Index("ix_network_allocations_vlan_id", "vlan_id"),
    )
