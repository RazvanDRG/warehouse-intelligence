"""Order details from System 1's order reads, and the last run of each sync (T-010).

Adds three nullable columns to orders_projection (filled by the order sync, D-046, D-048) with an index for
"orders of operator X" (D-049), and a new sync_state table (D-050). No row is rewritten. Downgrade drops exactly
these: the index, the three columns and sync_state.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Empty until the order sync reads the order from System 1; events do not carry them (D-025).
    op.add_column("orders_projection", sa.Column("source_company", sa.Text(), nullable=True))
    op.add_column("orders_projection", sa.Column("reference", sa.Text(), nullable=True))
    op.add_column("orders_projection", sa.Column("assigned_operator_id", sa.BigInteger(), nullable=True))
    op.create_index("ix_orders_projection_operator", "orders_projection", ["assigned_operator_id"])
    # One row per sync: the newest System 1 updated_at it has fully read.
    op.create_table(
        "sync_state",
        sa.Column("name", sa.Text(), primary_key=True),
        sa.Column("last_updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("sync_state")
    op.drop_index("ix_orders_projection_operator", table_name="orders_projection")
    op.drop_column("orders_projection", "assigned_operator_id")
    op.drop_column("orders_projection", "reference")
    op.drop_column("orders_projection", "source_company")
