"""Runs due reviews in the api process. Reviews are stored, so a restart loses none: the loop puts the
ones that were running back to due and runs them again. A review is one model call that writes its
proposals with its end in one transaction, so running it twice cannot apply anything twice.

Limits are enforced here: at most MAX_RUNNING reviews at once across the api, and at most
DAILY_LIMIT started per workspace in a day; past that a review waits, saying why."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from apps.agents.repositories.agents import agents
from apps.credentials.services import credential_service
from apps.credentials.services.providers import build_model
from apps.learning.repositories import learning
from apps.learning.services import checks, outcomes, proposals, reviewer
from apps.learning.services.triggers import find_triggers
from apps.usage.repositories import usage
from apps.usage.services.meter import Meter
from core.config import Settings
from core.errors import AppError

logger = logging.getLogger(__name__)

MAX_RUNNING = 2
DAILY_LIMIT = 30
# One retry after a provider error, this much later; a missing key or model is not retried.
RETRY_AFTER = timedelta(minutes=10)
LIMIT_WAIT = timedelta(hours=1)
# How far back another chat's first message counts as the same request repeated.
REPEAT_WINDOW = timedelta(days=30)
OTHER_CHATS_MAX = 200
# The loop also wakes this often, so a review made due by another path is never missed for long.
POLL_SECONDS = 60
AUTO_OPS = ("add", "update", "retire")

_wake = asyncio.Event()


def wake() -> None:
    """Tells the loop a review may be due now (a review asked for through the API)."""
    _wake.set()


class Failed(Exception):
    """A review that cannot run as set up; `retry` says whether trying again later could help."""

    def __init__(self, message: str, retry: bool = False):
        super().__init__(message)
        self.message, self.retry = message, retry


async def loop(settings: Settings, engine: AsyncEngine) -> None:
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as db:
        if count := await learning.reset_running(db, datetime.now(UTC)):
            logger.info("Running %s reviews again that the last shutdown interrupted", count)
        await db.commit()
    running: set[asyncio.Task] = set()
    while True:
        try:
            await _tick(sessions, settings, running)
        except Exception:
            # A database hiccup must not end reviews for the life of the process.
            logger.exception("The review loop failed; trying again")
            await asyncio.sleep(POLL_SECONDS)


async def _tick(sessions, settings: Settings, running: set[asyncio.Task]) -> None:
    _wake.clear()
    while len(running) < MAX_RUNNING:
        async with sessions() as db:
            claimed = await learning.claim_due(db, datetime.now(UTC))
            await db.commit()
        if claimed is None:
            break
        task = asyncio.create_task(run_review(settings, sessions, claimed))
        running.add(task)
        task.add_done_callback(lambda t: (running.discard(t), _wake.set()))
    async with sessions() as db:
        due = await learning.next_due_at(db)
    # With every slot taken, a finishing review is what wakes the loop.
    wait = POLL_SECONDS if due is None or len(running) >= MAX_RUNNING else min(POLL_SECONDS, max(0.5, (due - datetime.now(UTC)).total_seconds()))
    try:
        await asyncio.wait_for(_wake.wait(), wait)
    except TimeoutError:
        pass


async def run_review(settings: Settings, sessions, review: dict) -> None:
    try:
        await _run(settings, sessions, review)
    except Exception:
        logger.exception("Review %s failed", review["id"])
        async with sessions() as db:
            await learning.update_review(db, review["id"], status="failed", error="The review stopped on an unexpected error.", ended_at=datetime.now(UTC))
            await db.commit()


async def _run(settings: Settings, sessions, review: dict) -> None:
    now = datetime.now(UTC)
    agent_id, chat_id = review["agent_id"], review["chat_id"]
    async with sessions() as db:
        agent = (await db.execute(sa.select(agents).where(agents.c.id == agent_id))).mappings().first()
        if agent is None:
            return
        if await learning.started_since(db, agent_id, now - timedelta(days=1)) > DAILY_LIMIT:
            await learning.update_review(
                db, review["id"], status="due", started_at=None, due_at=now + LIMIT_WAIT,
                error=f"Waiting: this workspace ran its {DAILY_LIMIT} reviews for the day.",
            )
            await db.commit()
            return
        turns = await learning.chat_turns(db, agent_id, chat_id, review["to_n"], reviewer.TURNS_MAX)
        others = await learning.first_prompts(db, agent_id, chat_id, now - REPEAT_WINDOW, OTHER_CHATS_MAX)
        found = find_triggers(turns, review["from_n"], others)
        covered = [t for t in turns if t["n"] >= review["from_n"]]
        tainted = any((t["signals"] or {}).get("tainted") for t in covered)
        if not found:
            await learning.update_review(db, review["id"], status="skipped", triggers=[], tainted=tainted, error=None, ended_at=now)
            # A quiet turn counts toward a kept change holding.
            await outcomes.settle(db, agent_id, now)
            await db.commit()
            return
        try:
            credential_id, model_id, effort = _reviewer_for(agent, covered)
            credential, key = await credential_service.with_key(settings, db, agent["owner_id"], credential_id)
            effort = "auto" if credential.provider == "openai_compatible" else effort
            model = build_model(credential.provider, key, credential.base_url, model_id, effort)
        except (Failed, AppError) as error:
            message = error.message if isinstance(error, Failed) else _key_message(error)
            await learning.update_review(db, review["id"], status="failed", triggers=found, tainted=tainted, model=None, error=message, ended_at=now)
            await db.commit()
            return
        policy = [p["reason"] for p in await learning.policy_for(db, agent_id, reviewer.POLICY_MAX)]
        shown = await learning.live_changes(db, agent_id, reviewer.LIVE_MAX)
    learned = await proposals.read_learned(settings, agent_id, agent["owner_id"])
    text = reviewer.prompt(turns, review["from_n"], found, reviewer.learned(learned), policy, reviewer.live(shown))
    meter = Meter(credential.provider)
    try:
        output = await reviewer.run(model, meter, text)
    except Exception as error:
        logger.warning("Review %s: the model call failed: %s", review["id"], error)
        retry = review["attempts"] < 1
        message = "The reviewer's model did not answer" + (f"; trying once more at {(now + RETRY_AFTER):%H:%M} UTC." if retry else ". It was tried twice.")
        async with sessions() as db:
            await _meter(db, meter, agent, review, credential_id, now)
            await learning.update_review(
                db, review["id"], status="due" if retry else "failed", due_at=now + RETRY_AFTER if retry else review["due_at"],
                attempts=review["attempts"] + 1, triggers=found, tainted=tainted, model=model_id, error=message,
                usage=meter.summary(), ended_at=None if retry else datetime.now(UTC),
            )
            await db.commit()
        return
    prompts = [t["prompt"] or "" for t in turns]
    kinds = {t["kind"] for t in found}
    rows, dropped = [], []
    for i, change in enumerate(output.proposals):
        if i >= reviewer.MAX_PROPOSALS:
            dropped.append({"target": change.target[:200], "why": f"more than {reviewer.MAX_PROPOSALS} proposals"})
            continue
        try:
            row = proposals.check(change, prompts, kinds, learned, tainted)
        except ValueError as error:
            dropped.append({"target": change.target[:200], "why": str(error)})
            continue
        rows.append({
            **row, "id": learning.new_id(), "review_id": review["id"], "agent_id": agent_id, "chat_id": chat_id,
            "tainted": tainted, "status": "open", "created_at": datetime.now(UTC),
        })
    drafts = []
    for i, draft in enumerate(output.checks):
        if i >= reviewer.MAX_CHECKS:
            dropped.append({"target": f"check: {draft.title[:80]}", "why": f"more than {reviewer.MAX_CHECKS} checks"})
            continue
        try:
            drafts.append(checks.check_draft(draft, turns, review["from_n"], kinds))
        except ValueError as error:
            dropped.append({"target": f"check: {draft.title[:80]}", "why": str(error)})
    misses = []
    for i, miss in enumerate(output.misses):
        if i >= reviewer.MAX_MISSES:
            dropped.append({"target": f"miss: {miss.ledger_id[:outcomes.SHORT_ID]}", "why": f"more than {reviewer.MAX_MISSES} misses"})
            continue
        try:
            misses.append(outcomes.check_miss(miss, shown, turns, review["from_n"]))
        except ValueError as error:
            dropped.append({"target": f"miss: {miss.ledger_id[:outcomes.SHORT_ID]}", "why": str(error)})
    async with sessions() as db:
        await learning.add_proposals(db, rows)
        dropped += await outcomes.record_misses(db, agent_id, review, misses, datetime.now(UTC))
        await db.commit()
    # Pinning calls the runner, so it runs after the proposals are stored and cannot cost them.
    dropped += await checks.add_drafts(settings, sessions, review, drafts, tainted, datetime.now(UTC))
    async with sessions() as db:
        await _meter(db, meter, agent, review, credential_id, now)
        await learning.update_review(
            db, review["id"], status="done", triggers=found, tainted=tainted, model=model_id, dropped=dropped,
            error=None, usage=meter.summary(), ended_at=datetime.now(UTC),
        )
        await outcomes.settle(db, agent_id, datetime.now(UTC))
        await db.commit()
    if agent["auto_accept_notes"] and not tainted:
        await _auto_accept(settings, sessions, agent_id, agent["owner_id"], rows)


def _reviewer_for(agent, covered: list[dict]) -> tuple[str, str, str]:
    if agent["reviewer"]:
        r = agent["reviewer"]
        return r["credential_id"], r["model"], r.get("effort", "high")
    last = next((t for t in reversed(covered) if t["credential_id"] and t["model"]), None)
    if last is None:
        raise Failed("This chat's turns do not say which key they used. Pick a reviewer model in the workspace's reviewer setting.")
    return last["credential_id"], last["model"], "high"


def _key_message(error: AppError) -> str:
    if error.status_code == 404:
        return "The key this workspace reviews with was deleted. Pick another in the reviewer setting."
    return f"The reviewer's model cannot be used: {error.message}"


async def _meter(db, meter: Meter, agent, review: dict, credential_id: str, at: datetime) -> None:
    rows = meter.rows(agent["owner_id"], agent["id"], review["chat_id"], review["id"], credential_id, at)
    if rows:
        await usage.add_rows(db, [{**r, "kind": "review"} for r in rows])


async def _auto_accept(settings: Settings, sessions, agent_id: str, user_id: str, rows: list[dict]) -> None:
    for row in rows:
        # Widening to every workspace and going over a budget are the user's call, never automatic.
        if row["kind"] != "note" or row["op"] not in AUTO_OPS or row["scope"] != "workspace" or row["over_budget"]:
            continue
        try:
            async with sessions() as db:
                await proposals.accept(settings, db, agent_id, user_id, row["id"], None, "auto", datetime.now(UTC))
        except Exception as error:
            # It stays open for the user to decide.
            logger.warning("Auto-accepting proposal %s failed: %s", row["id"], error)
