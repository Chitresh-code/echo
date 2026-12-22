"""Checks: making them from a turn, by hand or from a reviewer's draft, and keeping their starting
state. The check itself lives only in the database. Its starting state is the git tree the turn
started from, pinned by a ref in the workspace's own git so git does not collect it. The agent can
write .git, but a git object id is a hash of its content, so it cannot change a check's starting
state without the stored id no longer matching; the worst it can do is delete the ref, which shows
as a missing snapshot."""

import re
import shlex
from datetime import datetime

from pydantic import TypeAdapter, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.chat.services.remember import folded
from apps.learning.models.checks import GRADERS_MAX, CheckEdit, DraftCheck, Grader, NewCheck
from apps.learning.repositories import checks as repo
from apps.learning.repositories import learning
from core.config import Settings
from core.errors import AppError
from sandbox.runner_sandbox import RunnerSandbox

# Each saved check is replayed in several trials per run, so the count is what bounds a run's cost.
MAX_SAVED = 100
# Drafts wait for the user; past this the reviewer's new drafts are dropped until some are decided.
MAX_DRAFTS = 20
QUOTE_MIN, QUOTE_MAX = 8, 500
TREE = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
CHECK_ID = re.compile(r"[0-9a-f]{32}")
# shortcut: refs in the workspace's own repo go out with `git push --mirror`, move them to an archive outside the workspace if users mind.
REF = "refs/echo/checks/"
# Exit codes of the pin command, so a missing tree and a missing repository say different things.
_NO_GIT, _NO_TREE = 3, 4
_graders = TypeAdapter(list[Grader])


# Hooks off: update-ref runs the reference-transaction hook, which the agent could have written.
GIT = "git -c core.hooksPath=/dev/null -c core.fsmonitor=false"


def _in_repo(sandbox: RunnerSandbox) -> str:
    return f"cd {shlex.quote(sandbox.root)} && [ -d .git ] || exit {_NO_GIT}\n"


def _is_tree(tree: str) -> str:
    return f'[ "$({GIT} cat-file -t {tree} 2>/dev/null)" = tree ]'


def _sandbox(settings: Settings, workspace_id: str) -> RunnerSandbox:
    # Protected like Echo's other git commands in the workspace, since the agent can write .git/config.
    return RunnerSandbox(workspace_id, settings.runner_socket, settings.command_timeout, protect_learned=True)


def pin_command(sandbox: RunnerSandbox, check_id: str, tree: str) -> str:
    if not TREE.fullmatch(tree) or not CHECK_ID.fullmatch(check_id):
        raise ValueError("not a tree or check id")
    return (
        f"{_in_repo(sandbox)}{_is_tree(tree)} || exit {_NO_TREE}\n"
        f'c=$({GIT} -c user.name=Echo -c user.email=echo@localhost commit-tree {tree} -m "Echo check {check_id}") || exit 1\n'
        f'{GIT} update-ref {REF}{check_id} "$c" || exit 1\n'
        'printf %s "$c"'
    )


async def pin(settings: Settings, workspace_id: str, check_id: str, tree: str) -> str:
    """Pins `tree` under the check's ref and returns the commit id. 409 when it cannot."""
    sandbox = _sandbox(settings, workspace_id)
    result = await sandbox.execute(pin_command(sandbox, check_id, tree))
    commit = result.stdout.strip()
    if result.exit_code == 0 and TREE.fullmatch(commit):
        return commit
    if result.exit_code == _NO_GIT:
        raise AppError(409, "not_a_repository", "The workspace is not a git repository, so the turn's starting state cannot be kept.")
    if result.exit_code == _NO_TREE:
        raise _snapshot_missing()
    raise AppError(409, "pin_failed", "Git could not keep the turn's starting state. Check the workspace's repository in the terminal and try again.")


async def unpin(settings: Settings, workspace_id: str, check_id: str) -> None:
    """Deletes the check's ref; one already gone is fine."""
    if not CHECK_ID.fullmatch(check_id):
        return
    sandbox = _sandbox(settings, workspace_id)
    await sandbox.execute(f"{_in_repo(sandbox)}{GIT} update-ref -d {REF}{check_id} 2>/dev/null; exit 0")


async def snapshot_ok(settings: Settings, workspace_id: str, tree: str) -> bool:
    if not TREE.fullmatch(tree):
        return False
    sandbox = _sandbox(settings, workspace_id)
    try:
        result = await sandbox.execute(f"{_in_repo(sandbox)}{_is_tree(tree)}")
    except AppError:
        return False
    return result.exit_code == 0


def _snapshot_missing() -> AppError:
    return AppError(409, "snapshot_missing", "The workspace as it was at the start of this turn is no longer in its git history, so it cannot be kept as a check.")


def not_found() -> AppError:
    return AppError(404, "check_not_found", "This workspace has no check with this id.")


async def _room(db: AsyncSession, agent_id: str) -> None:
    if await repo.count(db, agent_id, "saved") >= MAX_SAVED:
        raise AppError(409, "checks_full", f"This workspace keeps at most {MAX_SAVED} checks. Delete one first, then try again.")


async def create(settings: Settings, db: AsyncSession, agent_id: str, body: NewCheck, at: datetime) -> dict:
    """A saved check from a turn of one of this workspace's chats."""
    turn = await repo.turn(db, agent_id, body.chat_id, body.turn_n)
    if turn is None:
        raise AppError(404, "turn_not_found", "This workspace has no such turn in that chat.")
    if not turn["tree_start"]:
        raise _snapshot_missing()
    await _room(db, agent_id)
    check_id = learning.new_id()
    commit = await pin(settings, agent_id, check_id, turn["tree_start"])
    row = {
        "id": check_id, "agent_id": agent_id, "chat_id": body.chat_id, "turn_n": body.turn_n, "review_id": None,
        "title": body.title.strip(), "prompt": turn["prompt"], "expected": body.expected.strip(), "setup": body.setup,
        "graders": [g.model_dump() for g in body.graders], "tree": turn["tree_start"], "pin": commit, "quote": None,
        "tainted": False, "status": "saved", "reason": None, "created_at": at, "updated_at": at, "decided_at": at,
    }
    try:
        await repo.add(db, row)
        await db.commit()
    except Exception:
        await unpin(settings, agent_id, check_id)
        raise
    return row


def _edits(edit: CheckEdit) -> dict:
    values = edit.model_dump(exclude_unset=True, exclude_none=True)
    if "graders" in values:
        values["graders"] = [g.model_dump() for g in edit.graders]
    if "setup" in values:
        values["setup"] = values["setup"].strip() or None
    for key in ("title", "expected"):
        if key in values:
            values[key] = values[key].strip()
    return values


async def save(db: AsyncSession, agent_id: str, check_id: str, edit: CheckEdit, at: datetime) -> dict:
    if await repo.get(db, agent_id, check_id) is None:
        raise not_found()
    await _room(db, agent_id)
    if not await repo.decide(db, agent_id, check_id, "saved", at, **_edits(edit)):
        raise _decided()
    await db.commit()
    return await repo.get(db, agent_id, check_id)


async def reject(settings: Settings, db: AsyncSession, agent_id: str, check_id: str, reason: str, at: datetime) -> dict:
    """Turns a draft down. The reason joins the write policy, which later reviews read."""
    if await repo.get(db, agent_id, check_id) is None:
        raise not_found()
    if not await repo.decide(db, agent_id, check_id, "rejected", at, reason):
        raise _decided()
    await learning.add_policy(db, {"id": learning.new_id(), "agent_id": agent_id, "proposal_id": check_id, "reason": f"(a drafted check) {reason}", "at": at})
    await db.commit()
    # A rejected draft is never replayed, so its tree need not be kept.
    await unpin(settings, agent_id, check_id)
    return await repo.get(db, agent_id, check_id)


async def edit(db: AsyncSession, agent_id: str, check_id: str, body: CheckEdit, at: datetime) -> dict:
    found = await repo.get(db, agent_id, check_id)
    if found is None:
        raise not_found()
    if found["status"] != "saved":
        raise AppError(409, "check_not_saved", "Only a saved check can be edited. Save or reject the draft instead.")
    values = _edits(body)
    if values:
        await repo.update(db, agent_id, check_id, **values, updated_at=at)
        await db.commit()
    return await repo.get(db, agent_id, check_id)


async def delete(settings: Settings, db: AsyncSession, agent_id: str, check_id: str) -> None:
    if not await repo.delete(db, agent_id, check_id):
        raise not_found()
    await db.commit()
    await unpin(settings, agent_id, check_id)


def _decided() -> AppError:
    return AppError(409, "check_decided", "This draft was already saved or rejected.")


def check_draft(draft: DraftCheck, turns: list[dict], from_n: int, found: set[str]) -> dict:
    """A reviewer's draft as the fields to store, or a ValueError saying why it was dropped. It must
    rest on a correction or a user's edit, quote the user, and name a turn under review or the one
    just before, since the corrected turn often sits just before the message that corrects it."""
    if not found & {"follow_up", "user_edit"}:
        raise ValueError("a check needs a correction or a user's edit in the chat")
    quote = draft.quote.strip()
    if not QUOTE_MIN <= len(quote) <= QUOTE_MAX or not any(folded(quote) in folded(t["prompt"] or "") for t in turns):
        raise ValueError("its quote is not in any of the user's messages")
    earlier = [t["n"] for t in turns if t["n"] < from_n]
    allowed = {t["n"] for t in turns if t["n"] >= from_n} | ({max(earlier)} if earlier else set())
    at = next((i for i, t in enumerate(turns) if t["n"] == draft.turn), None)
    # Reviewers often name the message that corrects. Replaying it would give the agent the answer, so the check is of the turn before it.
    if at and folded(quote) in folded(turns[at]["prompt"] or ""):
        at -= 1
    turn = turns[at] if at is not None else None
    if turn is None or turn["n"] not in allowed:
        raise ValueError("it names a turn that is not under review")
    if not (turn["signals"] or {}).get("tree_start"):
        raise ValueError("the turn's starting state was not recorded")
    if not 1 <= len(draft.graders) <= GRADERS_MAX:
        raise ValueError(f"it needs 1 to {GRADERS_MAX} graders")
    title, expected, setup = draft.title.strip(), draft.expected.strip(), draft.setup.strip()
    if not 1 <= len(title) <= 80 or not 1 <= len(expected) <= 2_000 or len(setup) > 2_000:
        raise ValueError("its title, expected result or setup is empty or too long")
    try:
        graders = _graders.validate_python(draft.graders)
    except ValidationError as error:
        raise ValueError(f"a grader is not valid: {error.errors()[0]['msg']}") from None
    return {
        "turn_n": turn["n"], "title": title, "prompt": turn["prompt"], "expected": expected, "setup": setup or None,
        "graders": [g.model_dump() for g in graders], "tree": turn["signals"]["tree_start"], "quote": quote,
    }


async def add_drafts(settings: Settings, sessions, review: dict, rows: list[dict], tainted: bool, at: datetime) -> list[dict]:
    """Pins and stores checked drafts, within the open draft limit. Returns the dropped ones with why."""
    dropped = []
    agent_id = review["agent_id"]
    for row in rows:
        async with sessions() as db:
            if await repo.count(db, agent_id, "draft") >= MAX_DRAFTS:
                dropped.append({"target": f"check: {row['title']}", "why": f"the workspace already has {MAX_DRAFTS} drafted checks waiting"})
                continue
            check_id = learning.new_id()
            try:
                commit = await pin(settings, agent_id, check_id, row["tree"])
            except (AppError, OSError) as error:
                why = error.message if isinstance(error, AppError) else "the workspace could not be reached to keep its starting state"
                dropped.append({"target": f"check: {row['title']}", "why": why})
                continue
            await repo.add(db, {
                **row, "id": check_id, "agent_id": agent_id, "chat_id": review["chat_id"], "review_id": review["id"], "pin": commit,
                "tainted": tainted, "status": "draft", "reason": None, "created_at": at, "updated_at": at, "decided_at": None,
            })
            await db.commit()
    return dropped
