"""A bin that still holds products cannot be deleted: product_slots.bin_id CASCADE -> RESTRICT (T-011, D-055).

Only the foreign key's delete rule changes, no rows. Deleting a rack or zone that contains such a bin is refused
too. Downgrade puts CASCADE back.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-25
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The name Postgres gave the unnamed foreign key in 0004.
FOREIGN_KEY = "product_slots_bin_id_fkey"


def set_delete_rule(rule: str) -> None:
    op.drop_constraint(FOREIGN_KEY, "product_slots", type_="foreignkey")
    op.create_foreign_key(FOREIGN_KEY, "product_slots", "bins", ["bin_id"], ["id"], ondelete=rule)


def upgrade() -> None:
    set_delete_rule("RESTRICT")


def downgrade() -> None:
    set_delete_rule("CASCADE")
