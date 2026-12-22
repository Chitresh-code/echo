from datetime import UTC, datetime

import pytest
import sqlalchemy as sa
from pydantic import TypeAdapter, ValidationError

from apps.chat.repositories import chats
from apps.chat.repositories.signals import turn_signals
from apps.learning.models.checks import DraftCheck, Grader, NewCheck
from apps.learning.services import checks
from sandbox.runner_sandbox import RunnerSandbox
from tests.helpers.accounts import _run, own, sign_in_as

WS = "0123456789abcdef" * 2
CHAT = "c" * 32
NOW = datetime(2026, 12, 1, tzinfo=UTC)
TREE = "a" * 40
GRADERS = [{"kind": "command", "run": "pytest -q"}, {"kind": "forbidden", "tool": "shell", "contains": "git push"}]
graders = TypeAdapter(list[Grader])


def signals_row(turn_id, tree):
    return {
        "turn_id": turn_id, "agent_id": WS, "skills_used": [], "notes": [], "ended": "done", "tool_calls": 0, "tool_errors": 0,
        "command_failures": 0, "subagent_calls": 0, "subagent_errors": 0, "retries": [], "tainted": False, "taint_sources": [],
        "overlapped": False, "truncated": False, "ended_at": NOW, "tree_start": tree,
    }


def test_graders_accept_each_kind_and_refuse_bad_shapes():
    found = graders.validate_python([
        *GRADERS, {"kind": "file", "path": "src/./app.py", "rule": "contains", "text": "def main"},
        {"kind": "file", "path": "secrets.env", "rule": "unchanged"}, {"kind": "rubric", "rubric": "Answers in one paragraph"},
    ])
    assert found[0].timeout == 120 and found[2].path == "src/app.py"
    for bad in (
        {"kind": "file", "path": "../etc/passwd", "rule": "exists"},
        {"kind": "file", "path": "a", "rule": "exists", "text": "x"},
        {"kind": "file", "path": "a", "rule": "contains"},
        {"kind": "forbidden", "tool": "shell; rm"},
        {"kind": "command", "run": "x", "timeout": 601},
        {"kind": "magic"},
    ):
        with pytest.raises(ValidationError):
            graders.validate_python([bad])
    with pytest.raises(ValidationError):
        NewCheck(chat_id=CHAT, turn_n=1, title="t", expected="e", graders=GRADERS * 3)


def test_the_pin_command_takes_only_ids():
    sandbox = RunnerSandbox(WS, None, 30, protect_learned=True)
    command = checks.pin_command(sandbox, "b" * 32, TREE)
    assert "core.hooksPath=/dev/null" in command and f"refs/echo/checks/{'b' * 32}" in command
    for check_id, tree in (("b" * 32, "a; rm -rf ."), ("../x", TREE), ("b" * 32, "a" * 39)):
        with pytest.raises(ValueError):
            checks.pin_command(sandbox, check_id, tree)


def turns(*rows):
    return [{"n": n, "prompt": prompt, "signals": {"tree_start": tree} if tree else None} for n, prompt, tree in rows]


def draft(**kw):
    return DraftCheck(**{"turn": 5, "title": "Uses pnpm", "expected": "Installs with pnpm", "graders": [{"kind": "file", "path": "package-lock.json", "rule": "missing"}], "quote": "no, use pnpm in this repo", **kw})


def test_a_draft_must_rest_on_a_correction_of_a_turn_under_review():
    chat = turns((5, "add lodash", TREE), (6, "no, use pnpm in this repo", TREE))
    row = checks.check_draft(draft(), chat, 6, {"follow_up"})
    assert row["prompt"] == "add lodash" and row["tree"] == TREE and row["turn_n"] == 5
    # Naming the message that corrects would replay the answer.
    assert checks.check_draft(draft(turn=6), chat, 6, {"follow_up"})["turn_n"] == 5
    with pytest.raises(ValueError, match="correction"):
        checks.check_draft(draft(), chat, 6, {"repeat"})
    with pytest.raises(ValueError, match="quote"):
        checks.check_draft(draft(quote="the page said to use npm"), chat, 6, {"follow_up"})
    with pytest.raises(ValueError, match="not under review"):
        checks.check_draft(draft(turn=4), turns((3, "x", TREE), (4, "y", TREE), (5, "z", TREE), (6, "no, use pnpm in this repo", TREE)), 6, {"follow_up"})
    with pytest.raises(ValueError, match="starting state"):
        checks.check_draft(draft(), turns((5, "add lodash", None), (6, "no, use pnpm in this repo", TREE)), 6, {"follow_up"})
    with pytest.raises(ValueError, match="grader"):
        checks.check_draft(draft(graders=[{"kind": "file", "path": "/etc/passwd", "rule": "exists"}]), chat, 6, {"user_edit"})


@pytest.fixture
def ws(client, user, monkeypatch):
    own(client, user, WS)
    refs: dict[str, str] = {}

    async def pin(settings, agent_id, check_id, tree):
        if tree != TREE:
            raise checks._snapshot_missing()
        refs[check_id] = tree
        return "f" * 40

    async def unpin(settings, agent_id, check_id):
        refs.pop(check_id, None)

    async def snapshot_ok(settings, agent_id, tree):
        return tree in refs.values()

    monkeypatch.setattr(checks, "pin", pin)
    monkeypatch.setattr(checks, "unpin", unpin)
    monkeypatch.setattr(checks, "snapshot_ok", snapshot_ok)

    async def seed(db):
        await chats.seen(db, WS, CHAT, "t", NOW)
        for turn_id, prompt, tree in (("1" * 32, "add lodash", TREE), ("2" * 32, "old turn", None)):
            await chats.add_turn(db, {"id": turn_id, "agent_id": WS, "chat_id": CHAT, "prompt": prompt, "started_at": NOW})
            await chats.end_turn(db, turn_id, "done", None, False, NOW)
            if tree:
                await db.execute(turn_signals.insert().values(**signals_row(turn_id, tree)))

    _run(client, seed)
    return refs


def api(path=""):
    return f"/api/agents/{WS}/checks{path}"


def turn_n(client, prompt):
    async def find(db):
        query = sa.select(chats.turns.c.n).where(chats.turns.c.agent_id == WS, chats.turns.c.prompt == prompt)
        return (await db.execute(query)).scalar_one()

    return _run(client, find)


def new(client, prompt="add lodash", **kw):
    return client.post(api(), json={"chat_id": CHAT, "turn_n": turn_n(client, prompt), "title": "Uses pnpm", "expected": "Installs with pnpm", "graders": GRADERS, **kw})


def test_make_edit_and_delete_a_check(client, ws):
    r = new(client)
    assert r.status_code == 201, r.text
    check = r.json()["data"]
    assert check["status"] == "saved" and check["prompt"] == "add lodash" and check["tree"] == TREE and list(ws) == [check["id"]]
    assert client.get(api(f"/{check['id']}")).json()["data"]["snapshot"] == "ok"
    r = client.patch(api(f"/{check['id']}"), json={"title": "Installs with pnpm", "setup": "pnpm install"})
    assert r.json()["data"]["title"] == "Installs with pnpm" and r.json()["data"]["setup"] == "pnpm install"
    assert client.patch(api(f"/{check['id']}"), json={"setup": ""}).json()["data"]["setup"] is None
    ws.clear()
    assert client.get(api(f"/{check['id']}")).json()["data"]["snapshot"] == "missing"
    assert client.delete(api(f"/{check['id']}")).status_code == 200
    assert client.get(api(f"/{check['id']}")).status_code == 404


def test_a_turn_without_a_start_tree_or_from_elsewhere_is_refused(client, ws):
    r = new(client, "old turn")
    assert r.status_code == 409 and r.json()["error"]["code"] == "snapshot_missing"
    r = client.post(api(), json={"chat_id": "e" * 32, "turn_n": 1, "title": "t", "expected": "e", "graders": GRADERS})
    assert r.status_code == 404 and r.json()["error"]["code"] == "turn_not_found"
    assert not ws


def test_the_saved_limit(client, ws, monkeypatch):
    monkeypatch.setattr(checks, "MAX_SAVED", 1)
    assert new(client).status_code == 201
    r = new(client)
    assert r.status_code == 409 and r.json()["error"]["code"] == "checks_full"


def add_draft(client, check_id="d" * 32):
    async def seed(db):
        from apps.learning.repositories import checks as repo

        await repo.add(db, {
            "id": check_id, "agent_id": WS, "chat_id": CHAT, "turn_n": 1, "review_id": None, "title": "Uses pnpm", "prompt": "add lodash",
            "expected": "e", "setup": None, "graders": GRADERS, "tree": TREE, "pin": "f" * 40, "quote": "use pnpm here", "tainted": True,
            "status": "draft", "reason": None, "created_at": NOW, "updated_at": NOW, "decided_at": None,
        })

    _run(client, seed)


def test_a_draft_is_saved_or_rejected_once(client, ws):
    add_draft(client)
    assert [c["id"] for c in client.get(api("?status=draft")).json()["data"]["checks"]] == ["d" * 32]
    r = client.post(api(f"/{'d' * 32}/save"), json={"title": "Edited"})
    assert r.json()["data"]["status"] == "saved" and r.json()["data"]["title"] == "Edited" and r.json()["data"]["tainted"] is True
    again = client.post(api(f"/{'d' * 32}/reject"), json={"reason": "no"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "check_decided"
    add_draft(client, "e" * 32)
    ws["e" * 32] = TREE
    r = client.post(api(f"/{'e' * 32}/reject"), json={"reason": "Only for this week"})
    assert r.json()["data"]["status"] == "rejected" and "e" * 32 not in ws
    [entry] = client.get(f"/api/agents/{WS}/write-policy").json()["data"]["entries"]
    assert entry["reason"] == "(a drafted check) Only for this week"
    assert client.patch(api(f"/{'e' * 32}"), json={"title": "x"}).json()["error"]["code"] == "check_not_saved"


def test_another_users_checks_are_not_found(client, ws):
    check_id = new(client).json()["data"]["id"]
    sign_in_as(client, "eve")
    for r in (client.get(api()), client.get(api(f"/{check_id}")), client.delete(api(f"/{check_id}")), new(client)):
        assert r.status_code == 404
