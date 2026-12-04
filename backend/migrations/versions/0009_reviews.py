"""Reviews and proposals: a reviewer reads a chat once it goes quiet and proposes changes to what
the workspace has learned, which the user accepts or rejects. Adds the key each turn ran on (so a
review can default to it), the workspace's reviewer settings, usage rows marked as review usage, and
the reviews, proposals, ledger of accepted changes and write policy of rejection reasons.

Turns from before this have no key recorded; nothing is backfilled, since the usage rows that name
it may have been pruned and old chats are never reviewed on their own."""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"


def upgrade() -> None:
    # Plain ADD COLUMN, which SQLite does in place, so no large table (turns, usage) is copied.
    op.add_column("turns", sa.Column("credential_id", sa.String(64), nullable=True))
    op.add_column("agents", sa.Column("reviewer", sa.JSON, nullable=True))
    op.add_column("agents", sa.Column("auto_accept_notes", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("usage", sa.Column("kind", sa.String(16), nullable=False, server_default="turn"))
    op.create_table(
        "reviews",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("agent_id", sa.String(32), nullable=False),
        sa.Column("chat_id", sa.String(32), nullable=False),
        # The turns.n range the review covers, both ends included.
        sa.Column("from_n", sa.Integer, nullable=False),
        sa.Column("to_n", sa.Integer, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("triggers", sa.JSON, nullable=False),
        sa.Column("model", sa.String(200), nullable=True),
        sa.Column("tainted", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("dropped", sa.JSON, nullable=False),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("usage", sa.JSON, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["agent_id", "chat_id"], ["chats.agent_id", "chats.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_reviews_due", "reviews", ["status", "due_at"])
    op.create_index("ix_reviews_chat", "reviews", ["agent_id", "chat_id"])
    op.create_table(
        "proposals",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("review_id", sa.String(32), sa.ForeignKey("reviews.id", ondelete="CASCADE"), nullable=False),
        sa.Column("agent_id", sa.String(32), nullable=False),
        sa.Column("chat_id", sa.String(32), nullable=False),
        sa.Column("op", sa.String(16), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("target", sa.String(200), nullable=False),
        sa.Column("sources", sa.JSON, nullable=False),
        sa.Column("content", sa.JSON, nullable=True),
        sa.Column("base", sa.JSON, nullable=False),
        sa.Column("problem", sa.Text, nullable=False),
        sa.Column("expected", sa.Text, nullable=False),
        sa.Column("trigger", sa.String(32), nullable=False),
        sa.Column("quote", sa.Text, nullable=False),
        sa.Column("checked_against", sa.JSON, nullable=False),
        sa.Column("scope", sa.String(16), nullable=False),
        sa.Column("tainted", sa.Boolean, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("reason", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_proposals_agent_status", "proposals", ["agent_id", "status", "created_at"])
    op.create_table(
        "ledger",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("agent_id", sa.String(32), sa.ForeignKey("agents.id", ondelete="CASCADE"), nullable=False),
        # Not a foreign key: the ledger outlives the chat, its review and its proposal.
        sa.Column("proposal_id", sa.String(32), nullable=False),
        sa.Column("op", sa.String(16), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("target", sa.String(200), nullable=False),
        sa.Column("problem", sa.Text, nullable=False),
        sa.Column("trigger", sa.String(32), nullable=False),
        sa.Column("expected", sa.Text, nullable=False),
        sa.Column("commit", sa.String(64), nullable=True),
        sa.Column("commit_note", sa.Text, nullable=True),
        sa.Column("model", sa.String(200), nullable=True),
        sa.Column("accepted_by", sa.String(16), nullable=False),
        sa.Column("before", sa.JSON, nullable=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_ledger_agent_at", "ledger", ["agent_id", "at"])
    op.create_table(
        "write_policy",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("agent_id", sa.String(32), sa.ForeignKey("agents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("proposal_id", sa.String(32), nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_write_policy_agent_at", "write_policy", ["agent_id", "at"])


def downgrade() -> None:
    op.drop_table("write_policy")
    op.drop_table("ledger")
    op.drop_table("proposals")
    op.drop_table("reviews")
    with op.batch_alter_table("usage") as batch:
        batch.drop_column("kind")
    with op.batch_alter_table("agents") as batch:
        batch.drop_column("auto_accept_notes")
        batch.drop_column("reviewer")
    with op.batch_alter_table("turns") as batch:
        batch.drop_column("credential_id")
