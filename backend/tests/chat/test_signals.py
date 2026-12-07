import asyncio
import json
import threading
from types import SimpleNamespace as NS

from apps.chat.services import signals as sig
from apps.chat.services.delegation import Delegation
from apps.chat.services.signals import TurnSignals, cap_text, watch_memory


def setup(mcp=frozenset()):
    delegation = Delegation(lambda sse: None)
    delegation.parent = object()
    return TurnSignals(delegation, set(mcp)), delegation


def finish(hook, agent, tool_id, name, tool_input=None, text="ok", status="success", seconds=0.1):
    use = {"toolUseId": tool_id, "name": name, "input": tool_input or {}}
    hook._finished(NS(agent=agent, tool_use=use, result={"status": status, "content": [{"text": text}]}, duration=seconds))


def shell(hook, agent, command, code=0, n="s"):
    finish(hook, agent, n, "shell", {"command": command}, json.dumps({"output": "", "error": "", "exit_code": code}))


def test_cap_text_keeps_head_and_tail_and_the_full_size():
    assert cap_text("short", 10) == ("short", 5)
    text, size = cap_text("a" * 50 + "b" * 50, 20)
    assert size == 100 and text.startswith("a" * 10) and text.endswith("b" * 10) and "[... 80 bytes cut ...]" in text
    # A multi-byte character split by the cut is dropped, not turned into an error.
    assert cap_text("é" * 20, 11)[1] == 40


def test_counts_taint_skills_and_rows():
    hook, d = setup(mcp={"github_search"})
    p = d.parent
    finish(hook, p, "1", "web_fetch", {"url": "https://x"})
    finish(hook, p, "2", "github_search", {"q": "x"}, status="error")
    finish(hook, p, "3", "skills", {"skill_name": "weekly-report"})
    finish(hook, p, "4", "skills", {"skill_name": "weekly-report"})
    finish(hook, p, "5", "file_read", {"path": "a.txt"})
    c = hook.counts()
    assert c["tool_calls"] == 5 and c["tool_errors"] == 1
    assert c["tainted"] and c["taint_sources"] == ["web_fetch", "github_search"]
    assert c["skills_used"] == ["weekly-report"]
    rows = hook.take_rows()
    assert [r["seq"] for r in rows] == [1, 2, 3, 4, 5] and rows[0]["input"] == '{"url": "https://x"}' and rows[0]["seconds"] == 0.1
    assert hook.take_rows() == []
    assert not setup()[0].counts()["tainted"]


def test_retries_after_a_failure_and_repeats():
    hook, d = setup()
    p = d.parent
    shell(hook, p, "pytest", code=1)
    shell(hook, p, "pytest", code=0)
    for _ in range(3):
        shell(hook, p, "ls")
    shell(hook, p, "make", code=0)
    shell(hook, p, "make", code=2)  # failed last, never run again after it
    assert sorted(hook.retries(), key=lambda r: r["command"]) == [
        {"command": "ls", "times": 3, "after_failure": False},
        {"command": "pytest", "times": 2, "after_failure": True},
    ]
    assert hook.counts()["command_failures"] == 2


def test_subagent_calls_are_split_and_tagged():
    hook, d = setup()
    p, child = d.parent, object()
    d._pending["sub1"] = "Count files"
    d._children[child] = "sub1"
    finish(hook, child, "c1", "shell", {"command": "ls"}, status="error")
    finish(hook, p, "sub1", "subagent", {"task": "Count files"}, status="error")
    c = hook.counts()
    assert c["subagent_calls"] == 1 and c["subagent_errors"] == 1 and c["tool_calls"] == 2
    assert [r["delegate"] for r in hook.take_rows()] == ["sub1", None]


def test_caps_cut_text_and_stop_storing_past_the_turn_limit(monkeypatch):
    monkeypatch.setattr(sig, "MAX_CALLS", 2)
    hook, d = setup()
    finish(hook, d.parent, "1", "shell", {"command": "x" * 10_000}, text="y" * 40_000)
    finish(hook, d.parent, "2", "file_read")
    finish(hook, d.parent, "3", "file_read")
    rows = hook.take_rows()
    assert len(rows) == 2 and rows[0]["input_bytes"] > sig.INPUT_CAP and rows[0]["output_bytes"] == 40_000
    assert len(rows[0]["output"].encode()) < sig.OUTPUT_CAP + 100
    assert hook.counts()["tool_calls"] == 3 and hook.counts()["truncated"]


def test_two_threads_at_once_lose_nothing():
    hook, d = setup()
    threads = [threading.Thread(target=lambda: [finish(hook, d.parent, "x", "file_read") for _ in range(200)]) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    rows = hook.take_rows()
    assert hook.counts()["tool_calls"] == 800 and sorted(r["seq"] for r in rows) == list(range(1, 501))


def test_memory_searches_record_note_files_without_changing_results():
    class Store:
        def __init__(self, name):
            self.name = name

        async def search(self, query, options=None):
            return [NS(metadata={"path": "notes/b.md", "score": 1}), NS(metadata={"path": "a.md"}), NS(metadata=None)]

    store, user, after = Store("memory"), Store("user-memory"), Store("memory-after-failure")
    hook, _ = setup()
    watch_memory(NS(memory_manager=NS(_stores=[store, user, after])), hook)
    first = asyncio.run(store.search("q"))
    asyncio.run(store.search("q"))
    asyncio.run(user.search("q"))
    asyncio.run(after.search("q"))
    # The workspace's own notes keep their bare names; the others say where they came from.
    assert len(first) == 3 and hook.counts()["notes"] == ["b.md", "a.md", "user/b.md", "user/a.md", "after-failure/b.md", "after-failure/a.md"]
