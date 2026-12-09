"""Held or missed: each kept change's outcome on its ledger row. Null while it is watched (and on
rows that are not watched, such as retires and moves); existing rows start as watched."""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"


def upgrade() -> None:
    op.add_column("ledger", sa.Column("outcome", sa.JSON, nullable=True))


def downgrade() -> None:
    op.drop_column("ledger", "outcome")
