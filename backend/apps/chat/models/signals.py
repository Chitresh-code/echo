from pydantic import BaseModel

from core.db import UtcDateTime


class ToolCall(BaseModel):
    seq: int
    tool_use_id: str
    name: str
    # The subagent call that made it, null for the agent's own.
    delegate: str | None
    # JSON of the input, and the tool's output, each cut in the middle past a limit; the sizes are the full ones.
    input: str
    input_bytes: int
    output: str
    output_bytes: int
    ok: bool
    seconds: float | None


class Change(BaseModel):
    path: str
    # git's letter: A added, M modified, D deleted, T type changed.
    status: str
    # Lines; null for a binary file, and for a turn recorded before they were counted.
    added: int | None = None
    removed: int | None = None
    # For a change made between turns: whether the agent changed this file in the turn before.
    agent_file: bool | None = None


class Retry(BaseModel):
    command: str
    times: int
    # Run again after it exited non-zero.
    after_failure: bool


class TurnSignals(BaseModel):
    turn_id: str
    # SKILL.md checksum per skill the turn could load; null when the workspace could not be read.
    skills: dict[str, str] | None
    skills_used: list[str]
    # Memory note files the agent was shown, in the order first shown.
    notes: list[str]
    # git blob id of AGENTS.md at the start, null when there was none.
    agents_md: str | None
    # done, failed, timeout, stopped or interrupted.
    ended: str
    tool_calls: int
    tool_errors: int
    # Shell commands that exited non-zero.
    command_failures: int
    subagent_calls: int
    subagent_errors: int
    retries: list[Retry]
    # Whether content from outside (web pages, search results, MCP tools) reached the turn, and from which tools.
    tainted: bool
    taint_sources: list[str]
    # git trees of the whole working copy at the start and end; null when they could not be written.
    tree_start: str | None
    tree_end: str | None
    # What the turn changed, and what changed between the previous turn of the workspace and this one.
    agent_changed: list[Change] | None
    user_changed: list[Change] | None
    # Another turn of the workspace ran at the same time, so the changes may be mixed.
    overlapped: bool
    # AGENTS.md the agent changed without being asked, which the read-only mount could not stop (the
    # turn started without one or with a link): path, restored, and what the agent left there
    # (agent_text or agent_link). {"path", "skipped": "overlapped"} when another turn was running.
    held_back: dict | None = None
    # Tool calls or their text were cut to the limits.
    truncated: bool
    ended_at: UtcDateTime
    calls: list[ToolCall]
