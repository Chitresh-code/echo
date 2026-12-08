import asyncio
import dataclasses
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker

from apps.learning.repositories import check_runs as repo
from apps.learning.repositories import checks as checks_repo
from apps.learning.services import run_loop, trials
from apps.usage.repositories.usage import usage
from core.config import get_settings
from tests.learning.conftest import A, T0

RUN, CHECK = "r" * 32, "c" * 32


@pytest.fixture
async def env(db, monkeypatch):
    monkeypatch.setattr(run_loop, "_wake", asyncio.Event())
    monkeypatch.setattr(run_loop, "_live", {})
    monkeypatch.setattr(run_loop, "POLL_SECONDS", 0.01)

    async def with_key(settings, db, owner, credential_id):
        return SimpleNamespace(provider="nobody"), "key"

    monkeypatch.setattr(run_loop.credential_service, "with_key", with_key)
    await checks_repo.add(db, {
        "id": CHECK, "agent_id": A, "chat_id": "c" * 32, "turn_n": 1, "review_id": "v" * 32, "title": "t", "prompt": "p", "expected": "e", "setup": None,
        "graders": [], "tree": "f" * 40, "pin": "refs/echo/checks/x", "quote": "q", "tainted": False, "status": "saved", "reason": None,
        "created_at": T0, "updated_at": T0, "decided_at": T0,
    })
    await db.commit()
    return db, async_sessionmaker(db.bind, expire_on_commit=False), dataclasses.replace(get_settings(), check_run_concurrency=1)


async def start(db, trial_count=4, **run):
    await repo.add(db, {
        "id": RUN, "agent_id": A, "user_id": "u", "credential_id": "k", "model": "m", "effort": None, "status": "queued",
        "max_cost_micros": None, "max_tokens": None, "spent_cost_micros": None, "tokens": {}, "check_versions": {CHECK: T0.isoformat()},
        "mcp_confirmed": [], "error": None, "created_at": T0, "started_at": None, "ended_at": None, **run,
    }, [
        {"id": f"{seq:x}" * 32, "run_id": RUN, "check_id": CHECK, "title": "t", "arm": "with" if seq % 2 else "without", "n": (seq + 1) // 2, "seq": seq, "status": "pending"}
        for seq in range(1, trial_count + 1)
    ])
    await db.commit()


async def drain(sessions, settings):
    running: set = set()
    for _ in range(100):
        await run_loop._tick(sessions, settings, running)
        async with sessions() as db:
            if (await repo.run_by_id(db, RUN))["status"] not in repo.ACTIVE and not running:
                return await repo.run_by_id(db, RUN), await repo.trials_of(db, RUN)
    raise AssertionError("the run never ended")


def fake_trial(seen: list, tokens=100):
    async def run(settings, sessions, run_row, trial, check, credential, key, meter, cancel, mcp_changes):
        seen.append(trial["seq"])
        meter.add("m", {"inputTokens": tokens})
        if cancel.is_set():
            return {"status": "skipped", "error": run_loop.STOPPED}
        return {"status": "passed", "grades": [], "answer": "ok"}

    return run


async def test_trials_run_in_order_and_their_usage_is_recorded_as_check_run(env, monkeypatch):
    db, sessions, settings = env
    seen: list = []
    monkeypatch.setattr(trials, "run", fake_trial(seen))
    await start(db)
    run, rows = await drain(sessions, settings)
    assert seen == [1, 2, 3, 4] and [t["arm"] for t in rows] == ["with", "without", "with", "without"]
    assert run["status"] == "done" and run["tokens"]["inputTokens"] == 400 and all(t["status"] == "passed" for t in rows)
    kinds = (await db.execute(sa.select(usage.c.kind, usage.c.chat_id))).all()
    assert kinds == [("check_run", RUN)] * 4


async def test_the_budget_cuts_off_the_running_trial_and_skips_the_rest(env, monkeypatch):
    db, sessions, settings = env
    seen: list = []
    monkeypatch.setattr(trials, "run", fake_trial(seen))
    await start(db, trial_count=6, max_tokens=250)
    run, rows = await drain(sessions, settings)
    assert run["status"] == "over_budget" and seen == [1, 2, 3]
    assert [t["status"] for t in rows] == ["passed", "passed", "skipped", "skipped", "skipped", "skipped"]
    assert rows[2]["error"] == run_loop.CUT_OFF and rows[3]["error"] == run_loop.OVER_BUDGET
    assert run["tokens"]["inputTokens"] == 300


async def test_an_edited_check_skips_its_trials(env, monkeypatch):
    db, sessions, settings = env
    seen: list = []
    monkeypatch.setattr(trials, "run", fake_trial(seen))
    await start(db, check_versions={CHECK: "2026-11-30T00:00:00+00:00"})
    run, rows = await drain(sessions, settings)
    assert seen == [] and run["status"] == "done" and {t["status"] for t in rows} == {"skipped"} and "edited" in rows[0]["error"]


async def test_a_deleted_key_fails_the_run(env, monkeypatch):
    db, sessions, settings = env
    from core.errors import AppError

    async def gone(*a):
        raise AppError(404, "credential_not_found", "There is no key with this id.")

    monkeypatch.setattr(run_loop.credential_service, "with_key", gone)
    await start(db)
    run, rows = await drain(sessions, settings)
    assert run["status"] == "failed" and "deleted" in run["error"] and {t["status"] for t in rows} == {"error", "skipped"}


async def test_a_restart_errors_the_running_trial_deletes_its_copy_and_the_run_goes_on(env, monkeypatch):
    db, sessions, settings = env
    deleted: list = []

    async def delete_copy(socket, workspace):
        deleted.append(workspace)

    monkeypatch.setattr(run_loop, "delete_copy", delete_copy)
    seen: list = []
    monkeypatch.setattr(trials, "run", fake_trial(seen))
    await start(db, status="running")
    first = (await repo.trials_of(db, RUN))[0]
    await repo.claim(db, first["id"], "w" * 32, T0)
    await db.commit()
    await run_loop.sweep(settings, sessions)
    assert deleted == ["w" * 32]
    run, rows = await drain(sessions, settings)
    assert seen == [2, 3, 4] and rows[0]["status"] == "error" and "restart" in rows[0]["error"] and rows[0]["workspace_id"] is None
    assert run["status"] == "done"


@pytest.mark.parametrize("outcome", ["passed", "trial_error", "crash"])
async def test_a_trials_copy_is_deleted_on_every_path(env, monkeypatch, outcome):
    db, sessions, settings = env
    deleted: list = []

    async def delete_copy(socket, workspace):
        deleted.append(workspace)

    async def body(*a):
        if outcome == "trial_error":
            raise trials.TrialError("The setup command exited with 1: no")
        if outcome == "crash":
            raise RuntimeError("boom")
        return {"status": "passed", "grades": [], "answer": ""}

    monkeypatch.setattr(trials, "delete_copy", delete_copy)
    monkeypatch.setattr(trials, "_run", body)
    await start(db, trial_count=1)
    trial = (await repo.trials_of(db, RUN))[0]
    await repo.claim(db, trial["id"], "w" * 32, T0)
    await db.commit()
    result = await trials.run(settings, sessions, {}, {**trial, "workspace_id": "w" * 32}, {}, None, "", None, None, None)
    assert deleted == ["w" * 32] and (await repo.trials_of(db, RUN))[0]["workspace_id"] is None
    assert result["status"] == {"passed": "passed", "trial_error": "error", "crash": "error"}[outcome]
    if outcome == "crash":
        assert "boom" not in result["error"]
