from typing import Literal

from pydantic import BaseModel, Field

from apps.learning.models.checks import DraftCheck
from core.db import UtcDateTime

Op = Literal["add", "update", "merge", "retire"]
Kind = Literal["note", "skill", "agents_md"]
# What showed there was something to learn. follow_up, which code finds, becomes correction or
# confirmation once the reviewer has read what the user said.
Trigger = Literal["user_edit", "fixed_failure", "correction", "confirmation", "repeat"]
# workspace loads in this workspace only; user loads in every workspace of the user.
Scope = Literal["workspace", "user"]
# always: whenever its words match; after_failure: only in a turn after a failed or stopped turn in its chat.
Load = Literal["always", "after_failure"]


class ProposedChange(BaseModel):
    """One change the reviewer proposes. Filled by the model, so every field is checked in code."""

    op: Op
    kind: Kind
    target: str = Field(description="For a note: its name as listed, or for add its title. For a skill: its folder name. For AGENTS.md: AGENTS.md.")
    sources: list[str] = Field(default_factory=list, description="For merge: the other items of the same kind folded into the target and retired.")
    # Required, so an answer that leaves it out goes back to the model to complete instead of being dropped.
    content: str = Field(description="For add, update and merge: the note's whole new text (first line is its title), the skill's whole SKILL.md, or the whole new AGENTS.md, never left empty. For retire: an empty string.")
    skill_files: dict[str, str] = Field(default_factory=dict, description="For a skill: its other files by path inside its folder. Usually empty.")
    problem: str = Field(description="The problem this addresses, in one sentence.")
    expected: str = Field(description="What the agent will do differently once this is kept, in one sentence.")
    trigger: Trigger
    quote: str = Field(description="The user's own words this rests on, copied exactly from one of their messages.")
    checked_against: list[str] = Field(default_factory=list, description="The existing items you compared this with, by name.")
    scope: Scope = Field("workspace", description="Where it loads. user only for something about the user that holds in any workspace, not about this project. For update, merge and retire: the scope the target is listed in.")
    load: Load | None = Field(None, description="Notes only. after_failure for a note that fixes a failure mode and would be noise on a normal turn: it is shown only after a failed attempt. Leave empty to keep how an existing note loads (always for a new one).")


class Miss(BaseModel):
    """A change kept earlier that the user had to correct again. Filled by the model, so checked in code."""

    ledger_id: str = Field(description="The change's id, as shown in brackets in the list of changes kept earlier.")
    turn: int = Field(description="The number of the turn whose user message corrects it again, as shown in the chat (## Turn <n>).")
    quote: str = Field(description="The user's own words in that message, copied exactly.")


class ReviewerOutput(BaseModel):
    proposals: list[ProposedChange] = Field(default_factory=list, description="At most 3. Empty when the chat holds no lasting lesson that is not already kept.")
    checks: list[DraftCheck] = Field(default_factory=list, description="At most 2, only for a turn the user corrected. Empty otherwise.")
    misses: list[Miss] = Field(default_factory=list, description="At most 3, only when the user corrected the agent about what a change kept earlier was meant to fix. Usually empty.")


class ProposalGate(BaseModel):
    run_id: str
    reason: str | None = None


class Proposal(BaseModel):
    id: str
    review_id: str
    chat_id: str
    op: Op
    kind: Kind
    target: str
    sources: list[str]
    # {"text"} for a note or AGENTS.md, {"files": {path: content}} for a skill, null for retire.
    content: dict | None
    problem: str
    expected: str
    trigger: Trigger
    quote: str
    checked_against: list[str]
    scope: Scope
    # How a note loads; always for skills and AGENTS.md.
    load: Load
    # The budget accepting it would take over its limit, as {budget, scope, used, after, limit}; null when within.
    over_budget: dict | None
    # The chat read content from outside the workspace (a web page, an MCP tool), which could have steered the reviewer.
    tainted: bool
    # gating: accepted and waiting for its gate run; held: the gate run did not let it through.
    status: Literal["open", "gating", "held", "accepted", "rejected"]
    reason: str | None
    created_at: UtcDateTime
    decided_at: UtcDateTime | None
    # While gating or held: the check run (`run_id`) and, when held, why (`reason`).
    gate: ProposalGate | None = None


class ProposalDetail(Proposal):
    # The target's content now ({"text"} or {"files"}), null when it does not exist, to compare with.
    current: dict | None
    # Whether the target changed since the proposal was made, which makes accepting it as is fail.
    stale: bool


class Proposals(BaseModel):
    proposals: list[Proposal]


class AcceptBody(BaseModel):
    # The content to keep instead of the proposed one, in the same shape: {"text"} or {"files"}.
    content: dict | None = None
    # Only for an add: where it loads instead of the proposed scope.
    scope: Scope | None = None
    # Only for a note: how it loads instead of the proposed load.
    load: Load | None = None
    # Only for a held proposal: applies it although its gate run held it back, recording why in the ledger.
    override_reason: str | None = Field(None, min_length=1, max_length=300)


class RejectBody(BaseModel):
    reason: str = Field(min_length=1, max_length=300, description="Why, in a sentence: the reviewer reads it before proposing anything for this workspace again.")


class Review(BaseModel):
    id: str
    chat_id: str
    # due, running, skipped (no trigger), done or failed.
    status: str
    due_at: UtcDateTime
    triggers: list[dict]
    model: str | None
    tainted: bool
    # Proposals the checks threw out, with why.
    dropped: list[dict]
    # Why it failed or is waiting, for the user.
    error: str | None
    usage: dict | None
    created_at: UtcDateTime
    started_at: UtcDateTime | None
    ended_at: UtcDateTime | None


class Reviews(BaseModel):
    reviews: list[Review]


class LedgerEntry(BaseModel):
    id: str
    # Null for a move, which the user made without a proposal.
    proposal_id: str | None
    op: Literal["add", "update", "merge", "retire", "move"]
    kind: Kind
    target: str
    problem: str
    trigger: str
    expected: str
    # The git commit that made the change; null for notes and user skills, which are not in git, or when it could not commit.
    commit: str | None
    commit_note: str | None
    model: str | None
    accepted_by: Literal["user", "auto"]
    # A note's text before the change, by note name (null where it did not exist), to put it back.
    before: dict | None
    scope: Scope
    load: Load | None
    at: UtcDateTime
    # Null for a change that is not gated (a workspace note, a move). Else `result` is passed, overridden
    # or ungated, with `reason` for the last two, and for a gate run its `run_id` and each arm's share of checks passing.
    gate: dict | None = None
    # Null while it is watched (and for a retire or a move, which are not). Else `result` is missed,
    # with the review, chat, turn number and the user's words that showed it, or held, with how many
    # reviewed turns and chats it went through. Once set it never changes.
    outcome: dict | None = None


class Ledger(BaseModel):
    entries: list[LedgerEntry]


class PolicyEntry(BaseModel):
    id: str
    proposal_id: str
    reason: str
    at: UtcDateTime


class Policy(BaseModel):
    entries: list[PolicyEntry]


class MoveBody(BaseModel):
    kind: Literal["note", "skill"]
    name: str = Field(min_length=1, max_length=100)
    scope: Scope = Field(description="Where it is now.")
    to_scope: Scope
    # Notes only; null keeps how it loads now.
    load: Load | None = None


class Used(BaseModel):
    used: int
    limit: int


class NotesBudget(BaseModel):
    count: Used
    chars: Used


class ScopeBudget(BaseModel):
    notes: NotesBudget
    skills: Used


class WorkspaceBudget(ScopeBudget):
    agents_md: Used


class Budget(BaseModel):
    workspace: WorkspaceBudget
    user: ScopeBudget
