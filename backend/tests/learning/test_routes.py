import asyncio
from datetime import UTC, datetime

import pytest

from apps.chat.repositories import chats
from apps.chat.services import turn_service
from apps.learning.repositories import learning
from apps.learning.services import proposals
from tests.helpers.accounts import _run, add_key, own, sign_in_as
from tests.helpers.turns import busy

WS = "0123456789abcdef" * 2
CHAT = "c" * 32
NOW = datetime(2026, 12, 1, tzinfo=UTC)


@pytest.fixture
def notes(monkeypatch):
    """The workspace's notes, read by accept and the detail route instead of the sandbox."""
    found: dict[str, str] = {}

    async def read(settings, agent_id, user_id=""):
        return proposals.Learned(None, dict(found), {})

    monkeypatch.setattr(proposals, "read_learned", read)
    return found


@pytest.fixture
def ws(client, user, notes):
    own(client, user, WS)

    async def seed(db):
        await chats.seen(db, WS, CHAT, "t", NOW)
        await chats.add_turn(db, {"id": "1" * 32, "agent_id": WS, "chat_id": CHAT, "prompt": "p", "started_at": NOW})
        await chats.end_turn(db, "1" * 32, "done", None, False, NOW)
        review = await learning.review_now(db, WS, CHAT, NOW)
        await learning.add_proposals(db, [{
            "id": "p" * 32, "review_id": review["id"], "agent_id": WS, "chat_id": CHAT, "op": "add", "kind": "note", "target": "use-pnpm",
            "sources": [], "content": {"text": "Use pnpm"}, "base": {"note:use-pnpm": None}, "problem": "p", "expected": "e",
            "trigger": "correction", "quote": "use pnpm here", "checked_against": [], "scope": "workspace", "tainted": False,
            "status": "open", "created_at": NOW,
        }])
        await learning.update_review(db, review["id"], status="done")

    _run(client, seed)
    return WS


def api(path):
    return f"/api/agents/{WS}{path}"


def test_accept_writes_the_note_and_records_it_once(client, ws):
    assert [p["id"] for p in client.get(api("/proposals")).json()["data"]["proposals"]] == ["p" * 32]
    detail = client.get(api(f"/proposals/{'p' * 32}")).json()["data"]
    assert detail["current"] is None and detail["stale"] is False
    r = client.post(api(f"/proposals/{'p' * 32}/accept"), json={})
    assert r.status_code == 200 and r.json()["data"]["accepted_by"] == "user" and r.json()["data"]["before"] == {"use-pnpm": None}
    again = client.post(api(f"/proposals/{'p' * 32}/accept"), json={})
    assert again.status_code == 409 and again.json()["error"]["code"] == "proposal_decided"
    assert len(client.get(api("/ledger")).json()["data"]["entries"]) == 1


def test_accept_with_edited_content(client, ws):
    r = client.post(api(f"/proposals/{'p' * 32}/accept"), json={"content": {"text": "Use pnpm, never npm"}})
    assert r.status_code == 200
    bad = client.post(api(f"/proposals/{'p' * 32}/accept"), json={"content": {"text": ""}})
    assert bad.status_code == 409


def test_a_stale_proposal_is_refused(client, ws, notes):
    notes["use-pnpm"] = "written meanwhile"
    r = client.post(api(f"/proposals/{'p' * 32}/accept"), json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "proposal_stale"
    assert client.get(api(f"/proposals/{'p' * 32}")).json()["data"]["stale"] is True


def test_reject_needs_a_reason_and_feeds_the_write_policy(client, ws):
    assert client.post(api(f"/proposals/{'p' * 32}/reject"), json={"reason": ""}).status_code == 422
    r = client.post(api(f"/proposals/{'p' * 32}/reject"), json={"reason": "Only for this week"})
    assert r.json()["data"]["status"] == "rejected"
    [entry] = client.get(api("/write-policy")).json()["data"]["entries"]
    assert entry["reason"] == "Only for this week"
    assert client.delete(api(f"/write-policy/{entry['id']}")).status_code == 200
    assert client.delete(api(f"/write-policy/{entry['id']}")).status_code == 404


def test_review_now(client, ws):
    r = client.post(api(f"/chats/{CHAT}/review"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "nothing_to_review"
    assert client.post(api(f"/chats/{'e' * 32}/review")).status_code == 404

    async def more(db):
        await chats.add_turn(db, {"id": "2" * 32, "agent_id": WS, "chat_id": CHAT, "prompt": "q", "started_at": NOW})
        await chats.end_turn(db, "2" * 32, "done", None, False, NOW)

    _run(client, more)
    r = client.post(api(f"/chats/{CHAT}/review"))
    assert r.status_code == 202 and r.json()["data"]["status"] == "due"
    assert len(client.get(api(f"/reviews?chat_id={CHAT}")).json()["data"]["reviews"]) == 2


def test_a_review_is_refused_while_a_reply_runs(client, ws):
    with busy(WS, CHAT):
        r = client.post(api(f"/chats/{CHAT}/review"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "chat_busy"


async def test_a_review_waits_for_an_ended_turn_to_be_stored(monkeypatch):
    with busy(WS, CHAT) as turn:
        turn.status = "done"
        waiting = asyncio.create_task(turn_service.stored(WS, CHAT))
        await asyncio.sleep(0.1)
        assert not waiting.done()
        turn_service._live.pop(turn.id)
        assert await waiting is True
    with busy(WS, CHAT) as turn:
        turn.status = "done"
        monkeypatch.setattr(turn_service, "STORED_WAIT_SECONDS", 0)
        assert await turn_service.stored(WS, CHAT) is False


def test_another_users_workspace_is_not_found(client, ws):
    sign_in_as(client, "eve")
    assert client.get(api("/proposals")).status_code == 404
    assert client.post(api(f"/proposals/{'p' * 32}/reject"), json={"reason": "x"}).status_code == 404


def test_the_reviewer_setting_takes_only_the_users_keys(client, ws, user):
    bad = client.patch(f"/api/agents/{WS}", json={"reviewer": {"credential_id": "nope", "model": "m"}})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "reviewer_invalid"
    key = add_key(client, user)
    r = client.patch(f"/api/agents/{WS}", json={"reviewer": {"credential_id": key, "model": "claude-haiku-5-5"}, "auto_accept_notes": True})
    assert r.json()["data"]["reviewer"] == {"credential_id": key, "model": "claude-haiku-5-5", "effort": "high"} and r.json()["data"]["auto_accept_notes"]
    cleared = client.patch(f"/api/agents/{WS}", json={"reviewer": None})
    assert cleared.json()["data"]["reviewer"] is None and cleared.json()["data"]["auto_accept_notes"]


def test_the_gate_setting_takes_only_the_users_keys_and_one_budget(client, ws, user):
    gate = {"credential_id": "nope", "model": "claude-haiku-5-5", "max_tokens": 50_000}
    bad = client.patch(f"/api/agents/{WS}", json={"gate": gate})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "gate_invalid"
    key = add_key(client, user)
    assert client.patch(f"/api/agents/{WS}", json={"gate": {**gate, "credential_id": key, "max_cost_usd": 1}}).status_code == 422
    unpriced = client.patch(f"/api/agents/{WS}", json={"gate": {"credential_id": key, "model": "no-such-model", "max_cost_usd": 1}})
    assert unpriced.status_code == 409 and unpriced.json()["error"]["code"] == "price_unknown"
    r = client.patch(f"/api/agents/{WS}", json={"gate": {**gate, "credential_id": key, "on_new_model": True}})
    assert r.json()["data"]["gate"] == {
        "credential_id": key, "model": "claude-haiku-5-5", "effort": "auto", "max_cost_usd": None, "max_tokens": 50_000, "mcp_confirmed": [], "on_new_model": True,
    }
    assert client.get(f"/api/agents/{WS}").json()["data"]["gate"]["max_tokens"] == 50_000
    assert client.patch(f"/api/agents/{WS}", json={"gate": None}).json()["data"]["gate"] is None
