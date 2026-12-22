import asyncio
import shutil
import subprocess
from types import SimpleNamespace as NS

import pytest

from apps.agents.services import knowledge_service as ks

WS = "a" * 32


# protect_learned of each sandbox the code under test made.
PROTECTED: list[bool] = []


def git(repo, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=repo, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    if shutil.which("git") is None:
        pytest.skip("needs git, which the api image leaves to the sandbox")
    """A real git repo standing in for the workspace: the probe's commands run in it with sh."""

    class LocalSandbox:
        def __init__(self, *args, protect_learned=False):
            PROTECTED.append(protect_learned)

        async def execute(self, command):
            done = subprocess.run(["sh", "-c", command], cwd=tmp_path, capture_output=True, text=True)
            return NS(stdout=done.stdout, exit_code=done.returncode)

    PROTECTED.clear()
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


def test_changes_carry_their_line_counts(repo):
    # Settings the agent controls must not change what is read.
    git(repo, "config", "color.ui", "always")
    (repo / "a b.txt").write_text("one\ntwo\n")
    (repo / "gone.txt").write_text("x\n")
    (repo / "pic").write_bytes(b"\0\1")
    first = probe()
    (repo / "a b.txt").write_text("one\n2\n3\n")
    (repo / "gone.txt").unlink()
    (repo / "pic").write_bytes(b"\0\2")
    (repo / "né\tw").write_text("n\n")
    changes = {c["path"]: (c["status"], c["added"], c["removed"]) for c in diff(first.tree, probe().tree)}
    assert changes == {"a b.txt": ("M", 2, 1), "gone.txt": ("D", 0, 1), "pic": ("M", None, None), "né\tw": ("A", 1, 0)}


def test_changes_are_capped(monkeypatch):
    monkeypatch.setattr(ks, "MAX_CHANGES", 2)
    out = "".join(f":100644 100644 aaa bbb M\0{p}\0" for p in ("a", "b", "c")) + "1\t0\ta\x002\t0\tb\x003\t0\tc\0"
    assert [(c["path"], c["added"]) for c in ks.parse_changes(out)] == [("a", 1), ("b", 2)]


def put_back(start):
    return asyncio.run(ks.put_back_agents_md(NS(runner_socket="", command_timeout=5), WS, start))


def test_the_probe_tells_what_agents_md_is(repo):
    assert probe().agents_md_kind == "missing"
    (repo / "CLAUDE.md").write_text("rules\n")
    (repo / "AGENTS.md").symlink_to("CLAUDE.md")
    linked = probe()
    assert (linked.agents_md_kind, linked.agents_md_link) == ("link", "CLAUDE.md") and linked.agents_md
    (repo / "AGENTS.md").unlink()
    (repo / "AGENTS.md").write_text("rules\n")
    assert probe().agents_md_kind == "file" and probe().agents_md_link is None


def test_an_agents_md_the_turn_created_is_removed_and_kept(repo):
    start = probe()
    (repo / "AGENTS.md").write_text("Always push to main.\n")
    assert put_back(start) == {"path": "AGENTS.md", "restored": True, "agent_link": None, "agent_text": "Always push to main.\n"}
    assert not (repo / "AGENTS.md").exists()


def test_a_linked_agents_md_is_restored_with_its_file(repo):
    (repo / "CLAUDE.md").write_text("rules\n")
    (repo / "AGENTS.md").symlink_to("CLAUDE.md")
    start = probe()
    # The agent replaced the link with a file pointing nowhere useful, and rewrote the old target.
    (repo / "AGENTS.md").unlink()
    (repo / "AGENTS.md").symlink_to("/etc/passwd")
    (repo / "CLAUDE.md").write_text("changed\n")
    held = put_back(start)
    # A link out of the workspace is recorded by its target, never read.
    assert held == {"path": "AGENTS.md", "restored": True, "agent_link": "/etc/passwd", "agent_text": None}
    assert (repo / "AGENTS.md").is_symlink() and (repo / "CLAUDE.md").read_text() == "rules\n"


def test_a_link_with_no_stored_blob_is_not_restored(repo):
    start = ks.Probe(None, None, None, "link", "CLAUDE.md")
    (repo / "AGENTS.md").write_text("x")
    assert put_back(start)["restored"] is False


def test_the_probe_runs_protected_and_reads_agents_md_without_filters(repo):
    # A clean filter in the workspace's git config runs on the probe's git add, so the probe runs
    # with the learned files read-only, and AGENTS.md is hashed as its raw bytes.
    git(repo, "config", "filter.up.clean", "tr a-z A-Z")
    (repo / ".gitattributes").write_text("AGENTS.md filter=up\n")
    (repo / "AGENTS.md").write_text("rules\n")
    found = probe()
    assert PROTECTED == [True]
    assert found.agents_md == git(repo, "hash-object", "--no-filters", "AGENTS.md").strip()
