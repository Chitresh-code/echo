"""A whole review run with a scripted model: triggers, the call, the checks, usage and auto-accept.
The workspace's files are faked; notes are real files under the test's data dir."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker

from apps.agents.services import knowledge_service
from apps.chat.repositories import signals
from apps.learning.repositories import learning
from apps.learning.repositories import checks as check_rows
from apps.learning.services import checks, proposals, scheduler
from apps.usage.repositories.usage import usage
from core.config import get_settings
from tests.helpers.scripted_model import ScriptedModel
from tests.learning.conftest import A, CHAT, T0, add_turn

NOTE = {"op": "add", "kind": "note", "target": "pm", "content": "Package manager\nUse pnpm.", "problem": "p", "expected": "e",
        "trigger": "correction", "quote": "always use pnpm"}


def sig(turn_id, **kw):
    return {
        "turn_id": turn_id, "agent_id": A, "skills": {}, "skills_used": [], "notes": [], "agents_md": None, "ended": "done", "tool_calls": 1,
        "tool_errors": 0, "command_failures": 0, "subagent_calls": 0, "subagent_errors": 0, "retries": [], "tainted": False, "taint_sources": [],
        "tree_start": None, "tree_end": None, "agent_changed": [], "user_changed": None, "overlapped": False, "truncated": False, "ended_at": T0, **kw,
    }


@pytest.fixture
def run(db, monkeypatch, tmp_path):
    """Seeds a chat whose second message corrects the first, and returns a function that reviews it
    with the given reviewer answer."""
    settings = get_settings()
    model = ScriptedModel([[]], usage={"inputTokens": 100, "outputTokens": 20})
    monkeypatch.setattr(scheduler.credential_service, "with_key", _with_key)
    monkeypatch.setattr(scheduler, "build_model", lambda *a: model)
    monkeypatch.setattr(proposals, "read_learned", _read_learned(settings))

    async def go(answer, tainted=False, auto=False, attempts=0, checks=(), misses=(), earlier=()):
        model.replies = [[("tool", "ReviewerOutput", {"proposals": e})] for e in earlier] + [[("tool", "ReviewerOutput", {"proposals": answer, "checks": list(checks), "misses": list(misses)})]]
        await add_turn(db, "1" * 32, prompt="add the deps")
        await add_turn(db, "2" * 32, prompt="No, always use pnpm here.")
        await db.execute(sa.text("update turns set credential_id='k', model='m'"))
        await db.execute(sa.text("update agents set auto_accept_notes=:a where id=:id"), {"a": auto, "id": A})
        await signals.add(db, sig("1" * 32, tree_start="a" * 40))
        await signals.add(db, sig("2" * 32, tainted=tainted))
        review = await learning.review_now(db, A, CHAT, T0)
        await learning.update_review(db, review["id"], attempts=attempts)
        await db.commit()
        sessions = async_sessionmaker(db.bind, expire_on_commit=False)
        await scheduler._run(settings, sessions, {**review, "attempts": attempts})
        return await learning.review(db, A, review["id"]), model

    return go


async def _with_key(settings, db, owner, credential_id):
    return SimpleNamespace(provider="anthropic", base_url=None), "key"


def _read_learned(settings):
    async def read(_settings, agent_id, user_id=""):
        return proposals.Learned(None, {n.name: n.text for n in knowledge_service.list_notes(settings, agent_id)}, {})
    return read


async def test_a_correction_becomes_an_open_proposal_with_review_usage(run, db):
    review, model = await run([NOTE, {**NOTE, "quote": "words the user never said"}])
    assert review["status"] == "done" and review["model"] == "m" and [t["kind"] for t in review["triggers"]] == ["follow_up"]
    assert [d["why"] for d in review["dropped"]] == ["its quote is not in any of the user's messages"]
    [p] = await learning.proposals_for(db, A, "open", 10)
    assert p["target"] == "package-manager" and not p["tainted"]
    [row] = (await db.execute(sa.select(usage))).mappings().all()
    assert row["kind"] == "review" and row["turn_id"] == review["id"] and row["input_tokens"] == 100
    assert "always use pnpm" in model.all_messages[0][0]["content"][0]["text"]


async def test_a_change_without_its_content_goes_back_to_the_model(run, db):
    """Left optional, a small model often skipped it and the change was dropped."""
    review, model = await run([NOTE], earlier=[[{k: v for k, v in NOTE.items() if k != "content"}]])
    assert model.calls == 2 and review["status"] == "done" and review["dropped"] == []
    [p] = await learning.proposals_for(db, A, "open", 10)
    assert p["content"] == {"text": NOTE["content"]}


async def test_auto_accept_keeps_notes_only_from_untainted_chats(run, db):
    await run([NOTE], auto=True)
    [entry] = await learning.ledger_for(db, A, 10)
    assert entry["accepted_by"] == "auto" and entry["before"] == {"package-manager": None}
    assert knowledge_service.read_note(get_settings(), A, "package-manager") == "Package manager\nUse pnpm."


async def test_a_tainted_chat_is_never_auto_accepted(run, db):
    await run([NOTE], auto=True, tainted=True)
    [p] = await learning.proposals_for(db, A, "open", 10)
    assert p["tainted"] and await learning.ledger_for(db, A, 10) == []


async def test_no_trigger_skips_without_a_call(run, db, monkeypatch):
    monkeypatch.setattr(scheduler, "find_triggers", lambda *a: [])
    review, model = await run([NOTE])
    assert review["status"] == "skipped" and model.calls == 0


async def test_a_provider_error_is_retried_once(run, db, monkeypatch):
    async def boom(*a):
        raise RuntimeError("provider down")
    monkeypatch.setattr(scheduler.reviewer, "run", boom)
    review, _ = await run([NOTE])
    assert review["status"] == "due" and review["attempts"] == 1 and "trying once more" in review["error"]
    await db.execute(sa.text("delete from reviews"))
    await db.execute(sa.text("delete from turns"))
    await db.commit()
    review, _ = await run([NOTE], attempts=1)
    assert review["status"] == "failed" and "tried twice" in review["error"]


async def test_a_deleted_key_fails_with_what_to_do(run, db, monkeypatch):
    from apps.credentials.services.credential_service import _not_found

    async def gone(*a):
        raise _not_found()
    monkeypatch.setattr(scheduler.credential_service, "with_key", gone)
    review, _ = await run([NOTE])
    assert review["status"] == "failed" and "was deleted" in review["error"]


async def test_the_daily_limit_makes_a_review_wait(run, db, monkeypatch):
    monkeypatch.setattr(scheduler, "DAILY_LIMIT", -1)
    review, model = await run([NOTE])
    assert review["status"] == "due" and "reviews for the day" in review["error"] and model.calls == 0
    assert review["due_at"] > datetime.now(UTC).replace(tzinfo=None) + timedelta(minutes=30)


CHECK = {"turn": 1, "title": "Installs with pnpm", "expected": "Adds the deps with pnpm", "quote": "always use pnpm",
         "graders": [{"kind": "file", "path": "package-lock.json", "rule": "missing"}]}


async def test_a_correction_drafts_a_check_and_a_failed_pin_keeps_the_proposals(run, db, monkeypatch):
    pinned = []

    async def pin(settings, agent_id, check_id, tree):
        if pinned:
            raise checks._snapshot_missing()
        pinned.append(tree)
        return "f" * 40

    monkeypatch.setattr(checks, "pin", pin)
    bad = {**CHECK, "graders": [{"kind": "command"}]}
    review, _ = await run([NOTE], tainted=True, checks=[CHECK, {**CHECK, "title": "Again"}, bad])
    assert review["status"] == "done" and pinned == ["a" * 40]
    assert [(d["target"], d["why"][:24]) for d in review["dropped"]] == [
        ("check: Installs with pnpm", "more than 2 checks"),
        ("check: Again", "The workspace as it was "),
    ]
    [draft] = await check_rows.list_for(db, A, "draft", 10)
    assert draft["prompt"] == "add the deps" and draft["tainted"] and draft["review_id"] == review["id"]
    assert len(await learning.proposals_for(db, A, "open", 10)) == 1


async def test_a_malformed_check_drops_only_itself(run, db, monkeypatch):
    review, _ = await run([NOTE], checks=[{**CHECK, "graders": [{"kind": "file", "path": "../x", "rule": "exists"}]}])
    assert review["status"] == "done" and review["dropped"][0]["why"].startswith("a grader is not valid")
    assert len(await learning.proposals_for(db, A, "open", 10)) == 1
