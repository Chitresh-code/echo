"""Reviews, proposals, the ledger of accepted changes and the write policy. Every read takes the
workspace id, and routes only pass a workspace the user owns, so a row is reachable only through its
own workspace. Status changes are conditional updates, so two loops or two tabs cannot both win."""

import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from apps.chat.repositories.chats import turn_events, turns
from apps.chat.repositories.signals import turn_signals, turn_tool_calls
from core.db import as_utc, metadata

reviews = sa.Table(
    "reviews", metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("agent_id", sa.String),
    sa.Column("chat_id", sa.String),
    sa.Column("from_n", sa.Integer),
    sa.Column("to_n", sa.Integer),
    sa.Column("status", sa.String),
    sa.Column("due_at", sa.DateTime(timezone=True)),
    sa.Column("attempts", sa.Integer),
    sa.Column("triggers", sa.JSON),
    sa.Column("model", sa.String),
    sa.Column("tainted", sa.Boolean),
    sa.Column("dropped", sa.JSON),
    sa.Column("error", sa.Text),
    sa.Column("usage", sa.JSON),
    sa.Column("created_at", sa.DateTime(timezone=True)),
    sa.Column("started_at", sa.DateTime(timezone=True)),
    sa.Column("ended_at", sa.DateTime(timezone=True)),
)
proposals = sa.Table(
    "proposals", metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("review_id", sa.String),
    sa.Column("agent_id", sa.String),
    sa.Column("chat_id", sa.String),
    sa.Column("op", sa.String),
    sa.Column("kind", sa.String),
    sa.Column("target", sa.String),
    sa.Column("sources", sa.JSON),
    sa.Column("content", sa.JSON),
    sa.Column("base", sa.JSON),
    sa.Column("problem", sa.Text),
    sa.Column("expected", sa.Text),
    sa.Column("trigger", sa.String),
    sa.Column("quote", sa.Text),
    sa.Column("checked_against", sa.JSON),
    sa.Column("scope", sa.String),
    sa.Column("load", sa.String),
    sa.Column("over_budget", sa.JSON),
    sa.Column("tainted", sa.Boolean),
    sa.Column("status", sa.String),
    sa.Column("reason", sa.Text),
    sa.Column("created_at", sa.DateTime(timezone=True)),
    sa.Column("decided_at", sa.DateTime(timezone=True)),
    sa.Column("gate", sa.JSON),
)
ledger = sa.Table(
    "ledger", metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("agent_id", sa.String),
    sa.Column("proposal_id", sa.String),
    sa.Column("op", sa.String),
    sa.Column("kind", sa.String),
    sa.Column("target", sa.String),
    sa.Column("problem", sa.Text),
    sa.Column("trigger", sa.String),
    sa.Column("expected", sa.Text),
    sa.Column("commit", sa.String),
    sa.Column("commit_note", sa.Text),
    sa.Column("model", sa.String),
    sa.Column("accepted_by", sa.String),
    sa.Column("before", sa.JSON),
    sa.Column("scope", sa.String),
    sa.Column("load", sa.String),
    sa.Column("at", sa.DateTime(timezone=True)),
    sa.Column("gate", sa.JSON),
    # A Python None is stored as SQL NULL, not JSON null, so "still watched" is one IS NULL test.
    sa.Column("outcome", sa.JSON(none_as_null=True)),
)
write_policy = sa.Table(
    "write_policy", metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("agent_id", sa.String),
    sa.Column("proposal_id", sa.String),
    sa.Column("reason", sa.Text),
    sa.Column("at", sa.DateTime(timezone=True)),
)


def new_id() -> str:
    return uuid.uuid4().hex


# Reviews


async def mark_due(db: AsyncSession, agent_id: str, chat_id: str, turn_id: str, due_at: datetime, now: datetime) -> None:
    """Makes the chat's review due at `due_at`, covering the turn. A review still waiting for its
    time grows to cover the new turn; one already running stays as it is and a new one is made."""
    n = (await db.execute(sa.select(turns.c.n).where(turns.c.id == turn_id, turns.c.agent_id == agent_id))).scalar()
    if n is None:
        return
    query = sa.select(reviews.c.id).where(reviews.c.agent_id == agent_id, reviews.c.chat_id == chat_id, reviews.c.status == "due")
    if (found := (await db.execute(query)).scalar()) is not None:
        values = {"to_n": sa.func.max(reviews.c.to_n, n), "due_at": due_at}
        await db.execute(reviews.update().where(reviews.c.id == found, reviews.c.status == "due").values(**values))
        return
    await db.execute(reviews.insert().values(
        id=new_id(), agent_id=agent_id, chat_id=chat_id, from_n=n, to_n=n, status="due", due_at=due_at, attempts=0,
        triggers=[], tainted=False, dropped=[], created_at=now,
    ))


async def review_now(db: AsyncSession, agent_id: str, chat_id: str, now: datetime) -> dict | None:
    """Makes the chat's due review due now, or a new one covering the turns after its last review
    that did not fail, so a review that failed (a deleted key, say) can be asked for again. None when
    there is no turn left to review."""
    last = (await db.execute(sa.select(sa.func.max(reviews.c.to_n)).where(reviews.c.agent_id == agent_id, reviews.c.chat_id == chat_id, reviews.c.status.not_in(("due", "failed"))))).scalar()
    query = sa.select(sa.func.min(turns.c.n), sa.func.max(turns.c.n)).where(turns.c.agent_id == agent_id, turns.c.chat_id == chat_id, turns.c.ended_at.is_not(None))
    if last is not None:
        query = query.where(turns.c.n > last)
    first, latest = (await db.execute(query)).one()
    if latest is None:
        return None
    due = (await db.execute(sa.select(reviews.c.id).where(reviews.c.agent_id == agent_id, reviews.c.chat_id == chat_id, reviews.c.status == "due"))).scalar()
    if due is not None:
        await db.execute(reviews.update().where(reviews.c.id == due).values(from_n=sa.func.min(reviews.c.from_n, first), to_n=latest, due_at=now, error=None))
        review_id = due
    else:
        review_id = new_id()
        await db.execute(reviews.insert().values(
            id=review_id, agent_id=agent_id, chat_id=chat_id, from_n=first, to_n=latest, status="due", due_at=now, attempts=0,
            triggers=[], tainted=False, dropped=[], created_at=now,
        ))
    return await review(db, agent_id, review_id)


async def claim_due(db: AsyncSession, now: datetime) -> dict | None:
    """Takes the earliest review that is due, marking it running. None when none is due."""
    query = sa.select(reviews).where(reviews.c.status == "due", reviews.c.due_at <= now).order_by(reviews.c.due_at).limit(1)
    row = (await db.execute(query)).mappings().first()
    if row is None:
        return None
    claimed = await db.execute(reviews.update().where(reviews.c.id == row["id"], reviews.c.status == "due").values(status="running", started_at=now))
    return {**row, "status": "running", "started_at": now} if claimed.rowcount == 1 else None


async def next_due_at(db: AsyncSession) -> datetime | None:
    at = (await db.execute(sa.select(sa.func.min(reviews.c.due_at)).where(reviews.c.status == "due"))).scalar()
    return as_utc(at) if at else None


async def update_review(db: AsyncSession, review_id: str, **values) -> None:
    await db.execute(reviews.update().where(reviews.c.id == review_id).values(**values))


async def reset_running(db: AsyncSession, now: datetime) -> int:
    """Reviews the last api process was running when it stopped; they run again."""
    return (await db.execute(reviews.update().where(reviews.c.status == "running").values(status="due", due_at=now))).rowcount


async def started_since(db: AsyncSession, agent_id: str, since: datetime) -> int:
    query = sa.select(sa.func.count()).select_from(reviews).where(reviews.c.agent_id == agent_id, reviews.c.started_at >= since)
    return (await db.execute(query)).scalar_one()


async def review(db: AsyncSession, agent_id: str, review_id: str) -> dict | None:
    row = (await db.execute(sa.select(reviews).where(reviews.c.agent_id == agent_id, reviews.c.id == review_id))).mappings().first()
    return dict(row) if row else None


async def reviews_for(db: AsyncSession, agent_id: str, chat_id: str | None = None, limit: int = 50) -> list[dict]:
    query = sa.select(reviews).where(reviews.c.agent_id == agent_id)
    if chat_id is not None:
        query = query.where(reviews.c.chat_id == chat_id)
    return [dict(r) for r in (await db.execute(query.order_by(reviews.c.created_at.desc()).limit(limit))).mappings()]


# What a review reads


async def chat_turns(db: AsyncSession, agent_id: str, chat_id: str, to_n: int, limit: int) -> list[dict]:
    """The chat's newest `limit` turns up to `to_n`, oldest first, each with its events, signals
    (None when not recorded) and tool calls."""
    query = (
        sa.select(turns.c.n, turns.c.id, turns.c.prompt, turns.c.model, turns.c.effort, turns.c.status, turns.c.credential_id, turns.c.started_at, turns.c.ended_at)
        .where(turns.c.agent_id == agent_id, turns.c.chat_id == chat_id, turns.c.n <= to_n)
        .order_by(turns.c.n.desc()).limit(limit)
    )
    rows = [dict(r) for r in (await db.execute(query)).mappings()][::-1]
    ids = [r["id"] for r in rows]
    if not ids:
        return rows
    events: dict[str, list] = {}
    for r in await db.execute(sa.select(turn_events).where(turn_events.c.turn_id.in_(ids)).order_by(turn_events.c.turn_id, turn_events.c.seq)):
        events.setdefault(r.turn_id, []).append((r.event, r.data))
    found = {r["turn_id"]: dict(r) for r in (await db.execute(sa.select(turn_signals).where(turn_signals.c.turn_id.in_(ids)))).mappings()}
    calls: dict[str, list] = {}
    for r in (await db.execute(sa.select(turn_tool_calls).where(turn_tool_calls.c.turn_id.in_(ids)).order_by(turn_tool_calls.c.turn_id, turn_tool_calls.c.seq))).mappings():
        calls.setdefault(r["turn_id"], []).append(dict(r))
    for row in rows:
        row["events"], row["signals"], row["calls"] = events.get(row["id"], []), found.get(row["id"]), calls.get(row["id"], [])
    return rows


async def first_prompts(db: AsyncSession, agent_id: str, except_chat: str, since: datetime, limit: int) -> list[str]:
    """The first message of each other chat of the workspace started since `since`, newest first."""
    first = sa.select(turns.c.chat_id, sa.func.min(turns.c.n).label("n")).where(turns.c.agent_id == agent_id, turns.c.chat_id != except_chat).group_by(turns.c.chat_id).subquery()
    query = (
        sa.select(turns.c.prompt).join(first, turns.c.n == first.c.n)
        .where(turns.c.started_at >= since).order_by(turns.c.n.desc()).limit(limit)
    )
    return list((await db.execute(query)).scalars())


# Proposals


async def add_proposals(db: AsyncSession, rows: list[dict]) -> None:
    if rows:
        await db.execute(proposals.insert(), rows)


async def proposals_for(db: AsyncSession, agent_id: str, status: str | None, limit: int) -> list[dict]:
    query = sa.select(proposals).where(proposals.c.agent_id == agent_id)
    if status is not None:
        query = query.where(proposals.c.status == status)
    return [dict(r) for r in (await db.execute(query.order_by(proposals.c.created_at.desc()).limit(limit))).mappings()]


async def proposal(db: AsyncSession, agent_id: str, proposal_id: str) -> dict | None:
    row = (await db.execute(sa.select(proposals).where(proposals.c.agent_id == agent_id, proposals.c.id == proposal_id))).mappings().first()
    return dict(row) if row else None


async def decide(
    db: AsyncSession, agent_id: str, proposal_id: str, status: str, at: datetime | None, reason: str | None = None,
    from_: tuple[str, ...] = ("open",), **values,
) -> bool:
    """Moves a proposal in one of `from_` to `status`, with any other columns in `values`. False
    when it had moved on meanwhile, so two requests never both act on it."""
    query = (
        proposals.update().where(proposals.c.agent_id == agent_id, proposals.c.id == proposal_id, proposals.c.status.in_(from_))
        .values(status=status, reason=reason, decided_at=at, **values)
    )
    return (await db.execute(query)).rowcount == 1


async def gating(db: AsyncSession) -> list[dict]:
    """Every workspace's proposals waiting for their gate run."""
    return [dict(r) for r in (await db.execute(sa.select(proposals).where(proposals.c.status == "gating"))).mappings()]


async def reopen(db: AsyncSession, agent_id: str, proposal_id: str, status: str = "open") -> None:
    """Undoes a claim whose change could not be applied, so the user can try again."""
    await db.execute(proposals.update().where(proposals.c.agent_id == agent_id, proposals.c.id == proposal_id).values(status=status, reason=None, decided_at=None))


# Ledger and write policy


async def add_ledger(db: AsyncSession, row: dict) -> None:
    await db.execute(ledger.insert().values(**row))


# The ledger ops that add or change something, whose outcome is watched; a retire or a move has
# nothing that could hold or miss.
WATCHED_OPS = ("add", "update", "merge")


def _watching():
    return sa.and_(ledger.c.op.in_(WATCHED_OPS), ledger.c.outcome.is_(None))


async def ledger_for(db: AsyncSession, agent_id: str, limit: int, outcome: str | None = None) -> list[dict]:
    """`outcome` is watching, missed or held; None lists every entry."""
    query = sa.select(ledger).where(ledger.c.agent_id == agent_id)
    if outcome == "watching":
        query = query.where(_watching())
    elif outcome is not None:
        query = query.where(sa.func.json_extract(ledger.c.outcome, "$.result") == outcome)
    return [dict(r) for r in (await db.execute(query.order_by(ledger.c.at.desc()).limit(limit))).mappings()]


async def watching(db: AsyncSession, agent_id: str) -> list[dict]:
    query = sa.select(ledger).where(ledger.c.agent_id == agent_id, _watching()).order_by(ledger.c.at)
    return [dict(r) for r in (await db.execute(query)).mappings()]


async def live_changes(db: AsyncSession, agent_id: str, limit: int) -> list[dict]:
    """The changes the reviewer is shown to name a miss against: the newest entry of each item that
    is still watched or already missed, newest first. An older entry for the same item was replaced
    by the newer one, so a miss is always pinned on the change that is live."""
    query = sa.select(ledger).where(ledger.c.agent_id == agent_id, ledger.c.op.in_(WATCHED_OPS)).order_by(ledger.c.at.desc()).limit(limit * 3)
    seen, out = set(), []
    for row in (await db.execute(query)).mappings():
        item = (row["kind"], row["target"], row["scope"])
        if item in seen:
            continue
        seen.add(item)
        if row["outcome"] is None or row["outcome"].get("result") == "missed":
            out.append(dict(row))
    return out[:limit]


async def set_outcome(db: AsyncSession, agent_id: str, ledger_id: str, outcome: dict) -> bool:
    """Settles a watched entry. False when it was settled meanwhile: an outcome is never changed."""
    query = ledger.update().where(ledger.c.agent_id == agent_id, ledger.c.id == ledger_id, _watching()).values(outcome=outcome)
    return (await db.execute(query)).rowcount == 1


async def reviewed_turns_since(db: AsyncSession, agent_id: str, since: datetime) -> tuple[int, int]:
    """How many ended turns of the workspace started after `since` that a finished review covered
    (done, or skipped for having no trigger), and in how many chats. A turn whose review has not
    run yet does not count, so it cannot make a change look held before anyone read it."""
    covered = sa.exists().where(
        reviews.c.agent_id == agent_id, reviews.c.chat_id == turns.c.chat_id, reviews.c.status.in_(("done", "skipped")),
        reviews.c.from_n <= turns.c.n, reviews.c.to_n >= turns.c.n,
    )
    query = sa.select(sa.func.count(), sa.func.count(sa.distinct(turns.c.chat_id))).where(
        turns.c.agent_id == agent_id, turns.c.started_at > since, turns.c.ended_at.is_not(None), covered,
    )
    count, chats_ = (await db.execute(query)).one()
    return count, chats_


async def add_policy(db: AsyncSession, row: dict) -> None:
    await db.execute(write_policy.insert().values(**row))


async def policy_for(db: AsyncSession, agent_id: str, limit: int) -> list[dict]:
    query = sa.select(write_policy).where(write_policy.c.agent_id == agent_id).order_by(write_policy.c.at.desc()).limit(limit)
    return [dict(r) for r in (await db.execute(query)).mappings()]


async def delete_policy(db: AsyncSession, agent_id: str, entry_id: str) -> bool:
    return (await db.execute(write_policy.delete().where(write_policy.c.agent_id == agent_id, write_policy.c.id == entry_id))).rowcount == 1
