"""Persist submission receipts and operator-authorized remote channel bindings."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "integration_operations",
        sa.Column("operation_key", sa.String(240), primary_key=True),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("attempt", sa.String(36), nullable=False),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("receipt", sa.JSON),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_table(
        "channel_accounts",
        sa.Column("channel_id", sa.String(80), sa.ForeignKey("channels.id"), primary_key=True),
        sa.Column("service", sa.String(20), primary_key=True),
        sa.Column("organization", sa.String(128), nullable=False),
        sa.Column("remote_channel", sa.String(128), nullable=False, unique=True),
        sa.Column("enabled", sa.Boolean, nullable=False),
    )


def downgrade():
    op.drop_table("channel_accounts")
    op.drop_table("integration_operations")
