"""Starting, stopping and reporting check runs. The trials themselves run in `run_loop`."""

import asyncio
import uuid
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from apps.credentials.services import credential_service, providers
from apps.learning.models.check_runs import NewCheckRun
from apps.learning.repositories import check_runs as repo
from apps.learning.repositories import checks as checks_repo
from apps.learning.services import checks, run_loop
from apps.mcp.repositories import mcp_servers
from apps.usage.services import pricing
from core.config import Settings
from core.db import as_utc
from core.errors import AppError

TRIALS = 3
ARMS = ("with", "without")
# Runs kept per workspace; older finished ones are deleted when a new one starts.
KEEP = 50
FAILURES_MAX = 10
# One run per workspace: the check and the insert are one step for this process.
# shortcut: two api processes could each start a run for the same workspace, add a unique index on active runs if Echo runs more than one api.
_starting = asyncio.Lock()


def not_found() -> AppError:
    return AppError(404, "check_run_not_found", "This workspace has no check run with this id.")


async def create(
    settings: Settings, db: AsyncSession, agent_id: str, user_id: str, body: NewCheckRun, at: datetime,
    trigger: str = "manual", proposal_id: str | None = None, commit: bool = True,
) -> dict | None:
    """Stores a run and its trials and wakes the loop. `trigger` gate and new_model are automatic
    runs: they queue behind an active run instead of being refused, and MCP servers the body does
    not name are left out of their trials, since nobody is there to confirm them. A new_model run is
    not made (None) when the workspace already has a run on that model. Without `commit` the caller
    commits, so the run is stored in one step with its own change."""
    credential, key = await credential_service.with_key(settings, db, user_id, body.credential_id)
    # Refuses an effort the model does not take now, not in every trial later.
    providers.build_model(credential.provider, key, credential.base_url, body.model, body.effort)
    max_cost, unpriced = None, None
    if body.max_cost_usd is not None:
        if pricing.price_of(credential.provider, body.model) is None:
            if trigger != "new_model":
                raise AppError(409, "price_unknown", f"Echo has no price for {body.model}, so a budget in dollars cannot be kept. Give max_tokens instead.")
            # Nobody is there to read an error, so the run is stored failed with the reason instead.
            unpriced = f"Echo has no price for {body.model}, so the gate's dollar budget cannot be kept. Give the gate setting a token budget."
        else:
            max_cost = round(body.max_cost_usd * 1_000_000)
    saved = await checks_repo.list_for(db, agent_id, "saved", checks.MAX_SAVED)
    if body.check_ids is not None:
        saved = [c for c in saved if c["id"] in set(body.check_ids)]
    if not saved:
        raise AppError(409, "no_checks", "There are no saved checks to run. Save a check first, or choose saved ones.")
    missing = [c["title"] for c in saved if not await checks.snapshot_ok(settings, agent_id, c["tree"])]
    if missing:
        raise AppError(409, "snapshot_missing", f"The starting state of these checks is no longer in the workspace's git: {', '.join(missing)}. Delete them or leave them out.")
    servers = sorted(row["name"] for row in await mcp_servers.for_agent(db, agent_id, user_id))
    if trigger != "manual":
        servers = [s for s in servers if s in body.mcp_confirmed]
    elif unconfirmed := [s for s in servers if s not in body.mcp_confirmed]:
        raise AppError(
            409, "mcp_not_confirmed",
            f"Trials run unattended and may call this workspace's MCP servers 6 times per check: {', '.join(unconfirmed)}. Name them in mcp_confirmed to go ahead.",
        )
    run = {
        "id": uuid.uuid4().hex, "agent_id": agent_id, "user_id": user_id, "credential_id": body.credential_id, "model": body.model, "effort": body.effort,
        "status": "queued", "max_cost_micros": max_cost, "max_tokens": body.max_tokens, "spent_cost_micros": None, "tokens": {},
        "check_versions": {c["id"]: as_utc(c["updated_at"]).isoformat() for c in saved}, "mcp_confirmed": servers, "error": None,
        "created_at": at, "started_at": None, "ended_at": None, "trigger": trigger, "proposal_id": proposal_id,
    }
    if unpriced:
        run |= {"status": "failed", "error": unpriced, "ended_at": at}
    # Arms alternate, so a run cut short by its budget still has both arms of the checks it reached.
    trials = [] if unpriced else [
        {"id": uuid.uuid4().hex, "run_id": run["id"], "check_id": c["id"], "title": c["title"], "arm": arm, "n": n, "status": "pending"}
        for c in saved for n in range(1, TRIALS + 1) for arm in ARMS
    ]
    for seq, trial in enumerate(trials, 1):
        trial["seq"] = seq
    async with _starting:
        if trigger == "manual" and await repo.active(db, agent_id):
            raise AppError(409, "run_in_progress", "This workspace already has a check run going. Wait for it to end or stop it.")
        if trigger == "new_model" and await repo.has_model(db, agent_id, body.model):
            return None
        await repo.prune(db, agent_id, KEEP - 1)
        await repo.add(db, run, trials)
        if not commit:
            return run
        await db.commit()
    run_loop.wake()
    return run


async def get(db: AsyncSession, agent_id: str, run_id: str) -> dict:
    run = await repo.get(db, agent_id, run_id)
    if run is None:
        raise not_found()
    return run


async def stop(db: AsyncSession, agent_id: str, run_id: str, at: datetime) -> dict:
    await get(db, agent_id, run_id)
    if not await repo.update_run(db, run_id, status="stopped", ended_at=at):
        raise AppError(409, "run_ended", "This check run has already ended.")
    await repo.skip_pending(db, run_id, "The run was stopped before this trial started.", at)
    # Their copies are deleted by the trials themselves as they end, or at the next start.
    await repo.stop_running(db, run_id, run_loop.STOPPED, at)
    await run_loop.settle(db, run_id, at)
    await db.commit()
    run_loop.stop(run_id)
    return await get(db, agent_id, run_id)


async def delete(db: AsyncSession, agent_id: str, run_id: str) -> None:
    await get(db, agent_id, run_id)
    if not await repo.delete(db, agent_id, run_id):
        raise AppError(409, "run_active", "A check run cannot be deleted while it runs. Stop it first.")
    await db.commit()


def _arm(trials: list[dict]) -> dict:
    costs = [t["cost_micros"] for t in trials if t["cost_micros"] is not None]
    failures: list[str] = []
    for t in trials:
        reasons = [t["error"]] if t["status"] in ("error", "skipped") else [g["reason"] for g in t["grades"] or [] if not g["passed"]]
        failures += [r for r in reasons if r and r not in failures]
    statuses = {t["status"] for t in trials}
    return {
        "passed": sum(t["status"] == "passed" for t in trials), "of": len(trials),
        "pass_k": (statuses == {"passed"}) if statuses <= {"passed", "failed"} else None,
        "tokens": sum(sum((t["tokens"] or {}).values()) for t in trials), "cost_micros": sum(costs) if costs else None,
        "failures": failures[:FAILURES_MAX],
    }


def report(run: dict, trials: list[dict]) -> dict:
    """Per check and arm: trials passed, pass^3 and why trials failed; per arm: the share of checks passing, and what the arm cost."""
    by_check: dict[str, list[dict]] = {}
    for t in trials:
        by_check.setdefault(t["check_id"], []).append(t)
    results = [
        {"check_id": check_id, "title": ts[0]["title"], **{("with_" if arm == "with" else arm): _arm([t for t in ts if t["arm"] == arm]) for arm in ARMS}}
        for check_id, ts in by_check.items()
    ]
    totals = {}
    for key in ("with_", "without"):
        arms = [r[key] for r in results]
        costs = [a["cost_micros"] for a in arms if a["cost_micros"] is not None]
        totals[key] = {
            "pass_k_share": sum(a["pass_k"] is True for a in arms) / len(arms) if arms else 0.0,
            "incomplete": sum(a["pass_k"] is None for a in arms),
            "tokens": sum(a["tokens"] for a in arms), "cost_micros": sum(costs) if costs else None,
        }
    return {**run, "checks": results, **totals, "trials": trials}
