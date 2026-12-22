"""Runs agent turns in the api process, not in the request that started them, so a turn goes on
whether or not a page is reading it. Each running turn keeps what it has shown in memory, so any
page can attach and replay it from the start, and queues the same events to be stored."""

import asyncio
import contextlib
import json
import logging
import threading
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from strands import Agent

from apps.agents.services.knowledge_service import Probe, changed_skills
from apps.chat.repositories import chats
from apps.chat.repositories import signals as signal_rows
from apps.chat.services.approvals import Approvals, Mode
from apps.chat.services.delegation import Delegation
from apps.chat.services.recorder import Writer
from apps.chat.services.signals import TurnSignals
from apps.chat.services.sse import done_data, message, parse, to_sse
from apps.learning.repositories import learning
from apps.mcp.services import mcp_service
from apps.mcp.services.connect import TurnMcp
from apps.usage.repositories import usage as ledger
from apps.usage.services.meter import Meter
from core.config import get_settings
from core.request_id import current

logger = logging.getLogger(__name__)

# Reads the workspace's skills, AGENTS.md version and git tree, before and after a turn.
Snapshot = Callable[[], Awaitable[Probe]]
# The files that differ between two of those trees, or None when that cannot be told.
TreeDiff = Callable[[str | None, str | None], Awaitable[list[dict] | None]]
# Puts AGENTS.md back as the start probe found it, returning what the agent left there.
PutBack = Callable[[Probe], Awaitable[dict]]
# Builds the turn's agent with its subagent reporter, its approval gate, its started MCP servers and
# the hook recording its signals.
MakeAgent = Callable[[Delegation, Approvals, TurnMcp | None, TurnSignals], Agent]
# Work that runs beside a turn and may report one event, such as naming a new workspace.
SideTask = Callable[[], Awaitable[str | None]]

# What one turn keeps and stores. Past either, only the events that end it are kept, so a runaway
# turn cannot fill memory or the database; the live stream still shows everything.
MAX_EVENTS = 5000
MAX_EVENT_BYTES = 2_000_000
ENDING_EVENTS = {"done", "error", "stopped"}
# Kept whatever the turn's size: how it ended and what it changed.
ALWAYS_STORED = ENDING_EVENTS | {"changed"}
# Files named in a turn's `changed` event; the event also says how many there are in all.
MAX_CHANGED_SHOWN = 100
# Not part of the chat: the workspace's new name, which the sidebar shows.
UNSTORED_EVENTS = {"title"}
# How long a request waits for an ended turn to be stored: usually milliseconds, longer while side work or a busy database holds it.
STORED_WAIT_SECONDS = 10
# How often a running turn's new events are handed to the writer.
FLUSH_SECONDS = 1.0
FLUSH_EVENTS = 50
# How long shutdown waits for interrupted turns to wind down.
SHUTDOWN_SECONDS = 10


@dataclass(eq=False)
class LiveTurn:
    id: str
    agent_id: str
    chat_id: str
    user_id: str
    prompt: str
    model: str | None
    effort: str | None
    title: str
    started_at: datetime
    # (event, data) in order, with runs of text joined into one.
    events: list[tuple[str, dict]] = field(default_factory=list)
    status: str = "running"
    usage: dict | None = None
    truncated: bool = False
    ended_at: datetime | None = None
    subscribers: set[asyncio.Queue] = field(default_factory=set)
    cancel: threading.Event = field(default_factory=threading.Event)
    task: asyncio.Task | None = None
    side: list[asyncio.Task] = field(default_factory=list)
    gate: Approvals | None = None
    # Why the turn was ended from outside: "stopped" by a user or "interrupted" by shutdown.
    ended_by: str | None = None
    signals: TurnSignals | None = None
    # The workspace's previous turn's record, which what changed between turns is measured from.
    previous: dict | None = None
    # Another turn of the workspace ran at some point during this one, so the changes may be mixed.
    overlapped: bool = False
    ended: asyncio.Event = field(default_factory=asyncio.Event)
    _bytes: int = 0
    # The first event changed since the last flush.
    _dirty: int = 0

    @property
    def chat_key(self) -> str:
        return f"{self.agent_id}/{self.chat_id}"

    @property
    def running(self) -> bool:
        return self.status == "running"

    def add(self, event: str, data: dict) -> None:
        if event in UNSTORED_EVENTS:
            return
        size = len(json.dumps(data))
        if event not in ALWAYS_STORED and (len(self.events) >= MAX_EVENTS or self._bytes + size > MAX_EVENT_BYTES):
            self.truncated = True
            return
        self._bytes += size
        last = self.events[-1] if self.events else None
        if event == "text" and last and last[0] == "text":
            # A new dict, since one already handed to the writer may not have been written yet.
            self.events[-1] = ("text", {"text": last[1]["text"] + data["text"]})
            self._dirty = min(self._dirty, len(self.events) - 1)
        else:
            self.events.append((event, data))

    def take_dirty(self) -> list[tuple[int, str, dict]]:
        rows = [(seq, e, d) for seq, (e, d) in enumerate(self.events) if seq >= self._dirty]
        self._dirty = len(self.events)
        return rows

    def stored(self) -> dict:
        """The turn as the chat API returns a stored one."""
        return {
            "id": self.id, "prompt": self.prompt, "model": self.model, "effort": self.effort, "status": self.status,
            "usage": self.usage, "truncated": self.truncated, "started_at": self.started_at, "ended_at": self.ended_at,
            "events": [{"event": e, "data": d} for e, d in self.events],
        }


# Turns by id, from start until their end is stored, so a page attaching in between still finds them.
# shortcut: in memory and per process, so it only holds with one api worker; move to a shared lock and a shared event log when the api runs more than one.
_live: dict[str, LiveTurn] = {}
# Turns running per user id, bounded by the max_running_turns setting.
_running: dict[str, int] = {}


def live(turn_id: str) -> LiveTurn | None:
    return _live.get(turn_id)


def live_in(agent_id: str, chat_id: str | None = None) -> list[LiveTurn]:
    """Live turns of an agent, or of one of its chats, oldest first."""
    found = [t for t in _live.values() if t.agent_id == agent_id and (chat_id is None or t.chat_id == chat_id)]
    return sorted(found, key=lambda t: t.started_at)


def live_for(user_id: str) -> list[LiveTurn]:
    """Live turns of a user, in any of their agents, oldest first."""
    return sorted((t for t in _live.values() if t.user_id == user_id), key=lambda t: t.started_at)


def is_busy(chat_key: str) -> bool:
    return any(t.chat_key == chat_key and t.running for t in _live.values())


def agent_busy(agent_id: str) -> bool:
    """Whether any chat of the agent has a turn in progress, or one whose record is still being stored."""
    return any(t.agent_id == agent_id for t in _live.values())


async def stored(agent_id: str, chat_id: str) -> bool:
    """Waits for a turn of the chat that has ended to be stored, so a read of the database sees it.
    False when one is still running, or was not stored in STORED_WAIT_SECONDS."""
    deadline = asyncio.get_running_loop().time() + STORED_WAIT_SECONDS
    while turns := live_in(agent_id, chat_id):
        if any(t.running for t in turns) or asyncio.get_running_loop().time() >= deadline:
            return False
        await asyncio.sleep(0.05)
    return True


def can_start(user_id: str, limit: int) -> bool:
    return _running.get(user_id, 0) < limit


def _release(user_id: str) -> None:
    _running[user_id] -= 1
    if not _running[user_id]:
        del _running[user_id]


def too_many_turns_message(limit: int) -> str:
    return f"You already have {limit} turns running, the most at once. Wait for one to finish."


async def _probe(snapshot: Snapshot | None) -> Probe | None:
    if snapshot is None:
        return None
    try:
        return await snapshot()
    except Exception:
        # Only the Learned line and the turn's signals depend on it, so a failure leaves those out and the turn goes on.
        logger.warning("Could not probe the workspace", exc_info=True)
        return None


async def _run(
    make_agent: MakeAgent, prompt: str, timeout: int, cancel: threading.Event, queue: asyncio.Queue, snapshot: Snapshot | None, gate: Approvals,
    signals: TurnSignals, mcp: TurnMcp | None = None, save_mcp: Callable[[dict], None] = lambda changes: None, meter: Meter | None = None,
    hold_back: Callable[[], Awaitable[None]] | None = None,
) -> None:
    seen_tools: set[str] = set()
    loop = asyncio.get_running_loop()
    delegation = signals.delegation
    gate.delegation = delegation
    try:
        async with asyncio.timeout(timeout) as limit:
            # Time spent waiting for the user's approval does not count against the turn.
            gate.extend = lambda seconds: loop.call_soon_threadsafe(_push_back, limit, seconds)
            signals.start = await _probe(snapshot)
            done = None
            if mcp is not None:
                # Inside the time limit: a server slow to start uses up the turn's time like any other step.
                for gone in await mcp.start():
                    await queue.put(message("mcp_unavailable", {"server": gone.name, "reason": gone.reason, "detail": gone.detail}))
                gate.mcp_tools = mcp.tool_info()
                signals.outside |= set(gate.mcp_tools)
            # Leaving the block shuts the agent down, which saves pending memory.
            async with make_agent(delegation, gate, mcp, signals) as agent:
                async for event in agent.stream_async(prompt, cancel_signal=cancel):
                    if "result" in event:
                        # Held until the skills are compared, so done stays the last event.
                        done = done_data(event["result"], meter)
                    elif sse := to_sse(event, seen_tools):
                        await queue.put(sse)
                # Inside the block, so done is not held back while the agent saves its memory.
                if done is not None:
                    # One sandbox call, as before this turn: the skills for the Learned line and the tree for the signals.
                    signals.end = await _probe(snapshot)
                    before, after = (signals.start and signals.start.skills), (signals.end and signals.end.skills)
                    if before is not None and after is not None:
                        done["learned"] = changed_skills(before, after)
                    if signals.remembered:
                        done["remembered"] = list(signals.remembered)
                    if hold_back is not None:
                        await hold_back()
                        if (held := signals.held_back) and "restored" in held:
                            done["held_back"] = [{"path": held["path"], "restored": held["restored"]}]
                    await queue.put(message("done", done))
    except TimeoutError:
        logger.warning("Turn stopped at its %s second limit", timeout)
        await queue.put(message("error", {"code": "turn_timeout", "message": "The turn ran past its time limit and was stopped."}))
    except Exception:
        # Provider errors can carry request bodies and paths, so the details stay in the log.
        logger.exception("Turn failed")
        await queue.put(message("error", {"code": "turn_failed", "message": "The turn failed. The server log has the details under this request id.", "request_id": current()}))
    finally:
        if mcp is not None:
            # However the turn ended, so no server connection outlives it.
            await mcp.stop()
            if mcp.changes:
                save_mcp(mcp.changes)
        await queue.put(None)


def _push_back(limit: asyncio.Timeout, seconds: float) -> None:
    # A wait can end after the turn's time block has closed; then there is nothing left to move.
    with contextlib.suppress(RuntimeError):
        if (when := limit.when()) is not None:
            limit.reschedule(when + seconds)


async def _side(work: SideTask, queue: asyncio.Queue) -> None:
    try:
        if (sse := await work()) is not None:
            await queue.put(sse)
    except Exception:
        logger.warning("Side task of a turn failed", exc_info=True)


def start_turn(
    writer: Writer,
    agent_id: str,
    chat_id: str,
    make_agent: MakeAgent,
    prompt: str,
    timeout: int,
    *,
    title: str,
    model: str | None = None,
    effort: str | None = None,
    snapshot: Snapshot | None = None,
    diff: TreeDiff | None = None,
    previous: dict | None = None,
    overlapped: bool = False,
    user_id: str = "",
    max_running: int | None = None,
    side_tasks: Sequence[SideTask] = (),
    approval_mode: Mode = "ask",
    mcp: TurnMcp | None = None,
    meter: Meter | None = None,
    credential_id: str | None = None,
    put_back: PutBack | None = None,
    retry: str | None = None,
) -> LiveTurn:
    """Starts a turn that runs until it ends, is stopped or the api shuts down. Its rows are only
    queued, never awaited, so the stream starts at once. `previous` is the workspace's last turn
    record and `overlapped` whether another of its turns was running when that was read. `retry` is
    why the chat's previous turn makes this one a retry, recorded in the turn's signals."""
    # The router already refused these; nothing here awaits, so no other request gets between the check and the claim.
    if is_busy(f"{agent_id}/{chat_id}"):
        raise TurnRefused("chat_busy", "This chat already has a turn in progress.")
    if max_running is not None and not can_start(user_id, max_running):
        raise TurnRefused("too_many_turns", too_many_turns_message(max_running))
    now = datetime.now(UTC)
    turn = LiveTurn(uuid.uuid4().hex, agent_id, chat_id, user_id, prompt, model, effort, title, now, previous=previous)
    # Turns of one workspace share its files, so a diff cannot tell their changes apart.
    for other in live_in(agent_id):
        other.overlapped = turn.overlapped = True
    turn.overlapped = turn.overlapped or overlapped
    _live[turn.id] = turn
    _running[user_id] = _running.get(user_id, 0) + 1
    row = {"id": turn.id, "agent_id": agent_id, "chat_id": chat_id, "prompt": prompt, "model": model, "effort": effort, "credential_id": credential_id, "started_at": now}
    writer.put(lambda db: chats.seen(db, agent_id, chat_id, title, now))
    writer.put(lambda db: chats.add_turn(db, row))
    queue: asyncio.Queue = asyncio.Queue()
    loop = asyncio.get_running_loop()
    turn.gate = Approvals(agent_id, user_id, approval_mode, lambda sse: loop.call_soon_threadsafe(queue.put_nowait, sse))
    # Subagents can report from the harness's background thread.
    turn.signals = TurnSignals(Delegation(lambda sse: loop.call_soon_threadsafe(queue.put_nowait, sse)))
    turn.signals.retry = retry
    turn.signals.prompt = prompt
    turn.gate.tainted = lambda: bool(turn.signals.taint_sources)
    save_mcp = lambda changes: writer.put(mcp_service.save_changes(get_settings(), user_id, changes))  # noqa: E731
    hold_back = (lambda: _hold_back(turn, put_back)) if put_back else None
    turn.task = asyncio.create_task(_run(make_agent, prompt, timeout, turn.cancel, queue, snapshot, turn.gate, turn.signals, mcp, save_mcp, meter, hold_back))
    # A task cancelled before it first runs never reaches _run's finally; this ends the pump anyway (a second None is skipped).
    turn.task.add_done_callback(lambda _: queue.put_nowait(None))
    # Not cancelled with the turn: each bounds its own time, and its result (a workspace's name)
    # should land even if the turn is stopped.
    turn.side = [asyncio.create_task(_side(work, queue)) for work in side_tasks]
    _pumps.add(pump := asyncio.create_task(_pump(turn, queue, writer, meter, credential_id, snapshot, diff, hold_back)))
    pump.add_done_callback(_pumps.discard)
    return turn


class TurnRefused(Exception):
    def __init__(self, code: str, text: str):
        super().__init__(text)
        self.code, self.text = code, text


# Holds each turn's pump until it ends, since nothing else references it once the request is gone.
_pumps: set[asyncio.Task] = set()


def _publish(turn: LiveTurn, chunk: str) -> None:
    for event, data in parse(chunk):
        turn.add(event, data)
        if event == "done":
            turn.usage = data.get("usage")
    for q in turn.subscribers:
        q.put_nowait(chunk)


def _flush(turn: LiveTurn, writer: Writer) -> None:
    if rows := turn.take_dirty():
        writer.put(lambda db: chats.add_events(db, turn.id, rows))
    if turn.signals and (calls := turn.signals.take_rows()):
        writer.put(lambda db: signal_rows.add_calls(db, turn.id, calls))


async def _pump(
    turn: LiveTurn, queue: asyncio.Queue, writer: Writer, meter: Meter | None = None, credential_id: str | None = None,
    snapshot: Snapshot | None = None, diff: TreeDiff | None = None, hold_back: Callable[[], Awaitable[None]] | None = None,
) -> None:
    """Hands the turn's events to the pages reading it and to the writer, then records how it ended."""
    loop = asyncio.get_running_loop()
    flushed_at, pending = loop.time(), 0
    try:
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), FLUSH_SECONDS)
            except TimeoutError:
                item = ""
            if item is None:
                break
            if item:
                _publish(turn, item)
                pending += 1
            if pending and (pending >= FLUSH_EVENTS or loop.time() - flushed_at >= FLUSH_SECONDS):
                _flush(turn, writer)
                flushed_at, pending = loop.time(), 0
        if turn.ended_by == "stopped":
            _publish(turn, message("stopped", {}))
        kinds = {e for e, _ in turn.events}
        turn.status = turn.ended_by or ("done" if "done" in kinds else "failed")
    except BaseException:
        # A pump that breaks still ends the turn, so the chat is not left busy for good.
        logger.exception("Turn could not be followed to its end")
        turn.status = turn.ended_by or "failed"
        turn.cancel.set()
        if turn.task:
            turn.task.cancel()
        raise
    finally:
        turn.ended_at = datetime.now(UTC)
        _release(turn.user_id)
        if turn.gate:
            turn.gate.close()
        # The page already has the turn's ending and the chat is free again, so this delays no reply.
        # Before the side work, so a slow title does not hold the changed files back.
        row = None
        if turn.signals is not None:
            try:
                row = await _signals_row(turn, snapshot, diff, hold_back)
                if changed := row["agent_changed"]:
                    _publish(turn, message("changed", _changed(changed, turn.overlapped)))
            except Exception:
                logger.warning("Could not record the turn's signals", exc_info=True)
        # Side work still running reports before the turn closes, so its event can come after done.
        try:
            await asyncio.gather(*turn.side)
        finally:
            while not queue.empty():
                if item := queue.get_nowait():
                    _publish(turn, item)
            turn.ended.set()
            for q in turn.subscribers:
                q.put_nowait(None)
            _flush(turn, writer)
            if meter is not None:
                # Read after the agent has shut down and side work has finished, so the record holds
                # memory extraction and the workspace title too, and a failed or stopped turn still
                # records what it spent.
                turn.usage = meter.summary()
                # shortcut: rows are written once the turn ends, so an api stopped mid-turn loses that turn's usage; write per call if that shows up.
                if rows := meter.rows(turn.user_id, turn.agent_id, turn.chat_id, turn.id, credential_id, turn.ended_at):
                    writer.put(lambda db: ledger.add_rows(db, rows))
            _log_end(turn)
            if row is not None:
                # Queued before the end, so the record is stored by the time the turn leaves memory.
                writer.put(lambda db: signal_rows.add(db, row))
            status, usage, truncated, at = turn.status, turn.usage, turn.truncated, turn.ended_at
            writer.put(lambda db: chats.end_turn(db, turn.id, status, usage, truncated, at), then=lambda: _live.pop(turn.id, None))
            if quiet := get_settings().review_quiet_seconds:
                # The chat's review waits for it to go quiet; each turn pushes it back.
                due = at + timedelta(seconds=quiet)
                writer.put(lambda db: learning.mark_due(db, turn.agent_id, turn.chat_id, turn.id, due, at))


def _changed(files: list[dict], overlapped: bool) -> dict:
    shown = [{"path": f["path"], "status": f["status"], "added": f.get("added"), "removed": f.get("removed")} for f in files[:MAX_CHANGED_SHOWN]]
    return {"files": shown, "total": len(files), "overlapped": overlapped}


async def _signals_row(
    turn: LiveTurn, snapshot: Snapshot | None, diff: TreeDiff | None, hold_back: Callable[[], Awaitable[None]] | None = None,
) -> dict:
    s = turn.signals
    # A turn that did not reach done is probed here, so a stopped or failed turn's changes are kept
    # too. Not at shutdown, which waits only briefly for turns to record their end.
    # shortcut: an interrupted turn has no end tree, so the next turn cannot tell what changed between them; probe at startup for turns left without one if that matters.
    if s.end is None and turn.status != "interrupted":
        s.end = await _probe(snapshot)
    if hold_back is not None and turn.status != "interrupted":
        await hold_back()
    start, end = s.start or Probe(None, None, None), s.end or Probe(None, None, None)
    agent_changed = user_changed = None
    if diff is not None and turn.status != "interrupted":
        agent_changed = await _safe_diff(diff, start.tree, end.tree)
        if turn.previous is not None:
            user_changed = await _safe_diff(diff, turn.previous.get("tree_end"), start.tree)
    if user_changed is not None and not turn.overlapped:
        # The "user corrected the agent's file" signal: what changed between turns that the agent itself changed last turn.
        agent_files = {c["path"] for c in turn.previous.get("agent_changed") or []}
        for change in user_changed:
            change["agent_file"] = change["path"] in agent_files
    timed_out = any(e == "error" and d.get("code") == "turn_timeout" for e, d in turn.events)
    skills = None if start.skills is None else {
        path.split("/")[-2]: digest for path, digest in start.skills.items() if path.endswith("/SKILL.md") and path.count("/") >= 3
    }
    return {
        "turn_id": turn.id, "agent_id": turn.agent_id, "skills": skills, "agents_md": start.agents_md,
        "ended": "timeout" if timed_out else turn.status, **s.counts(), "retries": s.retries(),
        "tree_start": start.tree, "tree_end": end.tree, "agent_changed": agent_changed, "user_changed": user_changed,
        "overlapped": turn.overlapped, "held_back": s.held_back, "ended_at": turn.ended_at,
    }


def agents_md_changed(start: Probe | None, end: Probe | None, remembered: list[dict]) -> bool:
    """Whether the turn changed an AGENTS.md the read-only mount could not cover (there was none, or
    it was a link) without the remember tool. Unknown either way counts as unchanged."""
    if start is None or end is None or start.agents_md_kind not in ("missing", "link") or end.agents_md_kind is None:
        return False
    if any(item["kind"] == "agents_md" for item in remembered):
        return False
    return (start.agents_md_kind, start.agents_md, start.agents_md_link) != (end.agents_md_kind, end.agents_md, end.agents_md_link)


async def _hold_back(turn: LiveTurn, put_back: PutBack) -> None:
    s = turn.signals
    # Marked first, so done and the record never both restore.
    if s.held_back_checked:
        return
    s.held_back_checked = True
    if not agents_md_changed(s.start, s.end, s.remembered):
        return
    if turn.overlapped:
        # Another turn shares the files, so the change may be its own (or its remember); left alone.
        s.held_back = {"path": "AGENTS.md", "skipped": "overlapped"}
        return
    try:
        s.held_back = await put_back(s.start)
    except Exception:
        logger.warning("Could not put AGENTS.md back", exc_info=True)
        s.held_back = {"path": "AGENTS.md", "restored": False, "agent_link": None, "agent_text": None}


async def _safe_diff(diff: TreeDiff, a: str | None, b: str | None) -> list[dict] | None:
    try:
        return await diff(a, b)
    except Exception:
        logger.warning("Could not compare the workspace's trees", exc_info=True)
        return None


def _log_end(turn: LiveTurn) -> None:
    """One line per finished turn for whoever runs Echo: what it used and cost. Never the prompt."""
    usage = turn.usage or {}
    cost = usage.get("costMicros")
    logger.info(
        "turn %s %s model=%s in=%s out=%s cache_read=%s cache_write=%s cost=%s seconds=%.1f",
        turn.id, turn.status, turn.model, usage.get("inputTokens", 0), usage.get("outputTokens", 0),
        usage.get("cacheReadInputTokens", 0), usage.get("cacheWriteInputTokens", 0),
        f"${cost / 1_000_000:.6f}" if cost is not None else "unpriced", (turn.ended_at - turn.started_at).total_seconds(),
    )


async def subscribe(turn: LiveTurn) -> AsyncIterator[str]:
    """Everything the turn has shown so far, then each new event until it ends. Leaving early only
    stops reading; the turn goes on."""
    queue: asyncio.Queue = asyncio.Queue()
    # Taken and registered with no await in between, so no event is missed or sent twice.
    replay = message("turn", {"id": turn.id}) + "".join(message(e, d) for e, d in turn.events)
    if turn.ended.is_set():
        yield replay
        return
    turn.subscribers.add(queue)
    try:
        yield replay
        while (item := await queue.get()) is not None:
            yield item
    finally:
        turn.subscribers.discard(queue)


def stop(turn: LiveTurn, reason: str = "stopped") -> None:
    """Ends a running turn. Cancelling the task closes any runner request in flight, and the runner
    then kills that command's jail."""
    if not turn.running or turn.ended_by:
        return
    logger.info("Turn %s: %s", reason, turn.id)
    turn.ended_by = reason
    turn.cancel.set()
    if turn.gate:
        # Subagents wait on another thread, which cancelling the task does not reach.
        turn.gate.deny_all()
    if turn.task:
        turn.task.cancel()


async def shutdown() -> None:
    """Ends every running turn as interrupted and waits for each to record that."""
    for turn in list(_live.values()):
        stop(turn, "interrupted")
        for s in turn.side:
            s.cancel()
    if _pumps:
        await asyncio.wait(list(_pumps), timeout=SHUTDOWN_SECONDS)
