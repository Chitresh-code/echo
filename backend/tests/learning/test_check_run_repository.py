from apps.learning.repositories import check_runs as repo
from tests.learning.conftest import A, T0

RUN = "r" * 32


def run_row(**kw):
    return {
        "id": RUN, "agent_id": A, "user_id": "u", "credential_id": "k", "model": "m", "effort": None, "status": "queued",
        "max_cost_micros": 200_000, "max_tokens": None, "spent_cost_micros": 0, "tokens": {}, "check_versions": {},
        "mcp_confirmed": [], "error": None, "created_at": T0, "started_at": None, "ended_at": None, **kw,
    }


def trial(n, seq):
    return {"id": f"{seq}" * 32, "run_id": RUN, "check_id": "c" * 32, "title": "t", "arm": "with" if seq % 2 else "without", "n": n, "seq": seq, "status": "pending"}


async def test_a_trial_is_claimed_once_and_a_restart_requeues_its_run(db):
    await repo.add(db, run_row(), [trial(1, 1), trial(1, 2)])
    first = await repo.next_pending(db, set())
    assert first["seq"] == 1 and await repo.next_pending(db, {RUN}) is None
    assert await repo.claim(db, first["id"], "w" * 32, T0)
    assert not await repo.claim(db, first["id"], "x" * 32, T0)
    await repo.update_run(db, RUN, status="running")
    assert await repo.interrupt(db, T0) == ["w" * 32]
    [one, two] = await repo.trials_of(db, RUN)
    assert one["status"] == "error" and "restart" in one["error"] and two["status"] == "pending"
    assert (await repo.run_by_id(db, RUN))["status"] == "queued"
    assert not await repo.delete(db, A, RUN)
