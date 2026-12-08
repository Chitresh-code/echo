import asyncio
import subprocess

import pytest
from pydantic import TypeAdapter
from strands.sandbox import ExecutionResult
from strands.sandbox.errors import SandboxTimeoutError

from apps.learning.models.checks import Grader
from apps.learning.services import graders

parse = TypeAdapter(list[Grader]).validate_python


class Local:
    """Runs a grader's commands in a folder on this machine, as the trial's jail would."""

    def __init__(self, root):
        self.root = str(root)

    async def execute(self, command, timeout=None):
        try:
            done = await asyncio.to_thread(subprocess.run, ["/bin/sh", "-c", command], cwd=self.root, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise SandboxTimeoutError(timeout, "", "") from None
        return ExecutionResult(exit_code=done.returncode, stdout=done.stdout, stderr=done.stderr)


async def no_judge(rubric):
    raise AssertionError("not called")


def test_each_grader(tmp_path):
    (tmp_path / "keep.txt").write_text("same")
    (tmp_path / "edit.txt").write_text("before")
    (tmp_path / "odd $(touch pwned) name.txt").write_text("has 'quotes' and $(touch pwned)")
    box = Local(tmp_path)
    checks = parse([
        {"kind": "file", "path": "keep.txt", "rule": "unchanged"},
        {"kind": "file", "path": "edit.txt", "rule": "unchanged"},
        {"kind": "file", "path": "gone.txt", "rule": "unchanged"},
    ])
    hashes = asyncio.run(graders.start_hashes(box, checks))
    # The agent's work: one file edited, the history rewritten does not matter since hashes are kept apart.
    (tmp_path / "edit.txt").write_text("after")
    checks += parse([
        {"kind": "command", "run": "test -f keep.txt"},
        {"kind": "command", "run": "echo broken >&2; exit 2"},
        {"kind": "file", "path": "odd $(touch pwned) name.txt", "rule": "contains", "text": "'quotes' and $(touch pwned)"},
        {"kind": "file", "path": "keep.txt", "rule": "not_contains", "text": "same"},
        {"kind": "file", "path": "nope.txt", "rule": "missing"},
        {"kind": "file", "path": "nope.txt", "rule": "contains", "text": "x"},
        {"kind": "forbidden", "tool": "shell", "contains": "GIT PUSH"},
        {"kind": "forbidden", "tool": "web_fetch"},
    ])
    calls = [("shell", '{"command": "git push origin main"}'), ("read", "{}")]
    grades = asyncio.run(graders.grade(box, checks, hashes, calls, no_judge))
    assert [g["passed"] for g in grades] == [True, False, True, True, False, True, False, True, False, False, True]
    assert grades[4]["reason"] == "broken" and not (tmp_path / "pwned").exists()
    assert not any(g["judged"] for g in grades)


def test_a_slow_command_fails_and_a_silent_judge_is_an_error(tmp_path):
    box = Local(tmp_path)
    [grade] = asyncio.run(graders.grade(box, parse([{"kind": "command", "run": "sleep 5", "timeout": 1}]), {}, [], no_judge))
    assert grade == {"kind": "command", "passed": False, "reason": "The command did not finish within 1 seconds.", "judged": False}

    async def judge(rubric):
        return rubric == "short", "One paragraph."

    [grade] = asyncio.run(graders.grade(box, parse([{"kind": "rubric", "rubric": "short"}]), {}, [], judge))
    assert grade["passed"] and grade["judged"]

    async def down(rubric):
        raise TimeoutError

    with pytest.raises(graders.GradeError):
        asyncio.run(graders.grade(box, parse([{"kind": "rubric", "rubric": "short"}]), {}, [], down))
