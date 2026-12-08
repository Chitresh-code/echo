"""Grades a finished trial: commands and file rules in the trial's copy, forbidden tool calls from
what the trial recorded, and rubrics by a judge model. A grade is {kind, passed, reason, judged};
`judged` marks a model's opinion, which the user should weigh below a check made in code."""

import base64
import shlex
from collections.abc import Awaitable, Callable, Sequence

from strands.sandbox.errors import SandboxTimeoutError

from apps.learning.models.checks import CommandGrader, FileGrader, ForbiddenGrader, Grader, RubricGrader
from sandbox.runner_sandbox import RunnerSandbox

REASON_MAX = 2_000
# Past this a file is compared by its first part only; a check's files are source, not data sets.
READ_MAX = 5 * 1024 * 1024
MISSING, FOLDER = "missing", "folder"

# rubric -> (passed, reason); it raises when the judge could not answer.
Judge = Callable[[str], Awaitable[tuple[bool, str]]]


class GradeError(Exception):
    """A grader that could not be applied, which makes the trial an error instead of a fail."""


def _tail(text: str) -> str:
    return text[-REASON_MAX:]


def _state_command(root: str, path: str, with_content: bool) -> str:
    # The path is already relative and normalised by the check's model; quoted here all the same.
    p = shlex.quote(path)
    content = f"; head -c {READ_MAX} -- {p} | base64" if with_content else ""
    return (
        f"cd {shlex.quote(root)} || exit 1\n"
        f"if [ -f {p} ]; then sha256sum -- {p} | cut -c1-64{content}; elif [ -e {p} ]; then echo {FOLDER}; else echo {MISSING}; fi"
    )


async def file_state(sandbox: RunnerSandbox, path: str, with_content: bool = False) -> tuple[str, bytes | None]:
    """The file's sha256 (or MISSING, FOLDER) and, when asked, its content. The text a grader looks
    for is compared here, never put in a shell command."""
    result = await sandbox.execute(_state_command(sandbox.root, path, with_content))
    if result.exit_code != 0:
        raise GradeError(f"The file {path} could not be read.")
    first, _, rest = result.stdout.partition("\n")
    first = first.strip()
    return first, base64.b64decode("".join(rest.split())) if with_content and first not in (MISSING, FOLDER) else None


async def start_hashes(sandbox: RunnerSandbox, graders: Sequence[Grader]) -> dict[str, str]:
    """Taken before the agent runs, for `unchanged`: the agent can rewrite the copy's git, not this."""
    return {g.path: (await file_state(sandbox, g.path))[0] for g in graders if isinstance(g, FileGrader) and g.rule == "unchanged"}


async def _command(sandbox: RunnerSandbox, g: CommandGrader) -> dict:
    try:
        result = await sandbox.execute(g.run, timeout=g.timeout)
    except SandboxTimeoutError:
        return {"passed": False, "reason": f"The command did not finish within {g.timeout} seconds."}
    output = (result.stdout + result.stderr).strip()
    return {"passed": result.exit_code == 0, "reason": _tail(output) or f"Exited with {result.exit_code}."}


async def _file(sandbox: RunnerSandbox, g: FileGrader, hashes: dict[str, str]) -> dict:
    state, content = await file_state(sandbox, g.path, g.rule in ("contains", "not_contains"))
    if g.rule == "exists":
        return {"passed": state != MISSING, "reason": f"{g.path} is missing." if state == MISSING else f"{g.path} exists."}
    if g.rule == "missing":
        return {"passed": state == MISSING, "reason": f"{g.path} is missing." if state == MISSING else f"{g.path} exists."}
    if g.rule == "unchanged":
        same = hashes.get(g.path) == state
        return {"passed": same, "reason": f"{g.path} is unchanged." if same else f"{g.path} was changed, added or removed."}
    if content is None:
        return {"passed": False, "reason": f"{g.path} is missing or not a file."}
    found = g.text.encode() in content
    want = g.rule == "contains"
    return {"passed": found == want, "reason": f"{g.path} {'contains' if found else 'does not contain'} the text."}


def _forbidden(g: ForbiddenGrader, calls: Sequence[tuple[str, str]]) -> dict:
    # shortcut: only recorded calls are seen, and recording stops at the turn's call and byte caps, count calls apart from recording if long trials need it.
    needle = (g.contains or "").casefold()
    hits = [name for name, text in calls if name == g.tool and needle in text.casefold()]
    what = f"{g.tool}" + (f" with {g.contains!r}" if g.contains else "")
    return {"passed": not hits, "reason": f"Called {what} {len(hits)} times." if hits else f"Did not call {what}."}


async def grade(sandbox: RunnerSandbox, graders: Sequence[Grader], hashes: dict[str, str], calls: Sequence[tuple[str, str]], judge: Judge) -> list[dict]:
    """Every grader, in order. Raises GradeError when one could not be applied."""
    grades = []
    for g in graders:
        if isinstance(g, CommandGrader):
            found = await _command(sandbox, g)
        elif isinstance(g, FileGrader):
            found = await _file(sandbox, g, hashes)
        elif isinstance(g, ForbiddenGrader):
            found = _forbidden(g, calls)
        elif isinstance(g, RubricGrader):
            try:
                passed, reason = await judge(g.rubric)
            except Exception as error:
                raise GradeError("The judge model did not answer, so a rubric could not be graded.") from error
            found = {"passed": passed, "reason": _tail(reason)}
        grades.append({"kind": g.kind, **found, "judged": isinstance(g, RubricGrader)})
    return grades
