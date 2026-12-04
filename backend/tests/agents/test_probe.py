import asyncio
import subprocess
from types import SimpleNamespace as NS

import pytest

from apps.agents.services import knowledge_service as ks

WS = "a" * 32


def git(repo, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=repo, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A real git repo standing in for the workspace: the probe's commands run in it with sh."""

    class LocalSandbox:
        def __init__(self, *args):
            pass

        async def execute(self, command):
            done = subprocess.run(["sh", "-c", command], cwd=tmp_path, capture_output=True, text=True)
            return NS(stdout=done.stdout, exit_code=done.returncode)

    monkeypatch.setattr(ks, "RunnerSandbox", LocalSandbox)
    git(tmp_path, "init", "-q")
    return tmp_path


def probe():
    return asyncio.run(ks.probe(NS(runner_socket="", command_timeout=5), WS))


def diff(a, b):
    return asyncio.run(ks.tree_diff(NS(runner_socket="", command_timeout=5), WS, a, b))


def test_the_tree_covers_untracked_files_and_leaves_the_users_staging_alone(repo):
    (repo / ".gitignore").write_text("secret.txt\n")
    (repo / "a.txt").write_text("one")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-qm", "first")
    (repo / "staged.txt").write_text("s")
    git(repo, "add", "staged.txt")
    status = git(repo, "status", "--porcelain")
    first = probe()
    assert first.tree and first.agents_md is None
    (repo / "a.txt").write_text("two")
    (repo / "new.txt").write_text("n")
    (repo / "secret.txt").write_text("ignored")
    (repo / "AGENTS.md").write_text("# rules")
    second = probe()
    assert second.agents_md == git(repo, "hash-object", "AGENTS.md").strip()
    changes = {c["path"]: c["status"] for c in diff(first.tree, second.tree)}
    assert changes == {"a.txt": "M", "new.txt": "A", "AGENTS.md": "A"}
    # The user's index is exactly as it was: staged.txt staged, nothing else added.
    assert git(repo, "diff", "--cached", "--name-only").split() == ["staged.txt"]
    assert "?? new.txt" in git(repo, "status", "--porcelain") and status.startswith("A  staged.txt")


def test_a_repo_with_no_commits_still_gets_a_tree(repo):
    (repo / "x").write_text("x")
    assert probe().tree
    assert diff(probe().tree, probe().tree) == []


def test_unknown_or_missing_trees_give_none(repo):
    assert diff(None, "a" * 40) is None
    assert diff("a" * 40, "b" * 40) is None  # not in the repo
    assert diff("; rm -rf /", "b" * 40) is None


def test_parsing_keeps_a_failed_section_apart():
    out = "@@skills\nabc  .agent/skills/r/SKILL.md\n@@skills-ok\n@@agents_md\n@@tree\n" + "f" * 40 + "\n"
    assert ks.parse_probe(out) == ks.Probe({".agent/skills/r/SKILL.md": "abc"}, None, "f" * 40)
    # The skills section failed (no ok marker) and git printed an error, not a tree.
    failed = ks.parse_probe("@@skills\n@@agents_md\n" + "1" * 40 + "\n@@tree\nfatal: not a git repository\n")
    assert failed == ks.Probe(None, "1" * 40, None)
    assert ks.parse_probe("") == ks.Probe(None, None, None)


def test_name_status_is_capped(monkeypatch):
    monkeypatch.setattr(ks, "MAX_CHANGES", 2)
    assert ks.parse_name_status("M\0a b\0A\0c\0D\0d\0") == [{"path": "a b", "status": "M"}, {"path": "c", "status": "A"}]
