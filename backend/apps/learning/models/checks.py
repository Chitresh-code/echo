"""Checks: a turn the user corrected, kept as a task that can be replayed and graded the same way
every time. The reviewer fills DraftCheck, so every field is limited and checked here or in code."""

from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from apps.agents.services.paths import safe_relpath
from core.db import UtcDateTime
from core.errors import AppError

TEXT_MAX = 2_000
GRADERS_MAX = 5
# Ten minutes: enough for a project's test suite, short enough that one check cannot hold up a run.
COMMAND_TIMEOUT_MAX = 600


class CommandGrader(BaseModel):
    """Passes when the command exits 0 in the finished copy of the workspace."""

    kind: Literal["command"]
    run: str = Field(min_length=1, max_length=TEXT_MAX)
    timeout: int = Field(120, ge=1, le=COMMAND_TIMEOUT_MAX)


class FileGrader(BaseModel):
    """A file's state at the end: present, absent, containing or not containing a text, or the same as at the start."""

    kind: Literal["file"]
    path: str = Field(min_length=1, max_length=500)
    rule: Literal["exists", "missing", "contains", "not_contains", "unchanged"]
    text: str | None = Field(None, min_length=1, max_length=TEXT_MAX)

    @field_validator("path")
    @classmethod
    def _path(cls, value: str) -> str:
        try:
            return safe_relpath(value)
        except AppError as error:
            raise ValueError(error.message) from None

    @model_validator(mode="after")
    def _text(self):
        if (self.rule in ("contains", "not_contains")) != (self.text is not None):
            raise ValueError("text is needed for contains and not_contains, and only for those")
        return self


class ForbiddenGrader(BaseModel):
    """Fails when the turn called `tool`, or only such calls whose input contains `contains` (any case).
    A plain substring, never a pattern, so a grader cannot be made slow on purpose."""

    kind: Literal["forbidden"]
    tool: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_.-]+$")
    contains: str | None = Field(None, min_length=1, max_length=200)


class RubricGrader(BaseModel):
    """Graded by a judge model against the final answer and the changed files."""

    kind: Literal["rubric"]
    rubric: str = Field(min_length=1, max_length=TEXT_MAX)


Grader = Annotated[CommandGrader | FileGrader | ForbiddenGrader | RubricGrader, Field(discriminator="kind")]
Graders = Annotated[list[Grader], Field(min_length=1, max_length=GRADERS_MAX)]


class DraftCheck(BaseModel):
    """A check the reviewer drafts from a turn the user corrected."""

    turn: int = Field(description="The number of the turn whose work was corrected, as shown in the chat (## Turn <n>): the one before the message that corrects it.")
    title: str = Field(description="A short name for the check, at most 80 characters.")
    expected: str = Field(description="What a correct result looks like, in the user's terms, at most 2000 characters.")
    setup: str = Field("", description="A command to run before the task, such as installing dependencies. Usually empty.")
    # Plain objects rather than the Grader union: one malformed grader then drops only this draft in
    # code, instead of failing the reviewer's whole answer and its proposals with it.
    graders: list[dict] = Field(description=(
        "1 to 5 ways to grade it, code before judgement. Shapes: "
        '{"kind": "command", "run": "<shell command, passes on exit 0>", "timeout": <seconds, default 120>}; '
        '{"kind": "file", "path": "<relative path>", "rule": "exists|missing|contains|not_contains|unchanged", "text": "<only for contains and not_contains>"}; '
        '{"kind": "forbidden", "tool": "<tool name the agent must not call>", "contains": "<optional text the call\'s input contains>"}; '
        '{"kind": "rubric", "rubric": "<what a judge checks in the answer and changed files, only for what code cannot check>"}.'
    ))
    quote: str = Field(description="The user's own words that show the correction, copied exactly from one of their messages.")


class NewCheck(BaseModel):
    chat_id: str = Field(min_length=1, max_length=64)
    turn_n: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=80)
    expected: str = Field(min_length=1, max_length=TEXT_MAX)
    setup: str | None = Field(None, min_length=1, max_length=TEXT_MAX)
    graders: Graders


class CheckEdit(BaseModel):
    """Changes to a check; anything left out stays as it is. An empty setup removes it."""

    title: str | None = Field(None, min_length=1, max_length=80)
    expected: str | None = Field(None, min_length=1, max_length=TEXT_MAX)
    setup: str | None = Field(None, max_length=TEXT_MAX)
    graders: Graders | None = None


class Check(BaseModel):
    id: str
    chat_id: str
    turn_n: int
    # The review that drafted it; null for one the user made.
    review_id: str | None
    title: str
    prompt: str
    expected: str
    setup: str | None
    graders: list[Grader]
    # The workspace tree the turn started from.
    tree: str
    quote: str | None
    # Drafted from a chat that read outside content, which could have steered the reviewer's graders.
    tainted: bool
    status: Literal["draft", "saved", "rejected"]
    reason: str | None
    created_at: UtcDateTime
    updated_at: UtcDateTime
    decided_at: UtcDateTime | None


class CheckDetail(Check):
    # Whether the starting tree is still in the workspace's git; a missing one cannot be replayed.
    snapshot: Literal["ok", "missing"]


class Checks(BaseModel):
    checks: list[Check]
