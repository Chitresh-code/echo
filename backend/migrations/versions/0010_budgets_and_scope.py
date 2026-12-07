"""Budgets and scope: proposals say how a note loads (always, or only after a failed or stopped
turn) and whether they would take a budget over its limit, the ledger records the scope and load of
what it kept (scope now also "user", items that load in every workspace of the user), and each turn
records whether it followed a failed or stopped turn in its chat. A ledger row may now have no
proposal: moving an item between scopes is recorded there too.

Existing rows are all workspace scope and load always, which the defaults give them; nothing else is
backfilled."""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"


def upgrade() -> None:
    # Plain ADD COLUMN, which SQLite does in place.
    op.add_column("proposals", sa.Column("load", sa.String(16), nullable=False, server_default="always"))
    op.add_column("proposals", sa.Column("over_budget", sa.JSON, nullable=True))
    op.add_column("ledger", sa.Column("scope", sa.String(16), nullable=False, server_default="workspace"))
    op.add_column("ledger", sa.Column("load", sa.String(16), nullable=True))
    op.add_column("turn_signals", sa.Column("retry", sa.String(16), nullable=True))
    # SQLite cannot drop NOT NULL in place, so batch mode copies the table.
    with op.batch_alter_table("ledger") as batch:
        batch.alter_column("proposal_id", existing_type=sa.String, nullable=True)


def downgrade() -> None:
    # Moves have no proposal and cannot satisfy NOT NULL again, so they go.
    op.execute("DELETE FROM ledger WHERE proposal_id IS NULL")
    with op.batch_alter_table("ledger") as batch:
        batch.alter_column("proposal_id", existing_type=sa.String, nullable=False)
    op.drop_column("turn_signals", "retry")
    op.drop_column("ledger", "load")
    op.drop_column("ledger", "scope")
    op.drop_column("proposals", "over_budget")
    op.drop_column("proposals", "load")
