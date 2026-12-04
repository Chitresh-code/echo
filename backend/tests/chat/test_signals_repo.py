import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from apps.chat.repositories import chats, signals
from core.db import create_engine, db_path, migrate

A, B, CHAT, OTHER = "a" * 32, "b" * 32, "c" * 32, "d" * 32
T0 = datetime(2026, 12, 1, tzinfo=UTC)


def row(turn_id, agent_id=A, at=T0):
    return {
        "turn_id": turn_id, "agent_id": agent_id, "skills": {"x": "1"}, "skills_used": [], "notes": ["n.md"], "agents_md": None,
        "ended": "done", "tool_calls": 1, "tool_errors": 0, "command_failures": 0, "subagent_calls": 0, "subagent_errors": 0,
        "retries": [], "tainted": False, "taint_sources": [], "tree_start": "s", "tree_end": "e", "agent_changed": [],
        "user_changed": None, "overlapped": False, "truncated": False, "ended_at": at,
    }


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


async def turn(db, turn_id, agent_id=A, chat_id=CHAT):
    await chats.add_turn(db, {"id": turn_id, "agent_id": agent_id, "chat_id": chat_id, "prompt": "p", "started_at": T0})


async def test_a_record_and_its_calls_round_trip_through_their_own_chat_only(db):
    await turn(db, "1" * 32)
    await signals.add_calls(db, "1" * 32, [{"seq": 1, "tool_use_id": "u", "name": "shell", "delegate": None, "input": "{}", "input_bytes": 2, "output": "ok", "output_bytes": 2, "ok": True, "seconds": 0.5}])
    await signals.add(db, row("1" * 32))
    found = await signals.get(db, A, CHAT, "1" * 32)
    assert found["notes"] == ["n.md"] and [c["name"] for c in found["calls"]] == ["shell"]
    assert await signals.get(db, B, CHAT, "1" * 32) is None
    assert await signals.get(db, A, OTHER, "1" * 32) is None


async def test_previous_is_the_latest_turn_of_that_workspace(db):
    for n, (agent, at) in enumerate(((A, T0), (A, T0 + timedelta(seconds=5)), (B, T0 + timedelta(seconds=9)))):
        turn_id = str(n) * 32
        await turn(db, turn_id, agent)
        await signals.add(db, row(turn_id, agent, at))
    assert (await signals.previous(db, A))["turn_id"] == "1" * 32
    assert await signals.previous(db, "e" * 32) is None


async def test_deleting_the_chat_deletes_its_records(db):
    await turn(db, "1" * 32)
    await signals.add_calls(db, "1" * 32, [{"seq": 1, "tool_use_id": "u", "name": "shell", "delegate": None, "input": "", "input_bytes": 0, "output": "", "output_bytes": 0, "ok": True, "seconds": None}])
    await signals.add(db, row("1" * 32))
    await db.commit()
    await chats.delete(db, A, CHAT)
    await db.commit()
    assert await signals.previous(db, A) is None
    assert (await db.execute(signals.turn_tool_calls.select())).first() is None
