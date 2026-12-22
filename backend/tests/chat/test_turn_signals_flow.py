import asyncio
from types import SimpleNamespace as NS

import pytest

from apps.agents.services.knowledge_service import Probe
from apps.chat.services import turn_service
from tests.chat.test_turns import DONE, WS, agent_maker, shell_then_done, wait_for

T1, T2, P = "1" * 40, "2" * 40, "9" * 40


class Writer:
    """Runs each write against a database that ignores it, and keeps the signals rows."""

    def __init__(self, monkeypatch):
        self.records, self.calls, self.tasks = [], [], []

        async def add(db, row):
            self.records.append(row)

        async def add_calls(db, turn_id, rows):
            self.calls.extend(rows)

        monkeypatch.setattr(turn_service, "signal_rows", NS(add=add, add_calls=add_calls))

    def put(self, write, then=None):
        self.tasks.append(asyncio.ensure_future(write(_NoDb())))
        if then:
            then()


class _NoDb:
    async def execute(self, *a, **k):
        pass


def probes(*answers):
    queue = list(answers)

    async def snapshot():
        answer = queue.pop(0) if queue else Probe(None, None, None)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return snapshot


def differ(table):
    async def diff(a, b):
        return table.get((a, b))

    return diff


SKILLS = {".agent/skills/report/SKILL.md": "abc", ".agent/skills/report/run.py": "def"}


def begin(writer, chat, model, **extra):
    extra.setdefault("approval_mode", "yolo")
    return turn_service.start_turn(writer, WS, chat, agent_maker(model), "go", 60, title="go", **extra)


async def finished(writer, turn):
    await asyncio.wait_for(turn.ended.wait(), 5)
    await wait_for(lambda: any(r["turn_id"] == turn.id for r in writer.records))
    return next(r for r in writer.records if r["turn_id"] == turn.id)


async def test_a_turn_records_its_calls_loaded_items_and_changes(monkeypatch, fake_runner):
    fake_runner.lines = [DONE]
    writer = Writer(monkeypatch)
    turn = begin(
        writer, "1" * 32, shell_then_done("pytest -q"),
        snapshot=probes(Probe(SKILLS, "aa" * 20, T1), Probe(SKILLS, "aa" * 20, T2)),
        diff=differ({(T1, T2): [{"path": "a.txt", "status": "M"}]}),
    )
    record = await finished(writer, turn)
    assert record["ended"] == "done" and record["skills"] == {"report": "abc"} and record["agents_md"] == "aa" * 20
    assert record["tree_start"] == T1 and record["tree_end"] == T2 and record["agent_changed"] == [{"path": "a.txt", "status": "M"}]
    assert record["user_changed"] is None and not record["overlapped"] and record["tool_calls"] == 1 and not record["tainted"]
    assert [(c["name"], c["input"]) for c in writer.calls] == [("shell", '{"command": "pytest -q"}')]


async def test_changes_between_turns_mark_files_the_agent_changed_last_time(monkeypatch, fake_runner):
    fake_runner.lines = [DONE]
    writer = Writer(monkeypatch)
    previous = {"turn_id": "p", "tree_end": P, "agent_changed": [{"path": "a.txt", "status": "M"}]}
    between = [{"path": "a.txt", "status": "M"}, {"path": "notes.md", "status": "A"}]
    turn = begin(
        writer, "2" * 32, shell_then_done(), previous=previous,
        snapshot=probes(Probe({}, None, T1), Probe({}, None, T1)), diff=differ({(P, T1): between, (T1, T1): []}),
    )
    record = await finished(writer, turn)
    assert record["user_changed"] == [{"path": "a.txt", "status": "M", "agent_file": True}, {"path": "notes.md", "status": "A", "agent_file": False}]
    assert record["agent_changed"] == []


async def test_turns_running_together_are_marked_overlapped(monkeypatch, fake_runner):
    fake_runner.lines = [DONE]
    fake_runner.hold = "sleep 100"
    writer = Writer(monkeypatch)
    previous = {"turn_id": "p", "tree_end": P, "agent_changed": [{"path": "a.txt", "status": "M"}]}
    diff = differ({(P, T1): [{"path": "a.txt", "status": "M"}]})
    first = begin(writer, "3" * 32, shell_then_done("sleep 100"), snapshot=probes(Probe({}, None, T1)), diff=diff)
    await wait_for(lambda: any(r["command"] == "sleep 100" for r in fake_runner.requests))
    second = begin(writer, "4" * 32, shell_then_done(), previous=previous, snapshot=probes(Probe({}, None, T1)), diff=diff)
    assert first.overlapped and second.overlapped
    record = await finished(writer, second)
    # Whose edit it was cannot be told, so the flag is left out.
    assert record["overlapped"] and record["user_changed"] == [{"path": "a.txt", "status": "M"}]
    turn_service.stop(first)
    stopped = await finished(writer, first)
    assert stopped["ended"] == "stopped" and stopped["overlapped"]


async def test_a_failed_probe_leaves_nulls_and_the_turn_still_ends_done(monkeypatch, fake_runner):
    fake_runner.lines = [DONE]
    writer = Writer(monkeypatch)
    turn = begin(writer, "5" * 32, shell_then_done(), snapshot=probes(OSError("runner"), OSError("runner")), diff=differ({}))
    record = await finished(writer, turn)
    assert turn.status == "done" and turn.events[-1][0] == "done"
    assert record["skills"] is None and record["tree_start"] is None and record["agent_changed"] is None


async def test_a_turn_with_no_workspace_probe_still_records_its_calls(monkeypatch, fake_runner):
    fake_runner.lines = [DONE]
    writer = Writer(monkeypatch)
    record = await finished(writer, begin(writer, "6" * 32, shell_then_done()))
    assert record["tool_calls"] == 1 and record["tree_start"] is None and record["ended"] == "done"


async def test_the_real_harness_reports_subagent_calls_and_notes_shown(monkeypatch, fake_runner):
    from core.config import get_settings
    from tests.chat.test_turns import ParentAndChild

    notes = get_settings().data_dir / "memory" / WS
    notes.mkdir(parents=True, exist_ok=True)
    (notes / "test-command.md").write_text("Run the tests with PYTHONPATH=src pytest -q, go.")
    fake_runner.lines = [DONE]
    writer = Writer(monkeypatch)
    model = ParentAndChild(
        [[("tool", "subagent", {"task": "Count the files"})], [("text", "Done.")]],
        [[("tool", "shell", {"command": "ls | wc -l"})], [("text", "3 files")]],
    )
    record = await finished(writer, begin(writer, "7" * 32, model))
    assert record["subagent_calls"] == 1 and record["tool_calls"] == 2
    sub = next(c for c in writer.calls if c["name"] == "subagent")
    assert [c["delegate"] for c in writer.calls if c["name"] == "shell"] == [sub["tool_use_id"]]
    assert record["notes"] == ["test-command.md"]


MISSING, CREATED = Probe({}, None, T1, "missing"), Probe({}, "ab" * 20, T2, "file")


async def test_an_agents_md_the_agent_created_unasked_is_put_back(monkeypatch, fake_runner):
    fake_runner.lines = [DONE]
    writer = Writer(monkeypatch)
    starts = []

    async def put_back(start):
        starts.append(start)
        return {"path": "AGENTS.md", "restored": True, "agent_link": None, "agent_text": "x"}

    turn = begin(writer, "7" * 32, shell_then_done(), snapshot=probes(MISSING, CREATED), diff=differ({}), put_back=put_back)
    record = await finished(writer, turn)
    done = next(d for e, d in turn.events if e == "done")
    assert done["held_back"] == [{"path": "AGENTS.md", "restored": True}] and starts == [MISSING]
    assert record["held_back"]["agent_text"] == "x"


@pytest.mark.parametrize("start, end, remembered, changed", [
    (MISSING, CREATED, [], True),
    (MISSING, MISSING, [], False),
    (MISSING, CREATED, [{"kind": "agents_md", "name": "AGENTS.md"}], False),
    # A regular file is mounted read-only, so any change was the user's own.
    (Probe({}, "cd" * 20, T1, "file"), CREATED, [], False),
    (Probe({}, "cd" * 20, T1, "link", "CLAUDE.md"), Probe({}, "ef" * 20, T2, "link", "CLAUDE.md"), [], True),
    (MISSING, Probe(None, None, None), [], False),
    (None, CREATED, [], False),
])
def test_only_an_unasked_change_the_mount_missed_counts(start, end, remembered, changed):
    assert turn_service.agents_md_changed(start, end, remembered) is changed


async def test_an_overlapped_turn_leaves_agents_md_alone(monkeypatch, fake_runner):
    fake_runner.lines = [DONE]
    writer = Writer(monkeypatch)

    async def put_back(start):
        raise AssertionError("must not run")

    turn = begin(writer, "8" * 32, shell_then_done(), snapshot=probes(MISSING, CREATED), diff=differ({}), put_back=put_back, overlapped=True)
    record = await finished(writer, turn)
    assert "held_back" not in next(d for e, d in turn.events if e == "done")
    assert record["held_back"] == {"path": "AGENTS.md", "skipped": "overlapped"}


CHANGE = {"path": "a.txt", "status": "M", "added": 2, "removed": 1}


async def test_changed_files_follow_the_ending_and_are_stored(monkeypatch, fake_runner):
    fake_runner.lines = [DONE]
    writer = Writer(monkeypatch)
    many = [{**CHANGE, "path": f"f{i}"} for i in range(turn_service.MAX_CHANGED_SHOWN + 5)]
    turn = begin(writer, "9" * 32, shell_then_done(), snapshot=probes(Probe({}, None, T1), Probe({}, None, T2)), diff=differ({(T1, T2): many}))
    # Over the size cap, where every other event is dropped.
    monkeypatch.setattr(turn_service, "MAX_EVENTS", 1)
    streamed = [e for chunk in [c async for c in turn_service.subscribe(turn)] for e in turn_service.parse(chunk)]
    assert [e for e, _ in streamed][-2:] == ["done", "changed"]
    assert streamed[-1][1]["total"] == len(many) and len(streamed[-1][1]["files"]) == turn_service.MAX_CHANGED_SHOWN
    assert not streamed[-1][1]["overlapped"] and turn.events[-1][0] == "changed" and turn.truncated


async def test_a_stopped_turn_says_what_it_changed_and_the_chat_is_free_meanwhile(monkeypatch, fake_runner):
    fake_runner.lines = [DONE]
    fake_runner.hold = "sleep 100"
    writer = Writer(monkeypatch)
    comparing, go_on = asyncio.Event(), asyncio.Event()

    async def slow(a, b):
        comparing.set()
        await go_on.wait()
        return [CHANGE]

    turn = begin(writer, "a" * 32, shell_then_done("sleep 100"), snapshot=probes(Probe({}, None, T1), Probe({}, None, T2)), diff=slow)
    await wait_for(lambda: any(r["command"] == "sleep 100" for r in fake_runner.requests))
    turn_service.stop(turn)
    await asyncio.wait_for(comparing.wait(), 5)
    assert turn.events[-1][0] == "stopped" and not turn_service.is_busy(turn.chat_key)
    go_on.set()
    await finished(writer, turn)
    assert turn.events[-1] == ("changed", {"files": [CHANGE], "total": 1, "overlapped": False})


async def test_nothing_changed_a_failed_comparison_and_a_restart_send_no_changed(monkeypatch, fake_runner):
    fake_runner.lines = [DONE]
    writer = Writer(monkeypatch)

    async def broken(a, b):
        raise OSError("runner")

    for chat, diff in (("b" * 32, differ({(T1, T2): []})), ("c" * 32, broken)):
        turn = begin(writer, chat, shell_then_done(), snapshot=probes(Probe({}, None, T1), Probe({}, None, T2)), diff=diff)
        await finished(writer, turn)
        assert turn.status == "done" and turn.events[-1][0] == "done"
    fake_runner.hold = "sleep 100"
    turn = begin(writer, "d" * 32, shell_then_done("sleep 100"), snapshot=probes(Probe({}, None, T1), Probe({}, None, T2)), diff=differ({(T1, T2): [CHANGE]}))
    await wait_for(lambda: any(r["command"] == "sleep 100" for r in fake_runner.requests))
    turn_service.stop(turn, "interrupted")
    await finished(writer, turn)
    assert "changed" not in {e for e, _ in turn.events}
