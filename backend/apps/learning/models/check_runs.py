"""Check runs: a workspace's saved checks replayed in fresh copies of it, three trials with its
learned items and three without, so the report shows whether what it learned makes the agent better."""

from typing import Annotated

from pydantic import BaseModel, Field, model_validator
from strands_harness.types.agent import Effort

from core.db import UtcDateTime

CHECK_IDS_MAX = 100


class NewCheckRun(BaseModel):
    # One of your keys from GET /api/credentials, and a model it can use.
    credential_id: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=200, pattern=r"^\S+$")
    effort: Effort = "auto"
    # Saved checks to run; all of them when left out.
    check_ids: list[Annotated[str, Field(max_length=64)]] | None = Field(None, min_length=1, max_length=CHECK_IDS_MAX)
    # The budget: dollars for a model with a known price, else tokens. Exactly one is given.
    max_cost_usd: float | None = Field(None, ge=0.01, le=100)
    max_tokens: int | None = Field(None, ge=10_000, le=100_000_000)
    # The names of the workspace's MCP servers, confirming that trials may call them unattended.
    mcp_confirmed: list[Annotated[str, Field(max_length=200)]] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def _one_budget(self):
        if (self.max_cost_usd is None) == (self.max_tokens is None):
            raise ValueError("give exactly one budget: max_cost_usd or max_tokens")
        return self


class CheckRun(BaseModel):
    id: str
    status: str
    credential_id: str
    model: str
    effort: str | None
    max_cost_micros: int | None
    max_tokens: int | None
    # What the run has spent so far: set when it ends; cost is None when the model has no price.
    spent_cost_micros: int | None
    tokens: dict[str, int] | None
    mcp_confirmed: list[str]
    error: str | None
    created_at: UtcDateTime
    started_at: UtcDateTime | None
    ended_at: UtcDateTime | None
    # manual, gate (checking one accepted proposal, `proposal_id`) or new_model (the first turn on a model).
    trigger: str = "manual"
    proposal_id: str | None = None


class CheckRuns(BaseModel):
    runs: list[CheckRun]


class Trial(BaseModel):
    id: str
    check_id: str
    title: str
    arm: str
    n: int
    status: str
    grades: list[dict] | None
    answer: str | None
    tokens: dict[str, int] | None
    cost_micros: int | None
    error: str | None
    started_at: UtcDateTime | None
    ended_at: UtcDateTime | None


class Arm(BaseModel):
    passed: int
    of: int
    # Whether every trial passed (pass^3); None while a trial is pending or when one errored or was skipped.
    pass_k: bool | None
    tokens: int
    cost_micros: int | None
    # Why trials did not pass: failed graders' reasons and errors, without repeats.
    failures: list[str]


class CheckResult(BaseModel):
    check_id: str
    title: str
    with_: Arm = Field(serialization_alias="with")
    without: Arm


class ArmTotal(BaseModel):
    # Checks whose arm passed every trial, over all checks of the run.
    pass_k_share: float
    incomplete: int
    tokens: int
    cost_micros: int | None


class CheckRunDetail(CheckRun):
    checks: list[CheckResult]
    with_: ArmTotal = Field(serialization_alias="with")
    without: ArmTotal
    trials: list[Trial]
