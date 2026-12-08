"""Check runs: a workspace's checks replayed in fresh copies of the workspace, three trials each with
its learned items and three without, graded, on the user's key under a budget. A run is stored with
its trials, so it keeps going while no page is open and continues after a restart."""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"


def upgrade() -> None:
    op.create_table(
        "check_runs",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("agent_id", sa.String(32), sa.ForeignKey("agents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(64), nullable=False),
        # Not a foreign key: a run outlives its key, and a trial started after the key is gone fails saying so.
        sa.Column("credential_id", sa.String(32), nullable=False),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("effort", sa.String(16), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("max_cost_micros", sa.BigInteger, nullable=True),
        sa.Column("max_tokens", sa.BigInteger, nullable=True),
        # Null once a call had no known price.
        sa.Column("spent_cost_micros", sa.BigInteger, nullable=True),
        sa.Column("tokens", sa.JSON, nullable=False),
        # Each check's updated_at when the run started, so an edited check is not graded as the old one.
        sa.Column("check_versions", sa.JSON, nullable=False),
        sa.Column("mcp_confirmed", sa.JSON, nullable=False),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_check_runs_agent", "check_runs", ["agent_id", "created_at"])
    op.create_table(
        "check_trials",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("run_id", sa.String(32), sa.ForeignKey("check_runs.id", ondelete="CASCADE"), nullable=False),
        # Not a foreign key, and the title is copied: a report outlives a deleted check.
        sa.Column("check_id", sa.String(32), nullable=False),
        sa.Column("title", sa.String(80), nullable=False),
        sa.Column("arm", sa.String(8), nullable=False),
        sa.Column("n", sa.Integer, nullable=False),
        # The order trials start in, so the two arms interleave.
        sa.Column("seq", sa.Integer, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        # The trial's own runner workspace, set before it is made, so a crash leaves a known copy to delete.
        sa.Column("workspace_id", sa.String(32), nullable=True),
        sa.Column("grades", sa.JSON, nullable=True),
        sa.Column("answer", sa.Text, nullable=True),
        sa.Column("tokens", sa.JSON, nullable=True),
        sa.Column("cost_micros", sa.BigInteger, nullable=True),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_check_trials_run", "check_trials", ["run_id", "status", "seq"])


def downgrade() -> None:
    op.drop_table("check_trials")
    op.drop_table("check_runs")
