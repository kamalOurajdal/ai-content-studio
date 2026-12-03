"""Workspace, revision, asset and delivery ledgers."""

from alembic import op
from studio.schema_v1 import metadata

revision = "0001"
down_revision = None
branch_labels = depends_on = None


def upgrade():
    metadata.create_all(op.get_bind(), checkfirst=False)


def downgrade():
    metadata.drop_all(op.get_bind(), checkfirst=False)
