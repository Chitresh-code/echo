import sqlite3
from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from apps.chat.repositories import chats
from core.db import create_engine, db_path, migrate

A, B, CHAT, OTHER = "a" * 32, "b" * 32, "c" * 32, "d" * 32
T0 = datetime(2026, 12, 1, tzinfo=UTC)


@pytest.fixture
async def db(tmp_path):
    migrate(tmp_path)
    with sqlite3.connect(db_path(tmp_path)) as conn:
        conn.execute("insert into users values ('u', 't', 'o', null, null, '2026-01-01', '2026-01-01')")
        for agent in (A, B):
            conn.execute("insert into agents (id, owner_id, created_at) values (?, 'u', '2026-01-01')", (agent,))
    engine = create_engine(tmp_path)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        for agent, chat in ((A, CHAT), (A, OTHER), (B, CHAT)):
            await chats.seen(session, agent, chat, "t", T0)
        yield session
    await engine.dispose()


async def add_turn(db, turn_id, chat_id=CHAT, agent_id=A, prompt="p", at=T0, ended=True):
    await chats.add_turn(db, {"id": turn_id, "agent_id": agent_id, "chat_id": chat_id, "prompt": prompt, "started_at": at})
    if ended:
        await chats.end_turn(db, turn_id, "done", None, False, at)
