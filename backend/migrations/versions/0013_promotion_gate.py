"""Promotion gate: a workspace's gate setting, a proposal's gate while its checks run or after they
held it back, the gate's result on each ledger row, and what started each check run (by hand, a
gate, or a new model) with the proposal a gate run is for. Existing runs were all started by hand."""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"


def upgrade() -> None:
    # Plain ADD COLUMN, which SQLite does in place.
    op.add_column("agents", sa.Column("gate", sa.JSON, nullable=True))
    op.add_column("proposals", sa.Column("gate", sa.JSON, nullable=True))
    op.add_column("ledger", sa.Column("gate", sa.JSON, nullable=True))
    op.add_column("check_runs", sa.Column("trigger", sa.String(16), nullable=False, server_default="manual"))
    op.add_column("check_runs", sa.Column("proposal_id", sa.String(32), nullable=True))


def downgrade() -> None:
    op.drop_column("check_runs", "proposal_id")
    op.drop_column("check_runs", "trigger")
    op.drop_column("ledger", "gate")
    op.drop_column("proposals", "gate")
    op.drop_column("agents", "gate")
