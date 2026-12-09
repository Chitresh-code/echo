"""Gate trials run on a frozen copy of the learned state: the `with` arm gets the change, the `without`
arm does not, and nothing real changes. The runner is faked by owner id; notes are real files."""

import dataclasses
from types import SimpleNamespace

import pytest

from apps.agents.services import agent_service, knowledge_service
from apps.chat.services import agent_factory
from apps.chat.services.delegation import Delegation
from apps.credentials.services import providers
from apps.learning.services import proposals, trials
from core.config import get_settings
from core.errors import AppError

WS, USER, WITH, WITHOUT = "a" * 32, "b" * 32, "c" * 32, "d" * 32
SKILL = "---\nname: {name}\ndescription: d\n---\nsteps"


@pytest.fixture
def state(tmp_path, monkeypatch):
    """Workspace files and user skills by owner id, standing in for the runner."""
    files = {WS: {"AGENTS.md": "Be brief.", ".agent/skills/release/SKILL.md": SKILL.format(name="release")}}
    user_skills = {USER: {"mine": {"SKILL.md": SKILL.format(name="mine")}}}

    async def read_file(settings, owner, path):
        if path not in files.get(owner, {}):
            raise AppError(404, "file_not_found", "no")
        return SimpleNamespace(content=files[owner][path])

    async def write_file(settings, owner, path, text, create=False):
        files.setdefault(owner, {})[path] = text

    async def read_skills(settings, owner):
        found = {p.split("/")[2]: t for p, t in files.get(owner, {}).items() if p.startswith(".agent/skills/") and p.endswith("/SKILL.md")}
        return found, False

    async def remove(settings, owner, names):
        files[owner] = {p: t for p, t in files.get(owner, {}).items() if not any(p.startswith(f".agent/skills/{n}/") for n in names)}
        return []

    async def commit(settings, owner, paths, message):
        return None, None

    async def read_user(settings, owner):
        return {n: dict(f) for n, f in user_skills.get(owner, {}).items()}

    async def put_user(settings, owner, name, skill_files):
        user_skills.setdefault(owner, {})[name] = dict(skill_files)

    async def delete_user(settings, owner, name):
        user_skills.get(owner, {}).pop(name, None)

    monkeypatch.setattr(agent_service, "read_file", read_file)
    monkeypatch.setattr(agent_service, "write_file", write_file)
    monkeypatch.setattr(knowledge_service, "read_skills", read_skills)
    monkeypatch.setattr(knowledge_service, "read_user_skills", read_user)
    monkeypatch.setattr(knowledge_service, "put_user_skill", put_user)
    monkeypatch.setattr(knowledge_service, "delete_user_skill", delete_user)
    monkeypatch.setattr(proposals, "_remove_workspace_skills", remove)
    monkeypatch.setattr(proposals, "_commit", commit)
    settings = dataclasses.replace(get_settings(), data_dir=tmp_path)
    knowledge_service.write_note(settings, WS, "use-pnpm", "Use pnpm", "workspace", "always")
    knowledge_service.write_note(settings, USER, "tabs", "Use tabs", "user", "always")
    return settings, files, user_skills


def change(kind, scope, op="add", target="new-one", content=None, base=None):
    if content is None and op != "retire":
        content = {"files": {"SKILL.md": SKILL.format(name=target)}} if kind == "skill" else {"text": "Run the tests first"}
    return {
        "id": "p" * 32, "op": op, "kind": kind, "target": target, "sources": [], "content": content, "scope": scope, "load": "always",
        "base": base or {}, "status": "gating", "gate": {"run_id": "r" * 32, "content": None, "scope": None, "load": None, "by": "u"},
    }


def seen(settings, files, user_skills, owner):
    """Everything learned that `owner` holds, by kind."""
    return {
        "agents_md": files.get(owner, {}).get("AGENTS.md"),
        "skills": sorted(p.split("/")[2] for p in files.get(owner, {}) if p.startswith(".agent/skills/")),
        "notes": sorted(n.name for n in knowledge_service.list_notes(settings, owner)),
        "user_notes": sorted(n.name for n in knowledge_service.list_notes(settings, owner, "user")),
        "user_skills": sorted(user_skills.get(owner, {})),
    }


@pytest.mark.parametrize("proposal, field, name", [
    (change("skill", "workspace"), "skills", "new-one"),
    (change("agents_md", "workspace", op="update", target="AGENTS.md", content={"text": "Run the tests first"}, base={"agents_md:AGENTS.md": "Be brief."}), "agents_md", None),
    (change("note", "user", target="run-tests"), "user_notes", "run-tests"),
    (change("skill", "user"), "user_skills", "new-one"),
    (change("skill", "user", op="retire", target="mine", base={"user:skill:mine": SKILL.format(name="mine")}), "user_skills", "mine"),
])
async def test_only_the_with_copy_sees_the_change_and_real_state_is_untouched(state, proposal, field, name):
    settings, files, user_skills = state
    # The runner's copy brings the workspace's committed learned files, which the fake copies here.
    for copy in (WITH, WITHOUT):
        files[copy] = dict(files[WS])
        await trials.freeze(settings, WS, USER, copy)
    real = (seen(settings, files, user_skills, WS), seen(settings, files, user_skills, USER))
    await trials._apply_to_copy(settings, WITH, proposal)
    with_, without = seen(settings, files, user_skills, WITH), seen(settings, files, user_skills, WITHOUT)
    assert with_ != without
    if field == "agents_md":
        assert with_["agents_md"] == "Run the tests first" and without["agents_md"] == "Be brief."
    elif proposal["op"] == "retire":
        assert name not in with_[field] and name in without[field]
    else:
        assert name in with_[field] and name not in without[field]
    assert without["notes"] == ["use-pnpm"] and without["user_notes"] == ["tabs"] and without["user_skills"] == ["mine"]
    assert (seen(settings, files, user_skills, WS), seen(settings, files, user_skills, USER)) == real


async def test_a_change_the_copy_rejects_is_a_trial_error(state):
    settings, files, _ = state
    files[WITH] = dict(files[WS])
    await trials.freeze(settings, WS, USER, WITH)
    with pytest.raises(trials.TrialError, match="could not be applied"):
        await trials._apply_to_copy(settings, WITH, change("skill", "user", target="mine"))


async def test_forget_copy_removes_the_frozen_notes(state, monkeypatch):
    settings, _, _ = state
    deleted = []

    async def delete_copy(socket, workspace):
        deleted.append(workspace)

    monkeypatch.setattr(trials, "delete_copy", delete_copy)
    await trials.freeze(settings, WS, USER, WITH)
    assert knowledge_service.notes_dir(settings, WITH, "user").is_dir()
    await trials.forget_copy(settings, WITH)
    assert deleted == [WITH] and not any(knowledge_service.notes_dir(settings, WITH, s, l).exists() for s, l in knowledge_service.NOTE_FOLDERS)
    assert knowledge_service.notes_dir(settings, USER, "user").is_dir()


def test_a_gate_trial_loads_notes_and_user_skills_from_its_copy():
    calls = []
    real = agent_factory.create_harness
    agent_factory.create_harness = lambda **kw: calls.append(kw) or real(**kw)
    try:
        side = providers.build_side_model("anthropic", "test-key", None, None)
        model = providers.build_model("anthropic", "test-key", None, "claude-sonnet-5-5")
        agent = agent_factory.build_agent(
            get_settings(), WITH, "e" * 32, model, "anthropic/claude-sonnet-5-5", side, "A", "", delegation=Delegation(lambda sse: None),
            user_id=USER, trial_of=WS, learned=True, learned_owner=WITH,
        )
    finally:
        agent_factory.create_harness = real
    stores = calls[0]["memory"]["stores"]
    assert agent.sandbox.user_id == WITH and calls[0]["skills"][0] == agent_factory.USER_SKILLS_DIR
    assert all(not s.writable for s in stores) and len(stores) == 2
