"""Turn signals: per turn facts the api records out of the agent's reach (what it loaded, how it
went, what changed in the workspace, whether outside content reached it), and each tool call with
its input and output, capped. Both go with their turn. Turns stored before this have no record:
what they loaded and the workspace's state at the time are gone, so nothing is backfilled."""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"


def upgrade() -> None:
    op.create_table(
        "turn_signals",
        sa.Column("turn_id", sa.String(32), sa.ForeignKey("turns.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("agent_id", sa.String(32), nullable=False),
        sa.Column("skills", sa.JSON, nullable=True),
        sa.Column("skills_used", sa.JSON, nullable=False),
        sa.Column("notes", sa.JSON, nullable=False),
        sa.Column("agents_md", sa.String(64), nullable=True),
        sa.Column("ended", sa.String(16), nullable=False),
        sa.Column("tool_calls", sa.Integer, nullable=False),
        sa.Column("tool_errors", sa.Integer, nullable=False),
        sa.Column("command_failures", sa.Integer, nullable=False),
        sa.Column("subagent_calls", sa.Integer, nullable=False),
        sa.Column("subagent_errors", sa.Integer, nullable=False),
        sa.Column("retries", sa.JSON, nullable=False),
        sa.Column("tainted", sa.Boolean, nullable=False),
        sa.Column("taint_sources", sa.JSON, nullable=False),
        sa.Column("tree_start", sa.String(64), nullable=True),
        sa.Column("tree_end", sa.String(64), nullable=True),
        sa.Column("agent_changed", sa.JSON, nullable=True),
        sa.Column("user_changed", sa.JSON, nullable=True),
        sa.Column("overlapped", sa.Boolean, nullable=False),
        sa.Column("truncated", sa.Boolean, nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=False),
    )
    # The workspace's latest turn, which the next turn compares the workspace against.
    op.create_index("ix_turn_signals_agent_ended", "turn_signals", ["agent_id", "ended_at"])
    op.create_table(
        "turn_tool_calls",
        sa.Column("turn_id", sa.String(32), sa.ForeignKey("turns.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("seq", sa.Integer, primary_key=True),
        sa.Column("tool_use_id", sa.String(64), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        # The subagent call that made it, null for the agent's own.
        sa.Column("delegate", sa.String(64), nullable=True),
        sa.Column("input", sa.Text, nullable=False),
        sa.Column("input_bytes", sa.Integer, nullable=False),
        sa.Column("output", sa.Text, nullable=False),
        sa.Column("output_bytes", sa.Integer, nullable=False),
        sa.Column("ok", sa.Boolean, nullable=False),
        sa.Column("seconds", sa.Float, nullable=True),
    )


def downgrade() -> None:
    op.drop_table("turn_tool_calls")
    op.drop_index("ix_turn_signals_agent_ended", "turn_signals")
    op.drop_table("turn_signals")
