"""What an agent has learned: its skills, which live in its workspace and are read through the
runner like every other workspace file, and its notes, which the harness's memory store keeps as one
Markdown file each in the api's data volume."""

import logging
import re
import shlex
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from strands.vended_plugins.skills import Skill as HarnessSkill

from apps.agents.models.knowledge import Note, Skill, Skills
from apps.agents.services.paths import check_agent_id
from core.config import Settings
from core.errors import AppError
import httpx

from sandbox.runner_sandbox import RunnerSandbox, raise_for_runner_error, runner_client

logger = logging.getLogger(__name__)

SKILLS_DIR = ".agent/skills"
MAX_SKILLS = 100
MAX_SKILL_BYTES = 64 * 1024
# The agentskills.io limit; the harness puts the whole description in the system prompt.
MAX_DESCRIPTION = 1024
MAX_NOTES = 200

# Per skill folder: its name, 1 or 0 for whether it has a SKILL.md (any case, as the harness finds
# it), then the file's first 64 KB with NUL bytes removed so they cannot break the record.
_LIST_SKILLS = f"""cd {SKILLS_DIR} 2>/dev/null || exit 0
for d in */; do
  d=${{d%/}}; [ -d "$d" ] || continue
  f=$(find "$d" -maxdepth 1 -type f -iname skill.md | head -n 1)
  if [ -n "$f" ]; then printf '%s\\0%s\\0' "$d" 1; head -c {MAX_SKILL_BYTES} "$f" | tr -d '\\000'; else printf '%s\\0%s\\0' "$d" 0; fi
  printf '\\0'
done | head -z -n {(MAX_SKILLS + 1) * 3}"""


def check_skill(folder: str, content: str | None) -> tuple[str, str, str | None]:
    """(status, description, problem) for one skill folder, by the harness's own parser."""
    if content is None:
        return "skipped", "", "There is no SKILL.md in this folder."
    try:
        skill = HarnessSkill.from_content(content)
    except Exception as error:
        return "skipped", "", f"The harness cannot load it: {error}"
    try:
        HarnessSkill.from_content(content, strict=True)
    except ValueError:
        return "warning", skill.description, "The name should be 1 to 64 lowercase letters, digits and single hyphens."
    if skill.name != folder:
        return "warning", skill.description, f"The name in SKILL.md is {skill.name!r}, not the folder name {folder!r}."
    if len(skill.description) > MAX_DESCRIPTION:
        return "warning", skill.description, f"The description is longer than {MAX_DESCRIPTION} characters."
    return "ok", skill.description, None


async def read_skills(settings: Settings, agent_id: str) -> tuple[dict[str, str | None], bool]:
    """Each skill folder's SKILL.md (None when it has none), and whether there were more folders."""
    sandbox = RunnerSandbox(check_agent_id(agent_id), settings.runner_socket, settings.command_timeout)
    result = await sandbox.execute(_LIST_SKILLS)
    if result.exit_code != 0:
        logger.warning("Listing skills exited %s: %s", result.exit_code, result.stderr[-2000:])
        raise AppError(500, "command_failed", "The workspace could not list its skills.")
    fields = result.stdout.split("\0")
    records = [fields[i : i + 3] for i in range(0, len(fields) - 2, 3)]
    return {folder: content if has_file == "1" else None for folder, has_file, content in records[:MAX_SKILLS]}, len(records) > MAX_SKILLS


async def list_skills(settings: Settings, agent_id: str) -> Skills:
    found, truncated = await read_skills(settings, agent_id)
    skills = []
    for folder, content in found.items():
        status, description, problem = check_skill(folder, content)
        skills.append(Skill(name=folder, description=description, path=f"{SKILLS_DIR}/{folder}/SKILL.md", status=status, problem=problem))
    return Skills(skills=skills, truncated=truncated)


# Where the runner mounts the user's own skills in the agent's jail, read-only.
USER_SKILLS_DIR = "/user-skills"


async def _user_skills_call(settings: Settings, method: str, user_id: str, name: str = "", body: dict | None = None) -> dict:
    """User skills live on the runner's volume, since jails read and run them, so they are read and
    written through the runner, which writes them outside any jail."""
    # Checked here too so a name like ".." never reaches the runner's URL, where it would be resolved away.
    if name and not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", name):
        raise AppError(404, "skill_not_found", "You have no skill with this name.")
    path = f"/users/{check_agent_id(user_id)}/skills" + (f"/{name}" if name else "")
    try:
        async with runner_client(settings.runner_socket) as client:
            response = await client.request(method, path, json=body)
            await raise_for_runner_error(response)
            return response.json()["data"]
    except httpx.HTTPError as error:
        logger.warning("User skills %s %s failed: %s", method, path, error)
        raise AppError(502, "user_skills_unavailable", "Echo could not reach your skills just now. Try again in a moment.") from None


async def read_user_skills(settings: Settings, user_id: str) -> dict[str, dict[str, str]]:
    """Each of the user's own skills with all its files by path."""
    return await _user_skills_call(settings, "GET", user_id)


async def put_user_skill(settings: Settings, user_id: str, name: str, files: dict[str, str]) -> None:
    """Replaces the whole skill with `files`."""
    await _user_skills_call(settings, "PUT", user_id, name, {"files": files})


async def delete_user_skill(settings: Settings, user_id: str, name: str) -> None:
    await _user_skills_call(settings, "DELETE", user_id, name)


async def list_user_skills(settings: Settings, user_id: str) -> Skills:
    skills = []
    for folder, files in (await read_user_skills(settings, user_id)).items():
        status, description, problem = check_skill(folder, files.get("SKILL.md"))
        skills.append(Skill(name=folder, description=description, path=f"{USER_SKILLS_DIR}/{folder}/SKILL.md", status=status, problem=problem))
    return Skills(skills=skills, truncated=False)


# Each scope and load mode is its own folder, side by side rather than nested, because the memory
# store searches everything under its root. `memory/<workspace>` is where notes always were.
NOTE_FOLDERS = {
    ("workspace", "always"): "memory",
    ("workspace", "after_failure"): "memory-after-failure",
    ("user", "always"): "user-memory",
    ("user", "after_failure"): "user-memory-after-failure",
}
LOADS = ("always", "after_failure")
NOTE_NAME = re.compile(r"[a-z0-9][a-z0-9_.-]{0,99}")


def notes_dir(settings: Settings, owner_id: str, scope: str = "workspace", load: str = "always") -> Path:
    """`owner_id` is the workspace id for workspace scope and the user id for user scope; both are
    32 hex characters, checked here because the id becomes a folder name."""
    return settings.data_dir / NOTE_FOLDERS[(scope, load)] / check_agent_id(owner_id)


def _note_files(settings: Settings, owner_id: str, scope: str, load: str) -> list[Path]:
    folder = notes_dir(settings, owner_id, scope, load)
    files = [p for p in folder.glob("*.md") if p.is_file() and not p.is_symlink()] if folder.is_dir() else []
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


def _find(settings: Settings, owner_id: str, scope: str, name: str) -> tuple[Path, str] | None:
    # Matched against the files present, so nothing from the request is joined into a path.
    for load in LOADS:
        if match := next((p for p in _note_files(settings, owner_id, scope, load) if p.stem == name), None):
            return match, load
    return None


def list_notes(settings: Settings, owner_id: str, scope: str = "workspace") -> list[Note]:
    files = [(p, load) for load in LOADS for p in _note_files(settings, owner_id, scope, load)]
    files.sort(key=lambda f: f[0].stat().st_mtime, reverse=True)
    return [
        Note(name=p.stem, text=p.read_text(errors="replace"), updated_at=datetime.fromtimestamp(p.stat().st_mtime, UTC), load=load)
        for p, load in files[:MAX_NOTES]
    ]


def read_note(settings: Settings, owner_id: str, name: str, scope: str = "workspace") -> str | None:
    found = _find(settings, owner_id, scope, name)
    return found[0].read_text(errors="replace") if found else None


def note_load(settings: Settings, owner_id: str, name: str, scope: str = "workspace") -> str | None:
    found = _find(settings, owner_id, scope, name)
    return found[1] if found else None


def write_note(settings: Settings, owner_id: str, name: str, text: str, scope: str = "workspace", load: str | None = None) -> None:
    """Replaces or creates the note. `name` must already be a safe file stem (a note name as listed,
    or one made by slugging a title), which the caller checks. A name is one note per scope, so a
    note given a new `load` moves folders; `load` None keeps how an existing note loads."""
    if not NOTE_NAME.fullmatch(name) or ".." in name:
        raise AppError(400, "note_invalid", "A note's name is lowercase letters, digits and hyphens.")
    found = _find(settings, owner_id, scope, name)
    load = load or (found[1] if found else "always")
    folder = notes_dir(settings, owner_id, scope, load)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.md"
    if path.is_symlink():
        raise AppError(400, "note_invalid", "This note cannot be written.")
    path.write_text(text)
    if found and found[1] != load:
        found[0].unlink()


def delete_note(settings: Settings, owner_id: str, name: str, scope: str = "workspace") -> None:
    found = _find(settings, owner_id, scope, name)
    if found is None:
        raise AppError(404, "note_not_found", "There is no note with this name." if scope == "user" else "This agent has no note with this name.")
    found[0].unlink()


_HASH_SKILLS = f"[ -d {SKILLS_DIR} ] || exit 0; find {SKILLS_DIR} -type f -print0 | head -z -n 5000 | xargs -0 -r sha1sum"
# The whole working copy as a git tree, tracked and untracked files alike and .gitignore honoured,
# written through a copy of the index so the user's own staging is never touched. Copying the real
# index keeps git's stat cache, so only changed files are hashed; -p keeps its time too, which git
# needs to rehash a file changed in the same second the index was written. With no index yet git starts a new
# one. The blobs it writes are ordinary loose objects that git's own gc removes once unreferenced.
# The workspace's own git config could name an fsmonitor command; the probe should not start one.
# Clean filters still apply, as they do to the user's own `git add`; the probe runs with the learned
# files read-only, so a filter the agent planted cannot write them either.
_WRITE_TREE = (
    'i=$(mktemp) && { cp -p .git/index "$i" 2>/dev/null || rm -f "$i"; '
    'GIT_INDEX_FILE="$i" git -c core.fsmonitor=false add -A >/dev/null 2>&1 && GIT_INDEX_FILE="$i" git write-tree; }; rm -f "$i"'
)
# One sandbox call before and after each turn. Each section starts with its marker line, so one that
# fails leaves only its own part empty.
_PROBE = (
    f"echo @@skills; ( {_HASH_SKILLS} ) 2>/dev/null && echo @@skills-ok; "
    f"echo @@tree; {_WRITE_TREE}; "
    # What AGENTS.md is (and a link's target), so the end of a turn can put back one the read-only
    # mount could not cover. Read after the tree, so a filter run by its `git add` cannot change it
    # unseen, and hashed without filters, as the raw bytes a restore writes back. The blob is written
    # into git when it can be, so a linked one can be restored.
    "echo @@agents_md_kind; if [ -L AGENTS.md ]; then echo link; readlink AGENTS.md; elif [ -f AGENTS.md ]; then echo file; "
    "elif [ -e AGENTS.md ]; then echo other; else echo missing; fi; "
    "echo @@agents_md; [ -f AGENTS.md ] && { git hash-object --no-filters -w AGENTS.md || git hash-object --no-filters AGENTS.md; } 2>/dev/null; "
    "true"
)
_OBJECT_ID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
# Paths listed per change set; a turn that touches more (a generated folder) is still marked changed.
MAX_CHANGES = 500


@dataclass
class Probe:
    """The workspace as a turn sees it. `skills` is path to checksum under the skills folder:
    checksums, not git status, so a change the agent already committed still counts. `agents_md` is
    the git blob id of AGENTS.md, and `tree` the git tree of the working copy. Each is None when it
    could not be read (or, for AGENTS.md, when there is none). `agents_md_kind` is file, link, other
    or missing, and `agents_md_link` a link's target."""

    skills: dict[str, str] | None
    agents_md: str | None
    tree: str | None
    agents_md_kind: str | None = None
    agents_md_link: str | None = None


async def probe(settings: Settings, agent_id: str) -> Probe:
    sandbox = RunnerSandbox(check_agent_id(agent_id), settings.runner_socket, settings.command_timeout, protect_learned=True)
    result = await sandbox.execute(_PROBE)
    return parse_probe(result.stdout)


def parse_probe(stdout: str) -> Probe:
    sections: dict[str, list[str]] = {}
    current = None
    for line in stdout.splitlines():
        if line.startswith("@@"):
            current = line[2:]
            sections[current] = []
        elif current is not None:
            sections[current].append(line)
    skills = None
    if "skills-ok" in sections:
        skills = {}
        for line in sections["skills"]:
            digest, _, path = line.partition("  ")
            if path:
                skills[path] = digest
    kind = sections.get("agents_md_kind") or [None]
    return Probe(
        skills, _object_id(sections.get("agents_md")), _object_id(sections.get("tree")),
        kind[0] if kind[0] in ("file", "link", "other", "missing") else None,
        "\n".join(kind[1:]) if kind[0] == "link" else None,
    )


# The agent's version of AGENTS.md kept with the turn, enough for any file the harness would show.
HELD_BACK_MAX = 64 * 1024


async def put_back_agents_md(settings: Settings, agent_id: str, start: Probe) -> dict:
    """Puts AGENTS.md back as the turn found it: removed when there was none, or the link restored
    and its file rewritten from the blob the start probe stored. Returns what the agent left there,
    its text (only when it resolves inside the workspace) or a link's target, and whether it worked."""
    restore = "rm -f -- AGENTS.md"
    if start.agents_md_kind == "link":
        restore += f" && ln -s -- {shlex.quote(start.agents_md_link or '')} AGENTS.md"
        restore += f" && git cat-file blob {start.agents_md} > AGENTS.md" if start.agents_md else " && false"
    sandbox = RunnerSandbox(check_agent_id(agent_id), settings.runner_socket, settings.command_timeout)
    result = await sandbox.execute(
        f"echo @@link; [ -L AGENTS.md ] && readlink AGENTS.md\n"
        f'echo @@text; case "$(realpath AGENTS.md 2>/dev/null)" in "$PWD"/*) [ -f AGENTS.md ] && head -c {HELD_BACK_MAX} AGENTS.md;; esac\n'
        f"echo; echo @@restore; ( {restore} ) 2>/dev/null && echo ok"
    )
    out = result.stdout
    link, _, rest = out.partition("@@text\n")
    text, _, restored = rest.rpartition("\n@@restore\n")
    link = link.removeprefix("@@link\n").removesuffix("\n")
    return {
        "path": "AGENTS.md", "restored": restored.strip() == "ok",
        "agent_link": link or None, "agent_text": None if link else text or None,
    }


def _object_id(lines: list[str] | None) -> str | None:
    value = (lines or [""])[-1].strip() if lines else ""
    return value if _OBJECT_ID.fullmatch(value) else None


async def tree_diff(settings: Settings, agent_id: str, a: str | None, b: str | None) -> list[dict] | None:
    """Files that differ between two trees the probe wrote, as git's status letter, path and lines
    added and removed. None when either tree is unknown or git cannot read it any more."""
    if not (a and b and _OBJECT_ID.fullmatch(a) and _OBJECT_ID.fullmatch(b)):
        return None
    if a == b:
        return []
    sandbox = RunnerSandbox(check_agent_id(agent_id), settings.runner_socket, settings.command_timeout)
    result = await sandbox.execute(f"git diff --raw --numstat -z --no-renames --no-ext-diff --no-textconv --no-color {a} {b}")
    if result.exit_code != 0:
        return None
    return parse_changes(result.stdout)


def parse_changes(stdout: str) -> list[dict]:
    """`git diff --raw --numstat -z`: every file's `:<modes> <ids> <letter>` and path, then every
    file's `added<tab>removed<tab>path`, with dashes for a binary file."""
    changes: dict[str, dict] = {}
    parts = iter(stdout.split("\0"))
    for part in parts:
        if part.startswith(":"):
            path = next(parts, "")
            if path and len(changes) < MAX_CHANGES:
                changes[path] = {"path": path, "status": part.rsplit(" ", 1)[-1][:1], "added": None, "removed": None}
        elif part.count("\t") >= 2:
            added, removed, path = part.split("\t", 2)
            if path in changes and added.isdigit() and removed.isdigit():
                changes[path].update(added=int(added), removed=int(removed))
    return list(changes.values())


def changed_skills(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """Skill folders with a file added, changed or removed."""
    changed = {p for p in before.keys() | after.keys() if before.get(p) != after.get(p)}
    return sorted({p.split("/")[2] for p in changed if p.count("/") >= 3})
