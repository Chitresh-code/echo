"""Checking the reviewer's proposals in code, and applying or rejecting them.

A proposal is kept only if it rests on the user's own words, names a trigger the code found, fits the
same limits as `remember`, and its targets exist (or, for add, do not). The state of every item it
touches is stored with it, so accepting it after that item changed is refused as stale instead of
silently overwriting the newer text."""

import re
import shlex
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from apps.agents.services import agent_service, knowledge_service
from apps.agents.services.knowledge_service import SKILLS_DIR
from apps.chat.services.remember import AGENTS_MD, AGENTS_MD_MAX, NOTE_MAX, SKILL_NAME, check_skill, commit_paths, folded
from apps.learning.models.learning import ProposedChange
from apps.learning.repositories import learning
from core.config import Settings
from core.errors import AppError
from sandbox.runner_sandbox import RunnerSandbox

QUOTE_MIN, QUOTE_MAX = 8, 500
TEXT_MAX = 2_000
# The note file name a title becomes, as the memory store names it, so a note added here is the one the agent's store finds.
_SLUG = re.compile(r"[^a-z0-9\s-]")
# Which trigger the code must have found for each trigger the reviewer names.
NEEDS = {"user_edit": "user_edit", "fixed_failure": "fixed_failure", "repeat": "repeat", "correction": "follow_up", "confirmation": "follow_up"}


def note_name(title: str) -> str:
    return re.sub(r"\s+", "-", _SLUG.sub("", title.lower()).strip())[:50].rstrip("-")


class Learned:
    """What the workspace keeps now, read once per review or accept."""

    def __init__(self, agents_md: str | None, notes: dict[str, str], skills: dict[str, str | None]):
        self.agents_md, self.notes, self.skills = agents_md, notes, skills

    def get(self, kind: str, name: str) -> str | None:
        if kind == "note":
            return self.notes.get(name)
        if kind == "skill":
            return self.skills.get(name)
        return self.agents_md

    def has(self, kind: str, name: str) -> bool:
        return name in self.skills if kind == "skill" else self.get(kind, name) is not None


async def read_learned(settings: Settings, agent_id: str) -> Learned:
    try:
        agents_md = (await agent_service.read_file(settings, agent_id, AGENTS_MD)).content
    except AppError as error:
        if error.code != "file_not_found":
            raise
        agents_md = None
    notes = {n.name: n.text for n in knowledge_service.list_notes(settings, agent_id)}
    skills, _ = await knowledge_service.read_skills(settings, agent_id)
    return Learned(agents_md, notes, skills)


def _key(kind: str, name: str) -> str:
    return f"{kind}:{name}"


def check(change: ProposedChange, prompts: list[str], found: set[str], now: Learned) -> dict:
    """The proposal as stored ({op, kind, target, sources, content, base, ...}), or a ValueError saying
    why it was dropped."""
    quote = change.quote.strip()
    if not QUOTE_MIN <= len(quote) <= QUOTE_MAX or not any(folded(quote) in folded(p) for p in prompts):
        raise ValueError("its quote is not in any of the user's messages")
    if NEEDS[change.trigger] not in found:
        raise ValueError(f"it names a {change.trigger} trigger the chat does not have")
    for text in (change.problem, change.expected):
        if not text.strip() or len(text) > TEXT_MAX:
            raise ValueError(f"its problem and expected change must be 1 to {TEXT_MAX} characters")
    content, target, sources = content_for(change.op, change.kind, change.target, change.content, change.skill_files, change.sources, now)
    return {
        "op": change.op, "kind": change.kind, "target": target, "sources": sources, "content": content,
        "base": {_key(change.kind, n): now.get(change.kind, n) for n in [target, *sources]},
        "problem": change.problem.strip(), "expected": change.expected.strip(), "trigger": change.trigger, "quote": quote,
        "checked_against": [c[:200] for c in change.checked_against[:20]],
    }


def content_for(op: str, kind: str, target: str, text: str, skill_files: dict[str, str], sources: list[str], now: Learned) -> tuple[dict | None, str, list[str]]:
    """Validates one operation against what exists now. Returns (content, target, sources) with the
    target named as stored, or raises ValueError. Used for the reviewer's proposals and for content
    the user edited before accepting."""
    if kind == "agents_md":
        if op not in ("add", "update") or sources:
            raise ValueError("AGENTS.md can only be added or updated")
        target = AGENTS_MD
    elif kind == "note":
        target = note_name(text.strip().split("\n", 1)[0]) if op == "add" else target.strip()
    else:
        target = target.strip()
        if not SKILL_NAME.fullmatch(target):
            raise ValueError("its skill name is not 1 to 64 lowercase letters, digits and hyphens")
    if not target:
        raise ValueError("it names no target")
    exists = now.has(kind, target)
    if op == "add" and exists:
        raise ValueError(f"{target} already exists, so it cannot be added")
    if op != "add" and not exists:
        raise ValueError(f"{target} does not exist")
    sources = [s.strip() for s in sources] if op == "merge" else []
    if op == "merge" and (not sources or len(sources) > 10 or target in sources or any(not now.has(kind, s) for s in sources)):
        raise ValueError("a merge needs 1 to 10 other existing items of the same kind")
    if op == "retire":
        return None, target, []
    text = text.strip()
    if not text:
        raise ValueError("it has no content")
    if kind == "note":
        if len(text) > NOTE_MAX:
            raise ValueError(f"a note is at most {NOTE_MAX} characters")
        return {"text": text}, target, sources
    if kind == "agents_md":
        if len(text) > AGENTS_MD_MAX:
            raise ValueError(f"AGENTS.md is at most {AGENTS_MD_MAX} characters")
        return {"text": text}, target, sources
    files = {**skill_files, "SKILL.md": text}
    check_skill(target, files)
    return {"files": files}, target, sources


def edited(proposal: dict, content: dict, now: Learned) -> dict:
    """The user's edited content for the proposal, checked as the reviewer's would be. An edit keeps
    the proposal's target, so an added note keeps its name even if its title changed."""
    try:
        if proposal["op"] == "retire":
            raise ValueError("a retirement has no content to edit")
        raw = content.get("files") or {}
        if not isinstance(raw, dict):
            raise ValueError("a skill's files must map each path to its text")
        files = dict(raw) if proposal["kind"] == "skill" else {}
        text = files.pop("SKILL.md", "") if proposal["kind"] == "skill" else content.get("text", "")
        if not isinstance(text, str) or not all(isinstance(k, str) and isinstance(v, str) for k, v in files.items()):
            raise ValueError("the content must be text")
        if proposal["op"] == "add" and now.has(proposal["kind"], proposal["target"]):
            raise ValueError(f"{proposal['target']} was added meanwhile")
        # Checked as an update of the target as it stands, which also checks it still exists.
        if proposal["op"] == "add":
            now = Learned(now.agents_md, {**now.notes, proposal["target"]: ""}, {**now.skills, proposal["target"]: ""})
            if proposal["kind"] == "agents_md":
                now.agents_md = ""
        checked, _, _ = content_for("update", proposal["kind"], proposal["target"], text, files, [], now)
    except ValueError as error:
        raise AppError(422, "proposal_invalid", f"The edited content cannot be kept: {error}.") from None
    return checked


def stale(proposal: dict, now: Learned) -> bool:
    return any(now.get(*key.split(":", 1)) != base for key, base in proposal["base"].items())


async def apply(settings: Settings, agent_id: str, proposal: dict, content: dict | None, ledger_id: str) -> tuple[dict | None, str | None, str | None]:
    """Makes the change. Returns (before, commit, commit_note): `before` holds the notes' earlier text
    by name, since notes are not in git; skills and AGENTS.md are committed together."""
    kind, names = proposal["kind"], [proposal["target"], *proposal["sources"]]
    if kind == "note":
        before = {n: knowledge_service.read_note(settings, agent_id, n) for n in names}
        if content is not None:
            knowledge_service.write_note(settings, agent_id, proposal["target"], content["text"])
        for name in names if content is None else proposal["sources"]:
            knowledge_service.delete_note(settings, agent_id, name)
        return before, None, None
    paths: list[str] = []
    if kind == "agents_md":
        await agent_service.write_file(settings, agent_id, AGENTS_MD, content["text"])
        paths.append(AGENTS_MD)
    else:
        if content is not None:
            for rel, text in content["files"].items():
                path = f"{SKILLS_DIR}/{proposal['target']}/{rel}"
                await agent_service.write_file(settings, agent_id, path, text)
                paths.append(path)
        gone = names if content is None else proposal["sources"]
        if gone:
            folders = [f"{SKILLS_DIR}/{n}" for n in gone]
            sandbox = RunnerSandbox(agent_id, settings.runner_socket, settings.command_timeout)
            result = await sandbox.execute(f"cd {shlex.quote(sandbox.root)} && rm -rf -- {' '.join(shlex.quote(f) for f in folders)}")
            if result.exit_code != 0:
                raise AppError(500, "write_failed", "The retired skill could not be removed from the workspace.")
            paths += folders
    note = await commit_paths(settings, agent_id, paths, f"Echo learned: {proposal['op']} {proposal['target']} (ledger {ledger_id})")
    head = None
    if note == "Saved and committed.":
        sandbox = RunnerSandbox(agent_id, settings.runner_socket, settings.command_timeout)
        head = (await sandbox.execute(f"cd {shlex.quote(sandbox.root)} && git rev-parse HEAD")).stdout.strip()[:64] or None
    return None, head, None if head else note


# shortcut: no undo route; the ledger keeps the commit or the note's earlier text, add an undo with the proposals UI.
async def accept(settings: Settings, db: AsyncSession, agent_id: str, proposal_id: str, content: dict | None, by: str, at: datetime) -> dict:
    """Applies an open proposal and records it in the ledger. Returns the ledger row."""
    proposal = await learning.proposal(db, agent_id, proposal_id)
    if proposal is None:
        raise AppError(404, "proposal_not_found", "This workspace has no proposal with this id.")
    if proposal["status"] != "open":
        raise _decided()
    now = await read_learned(settings, agent_id)
    if content is not None:
        content = edited(proposal, content, now)
    elif stale(proposal, now):
        raise AppError(409, "proposal_stale", "What this proposal changes was edited since it was made. Reject it, or accept it with content written against the current text.")
    if not await learning.decide(db, agent_id, proposal_id, "accepted", at):
        raise _decided()
    await db.commit()
    ledger_id = learning.new_id()
    try:
        before, commit, commit_note = await apply(settings, agent_id, proposal, content if content is not None else proposal["content"], ledger_id)
    except Exception:
        # Nothing is recorded as accepted that was not applied; the user can try again.
        await learning.reopen(db, agent_id, proposal_id)
        await db.commit()
        raise
    review = await learning.review(db, agent_id, proposal["review_id"])
    row = {
        "id": ledger_id, "agent_id": agent_id, "proposal_id": proposal_id, "op": proposal["op"], "kind": proposal["kind"], "target": proposal["target"],
        "problem": proposal["problem"], "trigger": proposal["trigger"], "expected": proposal["expected"], "commit": commit, "commit_note": commit_note,
        "model": review["model"] if review else None, "accepted_by": by, "before": before, "at": at,
    }
    await learning.add_ledger(db, row)
    await db.commit()
    return row


async def reject(db: AsyncSession, agent_id: str, proposal_id: str, reason: str, at: datetime) -> None:
    if await learning.proposal(db, agent_id, proposal_id) is None:
        raise AppError(404, "proposal_not_found", "This workspace has no proposal with this id.")
    if not await learning.decide(db, agent_id, proposal_id, "rejected", at, reason):
        raise _decided()
    await learning.add_policy(db, {"id": learning.new_id(), "agent_id": agent_id, "proposal_id": proposal_id, "reason": reason, "at": at})
    await db.commit()


def _decided() -> AppError:
    return AppError(409, "proposal_decided", "This proposal was already accepted or rejected.")
