"""Whether a chat holds anything worth reviewing, decided in code from the stored turns and their
signals before any model is called. A review with no trigger is skipped and costs nothing.

Corrections and confirmations are language, which code cannot tell apart, so any later message after
a turn that did work is a "follow_up" trigger; the reviewer then has to say which it was and quote
the user's words for it."""

import re

# The words a request is made of, short and common ones left out, for telling a repeated request.
_WORD = re.compile(r"[a-z0-9]{3,}")
_STOP = frozenset(
    "the and for with that this from into you your are was were has have had can could would should will "
    "please make add use all any not but its our out get let just now then them they what when where which "
    "how why who also some more most very there here about over under again new one two".split()
)
# A first message this close to another chat's first message is the same kind of request again.
# shortcut: word overlap misses rephrased requests, move to embeddings if the evals show repeats are missed.
REPEAT_OVERLAP = 0.5
REPEAT_MIN_SHARED = 4
FAILED_ENDS = frozenset({"failed", "timeout"})


def words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOP}


def _failed(turn: dict) -> bool:
    s = turn["signals"]
    return bool(s) and (s["ended"] in FAILED_ENDS or s["command_failures"] > 0)


def _ended_well(turn: dict) -> bool:
    return bool(turn["signals"]) and turn["signals"]["ended"] == "done"


# shortcut: an AGENTS.md the agent changed unasked (held back in its signals) is not a trigger, add one if those changes prove worth keeping.
def find_triggers(turns: list[dict], from_n: int, others: list[str]) -> list[dict]:
    """`turns` are the chat's turns up to the review's last one, oldest first, each with its
    signals; `from_n` is the first turn the review covers; `others` are the first messages of the
    workspace's other recent chats. Each trigger is {kind, turn_id, detail}."""
    found: list[dict] = []
    for i, turn in enumerate(turns):
        if turn["n"] < from_n:
            continue
        s = turn["signals"] or {}
        edited = [c["path"] for c in s.get("user_changed") or [] if c.get("agent_file")]
        if edited:
            found.append({"kind": "user_edit", "turn_id": turn["id"], "detail": ", ".join(edited[:10])})
        earlier = turns[:i]
        if _ended_well(turn) and any(_failed(t) for t in earlier):
            found.append({"kind": "fixed_failure", "turn_id": turn["id"], "detail": "a later turn ended well after an earlier one failed"})
        elif _ended_well(turn) and any(r.get("after_failure") for r in s.get("retries") or []):
            found.append({"kind": "fixed_failure", "turn_id": turn["id"], "detail": "a command that failed was run again in a turn that ended well"})
        if earlier and (earlier[-1]["signals"] or {}).get("tool_calls"):
            found.append({"kind": "follow_up", "turn_id": turn["id"], "detail": "a message after a turn that did work"})
    first = turns[0] if turns else None
    if first is not None and first["n"] >= from_n:
        mine = words(first["prompt"])
        for other in others:
            theirs = words(other)
            shared = mine & theirs
            if len(shared) >= REPEAT_MIN_SHARED and len(shared) / len(mine | theirs) >= REPEAT_OVERLAP:
                found.append({"kind": "repeat", "turn_id": first["id"], "detail": other[:200]})
                break
    return found
