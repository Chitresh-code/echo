"""Checks. Every read and write takes the workspace id, and routes pass only a workspace the user
owns. Saving and rejecting a draft are conditional updates, so two tabs cannot both decide it."""

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from apps.chat.repositories.chats import turns
from apps.chat.repositories.signals import turn_signals
from core.db import metadata

checks = sa.Table(
    "checks", metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("agent_id", sa.String),
    sa.Column("chat_id", sa.String),
    sa.Column("turn_n", sa.Integer),
    sa.Column("review_id", sa.String),
    sa.Column("title", sa.String),
    sa.Column("prompt", sa.Text),
    sa.Column("expected", sa.Text),
    sa.Column("setup", sa.Text),
    sa.Column("graders", sa.JSON),
    sa.Column("tree", sa.String),
    sa.Column("pin", sa.String),
    sa.Column("quote", sa.Text),
    sa.Column("tainted", sa.Boolean),
    sa.Column("status", sa.String),
    sa.Column("reason", sa.Text),
    sa.Column("created_at", sa.DateTime(timezone=True)),
    sa.Column("updated_at", sa.DateTime(timezone=True)),
    sa.Column("decided_at", sa.DateTime(timezone=True)),
)


async def add(db: AsyncSession, row: dict) -> None:
    await db.execute(checks.insert().values(**row))


async def list_for(db: AsyncSession, agent_id: str, status: str | None, limit: int) -> list[dict]:
    query = sa.select(checks).where(checks.c.agent_id == agent_id)
    if status:
        query = query.where(checks.c.status == status)
    return [dict(r) for r in (await db.execute(query.order_by(checks.c.created_at.desc()).limit(limit))).mappings()]


async def get(db: AsyncSession, agent_id: str, check_id: str) -> dict | None:
    row = (await db.execute(sa.select(checks).where(checks.c.agent_id == agent_id, checks.c.id == check_id))).mappings().first()
    return dict(row) if row else None


async def count(db: AsyncSession, agent_id: str, status: str) -> int:
    return (await db.execute(sa.select(sa.func.count()).select_from(checks).where(checks.c.agent_id == agent_id, checks.c.status == status))).scalar_one()


async def decide(db: AsyncSession, agent_id: str, check_id: str, status: str, at: datetime, reason: str | None = None, **edits) -> bool:
    """Moves a draft to `status`, with any edits. False when it was already decided."""
    query = (
        checks.update().where(checks.c.agent_id == agent_id, checks.c.id == check_id, checks.c.status == "draft")
        .values(status=status, reason=reason, decided_at=at, updated_at=at, **edits)
    )
    return (await db.execute(query)).rowcount == 1


async def update(db: AsyncSession, agent_id: str, check_id: str, **values) -> bool:
    query = checks.update().where(checks.c.agent_id == agent_id, checks.c.id == check_id, checks.c.status == "saved").values(**values)
    return (await db.execute(query)).rowcount == 1


async def delete(db: AsyncSession, agent_id: str, check_id: str) -> bool:
    return (await db.execute(checks.delete().where(checks.c.agent_id == agent_id, checks.c.id == check_id))).rowcount == 1


async def turn(db: AsyncSession, agent_id: str, chat_id: str, n: int) -> dict | None:
    """A turn of the workspace's chat with its prompt and start tree (None when not recorded)."""
    query = (
        sa.select(turns.c.n, turns.c.prompt, turn_signals.c.tree_start)
        .select_from(turns.outerjoin(turn_signals, turn_signals.c.turn_id == turns.c.id))
        .where(turns.c.agent_id == agent_id, turns.c.chat_id == chat_id, turns.c.n == n)
    )
    row = (await db.execute(query)).mappings().first()
    return dict(row) if row else None
