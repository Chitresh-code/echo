from datetime import UTC, datetime

import pytest

from apps.agents.services import agent_service, knowledge_service
from apps.chat.repositories import chats
from apps.learning.repositories import learning
from apps.learning.services import budgets
from apps.learning.services.proposals import Learned, check, stale
from core.config import get_settings
from core.errors import AppError
from tests.helpers.accounts import _run, own
from tests.learning.test_proposals import PROMPTS, change

WS = "0123456789abcdef" * 2
CHAT = "c" * 32
NOW = datetime(2026, 12, 1, tzinfo=UTC)


def test_a_budget_flags_growth_past_the_limit_only():
    full = {f"n{i}": "x" for i in range(budgets.NOTES_MAX_COUNT)}
    assert budgets.over("note", "workspace", full, [], ("new", "x"))["budget"] == "notes_count"
    # Replacing, merging and retiring never grow the count, so they always go through.
    assert budgets.over("note", "workspace", full, [], ("n1", "y")) is None
    assert budgets.over("note", "workspace", full, ["n1", "n2"], ("n3", "x")) is None
    over_full = {**full, "extra": "x"}
    assert budgets.over("note", "workspace", over_full, ["extra"], None) is None
    big = {"a": "x" * budgets.NOTES_MAX_CHARS}
    found = budgets.over("note", "user", big, [], ("a", "x" * (budgets.NOTES_MAX_CHARS + 1)))
    assert found == {"budget": "notes_chars", "scope": "user", "used": 40_000, "after": 40_001, "limit": 40_000}
    assert "your notes and skills for every workspace" in budgets.message(found) and "40,001 characters" in budgets.message(found)


def now(**kw):
    return Learned(None, kw.get("notes", {}), {}, kw.get("user_notes", {}), {}, kw.get("loads", {}))


def test_check_refuses_widening_from_a_tainted_chat_and_misplaced_options():
    with pytest.raises(ValueError, match="outside the workspace"):
        check(change(scope="user"), PROMPTS, {"follow_up"}, now(), tainted=True)
    with pytest.raises(ValueError, match="only a note"):
        check(change(kind="skill", load="after_failure"), PROMPTS, {"follow_up"}, now())
    with pytest.raises(ValueError, match="AGENTS.md belongs to the workspace"):
        check(change(kind="agents_md", op="update", target="AGENTS.md", scope="user"), PROMPTS, {"follow_up"}, now())


def test_check_resolves_the_targets_scope_keeps_its_load_and_flags_budget():
    row = check(change(op="update", target="tone", content="Short answers"), PROMPTS, {"follow_up"}, now(user_notes={"tone": "Long"}, loads={("user", "tone"): "after_failure"}))
    assert row["scope"] == "user" and row["load"] == "after_failure" and row["base"] == {"user:note:tone": "Long"}
    assert not stale(row, now(user_notes={"tone": "Long"}))
    assert stale(row, now(user_notes={"tone": "edited"}))
    full = {f"n{i}": "x" for i in range(budgets.NOTES_MAX_COUNT)}
    row = check(change(), PROMPTS, {"follow_up"}, now(notes=full))
    assert row["over_budget"]["budget"] == "notes_count" and row["load"] == "always"


def test_retry_builds_the_after_failure_stores_too():
    from apps.chat.services.agent_factory import note_stores

    settings, user = get_settings(), "fedcba9876543210" * 2
    assert [s.name for s in note_stores(settings, WS, user, None)] == ["memory", "user-memory"]
    stores = note_stores(settings, WS, user, "failed")
    assert [s.name for s in stores] == ["memory", "user-memory", "memory-after-failure", "user-memory-after-failure"]
    # Only the workspace's own always-loaded notes are written through the remember tool.
    assert [s.writable for s in stores] == [True, False, False, False]


@pytest.fixture
def ws(client, user, monkeypatch):
    """A workspace with no AGENTS.md or skills, so notes are read from disk as they are."""
    own(client, user, WS)

    async def no_file(settings, agent_id, path):
        raise AppError(404, "file_not_found", "none")

    async def no_skills(settings, agent_id):
        return {}, False

    async def no_user_skills(settings, user_id):
        return {}

    monkeypatch.setattr(agent_service, "read_file", no_file)
    monkeypatch.setattr(knowledge_service, "read_skills", no_skills)
    monkeypatch.setattr(knowledge_service, "read_user_skills", no_user_skills)
    return user


def api(path):
    return f"/api/agents/{WS}{path}"


def seed_proposal(target="use-pnpm", op="add", scope="workspace"):
    async def seed(db):
        await chats.seen(db, WS, CHAT, "t", NOW)
        await chats.add_turn(db, {"id": "1" * 32, "agent_id": WS, "chat_id": CHAT, "prompt": "p", "started_at": NOW})
        await chats.end_turn(db, "1" * 32, "done", None, False, NOW)
        review = await learning.review_now(db, WS, CHAT, NOW)
        await learning.add_proposals(db, [{
            "id": "p" * 32, "review_id": review["id"], "agent_id": WS, "chat_id": CHAT, "op": op, "kind": "note", "target": target,
            "sources": [], "content": {"text": "Use pnpm"}, "base": {f"note:{target}": None}, "problem": "p", "expected": "e",
            "trigger": "correction", "quote": "q", "checked_against": [], "scope": scope, "load": "always", "tainted": False,
            "status": "open", "created_at": NOW,
        }])
    return seed


def test_accept_into_user_scope_with_after_failure_load(client, ws):
    _run(client, seed_proposal())
    r = client.post(api(f"/proposals/{'p' * 32}/accept"), json={"scope": "user", "load": "after_failure"})
    assert r.status_code == 200 and r.json()["data"]["scope"] == "user" and r.json()["data"]["load"] == "after_failure"
    mine = client.get("/api/user/notes").json()["data"]
    assert [(n["name"], n["load"]) for n in mine] == [("use-pnpm", "after_failure")]
    assert knowledge_service.list_notes(get_settings(), WS) == []


def test_accept_is_refused_over_budget_until_there_is_room(client, ws):
    settings = get_settings()
    for i in range(budgets.NOTES_MAX_COUNT):
        knowledge_service.write_note(settings, WS, f"n{i}", "x")
    _run(client, seed_proposal())
    r = client.post(api(f"/proposals/{'p' * 32}/accept"), json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "over_budget"
    assert "41 notes, over the limit of 40" in r.json()["error"]["message"]
    knowledge_service.delete_note(settings, WS, "n0")
    assert client.post(api(f"/proposals/{'p' * 32}/accept"), json={}).status_code == 200


def test_another_scope_is_only_for_a_new_item(client, ws):
    knowledge_service.write_note(get_settings(), WS, "use-pnpm", "Use npm")
    _run(client, seed_proposal(op="update"))
    r = client.post(api(f"/proposals/{'p' * 32}/accept"), json={"scope": "user"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "proposal_invalid"


def test_move_a_note_to_the_user_and_back(client, ws):
    settings = get_settings()
    knowledge_service.write_note(settings, WS, "tone", "Short answers")
    r = client.post(api("/learning/move"), json={"kind": "note", "name": "tone", "scope": "workspace", "to_scope": "user"})
    assert r.status_code == 200 and r.json()["data"]["op"] == "move" and r.json()["data"]["proposal_id"] is None
    assert knowledge_service.read_note(settings, ws, "tone", "user") == "Short answers" and knowledge_service.list_notes(settings, WS) == []
    budget = client.get(api("/learning/budget")).json()["data"]
    assert budget["user"]["notes"]["count"] == {"used": 1, "limit": 40} and budget["workspace"]["notes"]["count"]["used"] == 0
    # Changing only how it loads is a move too.
    r = client.post(api("/learning/move"), json={"kind": "note", "name": "tone", "scope": "user", "to_scope": "user", "load": "after_failure"})
    assert r.status_code == 200 and knowledge_service.note_load(settings, ws, "tone", "user") == "after_failure"
    same = client.post(api("/learning/move"), json={"kind": "note", "name": "tone", "scope": "user", "to_scope": "user", "load": "after_failure"})
    assert same.status_code == 422
    missing = client.post(api("/learning/move"), json={"kind": "note", "name": "nope", "scope": "workspace", "to_scope": "user"})
    assert missing.status_code == 404
    knowledge_service.write_note(settings, WS, "tone", "Other")
    clash = client.post(api("/learning/move"), json={"kind": "note", "name": "tone", "scope": "user", "to_scope": "workspace"})
    assert clash.status_code == 409 and clash.json()["error"]["code"] == "name_exists"
    assert len(client.get(api("/ledger")).json()["data"]["entries"]) == 2


def test_user_notes_are_only_the_callers(client, ws):
    knowledge_service.write_note(get_settings(), ws, "tone", "Short answers", "user")
    assert [n["name"] for n in client.get("/api/user/notes").json()["data"]] == ["tone"]
    assert client.delete("/api/user/notes/tone").json()["data"] == {"deleted": True}
    assert client.delete("/api/user/notes/tone").status_code == 404
    assert client.delete("/api/user/skills/..").status_code == 404


def test_retry_reason_is_the_chats_last_turn(client, ws):
    from apps.chat.repositories import signals

    async def turn(db, n, status):
        await chats.add_turn(db, {"id": str(n) * 32, "agent_id": WS, "chat_id": CHAT, "prompt": "p", "started_at": NOW})
        await chats.end_turn(db, str(n) * 32, status, None, False, NOW)

    async def check_it(db):
        await chats.seen(db, WS, CHAT, "t", NOW)
        assert await signals.retry_reason(db, WS, CHAT) is None
        await turn(db, 1, "failed")
        assert await signals.retry_reason(db, WS, CHAT) == "failed"
        await turn(db, 2, "done")
        assert await signals.retry_reason(db, WS, CHAT) is None
        await turn(db, 3, "stopped")
        assert await signals.retry_reason(db, WS, CHAT) == "stopped"
        assert await signals.retry_reason(db, WS, "d" * 32) is None

    _run(client, check_it)
