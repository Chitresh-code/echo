"""The usage ledger. Every read takes the user id, so a user only ever sees their own rows."""

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from core.db import metadata

usage = sa.Table(
    "usage", metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("user_id", sa.String),
    sa.Column("agent_id", sa.String),
    sa.Column("chat_id", sa.String),
    sa.Column("turn_id", sa.String),
    sa.Column("credential_id", sa.String),
    sa.Column("provider", sa.String),
    sa.Column("model", sa.String),
    sa.Column("input_tokens", sa.Integer),
    sa.Column("output_tokens", sa.Integer),
    sa.Column("cache_read_tokens", sa.Integer),
    sa.Column("cache_write_tokens", sa.Integer),
    sa.Column("calls", sa.Integer),
    sa.Column("cost_micros", sa.BigInteger),
    sa.Column("at", sa.DateTime(timezone=True)),
    # "turn", or "review" for a reviewer's call, whose turn_id holds the review's id.
    sa.Column("kind", sa.String),
)


async def add_rows(db: AsyncSession, rows: list[dict]) -> None:
    await db.execute(usage.insert(), rows)


async def rows_for(db: AsyncSession, user_id: str, start: datetime, end: datetime) -> list[dict]:
    """The user's rows with `start <= at < end`."""
    query = sa.select(usage).where(usage.c.user_id == user_id, usage.c.at >= start, usage.c.at < end)
    return [dict(r) for r in (await db.execute(query)).mappings()]


async def chat_totals(db: AsyncSession, user_id: str, agent_id: str, chat_id: str) -> dict:
    """What the chat's turns used, without reviews of it; zeros when nothing was counted."""
    total = lambda column: sa.func.coalesce(sa.func.sum(column), 0)
    tokens = usage.c.input_tokens + usage.c.output_tokens + usage.c.cache_read_tokens + usage.c.cache_write_tokens
    query = sa.select(
        *(total(usage.c[name]).label(name) for name in ("cost_micros", "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")),
        sa.func.count(sa.distinct(usage.c.turn_id)).label("turns"),
        total(sa.case((usage.c.cost_micros.is_(None), tokens), else_=0)).label("unpriced_tokens"),
    ).where(usage.c.user_id == user_id, usage.c.agent_id == agent_id, usage.c.chat_id == chat_id, usage.c.kind == "turn")
    return dict((await db.execute(query)).mappings().one())


async def first_at(db: AsyncSession, user_id: str) -> datetime | None:
    """When the user's usage was first counted."""
    return (await db.execute(sa.select(sa.func.min(usage.c.at)).where(usage.c.user_id == user_id))).scalar()
