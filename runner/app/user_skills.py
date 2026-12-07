"""Skills that load in every workspace of one user, kept on the runner's volume because they are read
and run inside the jails. Only this process writes them, outside any jail; protected jails of the
user's workspaces see them read-only at `MOUNT`, so nothing a command does can change or plant a link
in them. The api decides what is kept (budgets, proposals); these checks keep a bad request from
reaching anything but the user's own folder."""

import os
import re
import shutil
import tempfile
from pathlib import Path, PurePosixPath

from app import jail

MOUNT = "/user-skills"
USER_ID = re.compile(r"[0-9a-f]{32}")
SKILL_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
PART = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}")
# The same limits the api puts on a workspace skill.
FILES_MAX = 10
FILE_MAX = 64 * 1024
# Far above the api's budget; only stops a listing from growing without bound.
LIST_MAX = 100


def check_user(user_id: str) -> str:
    if not USER_ID.fullmatch(user_id):
        raise jail.JailError("invalid_user_id", "A user id is 32 lowercase hex characters.")
    return user_id


def _check_name(name: str) -> str:
    if not SKILL_NAME.fullmatch(name):
        raise jail.JailError("invalid_skill", "A skill name is 1 to 64 lowercase letters, digits and hyphens.")
    return name


def _check_path(rel: str) -> PurePosixPath:
    # Checked on the raw text: PurePosixPath would quietly drop "." and repeated slashes.
    parts = rel.split("/")
    if not 1 <= len(parts) <= 4 or not all(PART.fullmatch(p) for p in parts):
        raise jail.JailError("invalid_skill", f"{rel[:100]} is not a file path inside the skill's folder.")
    return PurePosixPath(rel)


def skills_dir(settings: jail.Settings, user_id: str) -> Path:
    return settings.data_dir / "users" / check_user(user_id) / "skills"


def ensure_dir(settings: jail.Settings, user_id: str) -> Path:
    folder = skills_dir(settings, user_id)
    folder.mkdir(parents=True, exist_ok=True, mode=0o755)
    return folder


def list_skills(settings: jail.Settings, user_id: str) -> dict[str, dict[str, str]]:
    folder = skills_dir(settings, user_id)
    found: dict[str, dict[str, str]] = {}
    if not folder.is_dir():
        return found
    for entry in sorted(folder.iterdir()):
        if len(found) >= LIST_MAX or not SKILL_NAME.fullmatch(entry.name) or entry.is_symlink() or not entry.is_dir():
            continue
        files: dict[str, str] = {}
        for root, dirs, names in os.walk(entry):
            dirs[:] = [d for d in dirs if not (Path(root) / d).is_symlink()]
            for name in names:
                path = Path(root) / name
                if path.is_symlink() or not path.is_file() or len(files) >= FILES_MAX:
                    continue
                files[path.relative_to(entry).as_posix()] = path.read_bytes()[:FILE_MAX].decode(errors="replace")
        found[entry.name] = files
    return found


def put_skill(settings: jail.Settings, user_id: str, name: str, files: dict[str, str]) -> None:
    """Replaces the whole skill. Written to a temporary folder beside it and renamed into place, so a
    jail reading the skill sees the old or the new one, never half of each."""
    _check_name(name)
    if not 1 <= len(files) <= FILES_MAX or "SKILL.md" not in files:
        raise jail.JailError("invalid_skill", f"A skill has a SKILL.md and at most {FILES_MAX} files.")
    paths = {_check_path(rel): text for rel, text in files.items()}
    if any(len(text.encode()) > FILE_MAX for text in paths.values()):
        raise jail.JailError("invalid_skill", f"Each file of a skill is at most {FILE_MAX // 1024} KB.")
    folder = ensure_dir(settings, user_id)
    tmp = Path(tempfile.mkdtemp(dir=folder, prefix=".new-"))
    try:
        os.chmod(tmp, 0o755)
        for rel, text in paths.items():
            target = tmp.joinpath(*rel.parts)
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
            target.write_text(text)
            os.chmod(target, 0o644)
        target = folder / name
        old = None
        if target.exists() or target.is_symlink():
            old = Path(tempfile.mkdtemp(dir=folder, prefix=".old-"))
            os.rename(target, old / "skill")
        os.rename(tmp, target)
        tmp = None
        if old is not None:
            shutil.rmtree(old, ignore_errors=True)
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)


def delete_skill(settings: jail.Settings, user_id: str, name: str) -> bool:
    target = skills_dir(settings, user_id) / _check_name(name)
    if target.is_symlink():
        target.unlink()
        return True
    if not target.is_dir():
        return False
    shutil.rmtree(target)
    return True
