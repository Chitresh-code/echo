"""Whether each kept change held or missed. A miss is named by the reviewer, since telling a repeated
correction from a new one is language, and checked here before it is recorded. Held is decided here
alone, from how many later turns were reviewed with no miss. Outcomes are final: a missed change that
is then fixed is a new ledger entry, watched from the start."""

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from apps.chat.services.remember import folded
from apps.learning.models.learning import Miss
from apps.learning.repositories import learning
from core.db import as_utc

# A change holds after this many later turns of the workspace were reviewed with no miss, across at
# least this many chats, so one long chat about one task cannot vouch for it alone.
HOLD_TURNS = 5
HOLD_CHATS = 2
# The shortest id the reviewer may name an entry by: the length it is shown at.
SHORT_ID = 8
QUOTE_MIN, QUOTE_MAX = 8, 500


def short(ledger_id: str) -> str:
    return ledger_id[:SHORT_ID]


def check_miss(miss: Miss, shown: list[dict], turns: list[dict], from_n: int) -> dict:
    """The miss as stored, or ValueError saying why it is not. It must name a change the reviewer was
    shown, and quote the user's words in a turn under review that started after that change went live."""
    name = miss.ledger_id.strip().lower()
    found = [e for e in shown if len(name) >= SHORT_ID and e["id"].startswith(name)]
    if len(found) != 1:
        raise ValueError("it does not name one of the changes listed")
    entry = found[0]
    turn = next((t for t in turns if t["n"] == miss.turn and t["n"] >= from_n), None)
    if turn is None:
        raise ValueError("its turn is not one under review")
    if as_utc(turn["started_at"]) <= as_utc(entry["at"]):
        raise ValueError("its turn started before the change was kept")
    quote = miss.quote.strip()
    if not QUOTE_MIN <= len(quote) <= QUOTE_MAX or folded(quote) not in folded(turn["prompt"] or ""):
        raise ValueError("its quote is not in the user's message in that turn")
    return {"ledger_id": entry["id"], "turn_n": turn["n"], "quote": quote}


async def record_misses(db: AsyncSession, agent_id: str, review: dict, misses: list[dict], at: datetime) -> list[dict]:
    """Writes the checked misses; one that was settled meanwhile comes back as dropped."""
    dropped = []
    for m in misses:
        outcome = {"result": "missed", "at": at.isoformat(), "review_id": review["id"], "chat_id": review["chat_id"], "turn_n": m["turn_n"], "quote": m["quote"]}
        if not await learning.set_outcome(db, agent_id, m["ledger_id"], outcome):
            dropped.append({"target": f"miss: {short(m['ledger_id'])}", "why": "the change was already settled"})
    return dropped


async def settle(db: AsyncSession, agent_id: str, at: datetime) -> None:
    """Marks held every watched change that enough reviewed turns have gone through. Runs after a
    review's misses are written, in the same transaction, so a change missed in this review is not
    also marked held."""
    for entry in await learning.watching(db, agent_id):
        count, chats = await learning.reviewed_turns_since(db, agent_id, as_utc(entry["at"]))
        if count >= HOLD_TURNS and chats >= HOLD_CHATS:
            await learning.set_outcome(db, agent_id, entry["id"], {"result": "held", "at": at.isoformat(), "turns": count, "chats": chats})
