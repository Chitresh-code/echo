from datetime import timedelta

from apps.chat.repositories import chats
from apps.learning.repositories import learning
from core.db import as_utc
from tests.learning.conftest import A, B, CHAT, OTHER, T0, add_turn

LATER = T0 + timedelta(minutes=10)


async def ids(db, agent=A):
    return [(r["status"], r["from_n"], r["to_n"]) for r in await learning.reviews_for(db, agent)]


async def test_each_turn_grows_the_due_review_and_pushes_it_back(db):
    await add_turn(db, "1" * 32)
    await learning.mark_due(db, A, CHAT, "1" * 32, LATER, T0)
    await add_turn(db, "2" * 32)
    await learning.mark_due(db, A, CHAT, "2" * 32, LATER + timedelta(minutes=1), T0)
    [r] = await learning.reviews_for(db, A)
    assert (r["from_n"], r["to_n"], as_utc(r["due_at"])) == (1, 2, LATER + timedelta(minutes=1))
    assert await learning.claim_due(db, LATER) is None
    claimed = await learning.claim_due(db, LATER + timedelta(minutes=1))
    assert claimed["status"] == "running" and await learning.claim_due(db, LATER + timedelta(minutes=1)) is None


async def test_a_turn_during_a_running_review_makes_a_new_one(db):
    await add_turn(db, "1" * 32)
    await learning.mark_due(db, A, CHAT, "1" * 32, T0, T0)
    await learning.claim_due(db, T0)
    await add_turn(db, "2" * 32)
    await learning.mark_due(db, A, CHAT, "2" * 32, LATER, T0)
    assert sorted(await ids(db)) == [("due", 2, 2), ("running", 1, 1)]


async def test_a_turn_of_another_workspace_is_not_marked(db):
    await add_turn(db, "1" * 32, agent_id=B)
    await learning.mark_due(db, A, CHAT, "1" * 32, T0, T0)
    assert await ids(db) == [] and await ids(db, B) == []


async def test_review_now_covers_the_turns_after_the_last_review(db):
    for n in "12":
        await add_turn(db, n * 32)
    await add_turn(db, "3" * 32, ended=False)
    first = await learning.review_now(db, A, CHAT, T0)
    assert (first["from_n"], first["to_n"]) == (1, 2)
    await learning.update_review(db, first["id"], status="done")
    assert await learning.review_now(db, A, CHAT, T0) is None
    await chats.end_turn(db, "3" * 32, "done", None, False, T0)
    again = await learning.review_now(db, A, CHAT, T0)
    assert (again["from_n"], again["to_n"]) == (3, 3)
    await learning.update_review(db, again["id"], status="failed")
    retry = await learning.review_now(db, A, CHAT, T0)
    assert (retry["from_n"], retry["to_n"]) == (3, 3) and retry["id"] != again["id"]


async def test_restart_puts_running_reviews_back_to_due(db):
    await add_turn(db, "1" * 32)
    await learning.mark_due(db, A, CHAT, "1" * 32, T0, T0)
    await learning.claim_due(db, T0)
    assert await learning.reset_running(db, LATER) == 1
    assert await learning.next_due_at(db) == LATER


async def test_reads_are_scoped_to_the_workspace(db):
    await add_turn(db, "1" * 32)
    review = await learning.review_now(db, A, CHAT, T0)
    assert await learning.review(db, B, review["id"]) is None
    row = {
        "id": "p" * 32, "review_id": review["id"], "agent_id": A, "chat_id": CHAT, "op": "add", "kind": "note", "target": "x",
        "sources": [], "content": {"text": "x"}, "base": {}, "problem": "p", "expected": "e", "trigger": "correction", "quote": "q",
        "checked_against": [], "scope": "workspace", "tainted": False, "status": "open", "created_at": T0,
    }
    await learning.add_proposals(db, [row])
    assert await learning.proposal(db, B, "p" * 32) is None
    assert not await learning.decide(db, B, "p" * 32, "rejected", T0, "no")
    assert await learning.decide(db, A, "p" * 32, "rejected", T0, "no")
    assert not await learning.decide(db, A, "p" * 32, "accepted", T0)
    await learning.add_policy(db, {"id": "w" * 32, "agent_id": A, "proposal_id": "p" * 32, "reason": "no", "at": T0})
    assert not await learning.delete_policy(db, B, "w" * 32) and await learning.delete_policy(db, A, "w" * 32)


async def test_chat_turns_and_other_chats_first_prompts(db):
    await add_turn(db, "1" * 32, prompt="first here")
    await add_turn(db, "2" * 32, prompt="second here")
    await add_turn(db, "3" * 32, chat_id=OTHER, prompt="other first")
    await add_turn(db, "4" * 32, chat_id=OTHER, prompt="other second")
    turns = await learning.chat_turns(db, A, CHAT, 2, 10)
    assert [t["prompt"] for t in turns] == ["first here", "second here"] and turns[0]["signals"] is None
    assert await learning.first_prompts(db, A, CHAT, T0, 10) == ["other first"]


async def test_deleting_the_chat_deletes_reviews_and_proposals_but_not_the_ledger(db):
    await add_turn(db, "1" * 32)
    review = await learning.review_now(db, A, CHAT, T0)
    await learning.add_ledger(db, {
        "id": "l" * 32, "agent_id": A, "proposal_id": "p" * 32, "op": "add", "kind": "note", "target": "x", "problem": "p",
        "trigger": "correction", "expected": "e", "commit": None, "commit_note": None, "model": None, "accepted_by": "user", "before": None, "at": T0,
    })
    await db.commit()
    await chats.delete(db, A, CHAT)
    await db.commit()
    assert await learning.review(db, A, review["id"]) is None
    assert len(await learning.ledger_for(db, A, 10)) == 1
