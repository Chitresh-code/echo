"""AGENTS.md put back at the end of a turn: what the agent left there and whether it was restored.
Older records have none, which is what they would have had."""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"


def upgrade() -> None:
    op.add_column("turn_signals", sa.Column("held_back", sa.JSON, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("turn_signals") as batch:
        batch.drop_column("held_back")
