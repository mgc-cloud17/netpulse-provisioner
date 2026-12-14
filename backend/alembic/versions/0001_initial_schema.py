"""Initial relational schema for NetPulse-Provisioner (5 tables).

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column(
            "id",
            sa.Uuid(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("username", sa.String(length=64), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column(
            "max_active_vlans",
            sa.Integer(),
            server_default=sa.text("5"),
            nullable=False,
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("TRUE"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("role IN ('developer', 'sre_admin')", name="ck_users_role_valid"),
        sa.CheckConstraint("max_active_vlans >= 0", name="ck_users_max_active_vlans_non_negative"),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
    )
    op.create_index("ix_users_username", "users", ["username"], unique=True)
    op.create_index("ix_users_role", "users", ["role"], unique=False)

    op.create_table(
        "provisioning_requests",
        sa.Column(
            "request_id",
            sa.Uuid(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("requester_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tenant", sa.String(length=64), nullable=False),
        sa.Column("environment", sa.String(length=32), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("subnet_size", sa.SmallInteger(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default=sa.text("'PENDING'"),
            nullable=False,
        ),
        sa.Column("vlan_id", sa.Integer(), nullable=True),
        sa.Column("ip_prefix", sa.String(length=32), nullable=True),
        sa.Column("gateway_ip", sa.String(length=32), nullable=True),
        sa.Column(
            "rollback_status",
            sa.String(length=20),
            server_default=sa.text("'NOT_NEEDED'"),
            nullable=False,
        ),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "requires_approval",
            sa.Boolean(),
            server_default=sa.text("FALSE"),
            nullable=False,
        ),
        sa.Column("approved_by", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "length(trim(tenant)) > 0",
            name="ck_provisioning_requests_tenant_not_blank",
        ),
        sa.CheckConstraint(
            "environment IN ('dev', 'staging', 'qa', 'prod')",
            name="ck_provisioning_requests_environment_valid",
        ),
        sa.CheckConstraint(
            "length(trim(description)) > 0",
            name="ck_provisioning_requests_description_not_blank",
        ),
        sa.CheckConstraint(
            "subnet_size IN (24, 26)",
            name="ck_provisioning_requests_subnet_size_valid",
        ),
        sa.CheckConstraint(
            "status IN ('PENDING', 'VALIDATING', 'PROVISIONING', 'COMPLETED', "
            "'FAILED', 'DEPROVISIONING', 'DEPROVISIONED')",
            name="ck_provisioning_requests_status_valid",
        ),
        sa.CheckConstraint(
            "vlan_id IS NULL OR vlan_id BETWEEN 100 AND 999",
            name="ck_provisioning_requests_vlan_id_range",
        ),
        sa.CheckConstraint(
            "rollback_status IN ('NOT_NEEDED', 'COMPLETED', 'ROLLBACK_FAILED')",
            name="ck_provisioning_requests_rollback_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["requester_id"],
            ["users.id"],
            name="fk_provisioning_requests_requester_id_users",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["approved_by"],
            ["users.id"],
            name="fk_provisioning_requests_approved_by_users",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("request_id", name="pk_provisioning_requests"),
    )
    op.create_index(
        "ix_provisioning_requests_requester_created",
        "provisioning_requests",
        ["requester_id", sa.text("created_at DESC")],
        unique=False,
    )
    op.create_index(
        "ix_provisioning_requests_status_created",
        "provisioning_requests",
        ["status", sa.text("created_at DESC")],
        unique=False,
    )
    op.create_index(
        "ix_provisioning_requests_tenant_status",
        "provisioning_requests",
        ["tenant", "status"],
        unique=False,
    )
    op.create_index(
        "uq_active_vlan_id",
        "provisioning_requests",
        ["vlan_id"],
        unique=True,
        postgresql_where=sa.text(
            "status IN ('VALIDATING', 'PROVISIONING', 'COMPLETED', 'DEPROVISIONING') "
            "AND vlan_id IS NOT NULL"
        ),
    )
    op.create_index(
        "uq_active_ip_prefix",
        "provisioning_requests",
        ["ip_prefix"],
        unique=True,
        postgresql_where=sa.text(
            "status IN ('VALIDATING', 'PROVISIONING', 'COMPLETED', 'DEPROVISIONING') "
            "AND ip_prefix IS NOT NULL"
        ),
    )

    op.create_table(
        "state_transition_audits",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("request_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("from_state", sa.String(length=20), nullable=True),
        sa.Column("to_state", sa.String(length=20), nullable=False),
        sa.Column("actor_user_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("actor_username", sa.String(length=64), nullable=False),
        sa.Column("actor_role", sa.String(length=20), nullable=False),
        sa.Column("vlan_id", sa.Integer(), nullable=True),
        sa.Column("ip_prefix", sa.String(length=32), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["provisioning_requests.request_id"],
            name="fk_state_transition_audits_request_id_provisioning_requests",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name="fk_state_transition_audits_actor_user_id_users",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_state_transition_audits"),
    )
    op.create_index(
        "ix_state_transition_audits_request_occurred",
        "state_transition_audits",
        ["request_id", sa.text("occurred_at ASC"), sa.text("id ASC")],
        unique=False,
    )
    op.create_index(
        "ix_state_transition_audits_occurred",
        "state_transition_audits",
        [sa.text("occurred_at DESC")],
        unique=False,
    )

    op.create_table(
        "execution_logs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("request_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("operation_type", sa.String(length=20), nullable=False),
        sa.Column("playbook_name", sa.String(length=128), nullable=False),
        sa.Column("runner_status", sa.String(length=32), nullable=False),
        sa.Column("return_code", sa.Integer(), nullable=True),
        sa.Column("stdout", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("stderr", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_seconds", sa.Numeric(precision=10, scale=3), nullable=True),
        sa.CheckConstraint(
            "operation_type IN ('provision', 'deprovision')",
            name="ck_execution_logs_operation_type_valid",
        ),
        sa.CheckConstraint(
            "playbook_name IN ('provision_vlan.yml', 'deprovision_vlan.yml')",
            name="ck_execution_logs_playbook_name_valid",
        ),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["provisioning_requests.request_id"],
            name="fk_execution_logs_request_id_provisioning_requests",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_execution_logs"),
    )
    op.create_index(
        "ix_execution_logs_request_started",
        "execution_logs",
        ["request_id", sa.text("started_at DESC")],
        unique=False,
    )
    op.create_index(
        "ix_execution_logs_playbook_rc",
        "execution_logs",
        ["playbook_name", "return_code"],
        unique=False,
    )

    op.create_table(
        "network_allocations",
        sa.Column(
            "id",
            sa.Uuid(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("request_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("netbox_vlan_object_id", sa.Integer(), nullable=True),
        sa.Column("netbox_prefix_object_id", sa.Integer(), nullable=True),
        sa.Column("vlan_id", sa.Integer(), nullable=False),
        sa.Column("ip_prefix", sa.String(length=32), nullable=True),
        sa.Column("gateway_ip", sa.String(length=32), nullable=True),
        sa.Column("edge_interface_name", sa.String(length=32), nullable=False),
        sa.Column("allocation_status", sa.String(length=24), nullable=False),
        sa.Column(
            "allocated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "vlan_id BETWEEN 100 AND 999",
            name="ck_network_allocations_vlan_id_range",
        ),
        sa.CheckConstraint(
            "allocation_status IN ('RESERVED', 'ACTIVE', 'ROLLED_BACK', "
            "'RELEASED', 'ROLLBACK_FAILED')",
            name="ck_network_allocations_allocation_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["provisioning_requests.request_id"],
            name="fk_network_allocations_request_id_provisioning_requests",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_network_allocations"),
        sa.UniqueConstraint("request_id", name="uq_network_allocations_request_id"),
    )
    op.create_index(
        "ix_network_allocations_status",
        "network_allocations",
        ["allocation_status"],
        unique=False,
    )
    op.create_index(
        "ix_network_allocations_vlan_id",
        "network_allocations",
        ["vlan_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_network_allocations_vlan_id", table_name="network_allocations")
    op.drop_index("ix_network_allocations_status", table_name="network_allocations")
    op.drop_table("network_allocations")

    op.drop_index("ix_execution_logs_playbook_rc", table_name="execution_logs")
    op.drop_index("ix_execution_logs_request_started", table_name="execution_logs")
    op.drop_table("execution_logs")

    op.drop_index("ix_state_transition_audits_occurred", table_name="state_transition_audits")
    op.drop_index(
        "ix_state_transition_audits_request_occurred",
        table_name="state_transition_audits",
    )
    op.drop_table("state_transition_audits")

    op.drop_index("uq_active_ip_prefix", table_name="provisioning_requests")
    op.drop_index("uq_active_vlan_id", table_name="provisioning_requests")
    op.drop_index("ix_provisioning_requests_tenant_status", table_name="provisioning_requests")
    op.drop_index("ix_provisioning_requests_status_created", table_name="provisioning_requests")
    op.drop_index("ix_provisioning_requests_requester_created", table_name="provisioning_requests")
    op.drop_table("provisioning_requests")

    op.drop_index("ix_users_role", table_name="users")
    op.drop_index("ix_users_username", table_name="users")
    op.drop_table("users")
