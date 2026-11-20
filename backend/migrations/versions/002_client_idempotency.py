"""002_client_idempotency

Revision ID: 002_client_idempotency
Revises: 001_initial_schema
Create Date: 2026-11-20 23:10:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "002_client_idempotency"
down_revision: Union[str, None] = "001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "client_idempotency",
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["workflow_id"], ["workflows.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("idempotency_key"),
    )
    op.create_index(
        "ix_client_idempotency_workflow_id", "client_idempotency", ["workflow_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_client_idempotency_workflow_id", table_name="client_idempotency")
    op.drop_table("client_idempotency")
