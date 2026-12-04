"""Accepting skill proposals against the real runner: the files land, are committed on their own, and a
retirement removes the folder. Run with `docker compose -f compose.test.yml run --rm api-test`."""

from datetime import UTC, datetime

import pytest

from apps.chat.repositories import chats
from apps.learning.repositories import learning
from tests.helpers.accounts import _run

pytestmark = pytest.mark.stack

SKILL = "---\nname: release\ndescription: Cut a release.\n---\nSteps.\n"
NOW = datetime(2026, 12, 1, tzinfo=UTC)


def _propose(client, ws, pid, op, content, base):
    async def seed(db):
        chat = "c" * 32
        if await chats.get(db, ws, chat) is None:
            await chats.seen(db, ws, chat, "t", NOW)
        review = {"id": learning.new_id()}
        await db.execute(learning.reviews.insert().values(
            id=review["id"], agent_id=ws, chat_id=chat, from_n=1, to_n=1, status="done", due_at=NOW, attempts=0,
            triggers=[], tainted=False, dropped=[], created_at=NOW,
        ))
        await learning.add_proposals(db, [{
            "id": pid, "review_id": review["id"], "agent_id": ws, "chat_id": chat, "op": op, "kind": "skill", "target": "release",
            "sources": [], "content": content, "base": base, "problem": "p", "expected": "e", "trigger": "repeat",
            "quote": "cut the release again", "checked_against": [], "scope": "workspace", "tainted": False, "status": "open", "created_at": NOW,
        }])

    _run(client, seed)


def test_a_skill_is_committed_and_retired(client, user):
    ws = client.post("/api/agents", json={"name": "Test agent"}).json()["data"]["id"]
    _propose(client, ws, "a" * 32, "add", {"files": {"SKILL.md": SKILL}}, {"skill:release": None})
    added = client.post(f"/api/agents/{ws}/proposals/{'a' * 32}/accept", json={}).json()["data"]
    assert added["commit"] and added["commit_note"] is None
    assert client.get(f"/api/agents/{ws}/file?path=.agent/skills/release/SKILL.md").json()["data"]["content"] == SKILL
    assert [s["name"] for s in client.get(f"/api/agents/{ws}/skills").json()["data"]["skills"]] == ["release"]

    _propose(client, ws, "b" * 32, "retire", None, {"skill:release": SKILL})
    retired = client.post(f"/api/agents/{ws}/proposals/{'b' * 32}/accept", json={}).json()["data"]
    assert retired["commit"] and retired["commit"] != added["commit"]
    assert client.get(f"/api/agents/{ws}/skills").json()["data"]["skills"] == []
    assert client.get(f"/api/agents/{ws}/git/status").json()["data"] == []
