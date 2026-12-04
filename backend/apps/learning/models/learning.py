from typing import Literal

from pydantic import BaseModel, Field

from core.db import UtcDateTime

Op = Literal["add", "update", "merge", "retire"]
Kind = Literal["note", "skill", "agents_md"]
# What showed there was something to learn. follow_up, which code finds, becomes correction or
# confirmation once the reviewer has read what the user said.
Trigger = Literal["user_edit", "fixed_failure", "correction", "confirmation", "repeat"]


class ProposedChange(BaseModel):
    """One change the reviewer proposes. Filled by the model, so every field is checked in code."""

    op: Op
    kind: Kind
    target: str = Field(description="For a note: its name as listed, or for add its title. For a skill: its folder name. For AGENTS.md: AGENTS.md.")
    sources: list[str] = Field(default_factory=list, description="For merge: the other items of the same kind folded into the target and retired.")
    content: str = Field("", description="The note's whole text (first line is its title), the skill's whole SKILL.md, or the whole new AGENTS.md. Empty for retire.")
    skill_files: dict[str, str] = Field(default_factory=dict, description="For a skill: its other files by path inside its folder. Usually empty.")
    problem: str = Field(description="The problem this addresses, in one sentence.")
    expected: str = Field(description="What the agent will do differently once this is kept, in one sentence.")
    trigger: Trigger
    quote: str = Field(description="The user's own words this rests on, copied exactly from one of their messages.")
    checked_against: list[str] = Field(default_factory=list, description="The existing items you compared this with, by name.")


class ReviewerOutput(BaseModel):
    proposals: list[ProposedChange] = Field(default_factory=list, description="At most 3. Empty, the default, when nothing is worth keeping.")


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
    # Where it loads: only this workspace for now.
    scope: Literal["workspace"]
    # The chat read content from outside the workspace (a web page, an MCP tool), which could have steered the reviewer.
    tainted: bool
    status: Literal["open", "accepted", "rejected"]
    reason: str | None
    created_at: UtcDateTime
    decided_at: UtcDateTime | None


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
    proposal_id: str
    op: Op
    kind: Kind
    target: str
    problem: str
    trigger: str
    expected: str
    # The git commit that made the change; null for notes, which are not in git, or when it could not commit.
    commit: str | None
    commit_note: str | None
    model: str | None
    accepted_by: Literal["user", "auto"]
    # A note's text before the change, by note name (null where it did not exist), to put it back.
    before: dict | None
    at: UtcDateTime


class Ledger(BaseModel):
    entries: list[LedgerEntry]


class PolicyEntry(BaseModel):
    id: str
    proposal_id: str
    reason: str
    at: UtcDateTime


class Policy(BaseModel):
    entries: list[PolicyEntry]
