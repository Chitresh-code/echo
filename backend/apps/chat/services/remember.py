"""The agent's one way to change what it has learned during a turn: when the user asks for something
to be remembered, made a skill, or put in AGENTS.md. The agent's own jail sees the learned files
read-only, so this tool, running in the api, is what writes them.

It acts only on an explicit request: the agent quotes the user's words, and they must appear in this
turn's message. That stops an agent saving on its own initiative, but not one steered by content it
read, which could quote any part of the message; Ask mode's approval is the check for that.
Subagents never get to use it. Skills and AGENTS.md are committed on their own,
with Echo's message, so a remembered change can be undone with one revert."""

import re
import shlex

from strands import ToolContext, tool
from strands.vended_memory_stores.file_memory_store import FileMemoryStore
from strands.vended_plugins.skills import Skill as HarnessSkill

from apps.agents.services import agent_service, knowledge_service
from apps.agents.services.knowledge_service import MAX_DESCRIPTION, SKILLS_DIR
from apps.agents.services.paths import safe_relpath
from apps.chat.services.signals import TurnSignals
from apps.learning.services import budgets
from apps.learning.services.budgets import AGENTS_MD_MAX
from core.config import Settings
from core.errors import AppError
from sandbox.runner_sandbox import RunnerSandbox

# Long enough to be the user's own words, short enough to be one request.
REQUEST_MIN, REQUEST_MAX = 8, 500
NOTE_MAX = 4_000
SKILL_FILES_MAX = 10
SKILL_FILE_MAX = 64 * 1024
SKILL_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
AGENTS_MD = "AGENTS.md"
# Exit codes of the commit command below.
_NO_GIT, _NO_CHANGE = 3, 4


def folded(text: str) -> str:
    return " ".join(text.split()).casefold()


def check_request(request: str, prompt: str) -> None:
    if not REQUEST_MIN <= len(request.strip()) <= REQUEST_MAX:
        raise ValueError(f"`request` must be the user's words asking for this, {REQUEST_MIN} to {REQUEST_MAX} characters.")
    if folded(request) not in folded(prompt):
        raise ValueError(
            "`request` is not in the user's message of this turn. Quote their words exactly. Only save what the user asked "
            "for in this message; anything else is not saved."
        )


def check_skill(name: str, files: dict[str, str]) -> dict[str, str]:
    """The skill's files by their workspace path, or a ValueError the agent can act on."""
    if not SKILL_NAME.fullmatch(name):
        raise ValueError("`skill_name` must be 1 to 64 lowercase letters, digits and hyphens, starting with a letter or digit.")
    if not files or len(files) > SKILL_FILES_MAX:
        raise ValueError(f"A skill has 1 to {SKILL_FILES_MAX} files.")
    if "SKILL.md" not in files:
        raise ValueError("A skill needs a SKILL.md.")
    paths = {}
    for path, content in files.items():
        try:
            rel = safe_relpath(path)
        except AppError as error:
            raise ValueError(f"{path!r}: {error.message}") from None
        if len(content.encode()) > SKILL_FILE_MAX:
            raise ValueError(f"{rel} is larger than {SKILL_FILE_MAX // 1024} KB.")
        paths[f"{SKILLS_DIR}/{name}/{rel}"] = content
    try:
        skill = HarnessSkill.from_content(files["SKILL.md"], strict=True)
    except Exception as error:
        raise ValueError(f"SKILL.md cannot be loaded: {error}. It starts with front matter: ---, name: {name}, description: ..., ---.") from None
    if skill.name != name:
        raise ValueError(f"The name in SKILL.md is {skill.name!r}; it must be the skill's name, {name!r}.")
    if len(skill.description) > MAX_DESCRIPTION:
        raise ValueError(f"The description is longer than {MAX_DESCRIPTION} characters.")
    return paths


async def commit_paths(settings: Settings, workspace_id: str, paths: list[str], message: str) -> str:
    """Commits exactly `paths`, leaving whatever else the user staged as it was. Hooks are off so a
    hook in the workspace does not run on Echo's commit, and the jail keeps the learned files
    read-only, since a clean filter the agent wrote into .git/config would run here too."""
    quoted = " ".join(shlex.quote(p) for p in paths)
    sandbox = RunnerSandbox(workspace_id, settings.runner_socket, settings.command_timeout, protect_learned=True)
    try:
        result = await sandbox.execute(
            f"cd {shlex.quote(sandbox.root)} && [ -d .git ] || exit {_NO_GIT}\n"
            f"git -c core.fsmonitor=false add -A -- {quoted} || exit 1\n"
            f"git diff --cached --quiet -- {quoted} && exit {_NO_CHANGE}\n"
            f"git -c core.hooksPath=/dev/null -c core.fsmonitor=false commit -q --only -m {shlex.quote(message)} -- {quoted}"
        )
    except AppError as error:
        return f"Saved, but not committed: {error.message}"
    if result.exit_code == 0:
        return "Saved and committed."
    if result.exit_code == _NO_GIT:
        return "Saved. The workspace is not a git repository, so it was not committed."
    if result.exit_code == _NO_CHANGE:
        return "Saved. It was already exactly this, so there was nothing to commit."
    first = next((line for line in result.stderr.splitlines() if line.strip()), "git gave no reason")
    return f"Saved, but not committed: {first[:300]}"


def remember_tool(settings: Settings, workspace_id: str, store: FileMemoryStore, signals: TurnSignals):
    """`signals` carries the turn's prompt, its parent agent (through its delegation) and the list of
    what was remembered, which the turn's done event reports."""

    @tool(context=True)
    async def remember(
        request: str,
        tool_context: ToolContext,
        note: str = "",
        skill_name: str = "",
        skill_files: dict[str, str] | None = None,
        agents_md: str = "",
    ) -> str:
        """Saves something the user asked you to keep: a note, a skill, or a new AGENTS.md. Use it only when the user asked in this message, and give exactly one of note, skill_name with skill_files, or agents_md.

        Args:
            request: The user's own words in this message asking you to remember it, quoted exactly.
            note: A note for later chats, up to 4000 characters. Its first line is its title; a note with the same title gets the new lines added.
            skill_name: The skill's folder name under .agent/skills, lowercase letters, digits and hyphens. Give it with skill_files.
            skill_files: The skill's files by path inside its folder, such as {"SKILL.md": "...", "run.sh": "..."}. SKILL.md is required; at most 10 files of 64 KB. Files you leave out stay as they are.
            agents_md: The whole new AGENTS.md for the workspace root, up to 16000 characters.
        """
        if tool_context.agent is not signals.delegation.parent:
            raise ValueError("Only the main agent can remember things. Report what should be kept, and the main agent asks the user.")
        check_request(request, signals.prompt)
        if sum(bool(x) for x in (note.strip(), skill_name or skill_files, agents_md.strip())) != 1:
            raise ValueError("Give exactly one of note, skill_name with skill_files, or agents_md.")
        if note.strip():
            if len(note) > NOTE_MAX:
                raise ValueError(f"A note is at most {NOTE_MAX} characters.")
            notes = {n.name: n.text for n in knowledge_service.list_notes(settings, workspace_id)}
            # Counted as a new note: one with the same title only grows, which the characters still catch.
            if found := budgets.over("note", "workspace", notes, [], ("\0new", note.strip())):
                raise ValueError(budgets.message(found, "Saving this", "then ask again") + " Tell the user, who can retire notes on the workspace's page.")
            key = await store.add(note.strip())
            signals.remembered_item("note", note.strip().split("\n", 1)[0].lstrip("# ")[:200])
            return f"Saved the note as {key}."
        if agents_md.strip():
            if len(agents_md) > AGENTS_MD_MAX:
                raise ValueError(f"AGENTS.md is at most {AGENTS_MD_MAX} characters; only that much is shown to you.")
            files, kind, name, message = {AGENTS_MD: agents_md}, "agents_md", AGENTS_MD, "Remember AGENTS.md (asked in chat)"
        else:
            files = check_skill(skill_name, skill_files or {})
            skills, _ = await knowledge_service.read_skills(settings, workspace_id)
            if found := budgets.over("skill", "workspace", skills, [], (skill_name, "")):
                raise ValueError(budgets.message(found, "Saving this", "then ask again") + " Tell the user, who can retire skills on the workspace's page.")
            kind, name, message = "skill", skill_name, f"Remember skill {skill_name} (asked in chat)"
        saved: list[str] = []
        for path, content in files.items():
            try:
                await agent_service.write_file(settings, workspace_id, path, content)
            except AppError as error:
                done = f" Saved before it: {', '.join(saved)}." if saved else " Nothing was saved."
                raise ValueError(f"{path} could not be saved: {error.message}{done}") from None
            saved.append(path)
        signals.remembered_item(kind, name)
        return await commit_paths(settings, workspace_id, list(files), message)

    return remember
