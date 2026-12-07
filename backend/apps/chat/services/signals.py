"""What a turn did, recorded by the api from Strands hooks so the agent can neither see nor change it:
each tool call with its input and output (capped), the counts, the shell commands it ran again,
which skills it activated, which memory notes it was shown, and whether content from outside the
workspace reached it. The turn service adds the workspace probes and stores the record when the
turn ends."""

import json
import threading
from pathlib import PurePosixPath

from strands.hooks import AfterToolCallEvent, HookProvider, HookRegistry

from apps.agents.services.knowledge_service import Probe
from apps.chat.services.delegation import SUBAGENT, Delegation

# A tool input is the model's own text, so 4 KB keeps every ordinary command or path whole.
INPUT_CAP = 4_000
# Enough of a test run or a fetched page to see what went wrong, head and tail.
OUTPUT_CAP = 16_000
# Stored calls and stored text per turn: a runaway turn cannot fill the database. Past these, calls
# are still counted.
MAX_CALLS = 500
MAX_BYTES = 2_000_000
# Tools whose results come from outside the workspace. MCP tools are added per turn by name.
# shortcut: a shell command that reaches the internet (curl, pip) does not taint the turn; count it once the runner logs each jail's connections.
OUTSIDE_TOOLS = frozenset({"web_fetch", "web_search"})
SHELL = "shell"
# A command run this many times in one turn is reported even when it never failed.
REPEATS = 3


def cap_text(text: str, limit: int) -> tuple[str, int]:
    """The text cut to about `limit` bytes, keeping its first and last halves around a marker, and
    its full size in bytes."""
    raw = text.encode()
    size = len(raw)
    if size <= limit:
        return text, size
    half = limit // 2
    head, tail = raw[:half].decode(errors="ignore"), raw[-half:].decode(errors="ignore")
    return f"{head}\n[... {size - 2 * half} bytes cut ...]\n{tail}", size


def result_text(result: dict) -> str:
    parts = []
    for block in result.get("content") or []:
        if isinstance(block.get("text"), str):
            parts.append(block["text"])
        elif "json" in block:
            parts.append(json.dumps(block["json"], ensure_ascii=False, default=str))
        else:
            parts.append(f"[{next(iter(block), 'content')}]")
    return "\n".join(parts)


def exit_code(text: str) -> int | None:
    """The shell tool returns JSON with its exit code; anything else has none."""
    try:
        value = json.loads(text)
    except ValueError:
        return None
    code = value.get("exit_code") if isinstance(value, dict) else None
    return code if isinstance(code, int) else None


class TurnSignals(HookProvider):
    """One per turn. The harness hands the agent's hooks to its subagents, so their calls arrive
    here too, from the harness's background thread: state is only touched under the lock."""

    def __init__(self, delegation: Delegation, mcp_tools: frozenset[str] = frozenset()):
        self.delegation = delegation
        self.outside = OUTSIDE_TOOLS | set(mcp_tools)
        self._lock = threading.Lock()
        self.tool_calls = self.tool_errors = self.command_failures = 0
        self.subagent_calls = self.subagent_errors = 0
        self.skills_used: list[str] = []
        self.notes: list[str] = []
        self.taint_sources: list[str] = []
        self.truncated = False
        # Why this turn counts as a retry ("failed", "stopped"), else None; set by the turn service.
        self.retry: str | None = None
        self._stored = self._stored_bytes = 0
        self._rows: list[dict] = []
        # Shell command to [times run, run again after a failure, last run failed].
        self._commands: dict[str, list] = {}
        # The workspace probes at the turn's start and end, set by the turn service.
        self.start: Probe | None = None
        self.end: Probe | None = None
        # The user's message, which the remember tool checks its quote against, and what it saved.
        self.prompt = ""
        self.remembered: list[dict] = []
        # AGENTS.md put back at the end of the turn; checked once, at done or when the turn is recorded.
        self.held_back: dict | None = None
        self.held_back_checked = False

    def remembered_item(self, kind: str, name: str) -> None:
        with self._lock:
            if {"kind": kind, "name": name} not in self.remembered:
                self.remembered.append({"kind": kind, "name": name})

    def register_hooks(self, registry: HookRegistry, **kwargs) -> None:
        registry.add_callback(AfterToolCallEvent, self._finished)

    def _finished(self, event: AfterToolCallEvent) -> None:
        use, result = event.tool_use, event.result
        name = str(use.get("name", ""))
        delegate = None if event.agent is self.delegation.parent else self.delegation.call_of(event.agent)
        ok = result.get("status") == "success"
        text = result_text(result)
        code = exit_code(text) if name == SHELL else None
        tool_input = use.get("input")
        with self._lock:
            self.tool_calls += 1
            self.tool_errors += not ok
            if name == SUBAGENT and delegate is None:
                self.subagent_calls += 1
                self.subagent_errors += not ok
            if name in self.outside and name not in self.taint_sources:
                self.taint_sources.append(name)
            if name == "skills" and isinstance(tool_input, dict) and (skill := str(tool_input.get("skill_name", ""))[:64]):
                if skill not in self.skills_used:
                    self.skills_used.append(skill)
            if name == SHELL and isinstance(tool_input, dict) and isinstance(command := tool_input.get("command"), str):
                failed = not ok or bool(code)
                self.command_failures += failed
                seen = self._commands.setdefault(command[:INPUT_CAP], [0, False, False])
                seen[0] += 1
                seen[1] = seen[1] or (seen[0] > 1 and seen[2])
                seen[2] = failed
            self._store(use, name, delegate, tool_input, text, ok, event.duration)

    def _store(self, use, name, delegate, tool_input, text, ok, seconds) -> None:
        if self._stored >= MAX_CALLS or self._stored_bytes >= MAX_BYTES:
            self.truncated = True
            return
        stored_input, input_bytes = cap_text(json.dumps(tool_input, ensure_ascii=False, default=str), INPUT_CAP)
        output, output_bytes = cap_text(text, OUTPUT_CAP)
        self.truncated = self.truncated or input_bytes > INPUT_CAP or output_bytes > OUTPUT_CAP
        self._stored += 1
        self._stored_bytes += len(stored_input.encode()) + len(output.encode())
        self._rows.append({
            "seq": self._stored, "tool_use_id": str(use.get("toolUseId", ""))[:64], "name": name[:128], "delegate": delegate,
            "input": stored_input, "input_bytes": input_bytes, "output": output, "output_bytes": output_bytes,
            "ok": ok, "seconds": seconds,
        })

    def saw_notes(self, entries, label: str = "") -> None:
        """Called with what a memory search returned; records each note's file once, in order, after
        `label` (empty for the workspace's own notes, so older records read the same)."""
        with self._lock:
            for entry in entries:
                path = (getattr(entry, "metadata", None) or {}).get("path")
                if isinstance(path, str) and (note := PurePosixPath(path).name) and (note := label + note) not in self.notes:
                    self.notes.append(note)

    def take_rows(self) -> list[dict]:
        """Calls not yet handed to the writer."""
        with self._lock:
            rows, self._rows = self._rows, []
            return rows

    def retries(self) -> list[dict]:
        with self._lock:
            return [
                {"command": command, "times": times, "after_failure": again}
                for command, (times, again, _) in self._commands.items()
                if again or times >= REPEATS
            ]

    def counts(self) -> dict:
        with self._lock:
            return {
                "skills_used": list(self.skills_used), "notes": list(self.notes),
                "tool_calls": self.tool_calls, "tool_errors": self.tool_errors, "command_failures": self.command_failures,
                "subagent_calls": self.subagent_calls, "subagent_errors": self.subagent_errors,
                "tainted": bool(self.taint_sources), "taint_sources": list(self.taint_sources), "truncated": self.truncated, "retry": self.retry,
            }


# By note store name (its folder), so the reviewer and evals can tell which notes were shown.
STORE_LABELS = {"user-memory": "user/", "memory-after-failure": "after-failure/", "user-memory-after-failure": "user/after-failure/"}


def watch_memory(agent, signals: TurnSignals) -> None:
    """Records the notes every memory search returns. The wrap is on the store itself, so the
    injection before each model call, the search tool, and subagents (which search the same store
    through a read-only view) are all seen. It only reads the results, never changes them."""
    manager = getattr(agent, "memory_manager", None)
    for store in getattr(manager, "_stores", None) or []:
        search = store.search
        label = STORE_LABELS.get(store.name, "")

        async def recorded(query, options=None, _search=search, _label=label):
            entries = await _search(query, options)
            signals.saw_notes(entries, _label)
            return entries

        store.search = recorded
