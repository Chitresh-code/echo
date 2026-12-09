"""The promotion gate: which accepts apply at once, which start a gate run, and how a run's end
settles the proposal."""

import asyncio
from datetime import UTC, datetime

import pytest

from apps.chat.repositories import chats
from apps.credentials.repositories import credentials
from apps.learning.repositories import check_runs as runs_repo
from apps.learning.repositories import checks as checks_repo
from apps.learning.repositories import learning
from apps.learning.services import checks, gate, proposals, run_loop
from tests.helpers.accounts import _run, add_key, own
from tests.learning.test_check_run_routes import check_row

WS = "0123456789abcdef" * 2
CHAT = "c" * 32
NOW = datetime(2026, 12, 1, tzinfo=UTC)
MODEL = "claude-haiku-4-5"
P = "p" * 32
REVIEW: list[str] = []


def api(path):
    return f"/api/agents/{WS}{path}"


def proposal_row(pid=P, kind="skill", scope="workspace", load="always", op="add", target="deploy"):
    content = {"text": "Use pnpm"} if kind in ("note", "agents_md") else {"files": {"SKILL.md": "---\nname: deploy\ndescription: d\n---\nsteps"}}
    return {
        "id": pid, "review_id": REVIEW[-1], "agent_id": WS, "chat_id": CHAT, "op": op, "kind": kind, "target": target, "sources": [], "content": content,
        "base": {f"{kind}:{target}" if scope == "workspace" else f"{kind}:{target}:user": None}, "problem": "p", "expected": "e", "trigger": "correction",
        "quote": "use pnpm here", "checked_against": [], "scope": scope, "load": load, "tainted": False, "status": "open", "created_at": NOW,
    }


@pytest.fixture
def applied(monkeypatch):
    """What accept would write, recorded instead of touching the sandbox."""
    found: list[tuple] = []

    async def read(settings, agent_id, user_id=""):
        return proposals.Learned(None, {}, {})

    async def apply(settings, agent_id, user_id, proposal, content, ledger_id):
        found.append((proposal["id"], proposal["kind"], proposal["scope"], content))
        return None, None, None

    monkeypatch.setattr(proposals, "read_learned", read)
    monkeypatch.setattr(proposals, "apply", apply)
    monkeypatch.setattr(proposals, "edited", lambda proposal, content, now: content)
    return found


@pytest.fixture
def ws(client, user, applied, monkeypatch):
    async def idle(*a):
        await asyncio.sleep(3600)

    monkeypatch.setattr(run_loop, "_tick", idle)
    monkeypatch.setattr(run_loop, "wake", lambda: None)

    async def snapshot_ok(settings, agent_id, tree):
        return True

    monkeypatch.setattr(checks, "snapshot_ok", snapshot_ok)
    own(client, user, WS)

    async def seed(db):
        await chats.seen(db, WS, CHAT, "t", NOW)
        await chats.add_turn(db, {"id": "1" * 32, "agent_id": WS, "chat_id": CHAT, "prompt": "p", "started_at": NOW})
        await chats.end_turn(db, "1" * 32, "done", None, False, NOW)
        review = await learning.review_now(db, WS, CHAT, NOW)
        REVIEW.append(review["id"])
        await learning.add_proposals(db, [
            proposal_row(), proposal_row("n" * 32, kind="note", target="use-pnpm"),
            proposal_row("u" * 32, kind="note", scope="user", load="after_failure", target="retry-tip"),
        ])

    _run(client, seed)
    return add_key(client, user)


def add_check(client):
    async def seed(db):
        await checks_repo.add(db, check_row("1" * 32))

    _run(client, seed)


def set_gate(client, key, **kw):
    r = client.patch(f"/api/agents/{WS}", json={"gate": {"credential_id": key, "model": MODEL, "max_cost_usd": 0.5, **kw}})
    assert r.status_code == 200, r.text


def accept(client, pid=P, **body):
    return client.post(api(f"/proposals/{pid}/accept"), json=body)


def code(r):
    return r.status_code, r.json()["error"]["code"]


def test_a_workspace_note_is_not_gated(client, ws, applied):
    set_gate(client, ws)
    add_check(client)
    r = accept(client, "n" * 32)
    assert r.status_code == 200 and r.json()["data"]["gate"] is None and applied


def test_a_skill_without_a_gate_setting_or_checks_goes_live_ungated(client, ws, applied):
    r = accept(client)
    assert r.status_code == 200 and r.json()["data"]["gate"] == {"result": "ungated", "reason": "This workspace has no gate setting."}
    set_gate(client, ws)

    async def seed(db):
        await learning.add_proposals(db, [proposal_row("q" * 32, target="other")])

    _run(client, seed)
    r = accept(client, "q" * 32)
    assert r.json()["data"]["gate"]["reason"] == "This workspace has no saved checks." and len(applied) == 2


def test_a_user_note_that_loads_after_a_failure_is_ungated(client, ws):
    set_gate(client, ws)
    add_check(client)
    r = accept(client, "u" * 32)
    assert r.json()["data"]["gate"] == {"result": "ungated", "reason": "Checks cannot show a note that loads only after a failure."}


def test_an_override_needs_a_held_proposal(client, ws):
    assert code(accept(client, override_reason="I know")) == (422, "proposal_invalid")


def test_a_gated_accept_starts_a_gate_run_that_queues_behind_a_manual_one(client, ws, applied):
    add_check(client)
    manual = client.post(f"/api/agents/{WS}/check-runs", json={"credential_id": ws, "model": MODEL, "max_cost_usd": 0.5})
    assert manual.status_code == 201
    set_gate(client, ws)
    r = accept(client, content={"files": {"SKILL.md": "edited"}})
    assert r.status_code == 202, r.text
    proposal = r.json()["data"]
    assert proposal["status"] == "gating" and not applied
    run = client.get(f"/api/agents/{WS}/check-runs/{proposal['gate']['run_id']}").json()["data"]
    assert run["trigger"] == "gate" and run["proposal_id"] == P and len(run["trials"]) == 6
    stored = _run(client, lambda db: learning.proposal(db, WS, P))["gate"]
    assert stored["content"] == {"files": {"SKILL.md": "edited"}} and stored["by"] == "user"
    assert code(accept(client)) == (409, "proposal_gating")
    assert code(client.post(f"/api/agents/{WS}/check-runs", json={"credential_id": ws, "model": MODEL, "max_cost_usd": 0.5})) == (409, "run_in_progress")


def test_rejecting_a_gating_proposal_stops_its_run(client, ws):
    add_check(client)
    set_gate(client, ws)
    run_id = accept(client).json()["data"]["gate"]["run_id"]
    r = client.post(api(f"/proposals/{P}/reject"), json={"reason": "not needed"})
    assert r.json()["data"]["status"] == "rejected"
    assert client.get(f"/api/agents/{WS}/check-runs/{run_id}").json()["data"]["status"] == "stopped"


def test_a_deleted_gate_key_is_named(client, ws, user):
    add_check(client)
    set_gate(client, ws)
    _run(client, lambda db: credentials.delete(db, ws, user))
    assert code(accept(client)) == (409, "gate_key_missing")
    assert _run(client, lambda db: learning.proposal(db, WS, P))["status"] == "open"


# Finishing a gate run


def arm(passed):
    return {"pass_k": passed}


def report(*rows):
    return {"checks": [{"title": t, "with_": arm(w), "without": arm(wo)} for t, w, wo in rows]}


def test_verdict():
    assert gate.verdict(report(("a", True, True), ("b", False, False))) == (True, None)
    assert gate.verdict(report(("a", True, False))) == (True, None)
    assert gate.verdict(report(("a", None, True)))[0] is False
    passed, reason = gate.verdict(report(("a", False, True), ("b", True, False)))
    assert not passed and reason == "With this change, 1 check that passed now fails: a."
    assert gate.verdict(report(("a", False, False), ("b", False, False))) == (True, None)


def finish_run(client, run_id, with_passes=True, status="done"):
    async def work(db):
        for t in await runs_repo.trials_of(db, run_id):
            ok = with_passes if t["arm"] == "with" else True
            values = {"status": "passed" if ok else "failed", "grades": [], "ended_at": NOW}
            await db.execute(runs_repo.check_trials.update().where(runs_repo.check_trials.c.id == t["id"]).values(**values))
        await runs_repo.update_run(db, run_id, status=status, ended_at=NOW)

    _run(client, work)


def settle(client):
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from core.config import get_settings

    sessions = async_sessionmaker(client.app.state.db_engine, expire_on_commit=False)
    client.portal.call(gate.finish_ended, get_settings(), sessions)


def test_a_passing_gate_applies_the_change_it_was_accepted_with(client, ws, applied):
    add_check(client)
    set_gate(client, ws)
    run_id = accept(client, content={"files": {"SKILL.md": "edited"}}).json()["data"]["gate"]["run_id"]
    settle(client)
    assert not applied
    finish_run(client, run_id)
    settle(client)
    assert applied == [(P, "skill", "workspace", {"files": {"SKILL.md": "edited"}})]
    entry = client.get(api("/ledger")).json()["data"]["entries"][0]
    assert entry["gate"] == {"result": "passed", "reason": None, "run_id": run_id, "with_share": 1.0, "without_share": 1.0}
    assert client.get(api(f"/proposals/{P}")).json()["data"]["status"] == "accepted"


def test_a_failing_gate_holds_and_an_override_or_a_new_accept_follows(client, ws, applied):
    add_check(client)
    set_gate(client, ws)
    run_id = accept(client).json()["data"]["gate"]["run_id"]
    finish_run(client, run_id, with_passes=False)
    settle(client)
    held = client.get(api(f"/proposals/{P}")).json()["data"]
    assert held["status"] == "held" and held["gate"] == {"run_id": run_id, "reason": "With this change, 1 check that passed now fails: check 1."}
    assert [p["id"] for p in client.get(api("/proposals?status=held")).json()["data"]["proposals"]] == [P]
    again = accept(client)
    assert again.status_code == 202 and again.json()["data"]["gate"]["run_id"] != run_id
    finish_run(client, again.json()["data"]["gate"]["run_id"], with_passes=False)
    settle(client)
    r = accept(client, override_reason="The check is flaky")
    assert r.status_code == 200 and r.json()["data"]["gate"]["result"] == "overridden" and r.json()["data"]["gate"]["reason"] == "The check is flaky"
    assert len(applied) == 1


def test_a_gate_run_that_ends_early_or_meets_a_changed_item_holds(client, ws, applied, monkeypatch):
    add_check(client)
    set_gate(client, ws)
    run_id = accept(client).json()["data"]["gate"]["run_id"]
    finish_run(client, run_id, status="over_budget")
    settle(client)
    assert client.get(api(f"/proposals/{P}")).json()["data"]["gate"]["reason"] == "The gate run ended before every check finished: its budget ran out."
    run_id = accept(client).json()["data"]["gate"]["run_id"]
    finish_run(client, run_id)
    monkeypatch.setattr(proposals, "stale", lambda proposal, now: True)
    settle(client)
    reason = client.get(api(f"/proposals/{P}")).json()["data"]["gate"]["reason"]
    assert reason.startswith("The checks passed, but the change could not be applied: What this proposal changes was edited") and not applied


def on_model(client, user, key, *models):
    """Runs the new-model trigger once per model, all at once, as turns starting together would."""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from apps.agents.repositories import agents as agents_repo
    from core.config import get_settings

    sessions = async_sessionmaker(client.app.state.db_engine, expire_on_commit=False)
    agent = _run(client, lambda db: agents_repo.get(db, WS, user))

    async def go():
        await asyncio.gather(*(gate.on_model(get_settings(), sessions, agent, user, key, m, None) for m in models))

    client.portal.call(go)
    return _run(client, lambda db: runs_repo.list_for(db, WS, 50))


def test_the_first_turn_on_a_new_model_starts_one_report_run(client, user, ws):
    add_check(client)
    set_gate(client, ws, on_new_model=True)
    runs = on_model(client, user, ws, "claude-sonnet-4-5", "claude-sonnet-4-5")
    assert [(r["trigger"], r["model"], r["status"], r["proposal_id"]) for r in runs] == [("new_model", "claude-sonnet-4-5", "queued", None)]
    assert len(on_model(client, user, ws, "claude-sonnet-4-5")) == 1


def test_no_new_model_run_when_off_or_without_checks(client, user, ws):
    set_gate(client, ws, on_new_model=True)
    assert on_model(client, user, ws, "claude-sonnet-4-5") == []
    add_check(client)
    set_gate(client, ws, on_new_model=False)
    assert on_model(client, user, ws, "claude-sonnet-4-5") == []


def test_an_unpriced_new_model_with_a_dollar_budget_is_stored_failed(client, user, ws):
    add_check(client)
    set_gate(client, ws, on_new_model=True)
    runs = on_model(client, user, ws, "made-up-model")
    assert runs[0]["status"] == "failed" and "no price for made-up-model" in runs[0]["error"]
    assert _run(client, lambda db: runs_repo.trials_of(db, runs[0]["id"])) == []
    assert len(on_model(client, user, ws, "made-up-model")) == 1
