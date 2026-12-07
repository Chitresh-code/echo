"""Checks: small repeatable tasks taken from turns the user corrected, kept on the api side where the
agent cannot read or change them. Each holds the turn's prompt, the id of the workspace tree the turn
started from (pinned in the workspace's git by a ref so it is not garbage collected), what correct
looks like and its graders. Drafts come from the reviewer and change nothing until the user saves
them."""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"


def upgrade() -> None:
    op.create_table(
        "checks",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("agent_id", sa.String(32), sa.ForeignKey("agents.id", ondelete="CASCADE"), nullable=False),
        # Where it came from. Not foreign keys: a check keeps its own copy of the prompt and outlives its chat.
        sa.Column("chat_id", sa.String(32), nullable=False),
        sa.Column("turn_n", sa.Integer, nullable=False),
        sa.Column("review_id", sa.String(32), nullable=True),
        sa.Column("title", sa.String(80), nullable=False),
        sa.Column("prompt", sa.Text, nullable=False),
        sa.Column("expected", sa.Text, nullable=False),
        sa.Column("setup", sa.Text, nullable=True),
        sa.Column("graders", sa.JSON, nullable=False),
        sa.Column("tree", sa.String(64), nullable=False),
        sa.Column("pin", sa.String(64), nullable=False),
        sa.Column("quote", sa.Text, nullable=True),
        sa.Column("tainted", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("reason", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_checks_agent_status", "checks", ["agent_id", "status", "created_at"])


def downgrade() -> None:
    # The refs pinning each check's tree stay in the workspaces; they hold nothing but old trees.
    op.drop_table("checks")
