"""Turn signals and stored tool calls. Reads take the agent and chat as well as the turn, and routes
only pass an agent the user owns, so a record is reachable only through its own chat."""

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from apps.chat.repositories.chats import turns
from core.db import metadata

turn_signals = sa.Table(
    "turn_signals", metadata,
    sa.Column("turn_id", sa.String, primary_key=True),
    sa.Column("agent_id", sa.String),
    sa.Column("skills", sa.JSON),
    sa.Column("skills_used", sa.JSON),
    sa.Column("notes", sa.JSON),
    sa.Column("agents_md", sa.String),
    sa.Column("ended", sa.String),
    sa.Column("tool_calls", sa.Integer),
    sa.Column("tool_errors", sa.Integer),
    sa.Column("command_failures", sa.Integer),
    sa.Column("subagent_calls", sa.Integer),
    sa.Column("subagent_errors", sa.Integer),
    sa.Column("retries", sa.JSON),
    sa.Column("tainted", sa.Boolean),
    sa.Column("taint_sources", sa.JSON),
    sa.Column("tree_start", sa.String),
    sa.Column("tree_end", sa.String),
    sa.Column("agent_changed", sa.JSON),
    sa.Column("user_changed", sa.JSON),
    sa.Column("overlapped", sa.Boolean),
    sa.Column("held_back", sa.JSON),
    sa.Column("truncated", sa.Boolean),
    sa.Column("retry", sa.String),
    sa.Column("ended_at", sa.DateTime(timezone=True)),
)
turn_tool_calls = sa.Table(
    "turn_tool_calls", metadata,
    sa.Column("turn_id", sa.String, primary_key=True),
    sa.Column("seq", sa.Integer, primary_key=True),
    sa.Column("tool_use_id", sa.String),
    sa.Column("name", sa.String),
    sa.Column("delegate", sa.String),
    sa.Column("input", sa.Text),
    sa.Column("input_bytes", sa.Integer),
    sa.Column("output", sa.Text),
    sa.Column("output_bytes", sa.Integer),
    sa.Column("ok", sa.Boolean),
    sa.Column("seconds", sa.Float),
)


async def add_calls(db: AsyncSession, turn_id: str, rows: list[dict]) -> None:
    if rows:
        await db.execute(turn_tool_calls.insert().values([{"turn_id": turn_id, **r} for r in rows]))


async def add(db: AsyncSession, row: dict) -> None:
    await db.execute(turn_signals.insert().values(**row))


async def previous(db: AsyncSession, agent_id: str) -> dict | None:
    """The workspace's most recently ended turn's record: where the next turn compares from."""
    query = sa.select(turn_signals).where(turn_signals.c.agent_id == agent_id).order_by(turn_signals.c.ended_at.desc()).limit(1)
    row = (await db.execute(query)).first()
    return dict(row._mapping) if row else None


# The chat's last turn ending one of these makes the next turn a retry: a failure (timeouts end as
# failed too) or the user stopping it, which is them saying the attempt was going wrong.
RETRY_AFTER = {"failed": "failed", "stopped": "stopped"}


async def retry_reason(db: AsyncSession, agent_id: str, chat_id: str) -> str | None:
    """Why the chat's next turn is a retry ("failed", "stopped"), or None. Only this chat counts: a
    failure in another chat is about another task."""
    query = sa.select(turns.c.status).where(turns.c.agent_id == agent_id, turns.c.chat_id == chat_id).order_by(turns.c.n.desc()).limit(1)
    return RETRY_AFTER.get((await db.execute(query)).scalar())


async def get(db: AsyncSession, agent_id: str, chat_id: str, turn_id: str) -> dict | None:
    query = (
        sa.select(turn_signals)
        .join(turns, turns.c.id == turn_signals.c.turn_id)
        .where(turns.c.agent_id == agent_id, turns.c.chat_id == chat_id, turns.c.id == turn_id)
    )
    row = (await db.execute(query)).first()
    if not row:
        return None
    found = dict(row._mapping)
    calls = await db.execute(sa.select(turn_tool_calls).where(turn_tool_calls.c.turn_id == turn_id).order_by(turn_tool_calls.c.seq))
    found["calls"] = [dict(c._mapping) for c in calls]
    return found
