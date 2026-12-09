"""The promotion gate: a learned skill, AGENTS.md rule or change in the user's own scope goes live
only when the workspace's saved checks pass at least as often with it as without it, and no check
that passed every trial without it fails with it. Accepting such a change starts a check run that
compares the two (trigger "gate"); the run loop calls `finish_ended`, which applies the change or
holds it with the reason. Workspace notes are not gated."""

import logging
from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.agents.models.agent import Agent
from apps.agents.repositories import agents
from apps.learning.models.check_runs import NewCheckRun
from apps.learning.repositories import check_runs as runs_repo
from apps.learning.repositories import checks as checks_repo
from apps.learning.repositories import learning
from apps.learning.services import check_runs, proposals, run_loop
from core.config import Settings
from core.errors import AppError

logger = logging.getLogger(__name__)


def gated(proposal: dict) -> bool:
    return proposal["kind"] in ("skill", "agents_md") or proposal["scope"] == "user"


async def ungated_reason(db: AsyncSession, agent_id: str, user_id: str, proposal: dict) -> str | None:
    """Why a gated change cannot be checked and goes live as it is, or None when its gate run starts."""
    agent = await agents.get(db, agent_id, user_id)
    if agent is None or agent.gate is None:
        return "This workspace has no gate setting."
    if proposal["kind"] == "note" and proposal["load"] == "after_failure":
        # Trials are first attempts, so a note shown only after a failure would never be seen.
        return "Checks cannot show a note that loads only after a failure."
    if await checks_repo.count(db, agent_id, "saved") == 0:
        return "This workspace has no saved checks."
    return None


async def start(settings: Settings, db: AsyncSession, agent_id: str, user_id: str, proposal: dict, accepted: dict, at: datetime) -> dict:
    """Starts the proposal's gate run with the workspace's gate setting and marks it gating, in one
    commit. `accepted` is what it was accepted with ({content, scope, load, by}), applied if it passes."""
    gate = (await agents.get(db, agent_id, user_id)).gate
    body = NewCheckRun(**gate.model_dump(exclude={"on_new_model"}))
    try:
        run = await check_runs.create(settings, db, agent_id, user_id, body, at, trigger="gate", proposal_id=proposal["id"], commit=False)
    except AppError as error:
        await db.rollback()
        if error.code == "credential_not_found":
            raise AppError(409, "gate_key_missing", "The key in this workspace's gate setting was deleted. Pick another key in the gate setting.") from None
        raise
    if not await learning.decide(db, agent_id, proposal["id"], "gating", None, from_=(proposal["status"],), gate={"run_id": run["id"], **accepted}):
        await db.rollback()
        raise AppError(409, "proposal_decided", "This proposal was already accepted or rejected.")
    await db.commit()
    run_loop.wake()
    return run


async def stop(db: AsyncSession, agent_id: str, run_id: str, at: datetime) -> None:
    """Stops a rejected proposal's gate run; one that has already ended is left as it is."""
    try:
        await check_runs.stop(db, agent_id, run_id, at)
    except AppError as error:
        if error.code not in ("run_ended", "check_run_not_found"):
            raise


def verdict(report: dict) -> tuple[bool, str | None]:
    """Whether the change passes its gate run's report (`with_` is the change, `without` the current
    state), and if not, why, naming the checks."""
    checks = report["checks"]
    unfinished = [c["title"] for c in checks if c["with_"]["pass_k"] is None or c["without"]["pass_k"] is None]
    if unfinished:
        return False, f"These checks did not finish every trial, so the change could not be judged: {', '.join(unfinished)}."
    broke = [c["title"] for c in checks if c["without"]["pass_k"] and not c["with_"]["pass_k"]]
    if broke:
        return False, f"With this change, {len(broke)} {'check' if len(broke) == 1 else 'checks'} that passed now {'fails' if len(broke) == 1 else 'fail'}: {', '.join(broke)}."
    with_, without = (sum(bool(c[arm]["pass_k"]) for c in checks) for arm in ("with_", "without"))
    if with_ < without:
        return False, f"With this change {with_} of {len(checks)} checks pass every trial, against {without} without it."
    return True, None


async def finish_ended(settings: Settings, sessions) -> None:
    """Settles every gating proposal whose run has ended. Called by the run loop on each tick, so a
    result is read even if the process stopped between the run ending and this."""
    async with sessions() as db:
        waiting = await learning.gating(db)
    for proposal in waiting:
        try:
            await _finish(settings, sessions, proposal)
        except Exception:
            logger.exception("Could not settle the gate of proposal %s", proposal["id"])


async def _finish(settings: Settings, sessions, proposal: dict) -> None:
    stored = proposal["gate"]
    now = datetime.now(UTC)
    async with sessions() as db:
        run = await runs_repo.run_by_id(db, stored["run_id"])
        if run is not None and run["status"] in runs_repo.ACTIVE:
            return
        if run is None:
            reason = "The gate run was deleted before its result was read. Accept the proposal again to run the checks again."
        elif run["status"] != "done":
            why = {"over_budget": "its budget ran out", "stopped": "it was stopped", "failed": run["error"] or "it failed"}.get(run["status"], run["status"])
            reason = f"The gate run ended before every check finished: {why}."
        else:
            report = check_runs.report(run, await runs_repo.trials_of(db, run["id"]))
            passed, reason = verdict(report)
            if passed:
                result = {"result": "passed", "reason": None, "run_id": run["id"], "with_share": report["with_"]["pass_k_share"], "without_share": report["without"]["pass_k_share"]}
                try:
                    prepared, final = await proposals._prepare(settings, proposal["agent_id"], run["user_id"], proposal, stored["content"], stored["scope"], stored["load"])
                    await proposals.apply_accepted(settings, db, proposal["agent_id"], run["user_id"], prepared, final, stored["by"], now, result)
                    return
                except AppError as error:
                    reason = f"The checks passed, but the change could not be applied: {error.message}"
        await learning.decide(db, proposal["agent_id"], proposal["id"], "held", now, from_=("gating", "held"), gate={**stored, "reason": reason})
        await db.commit()


async def on_model(settings: Settings, sessions, agent: Agent, user_id: str, credential_id: str, model: str, effort: str | None) -> None:
    """With `on_new_model` in the gate setting, the first turn on a model no check run of the
    workspace has used starts one run of every saved check on it, with the turn's key, model and
    effort and the gate's budget: a report of how the workspace does on it, nothing is applied.
    Runs while the turn goes on, so a failure only logs."""
    # shortcut: models are matched by id alone, so one id from two providers counts as one; compare the provider too if that confuses users.
    gate = agent.gate
    if gate is None or not gate.on_new_model:
        return
    try:
        body = NewCheckRun(**{**gate.model_dump(exclude={"on_new_model"}), "credential_id": credential_id, "model": model, "effort": effort or "auto"})
        async with sessions() as db:
            if await checks_repo.count(db, agent.id, "saved") == 0:
                return
            await check_runs.create(settings, db, agent.id, user_id, body, datetime.now(UTC), trigger="new_model")
    except (AppError, ValidationError) as error:
        logger.info("No new-model check run for workspace %s: %s", agent.id, getattr(error, "message", error))
    except Exception:
        logger.exception("Could not start a new-model check run for workspace %s", agent.id)
