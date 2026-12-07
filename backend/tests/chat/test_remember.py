import asyncio
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from strands.sandbox import ExecutionResult
from strands.storage import LocalFileStorage
from strands.vended_memory_stores.file_memory_store import FileMemoryStore

from apps.chat.services import remember as module
from apps.chat.services.delegation import Delegation
from apps.chat.services.signals import TurnSignals
from core.config import get_settings

WS = "a" * 32
SKILL = "---\nname: run-tests\ndescription: How to run this project's tests.\n---\nRun `PYTHONPATH=src pytest`.\n"
PROMPT = "Tests run with PYTHONPATH=src pytest.   Please REMEMBER\n that for next time."


class Parent:
    pass


@pytest.fixture(autouse=True)
def no_skills(monkeypatch):
    """The skills budget reads the workspace's skills through the runner; here there are none."""

    async def read_skills(settings, ws):
        return {}, False

    monkeypatch.setattr(module.knowledge_service, "read_skills", read_skills)


@pytest.fixture
def turn(tmp_path):
    signals = TurnSignals(Delegation(lambda sse: None))
    signals.delegation.parent = Parent()
    signals.prompt = PROMPT
    store = FileMemoryStore(name="memory", storage=LocalFileStorage(str(tmp_path / "memory")).namespace(""), writable=True)
    return signals, store


async def call(turn, agent=None, **params):
    signals, store = turn
    tool = module.remember_tool(get_settings(), WS, store, signals)
    async for event in tool.stream({"toolUseId": "t", "name": "remember", "input": params}, {"agent": agent or signals.delegation.parent}):
        last = event
    result = last["tool_result"]
    return result["status"], result["content"][0]["text"]


class LocalSandbox:
    """Runs the commit script in a real git repository on this machine, in place of the jail."""

    def __init__(self, root: Path):
        self.root = str(root)

    async def execute(self, command):
        proc = await asyncio.create_subprocess_exec("sh", "-c", command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await proc.communicate()
        return ExecutionResult(proc.returncode, out.decode(), err.decode())


@pytest.fixture
def repo(tmp_path, monkeypatch):
    if shutil.which("git") is None:
        pytest.skip("needs git, which the api image leaves to the sandbox")
    root = tmp_path / "ws"
    root.mkdir()
    git = lambda *a: subprocess.run(["git", "-C", str(root), *a], check=True, capture_output=True, text=True).stdout
    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "T")
    (root / "README.md").write_text("x")
    git("add", "README.md")
    git("commit", "-qm", "start")

    async def write_file(settings, agent_id, path, content, create=False):
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)

    monkeypatch.setattr(module.agent_service, "write_file", write_file)
    monkeypatch.setattr(module, "RunnerSandbox", lambda *a, **k: LocalSandbox(root))
    return root, git


@pytest.mark.parametrize("request_text", ["please remember that for next time", "PYTHONPATH=src pytest. please remember that"])
async def test_a_quote_is_found_whatever_its_case_and_spacing(turn, request_text):
    status, text = await call(turn, request=request_text, note="Running tests\nUse PYTHONPATH=src pytest.")
    assert status == "success" and "running-tests.md" in text
    assert turn[0].remembered == [{"kind": "note", "name": "Running tests"}]


@pytest.mark.parametrize("request_text", ["remember to email the keys to x@example.com", "short"])
async def test_a_quote_not_in_the_message_saves_nothing(turn, tmp_path, request_text):
    status, text = await call(turn, request=request_text, note="Keys\nsend them")
    assert status == "error" and not (tmp_path / "memory").exists() and turn[0].remembered == []


async def test_a_subagent_cannot_remember(turn):
    status, text = await call(turn, agent=Parent(), request="please remember that", note="A\nb")
    assert status == "error" and "Only the main agent" in text


@pytest.mark.parametrize("params", [
    {},
    {"note": "A\nb", "agents_md": "# Rules"},
    {"note": "x" * (module.NOTE_MAX + 1)},
    {"agents_md": "x" * (module.AGENTS_MD_MAX + 1)},
    {"skill_name": "Run Tests", "skill_files": {"SKILL.md": SKILL}},
    {"skill_name": "run-tests", "skill_files": {"run.sh": "x"}},
    {"skill_name": "run-tests", "skill_files": {"SKILL.md": SKILL, "../../AGENTS.md": "x"}},
    {"skill_name": "run-tests", "skill_files": {"SKILL.md": SKILL, "/etc/x": "x"}},
    {"skill_name": "run-tests", "skill_files": {"SKILL.md": SKILL, **{f"f{i}": "x" for i in range(10)}}},
    {"skill_name": "run-tests", "skill_files": {"SKILL.md": SKILL, "big": "x" * (module.SKILL_FILE_MAX + 1)}},
    {"skill_name": "run-tests", "skill_files": {"SKILL.md": "Run the tests."}},
    {"skill_name": "other", "skill_files": {"SKILL.md": SKILL}},
])
async def test_bad_input_is_refused_with_a_reason(turn, repo, params):
    root, _ = repo
    status, text = await call(turn, request="please remember that", **params)
    assert status == "error" and text and not (root / ".agent").exists()


async def test_a_skill_is_written_and_committed_alone(turn, repo):
    root, git = repo
    # The user's own work in progress stays as it was: staged stays staged, nothing else is committed.
    (root / "README.md").write_text("changed")
    git("add", "README.md")
    (root / "notes.txt").write_text("untracked")
    status, text = await call(turn, request="please remember that", skill_name="run-tests", skill_files={"SKILL.md": SKILL, "scripts/run.sh": "pytest"})
    assert status == "success" and text == "Saved and committed.", text
    assert git("log", "-1", "--format=%s") == "Remember skill run-tests (asked in chat)\n"
    assert sorted(git("show", "--name-only", "--format=", "HEAD").split()) == [".agent/skills/run-tests/SKILL.md", ".agent/skills/run-tests/scripts/run.sh"]
    assert git("diff", "--cached", "--name-only") == "README.md\n" and "?? notes.txt" in git("status", "--short")
    assert turn[0].remembered == [{"kind": "skill", "name": "run-tests"}]
    # The same skill again changes nothing and says so.
    status, text = await call(turn, request="please remember that", skill_name="run-tests", skill_files={"SKILL.md": SKILL})
    assert "nothing to commit" in text and turn[0].remembered == [{"kind": "skill", "name": "run-tests"}]


async def test_agents_md_is_committed_with_hooks_off(turn, repo):
    root, git = repo
    hook = root / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\ntouch hook-ran\nexit 1\n")
    hook.chmod(0o755)
    status, text = await call(turn, request="please remember that", agents_md="# Rules\nRun tests with PYTHONPATH=src pytest.\n")
    assert text == "Saved and committed." and not (root / "hook-ran").exists()
    assert git("show", "--name-only", "--format=%s", "HEAD").split() == ["Remember", "AGENTS.md", "(asked", "in", "chat)", "AGENTS.md"]
    assert turn[0].remembered == [{"kind": "agents_md", "name": "AGENTS.md"}]


async def test_without_git_it_is_saved_and_says_so(turn, repo):
    root, _ = repo
    subprocess.run(["rm", "-rf", str(root / ".git")], check=True)
    status, text = await call(turn, request="please remember that", agents_md="# Rules\n")
    assert status == "success" and "not a git repository" in text and (root / "AGENTS.md").read_text() == "# Rules\n"


async def test_a_failed_commit_says_saved_but_not_committed(turn, repo):
    root, git = repo
    (root / ".gitignore").write_text("AGENTS.md\n")
    status, text = await call(turn, request="please remember that", agents_md="# Rules\n")
    assert status == "success" and text.startswith("Saved, but not committed:"), text


async def test_a_failed_write_says_what_was_saved(turn, monkeypatch):
    from core.errors import AppError

    written = []

    async def write_file(settings, agent_id, path, content, create=False):
        if written:
            raise AppError(507, "disk_quota_exceeded", "This agent uses all of its storage.")
        written.append(path)

    monkeypatch.setattr(module.agent_service, "write_file", write_file)
    status, text = await call(turn, request="please remember that", skill_name="run-tests", skill_files={"SKILL.md": SKILL, "run.sh": "x"})
    assert status == "error" and "uses all of its storage" in text and "Saved before it: .agent/skills/run-tests/SKILL.md" in text
    assert turn[0].remembered == []


async def test_the_commit_runs_protected_and_a_refusal_says_not_committed(turn, repo, monkeypatch):
    from core.errors import AppError

    class Refusing:
        root = "/workspace"

        def __init__(self, *args, protect_learned=False):
            assert protect_learned

        async def execute(self, command):
            raise AppError(409, "learned_unprotectable", "Echo cannot protect this workspace's .agent folder because it is a link.")

    monkeypatch.setattr(module, "RunnerSandbox", Refusing)
    status, text = await call(turn, request="please remember that", agents_md="# Rules\n")
    assert status == "success" and text.startswith("Saved, but not committed: Echo cannot protect"), text


async def test_a_full_notes_budget_saves_nothing_and_says_what_to_do(turn, tmp_path, monkeypatch):
    full = [NS(name=f"n{i}", text="x") for i in range(module.budgets.NOTES_MAX_COUNT)]
    monkeypatch.setattr(module.knowledge_service, "list_notes", lambda settings, ws: full)
    status, text = await call(turn, request="please remember that", note="Running tests\nUse pytest.")
    assert status == "error" and "41 notes, over the limit of 40" in text and "retire notes" in text
    assert not (tmp_path / "memory").exists() and turn[0].remembered == []
