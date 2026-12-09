"""Runs check runs' trials in the api process, so a run goes on with the page closed. Runs and
trials are stored: after a restart the trials that were running become errors (their agent was
cut off part way), their copies are deleted, and the rest of each run continues.

Limits are enforced here: at most `check_run_concurrency` trials at once in this process, counted
apart from chat turns, and each run's budget, checked after every model call of its trials."""

import asyncio
import logging
import threading
import uuid
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from apps.credentials.services import credential_service
from apps.learning.repositories import check_runs as repo
from apps.learning.repositories import checks as checks_repo
from apps.learning.services import gate, trials
from apps.mcp.services import mcp_service
from apps.usage.repositories import usage
from apps.usage.services.meter import Meter
from core.config import Settings
from core.db import as_utc
from core.errors import AppError

logger = logging.getLogger(__name__)

# The loop also wakes this often, so a run started by another api process is not missed for long.
POLL_SECONDS = 30
OVER_BUDGET = "The run's budget was reached before this trial started."
STOPPED = "The run was stopped before this trial finished."
CUT_OFF = "The run's budget was reached while this trial ran."

_wake = asyncio.Event()
# Runs with a trial going in this process, by run id.
_live: dict[str, "Live"] = {}


def wake() -> None:
    _wake.set()


def _tokens(usage_: dict | None) -> int:
    return sum(int(v or 0) for v in (usage_ or {}).values())


class Live:
    """A run's spend in this process: what its finished trials stored plus its running trials' meters."""

    def __init__(self, run: dict, done: list[dict]):
        self.run = run
        self.base_cost = sum(t["cost_micros"] or 0 for t in done)
        self.base_tokens = sum(_tokens(t["tokens"]) for t in done)
        self.meters: dict[str, Meter] = {}
        self.cancels: dict[str, threading.Event] = {}
        self.over = False
        self._lock = threading.Lock()
        self.check()

    def spent(self) -> tuple[int, int]:
        with self._lock:
            meters = list(self.meters.values())
        cost = self.base_cost + sum(m.cost_micros() or 0 for m in meters)
        return cost, self.base_tokens + sum(_tokens(m.usage()) for m in meters)

    def check(self) -> None:
        """Called after every model call: past the cap, every trial of the run is cancelled."""
        cost, tokens = self.spent()
        cap_cost, cap_tokens = self.run["max_cost_micros"], self.run["max_tokens"]
        if (cap_cost is not None and cost >= cap_cost) or (cap_tokens is not None and tokens >= cap_tokens):
            self.over = True
            self.cancel()

    def cancel(self) -> None:
        with self._lock:
            for event in self.cancels.values():
                event.set()

    def done(self, trial_id: str) -> None:
        with self._lock:
            meter = self.meters.pop(trial_id, None)
            self.cancels.pop(trial_id, None)
        if meter is not None:
            self.base_cost += meter.cost_micros() or 0
            self.base_tokens += _tokens(meter.usage())


class _Meter(Meter):
    def __init__(self, provider: str, live: Live):
        super().__init__(provider)
        self.live = live

    def add(self, model_id: str, usage_: dict) -> None:
        super().add(model_id, usage_)
        self.live.check()


def stop(run_id: str) -> None:
    """Cancels the run's trials going in this process; the route has already marked them in the database."""
    # shortcut: a trial running in another api process goes on until it ends, signal stops through the database if Echo runs more than one api.
    if (live := _live.get(run_id)) is not None:
        live.cancel()


async def loop(settings: Settings, engine: AsyncEngine) -> None:
    global _wake
    # Made on the loop that waits on it: an asyncio event stays bound to the first loop that used it.
    _wake = asyncio.Event()
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    await sweep(settings, sessions)
    running: set[asyncio.Task] = set()
    try:
        while True:
            try:
                await _tick(sessions, settings, running)
            except Exception:
                # A database hiccup must not end check runs for the life of the process.
                logger.exception("The check run loop failed; trying again")
                await asyncio.sleep(POLL_SECONDS)
    finally:
        # Trials end with the loop, while the database is still open, so each deletes its copy and records why it stopped.
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)


async def sweep(settings: Settings, sessions) -> None:
    """At startup: trials cut off by the last shutdown become errors and their copies are deleted."""
    async with sessions() as db:
        leftovers = await repo.interrupt(db, datetime.now(UTC))
        await db.commit()
    for workspace in leftovers:
        try:
            await trials.forget_copy(settings, workspace)
            async with sessions() as db:
                await repo.forget_workspace(db, workspace)
                await db.commit()
        except Exception:
            logger.warning("Could not delete a check run's copy %s", workspace, exc_info=True)


async def _tick(sessions, settings: Settings, running: set[asyncio.Task]) -> None:
    _wake.clear()
    # Here rather than where a run ends, so a gate whose run ended before a restart is still settled.
    await gate.finish_ended(settings, sessions)
    while len(running) < settings.check_run_concurrency:
        async with sessions() as db:
            trial = await repo.next_pending(db, {run_id for run_id, live in _live.items() if live.over})
            if trial is None:
                break
            run = await repo.run_by_id(db, trial["run_id"])
            check = await checks_repo.get(db, run["agent_id"], trial["check_id"])
            now = datetime.now(UTC)
            version = (run["check_versions"] or {}).get(trial["check_id"])
            if check is None or check["status"] != "saved" or version != as_utc(check["updated_at"]).isoformat():
                # Never mix two versions of a check in one report.
                await repo.skip_pending(db, run["id"], "The check was edited or deleted after the run started.", now, trial["check_id"])
                await settle(db, run["id"], now)
                await db.commit()
                continue
            workspace = uuid.uuid4().hex
            # Stored before the copy exists, so a crash leaves a known copy for the next start to delete.
            if not await repo.claim(db, trial["id"], workspace, now):
                await db.commit()
                continue
            await repo.update_run(db, run["id"], only_if=("queued",), status="running", started_at=run["started_at"] or now)
            done = [t for t in await repo.trials_of(db, run["id"]) if t["status"] in repo.FINISHED]
            await db.commit()
        trial["workspace_id"] = workspace
        live = _live.get(run["id"]) or _live.setdefault(run["id"], Live(run, done))
        task = asyncio.create_task(_trial(settings, sessions, live, trial, check))
        running.add(task)
        task.add_done_callback(lambda t: (running.discard(t), _wake.set()))
    try:
        await asyncio.wait_for(_wake.wait(), POLL_SECONDS)
    except TimeoutError:
        pass


async def _trial(settings: Settings, sessions, live: Live, trial: dict, check: dict) -> None:
    run = live.run
    meter: Meter | None = None
    result: dict
    try:
        async with sessions() as db:
            credential, key = await credential_service.with_key(settings, db, run["user_id"], run["credential_id"])
        meter = _Meter(credential.provider, live)
        cancel = threading.Event()
        live.meters[trial["id"]], live.cancels[trial["id"]] = meter, cancel
        if live.over:
            cancel.set()
        result = await trials.run(settings, sessions, run, trial, check, credential, key, meter, cancel, lambda changes: _save_mcp(settings, sessions, run, changes))
    except AppError as error:
        # The key was deleted or cannot be read: no later trial can run either.
        message = "The key this run uses was deleted." if error.status_code == 404 else f"The run's key cannot be used: {error.message}"
        result = {"status": "error", "error": message}
        async with sessions() as db:
            await repo.update_run(db, run["id"], status="failed", error=message)
            await repo.skip_pending(db, run["id"], message, datetime.now(UTC))
            await db.commit()
    except Exception:
        logger.exception("Check run %s: trial %s failed", run["id"], trial["id"])
        result = {"status": "error", "error": "The trial failed for a reason Echo did not expect. The server log has the details."}
    if result["status"] == "skipped" and live.over:
        result["error"] = CUT_OFF
    now = datetime.now(UTC)
    async with sessions() as db:
        values = {**result, "ended_at": now}
        if meter is not None:
            values |= {"tokens": meter.usage(), "cost_micros": meter.cost_micros()}
            if rows := meter.rows(run["user_id"], run["agent_id"], run["id"], trial["id"], run["credential_id"], now):
                await usage.add_rows(db, [{**r, "kind": "check_run"} for r in rows])
        # False when the run was stopped meanwhile: the trial stays as the stop marked it, but its
        # usage is real, so it is kept on the trial all the same.
        if not await repo.finish(db, trial["id"], **values) and meter is not None:
            await repo.set_usage(db, trial["id"], meter.usage(), meter.cost_micros())
        if live.over:
            await repo.skip_pending(db, run["id"], OVER_BUDGET, now)
        await settle(db, run["id"], now, live.over)
        await db.commit()
    live.done(trial["id"])


async def settle(db, run_id: str, now: datetime, over: bool = False) -> None:
    """When no trial of the run is pending or running: stores what it spent and ends it, as
    over_budget if its cap stopped it, else done. A stopped or failed run keeps its status."""
    if await repo.pending_left(db, run_id):
        return
    trials_ = await repo.trials_of(db, run_id)
    cost = [t["cost_micros"] for t in trials_ if t["cost_micros"] is not None]
    tokens: dict[str, int] = {}
    for t in trials_:
        for k, v in (t["tokens"] or {}).items():
            tokens[k] = tokens.get(k, 0) + int(v or 0)
    await repo.update_run(db, run_id, status="over_budget" if over else "done", ended_at=now)
    await repo.update_run(db, run_id, only_if=repo.RUN_STATUSES, spent_cost_micros=sum(cost) if cost else None, tokens=tokens)
    _live.pop(run_id, None)


async def _save_mcp(settings: Settings, sessions, run: dict, changes: dict) -> None:
    async with sessions() as db:
        await mcp_service.save_changes(settings, run["user_id"], changes)(db)
        await db.commit()
