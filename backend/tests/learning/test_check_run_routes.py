import asyncio

import pytest

from apps.learning.repositories import check_runs as repo
from apps.learning.repositories import checks as checks_repo
from apps.learning.services import checks, run_loop
from apps.mcp.repositories import mcp_servers
from tests.helpers.accounts import _run, add_key, own, sign_in_as
from tests.learning.conftest import T0

WS = "0123456789abcdef" * 2
MODEL = "claude-haiku-4-5"


def api(path=""):
    return f"/api/agents/{WS}/check-runs{path}"


def check_row(check_id, status="saved", tree="a" * 40):
    return {
        "id": check_id, "agent_id": WS, "chat_id": "c" * 32, "turn_n": 1, "review_id": None, "title": f"check {check_id[0]}", "prompt": "p", "expected": "e",
        "setup": None, "graders": [], "tree": tree, "pin": "refs/echo/checks/x", "quote": None, "tainted": False, "status": status, "reason": None,
        "created_at": T0, "updated_at": T0, "decided_at": T0,
    }


@pytest.fixture
def ws(client, user, monkeypatch):
    async def idle(*a):
        await asyncio.sleep(3600)

    # The background loop is tested on its own; here runs stay as the routes leave them.
    monkeypatch.setattr(run_loop, "_tick", idle)
    monkeypatch.setattr(run_loop, "wake", lambda: None)

    async def snapshot_ok(settings, agent_id, tree):
        return tree != "0" * 40

    monkeypatch.setattr(checks, "snapshot_ok", snapshot_ok)
    own(client, user, WS)

    async def seed(db):
        for row in (check_row("1" * 32), check_row("2" * 32), check_row("3" * 32, status="draft")):
            await checks_repo.add(db, row)

    _run(client, seed)
    return add_key(client, user)


def start(client, key, **kw):
    return client.post(api(), json={"credential_id": key, "model": MODEL, "max_cost_usd": 0.5, **kw})


def code(r):
    return r.status_code, r.json()["error"]["code"]


def test_a_run_has_three_trials_per_arm_and_check_interleaved_and_reports_incomplete(client, ws):
    r = start(client, ws)
    assert r.status_code == 201, r.text
    run = r.json()["data"]
    assert run["status"] == "queued" and run["max_cost_micros"] == 500_000
    detail = client.get(api(f"/{run['id']}")).json()["data"]
    first = detail["trials"][:6]
    assert len({t["check_id"] for t in first}) == 1
    assert [(t["arm"], t["n"]) for t in first] == [("with", 1), ("without", 1), ("with", 2), ("without", 2), ("with", 3), ("without", 3)]
    assert len(detail["trials"]) == 12 and {c["check_id"][0] for c in detail["checks"]} == {"1", "2"}
    assert detail["checks"][0]["with"]["pass_k"] is None and detail["with"]["incomplete"] == 2
    assert code(start(client, ws)) == (409, "run_in_progress")
    assert code(client.delete(api(f"/{run['id']}"))) == (409, "run_active")
    assert client.get(api()).json()["data"]["runs"][0]["id"] == run["id"]


def test_the_report_counts_pass_k_only_when_every_trial_ran(client, ws):
    run = start(client, ws, check_ids=["1" * 32]).json()["data"]

    async def finish(db):
        trials = await repo.trials_of(db, run["id"])
        for t in trials:
            failed = t["arm"] == "without" and t["n"] == 2
            await db.execute(repo.check_trials.update().where(repo.check_trials.c.id == t["id"]).values(
                status="failed" if failed else "passed", tokens={"inputTokens": 10}, cost_micros=5,
                grades=[{"kind": "command", "passed": not failed, "reason": "pytest failed" if failed else "ok", "judged": False}],
            ))

    _run(client, finish)
    detail = client.get(api(f"/{run['id']}")).json()["data"]
    [result] = detail["checks"]
    assert result["with"] == {"passed": 3, "of": 3, "pass_k": True, "tokens": 30, "cost_micros": 15, "failures": []}
    assert result["without"]["pass_k"] is False and result["without"]["failures"] == ["pytest failed"]
    assert detail["with"]["pass_k_share"] == 1.0 and detail["without"]["pass_k_share"] == 0.0


def test_stop_skips_the_rest_and_then_the_run_can_be_deleted(client, ws):
    run = start(client, ws).json()["data"]

    async def one_running(db):
        first = (await repo.trials_of(db, run["id"]))[0]
        await repo.claim(db, first["id"], "w" * 32, T0)

    _run(client, one_running)
    r = client.post(api(f"/{run['id']}/stop"))
    assert r.status_code == 200 and r.json()["data"]["status"] == "stopped"
    trials = client.get(api(f"/{run['id']}")).json()["data"]["trials"]
    assert {t["status"] for t in trials} == {"skipped"} and trials[0]["error"] == run_loop.STOPPED
    assert code(client.post(api(f"/{run['id']}/stop"))) == (409, "run_ended")
    assert client.delete(api(f"/{run['id']}")).status_code == 200
    assert client.get(api(f"/{run['id']}")).status_code == 404


def test_each_refusal(client, ws, user):
    assert code(start(client, ws, check_ids=["3" * 32])) == (409, "no_checks")
    assert code(start(client, ws, model="no-such-model")) == (409, "price_unknown")
    assert start(client, ws, model="no-such-model", max_cost_usd=None, max_tokens=50_000).status_code == 201
    client.post(api(f"/{client.get(api()).json()['data']['runs'][0]['id']}/stop"))
    assert start(client, ws, max_tokens=50_000).status_code == 422
    assert start(client, "f" * 32).status_code == 404

    async def broken_tree(db):
        await db.execute(checks_repo.checks.update().where(checks_repo.checks.c.id == "2" * 32).values(tree="0" * 40))

    _run(client, broken_tree)
    r = start(client, ws)
    assert code(r) == (409, "snapshot_missing") and "check 2" in r.json()["error"]["message"]

    async def server(db):
        row = await mcp_servers.add(db, user, name="mail", kind="remote", url="https://mail.example.com/mcp", auth="none", secret=b"", status="ok", tools=[], tools_hash="")
        await mcp_servers.set_for_agent(db, WS, [row["id"]])

    _run(client, server)
    r = start(client, ws, check_ids=["1" * 32])
    assert code(r) == (409, "mcp_not_confirmed") and "mail" in r.json()["error"]["message"]
    r = start(client, ws, check_ids=["1" * 32], mcp_confirmed=["mail"])
    assert r.status_code == 201 and r.json()["data"]["mcp_confirmed"] == ["mail"]


def test_another_users_runs_are_not_found(client, ws):
    run = start(client, ws).json()["data"]
    sign_in_as(client, "eve")
    assert client.get(api(f"/{run['id']}")).status_code == 404
    assert client.post(api(f"/{run['id']}/stop")).status_code == 404
    assert client.get(api()).status_code == 404
