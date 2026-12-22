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
from apps.chat.services.remember import AGENTS_MD, NOTE_MAX, SKILL_FILES_MAX, SKILL_NAME, check_skill, commit_paths, folded
from apps.learning.models.learning import MoveBody, ProposedChange
from apps.learning.repositories import learning
from apps.learning.services import budgets
from apps.learning.services import gate as gates
from apps.learning.services.budgets import AGENTS_MD_MAX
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
    """What the workspace and its owner keep now, read once per review or accept. Notes and skills
    are by scope, then name; a skill's value is its SKILL.md, which is what staleness compares."""

    def __init__(
        self, agents_md: str | None, notes: dict[str, str], skills: dict[str, str | None],
        user_notes: dict[str, str] | None = None, user_skills: dict[str, str | None] | None = None, loads: dict[tuple[str, str], str] | None = None,
    ):
        self.agents_md = agents_md
        self.items = {("note", "workspace"): notes, ("skill", "workspace"): skills, ("note", "user"): user_notes or {}, ("skill", "user"): user_skills or {}}
        # How each note loads, by (scope, name); missing means always.
        self.loads = loads or {}

    @property
    def notes(self) -> dict[str, str]:
        return self.items[("note", "workspace")]

    @property
    def skills(self) -> dict[str, str | None]:
        return self.items[("skill", "workspace")]

    def of(self, kind: str, scope: str) -> dict[str, str | None]:
        """One kind's items in one scope by name; AGENTS.md is one item, in the workspace only."""
        if kind == "agents_md":
            return {AGENTS_MD: self.agents_md} if scope == "workspace" and self.agents_md is not None else {}
        return self.items[(kind, scope)]

    def get(self, kind: str, name: str, scope: str = "workspace") -> str | None:
        return self.of(kind, scope).get(AGENTS_MD if kind == "agents_md" else name)

    def has(self, kind: str, name: str, scope: str = "workspace") -> bool:
        return (AGENTS_MD if kind == "agents_md" else name) in self.of(kind, scope)

    def load(self, scope: str, name: str) -> str:
        return self.loads.get((scope, name), "always")

    def with_placeholder(self, kind: str, name: str, scope: str) -> "Learned":
        """A copy where the item exists with empty content, to check new content as an update."""
        copy = Learned(self.agents_md, dict(self.notes), dict(self.skills), dict(self.items[("note", "user")]), dict(self.items[("skill", "user")]), self.loads)
        if kind == "agents_md":
            copy.agents_md = ""
        else:
            copy.items[(kind, scope)][name] = ""
        return copy


async def read_learned(settings: Settings, agent_id: str, user_id: str = "") -> Learned:
    """`user_id` is the workspace's owner; without it the user scope reads as empty."""
    try:
        agents_md = (await agent_service.read_file(settings, agent_id, AGENTS_MD)).content
    except AppError as error:
        if error.code != "file_not_found":
            raise
        agents_md = None
    found = knowledge_service.list_notes(settings, agent_id)
    loads = {("workspace", n.name): n.load for n in found}
    skills, _ = await knowledge_service.read_skills(settings, agent_id)
    user_notes, user_skills = {}, {}
    if user_id:
        mine = knowledge_service.list_notes(settings, user_id, "user")
        user_notes = {n.name: n.text for n in mine}
        loads |= {("user", n.name): n.load for n in mine}
        user_skills = {name: files.get("SKILL.md") for name, files in (await knowledge_service.read_user_skills(settings, user_id)).items()}
    return Learned(agents_md, {n.name: n.text for n in found}, skills, user_notes, user_skills, loads)


def _key(kind: str, name: str, scope: str = "workspace") -> str:
    # Workspace keys keep the form proposals made before scopes stored, so their staleness still checks.
    return f"{kind}:{name}" if scope == "workspace" else f"user:{kind}:{name}"


def _parse_key(key: str) -> tuple[str, str, str]:
    """(kind, name, scope) from a base key."""
    scope = "workspace"
    if key.startswith("user:"):
        scope, key = "user", key[5:]
    kind, name = key.split(":", 1)
    return kind, name, scope


def budget(now: Learned) -> dict:
    """Each budget's use and limit, shaped as the Budget model."""
    def scope(name: str) -> dict:
        notes = budgets.usage("note", now.of("note", name))
        return {"notes": {"count": notes["notes_count"], "chars": notes["notes_chars"]}, "skills": budgets.usage("skill", now.of("skill", name))["skills"]}

    return {"workspace": {**scope("workspace"), "agents_md": budgets.usage("agents_md", now.of("agents_md", "workspace"))["agents_md"]}, "user": scope("user")}


def over_budget(op: str, kind: str, scope: str, target: str, sources: list[str], content: dict | None, now: Learned) -> dict | None:
    """The budget this change would take over its limit, or None."""
    drop = [target, *sources] if content is None else sources
    added = None if content is None else (target, content.get("text", ""))
    return budgets.over(kind, scope, now.of(kind, scope), drop, added)


def check(change: ProposedChange, prompts: list[str], found: set[str], now: Learned, tainted: bool = False) -> dict:
    """The proposal as stored ({op, kind, target, sources, content, base, scope, load, over_budget,
    ...}), or a ValueError saying why it was dropped. A proposal over budget is kept, flagged, so the
    user can make room and accept it. `tainted` is whether the chat read outside content."""
    if change.scope == "user" and tainted:
        # A page or tool result could otherwise plant something that loads in every workspace.
        raise ValueError("the chat read content from outside the workspace, so it cannot propose anything for every workspace")
    if change.kind != "note" and change.load == "after_failure":
        raise ValueError("only a note can load after a failure")
    quote = change.quote.strip()
    if not QUOTE_MIN <= len(quote) <= QUOTE_MAX or not any(folded(quote) in folded(p) for p in prompts):
        raise ValueError("its quote is not in any of the user's messages")
    if NEEDS[change.trigger] not in found:
        raise ValueError(f"it names a {change.trigger} trigger the chat does not have")
    for text in (change.problem, change.expected):
        if not text.strip() or len(text) > TEXT_MAX:
            raise ValueError(f"its problem and expected change must be 1 to {TEXT_MAX} characters")
    op = change.op
    # Small models often call a new item an update. Naming nothing that exists in either scope, it can only be an add.
    if op == "update" and not any(now.has(change.kind, change.target.strip(), s) for s in ("workspace", "user")):
        op = "add"
    content, target, sources, scope = content_for(op, change.kind, change.target, change.content, change.skill_files, change.sources, now, change.scope)
    # A note being changed keeps how it loads unless the reviewer says otherwise.
    load = (change.load or (now.load(scope, target) if op != "add" else "always")) if change.kind == "note" else "always"
    return {
        "op": op, "kind": change.kind, "target": target, "sources": sources, "content": content, "scope": scope, "load": load,
        "over_budget": over_budget(op, change.kind, scope, target, sources, content, now),
        "base": {_key(change.kind, n, scope): now.get(change.kind, n, scope) for n in [target, *sources]},
        "problem": change.problem.strip(), "expected": change.expected.strip(), "trigger": change.trigger, "quote": quote,
        "checked_against": [c[:200] for c in change.checked_against[:20]],
    }


def content_for(
    op: str, kind: str, target: str, text: str, skill_files: dict[str, str], sources: list[str], now: Learned, scope: str = "workspace",
) -> tuple[dict | None, str, list[str], str]:
    """Validates one operation against what exists now. Returns (content, target, sources, scope)
    with the target named as stored, or raises ValueError. An existing target's own scope wins over
    the one given, so a change lands where the item is. Used for the reviewer's proposals and for
    content the user edited before accepting."""
    if kind == "agents_md" and scope == "user":
        raise ValueError("AGENTS.md belongs to the workspace; user-wide instructions go in a user note")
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
    other = "user" if scope == "workspace" else "workspace"
    if op != "add" and kind != "agents_md" and not now.has(kind, target, scope) and now.has(kind, target, other):
        scope = other
    exists = now.has(kind, target, scope)
    if op == "add" and exists:
        raise ValueError(f"{target} already exists, so it cannot be added")
    if op != "add" and not exists:
        raise ValueError(f"{target} does not exist")
    sources = [s.strip() for s in sources] if op == "merge" else []
    if op == "merge" and (not sources or len(sources) > 10 or target in sources or any(not now.has(kind, s, scope) for s in sources)):
        raise ValueError("a merge needs 1 to 10 other existing items of the same kind and scope")
    if op == "retire":
        return None, target, [], scope
    text = text.strip()
    if not text:
        raise ValueError("it has no content")
    if kind == "note":
        if len(text) > NOTE_MAX:
            raise ValueError(f"a note is at most {NOTE_MAX} characters")
        return {"text": text}, target, sources, scope
    if kind == "agents_md":
        if len(text) > AGENTS_MD_MAX:
            raise ValueError(f"AGENTS.md is at most {AGENTS_MD_MAX} characters")
        return {"text": text}, target, sources, scope
    files = {**skill_files, "SKILL.md": text}
    check_skill(target, files)
    return {"files": files}, target, sources, scope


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
        scope = proposal["scope"]
        if proposal["op"] == "add" and now.has(proposal["kind"], proposal["target"], scope):
            raise ValueError(f"{proposal['target']} was added meanwhile")
        # Checked as an update of the target as it stands, which also checks it still exists.
        if proposal["op"] == "add":
            now = now.with_placeholder(proposal["kind"], proposal["target"], scope)
        checked, _, _, _ = content_for("update", proposal["kind"], proposal["target"], text, files, [], now, scope)
    except ValueError as error:
        raise AppError(422, "proposal_invalid", f"The edited content cannot be kept: {error}.") from None
    return checked


def stale(proposal: dict, now: Learned) -> bool:
    return any(now.get(kind, name, scope) != base for (kind, name, scope), base in ((_parse_key(k), b) for k, b in proposal["base"].items()))


async def _remove_workspace_skills(settings: Settings, agent_id: str, names: list[str]) -> list[str]:
    folders = [f"{SKILLS_DIR}/{n}" for n in names]
    sandbox = RunnerSandbox(agent_id, settings.runner_socket, settings.command_timeout)
    result = await sandbox.execute(f"cd {shlex.quote(sandbox.root)} && rm -rf -- {' '.join(shlex.quote(f) for f in folders)}")
    if result.exit_code != 0:
        raise AppError(500, "write_failed", "The retired skill could not be removed from the workspace.")
    return folders


async def _commit(settings: Settings, agent_id: str, paths: list[str], message: str) -> tuple[str | None, str | None]:
    """(commit, note): the commit made, or why there is none."""
    note = await commit_paths(settings, agent_id, paths, message)
    head = None
    if note == "Saved and committed.":
        sandbox = RunnerSandbox(agent_id, settings.runner_socket, settings.command_timeout)
        head = (await sandbox.execute(f"cd {shlex.quote(sandbox.root)} && git rev-parse HEAD")).stdout.strip()[:64] or None
    return head, None if head else note


async def apply(settings: Settings, agent_id: str, user_id: str, proposal: dict, content: dict | None, ledger_id: str) -> tuple[dict | None, str | None, str | None]:
    """Makes the change in the proposal's scope. Returns (before, commit, commit_note): `before` holds
    the earlier text of notes and user skills by name, since they are not in git; workspace skills and
    AGENTS.md are committed together."""
    kind, scope, names = proposal["kind"], proposal["scope"], [proposal["target"], *proposal["sources"]]
    gone = names if content is None else proposal["sources"]
    if kind == "note":
        owner = user_id if scope == "user" else agent_id
        before = {n: knowledge_service.read_note(settings, owner, n, scope) for n in names}
        if content is not None:
            knowledge_service.write_note(settings, owner, proposal["target"], content["text"], scope, proposal["load"])
        for name in gone:
            knowledge_service.delete_note(settings, owner, name, scope)
        return before, None, None
    if scope == "user":
        current = await knowledge_service.read_user_skills(settings, user_id)
        before = {n: current.get(n) for n in names}
        if content is not None:
            await knowledge_service.put_user_skill(settings, user_id, proposal["target"], content["files"])
        for name in gone:
            await knowledge_service.delete_user_skill(settings, user_id, name)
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
        if gone:
            paths += await _remove_workspace_skills(settings, agent_id, gone)
    head, note = await _commit(settings, agent_id, paths, f"Echo learned: {proposal['op']} {proposal['target']} (ledger {ledger_id})")
    return None, head, note


async def _prepare(
    settings: Settings, agent_id: str, user_id: str, proposal: dict, content: dict | None, scope: str | None, load: str | None,
) -> tuple[dict, dict | None]:
    """The proposal with the scope and load it is accepted with, and the content to apply, after the
    checks that the change still fits the current state. Raises AppError."""
    if scope and scope != proposal["scope"] and (proposal["op"] != "add" or proposal["kind"] == "agents_md"):
        raise AppError(422, "proposal_invalid", "Only a new note or skill can be given another scope. Move an existing one instead.")
    if load and proposal["kind"] != "note":
        raise AppError(422, "proposal_invalid", "Only a note can load after a failure.")
    proposal = {**proposal, "scope": scope or proposal["scope"], "load": load or proposal["load"]}
    now = await read_learned(settings, agent_id, user_id)
    if content is not None:
        content = edited(proposal, content, now)
    elif stale(proposal, now):
        raise AppError(409, "proposal_stale", "What this proposal changes was edited since it was made. Reject it, or accept it with content written against the current text.")
    if proposal["op"] == "add" and now.has(proposal["kind"], proposal["target"], proposal["scope"]):
        raise _exists(proposal["kind"], proposal["target"], proposal["scope"])
    final = content if content is not None else proposal["content"]
    if found := over_budget(proposal["op"], proposal["kind"], proposal["scope"], proposal["target"], proposal["sources"], final, now):
        raise AppError(409, "over_budget", budgets.message(found))
    return proposal, final


async def apply_accepted(
    settings: Settings, db: AsyncSession, agent_id: str, user_id: str, proposal: dict, final: dict | None, by: str, at: datetime, gate: dict | None,
) -> dict:
    """Claims the proposal from the status it was read in, applies it and records it in the ledger
    with `gate`. Returns the ledger row. A change that could not be applied puts the proposal back."""
    if not await learning.decide(db, agent_id, proposal["id"], "accepted", at, from_=(proposal["status"],), gate=None):
        raise _decided()
    await db.commit()
    ledger_id = learning.new_id()
    try:
        before, commit, commit_note = await apply(settings, agent_id, user_id, proposal, final, ledger_id)
    except Exception:
        # Nothing is recorded as accepted that was not applied; the user can try again.
        await learning.reopen(db, agent_id, proposal["id"], "open" if proposal["status"] == "open" else "held")
        await db.commit()
        raise
    review = await learning.review(db, agent_id, proposal["review_id"])
    row = {
        "id": ledger_id, "agent_id": agent_id, "proposal_id": proposal["id"], "op": proposal["op"], "kind": proposal["kind"], "target": proposal["target"],
        "problem": proposal["problem"], "trigger": proposal["trigger"], "expected": proposal["expected"], "commit": commit, "commit_note": commit_note,
        "model": review["model"] if review else None, "accepted_by": by, "before": before,
        "scope": proposal["scope"], "load": proposal["load"] if proposal["kind"] == "note" else None, "at": at, "gate": gate,
    }
    await learning.add_ledger(db, row)
    await db.commit()
    return row


# shortcut: no undo route; the ledger keeps the commit or the note's earlier text, add an undo with the proposals UI.
async def accept(
    settings: Settings, db: AsyncSession, agent_id: str, user_id: str, proposal_id: str, content: dict | None, by: str, at: datetime,
    scope: str | None = None, load: str | None = None, override_reason: str | None = None,
) -> dict | None:
    """Applies an open or held proposal and records it in the ledger, returning the ledger row; or,
    for a gated change, starts its gate run and returns None. `user_id` is the workspace's owner.
    `scope` (an add only) and `load` (a note only) replace the proposed ones; for a held proposal
    the content, scope and load it was accepted with before are used unless new ones are given.
    `override_reason` applies a held proposal without another gate run. The budget is checked again
    here, so a proposal flagged over budget goes through once there is room."""
    proposal = await learning.proposal(db, agent_id, proposal_id)
    if proposal is None:
        raise AppError(404, "proposal_not_found", "This workspace has no proposal with this id.")
    if proposal["status"] == "gating":
        raise AppError(409, "proposal_gating", "This proposal's checks are still running. Wait for them, or reject it to stop them.")
    if proposal["status"] not in ("open", "held"):
        raise _decided()
    if override_reason is not None and proposal["status"] != "held":
        raise AppError(422, "proposal_invalid", "Only a held proposal can be accepted with an override reason.")
    if proposal["status"] == "held" and (held := proposal["gate"]):
        content = content if content is not None else held["content"]
        scope, load = scope or held["scope"], load or held["load"]
    prepared, final = await _prepare(settings, agent_id, user_id, proposal, content, scope, load)
    if override_reason is not None:
        gate = {"result": "overridden", "reason": override_reason, "run_id": (proposal["gate"] or {}).get("run_id")}
    elif not gates.gated(prepared):
        gate = None
    else:
        reason = await gates.ungated_reason(db, agent_id, user_id, prepared)
        if reason is None:
            await gates.start(settings, db, agent_id, user_id, proposal, {"content": content, "scope": scope, "load": load, "by": by}, at)
            return None
        gate = {"result": "ungated", "reason": reason}
    return await apply_accepted(settings, db, agent_id, user_id, prepared, final, by, at, gate)


async def reject(db: AsyncSession, agent_id: str, proposal_id: str, reason: str, at: datetime) -> None:
    """Turns down an open or held proposal, or a gating one, whose gate run is then stopped."""
    proposal = await learning.proposal(db, agent_id, proposal_id)
    if proposal is None:
        raise AppError(404, "proposal_not_found", "This workspace has no proposal with this id.")
    if not await learning.decide(db, agent_id, proposal_id, "rejected", at, reason, from_=("open", "gating", "held")):
        raise _decided()
    if proposal["status"] == "gating":
        await gates.stop(db, agent_id, proposal["gate"]["run_id"], at)
    await learning.add_policy(db, {"id": learning.new_id(), "agent_id": agent_id, "proposal_id": proposal_id, "reason": reason, "at": at})
    await db.commit()


async def _workspace_skill_files(settings: Settings, agent_id: str, name: str) -> dict[str, str]:
    """All of a workspace skill's files by path inside its folder. Links are left out: `find -type f`
    does not follow them, and every read goes through the workspace's jail anyway."""
    folder = f"{SKILLS_DIR}/{name}"
    sandbox = RunnerSandbox(agent_id, settings.runner_socket, settings.command_timeout)
    result = await sandbox.execute(f"cd {shlex.quote(sandbox.root)}/{shlex.quote(folder)} && find . -type f -printf '%P\\0' | head -z -n {SKILL_FILES_MAX + 1}")
    paths = [p for p in result.stdout.split("\0") if p]
    if result.exit_code != 0 or not paths or len(paths) > SKILL_FILES_MAX:
        raise AppError(422, "skill_invalid", f"Only a skill of 1 to {SKILL_FILES_MAX} files can be moved.")
    files = {}
    for rel in paths:
        found = await agent_service.read_file(settings, agent_id, f"{folder}/{rel}")
        if found.encoding != "utf-8":
            raise AppError(422, "skill_invalid", f"{rel} is not text, so the skill cannot be moved.")
        files[rel] = found.content
    return files


async def move(settings: Settings, db: AsyncSession, agent_id: str, user_id: str, body: MoveBody, at: datetime) -> dict:
    """Moves a note or skill between this workspace and the user's own scope, or changes how a note
    loads, and records it in the ledger. Returns the ledger row. The destination's budget applies."""
    name, kind, scope, to_scope = body.name.strip(), body.kind, body.scope, body.to_scope
    if kind == "skill" and body.load:
        raise AppError(422, "move_invalid", "Only a note can load after a failure.")
    now = await read_learned(settings, agent_id, user_id)
    if not now.has(kind, name, scope):
        raise AppError(404, f"{kind}_not_found", f"There is no {kind} named {name} {'in your own scope' if scope == 'user' else 'in this workspace'}.")
    load_now = now.load(scope, name) if kind == "note" else None
    load = body.load or load_now
    if to_scope == scope and load == load_now:
        raise AppError(422, "move_invalid", "It is already there and loads that way.")
    if to_scope != scope:
        if now.has(kind, name, to_scope):
            raise _exists(kind, name, to_scope)
        if found := budgets.over(kind, to_scope, now.of(kind, to_scope), [], (name, now.get(kind, name, scope) or "")):
            raise AppError(409, "over_budget", budgets.message(found, "Moving this", "then move it again"))
    owners = {"workspace": agent_id, "user": user_id}
    commit = commit_note = None
    if kind == "note":
        text = now.get(kind, name, scope)
        before = {name: text}
        knowledge_service.write_note(settings, owners[to_scope], name, text, to_scope, load)
        if to_scope != scope:
            knowledge_service.delete_note(settings, owners[scope], name, scope)
    elif scope == "workspace":
        files = await _workspace_skill_files(settings, agent_id, name)
        before = {name: files}
        # Written to the destination first, so a failure part way leaves a copy rather than nothing.
        await knowledge_service.put_user_skill(settings, user_id, name, files)
        commit, commit_note = await _commit(settings, agent_id, await _remove_workspace_skills(settings, agent_id, [name]), f"Echo: moved skill {name} to the user's own skills")
    else:
        files = (await knowledge_service.read_user_skills(settings, user_id))[name]
        before = {name: files}
        try:
            paths = list(check_skill(name, files))
        except ValueError as error:
            raise AppError(422, "skill_invalid", f"The skill cannot be moved: {error}") from None
        for rel, text in files.items():
            await agent_service.write_file(settings, agent_id, f"{SKILLS_DIR}/{name}/{rel}", text)
        commit, commit_note = await _commit(settings, agent_id, paths, f"Echo: moved skill {name} from the user's own skills")
        await knowledge_service.delete_user_skill(settings, user_id, name)
    row = {
        "id": learning.new_id(), "agent_id": agent_id, "proposal_id": None, "op": "move", "kind": kind, "target": name,
        "problem": f"Moved by the user from {scope} to {to_scope} scope" + (f", loading {load}" if kind == "note" else "") + ".",
        "trigger": "user", "expected": "", "commit": commit, "commit_note": commit_note, "model": None, "accepted_by": "user",
        "before": before, "scope": to_scope, "load": load, "at": at,
    }
    await learning.add_ledger(db, row)
    await db.commit()
    return row


def _exists(kind: str, name: str, scope: str) -> AppError:
    where = "your own notes and skills" if scope == "user" else "this workspace"
    return AppError(409, "name_exists", f"There is already a {'note' if kind == 'note' else 'skill'} named {name} in {where}. Retire or rename one of them first.")


def _decided() -> AppError:
    return AppError(409, "proposal_decided", "This proposal was already accepted or rejected.")
