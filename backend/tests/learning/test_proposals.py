import pytest

from apps.learning.models.learning import ProposedChange
from apps.learning.services.proposals import Learned, check, edited, note_name, stale
from core.errors import AppError

SKILL = "---\nname: release\ndescription: Cut a release.\n---\nSteps."
PROMPTS = ["No, always use pnpm in this repo, never npm.", "thanks"]


def learned(**kw):
    return Learned(kw.get("agents_md"), kw.get("notes", {"use-pnpm": "Use pnpm"}), kw.get("skills", {"release": SKILL}))


def change(**kw):
    base = {"op": "add", "kind": "note", "target": "x", "content": "Package manager\nUse pnpm, not npm.", "problem": "p", "expected": "e",
            "trigger": "correction", "quote": "always use pnpm in this repo"}
    return ProposedChange(**{**base, **kw})


def test_a_note_resting_on_the_users_words_is_kept_with_its_base():
    row = check(change(), PROMPTS, {"follow_up"}, learned())
    assert row["target"] == "package-manager" and row["content"] == {"text": "Package manager\nUse pnpm, not npm."}
    assert row["base"] == {"note:package-manager": None}


@pytest.mark.parametrize("kw, found, why", [
    ({"quote": "use yarn everywhere please"}, {"follow_up"}, "quote"),
    ({"quote": "pnpm"}, {"follow_up"}, "quote"),
    ({}, {"user_edit"}, "trigger"),
    ({"op": "retire", "target": "nope"}, {"follow_up"}, "does not exist"),
    ({"content": "Use pnpm"}, {"follow_up"}, "already exists"),
    ({"op": "merge", "target": "use-pnpm", "sources": []}, {"follow_up"}, "merge"),
    ({"kind": "skill", "target": "Bad Name"}, {"follow_up"}, "skill name"),
    ({"kind": "skill", "op": "update", "target": "release", "content": "no front matter"}, {"follow_up"}, "SKILL.md"),
    ({"kind": "agents_md", "op": "retire"}, {"follow_up"}, "AGENTS.md"),
    ({"content": "x" * 4001}, {"follow_up"}, "at most"),
])
def test_proposals_that_fail_a_check_are_dropped(kw, found, why):
    with pytest.raises(ValueError, match=why):
        check(change(**kw), PROMPTS, found, learned())


def test_a_merge_and_a_retire_record_every_item_they_touch():
    now = learned(notes={"a": "A", "b": "B"})
    merged = check(change(op="merge", target="a", sources=["b"], content="A and B"), PROMPTS, {"follow_up"}, now)
    assert merged["base"] == {"note:a": "A", "note:b": "B"} and merged["sources"] == ["b"]
    retired = check(change(op="retire", target="b", content=""), PROMPTS, {"follow_up"}, now)
    assert retired["content"] is None


def test_stale_when_a_target_changed_since():
    row = check(change(op="update", target="use-pnpm", content="Use pnpm always"), PROMPTS, {"follow_up"}, learned())
    assert not stale(row, learned())
    assert stale(row, learned(notes={"use-pnpm": "edited by the user"}))


def test_an_update_of_something_that_does_not_exist_is_an_add():
    row = check(change(op="update", target="package rules"), PROMPTS, {"follow_up"}, learned())
    assert row["op"] == "add" and row["target"] == "package-manager" and row["base"] == {"note:package-manager": None}
    assert check(change(op="update", target="use-pnpm"), PROMPTS, {"follow_up"}, learned())["op"] == "update"


def test_edited_content_is_checked_like_the_reviewers():
    row = check(change(), PROMPTS, {"follow_up"}, learned())
    assert edited(row, {"text": "New title\nbody"}, learned()) == {"text": "New title\nbody"}
    with pytest.raises(AppError, match="was added meanwhile"):
        edited(row, {"text": "t"}, learned(notes={"package-manager": "x"}))
    skill = check(change(kind="skill", op="update", target="release", content=SKILL + " More."), PROMPTS, {"follow_up"}, learned())
    with pytest.raises(AppError, match="SKILL.md"):
        edited(skill, {"files": {"SKILL.md": "broken"}}, learned())
    with pytest.raises(AppError, match="map each path"):
        edited(skill, {"files": 5}, learned())


def test_note_names_match_the_memory_store():
    assert note_name("# Use PNPM, not npm!") == "use-pnpm-not-npm"


async def test_a_note_merge_writes_the_target_and_removes_the_sources():
    from apps.agents.services import knowledge_service
    from apps.learning.services.proposals import apply
    from core.config import get_settings

    settings, ws = get_settings(), "0123456789abcdef" * 2
    knowledge_service.write_note(settings, ws, "a", "A")
    knowledge_service.write_note(settings, ws, "b", "B")
    row = check(change(op="merge", target="a", sources=["b"], content="A and B"), PROMPTS, {"follow_up"}, learned(notes={"a": "A", "b": "B"}))
    before, commit, _ = await apply(settings, ws, "", row, row["content"], "l1")
    assert before == {"a": "A", "b": "B"} and commit is None
    assert knowledge_service.read_note(settings, ws, "a") == "A and B" and knowledge_service.read_note(settings, ws, "b") is None
