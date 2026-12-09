"""Held or missed: the reviewer names a change that did not stick and code checks it, and code alone
marks a change held once enough later turns were reviewed without a miss."""

from datetime import timedelta

import pytest

from apps.learning.models.learning import Miss
from apps.learning.repositories import learning
from apps.learning.services import outcomes, reviewer
from tests.helpers.accounts import _run, own
from tests.learning.conftest import A, CHAT, OTHER, T0, add_turn
from tests.learning.test_scheduler import run  # noqa: F401  (fixture)

E = "e" * 32
BEFORE = T0 - timedelta(days=1)


def entry(eid=E, at=BEFORE, target="pm", op="add", kind="note", scope="workspace", outcome=None, agent_id=A):
    return {
        "id": eid, "agent_id": agent_id, "proposal_id": None, "op": op, "kind": kind, "target": target, "problem": "p", "trigger": "correction",
        "expected": "Uses pnpm", "commit": None, "commit_note": None, "model": None, "accepted_by": "user", "before": None, "scope": scope,
        "load": "always", "at": at, "gate": None, "outcome": outcome,
    }


async def reviewed(db, chat, ids, status="done"):
    for i in ids:
        await add_turn(db, i, chat_id=chat)
    review = await learning.review_now(db, A, chat, T0)
    await learning.update_review(db, review["id"], status=status)


async def outcome_of(db, eid=E):
    return next(e for e in await learning.ledger_for(db, A, 50) if e["id"] == eid)["outcome"]


# Repository


async def test_live_changes_show_the_newest_entry_per_item_watched_or_missed(db):
    await learning.add_ledger(db, entry("1" * 32, at=BEFORE - timedelta(hours=1)))
    await learning.add_ledger(db, entry("2" * 32, at=BEFORE + timedelta(hours=1)))
    await learning.add_ledger(db, entry("3" * 32, target="held-one", outcome={"result": "held"}))
    await learning.add_ledger(db, entry("4" * 32, target="missed-one", outcome={"result": "missed", "quote": "q"}))
    await learning.add_ledger(db, entry("5" * 32, target="gone", op="retire"))
    await learning.add_ledger(db, entry("6" * 32, agent_id="b" * 32))
    assert [e["id"] for e in await learning.live_changes(db, A, 20)] == ["2" * 32, "4" * 32]


async def test_only_reviewed_turns_after_the_change_count(db):
    await reviewed(db, CHAT, ["1" * 32, "2" * 32])
    await reviewed(db, OTHER, ["3" * 32], status="due")
    assert await learning.reviewed_turns_since(db, A, BEFORE) == (2, 1)
    assert await learning.reviewed_turns_since(db, A, T0 + timedelta(hours=1)) == (0, 0)


# Held


async def test_a_change_holds_after_five_reviewed_turns_in_two_chats(db):
    await learning.add_ledger(db, entry())
    await reviewed(db, CHAT, ["1" * 32, "2" * 32, "3" * 32])
    await reviewed(db, OTHER, ["4" * 32, "5" * 32])
    await outcomes.settle(db, A, T0)
    assert (await outcome_of(db))["result"] == "held" and (await outcome_of(db))["turns"] == 5


async def test_five_turns_in_one_chat_or_unreviewed_turns_do_not_hold(db):
    await learning.add_ledger(db, entry())
    await reviewed(db, CHAT, [str(i) * 32 for i in range(1, 6)])
    await reviewed(db, OTHER, ["6" * 32], status="due")
    await outcomes.settle(db, A, T0)
    assert await outcome_of(db) is None


async def test_retires_and_missed_changes_are_never_held(db):
    await learning.add_ledger(db, entry("r" * 32, op="retire"))
    await learning.add_ledger(db, entry(outcome={"result": "missed", "quote": "q"}))
    await reviewed(db, CHAT, ["1" * 32, "2" * 32, "3" * 32])
    await reviewed(db, OTHER, ["4" * 32, "5" * 32])
    await outcomes.settle(db, A, T0)
    assert await outcome_of(db, "r" * 32) is None and (await outcome_of(db))["result"] == "missed"


# Missed, checked in code


TURNS = [{"n": 1, "prompt": "add the deps", "started_at": T0}, {"n": 2, "prompt": "No, always use pnpm here.", "started_at": T0}]


def miss(ledger_id="eeeeeeee", turn=2, quote="always use pnpm"):
    return Miss(ledger_id=ledger_id, turn=turn, quote=quote)


@pytest.mark.parametrize("bad, shown, from_n, why", [
    (miss("zzzzzzzz"), [entry()], 1, "does not name"),
    (miss("eee"), [entry()], 1, "does not name"),
    (miss(), [entry(), entry("e" * 31 + "f")], 1, "does not name"),
    (miss(turn=1), [entry()], 2, "not one under review"),
    (miss(turn=1), [entry()], 1, "quote is not"),
    (miss(), [entry(at=T0 + timedelta(hours=1))], 1, "started before"),
])
def test_a_miss_that_does_not_hold_up_is_refused(bad, shown, from_n, why):
    with pytest.raises(ValueError, match=why):
        outcomes.check_miss(bad, shown, TURNS, from_n)


def test_the_reviewer_sees_a_missed_change_with_the_users_words():
    text = reviewer.live([entry(), entry("f" * 32, target="tests", outcome={"result": "missed", "quote": "run the tests first"})])
    assert "[eeeeeeee] add note pm (scope workspace), kept 2026-11-30: Uses pnpm" in text
    assert 'MISSED, the user said: "run the tests first"' in text


async def test_a_review_records_a_miss_and_drops_what_does_not_check(run, db):  # noqa: F811
    await learning.add_ledger(db, entry())
    await db.commit()
    review, model = await run([], misses=[
        {"ledger_id": "eeeeeeee", "turn": 2, "quote": "always use pnpm"},
        {"ledger_id": "eeeeeeee", "turn": 2, "quote": "always use pnpm"},
        {"ledger_id": "zzzzzzzz", "turn": 2, "quote": "always use pnpm"},
        {"ledger_id": "eeeeeeee", "turn": 2, "quote": "always use pnpm"},
    ])
    assert "[eeeeeeee]" in model.all_messages[0][0]["content"][0]["text"]
    out = await outcome_of(db)
    assert out["result"] == "missed" and out["turn_n"] == 2 and out["quote"] == "always use pnpm" and out["review_id"] == review["id"]
    assert sorted(d["why"] for d in review["dropped"]) == [
        "it does not name one of the changes listed", "more than 3 misses", "the change was already settled",
    ]


# Route


def test_the_ledger_filters_by_outcome(client, user):
    ws = "0123456789abcdef" * 2
    own(client, user, ws)

    async def seed(db):
        await learning.add_ledger(db, entry("1" * 32, agent_id=ws))
        await learning.add_ledger(db, entry("2" * 32, agent_id=ws, outcome={"result": "held"}))
        await learning.add_ledger(db, entry("3" * 32, agent_id=ws, outcome={"result": "missed", "quote": "q"}))
        await learning.add_ledger(db, entry("4" * 32, agent_id=ws, op="retire"))

    _run(client, seed)
    ids = lambda q: [e["id"][0] for e in client.get(f"/api/agents/{ws}/ledger{q}").json()["data"]["entries"]]  # noqa: E731
    assert ids("?outcome=watching") == ["1"] and ids("?outcome=held") == ["2"] and ids("?outcome=missed") == ["3"]
    assert sorted(ids("")) == ["1", "2", "3", "4"]
    assert client.get(f"/api/agents/{ws}/ledger?outcome=lost").status_code == 422
