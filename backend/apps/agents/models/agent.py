from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator
from strands_harness.types.agent import Effort

from core.db import UtcDateTime

# Files the api reads or saves whole in an agent's workspace; past this the UI does not open them in an editor.
MAX_FILE_BYTES = 5 * 1024 * 1024


ApprovalMode = Literal["ask", "yolo"]


class Reviewer(BaseModel):
    """The key and model that review this workspace's chats for what it should learn."""

    # One of your keys from GET /api/credentials.
    credential_id: str = Field(min_length=1, max_length=64)
    # A model id the key can use, as GET /api/credentials/{id}/models lists it.
    model: str = Field(min_length=1, max_length=200, pattern=r"^\S+$")
    effort: Effort = "high"


class Gate(BaseModel):
    """The key, model and budget that check a learned skill, AGENTS.md rule or user-wide change
    before it goes live: every saved check runs 3 times with the change and 3 times without."""

    # One of your keys from GET /api/credentials, and a model it can use.
    credential_id: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=200, pattern=r"^\S+$")
    effort: Effort = "auto"
    # The budget of each gate run, as for a check run: dollars for a model with a known price, else tokens. Exactly one is given.
    max_cost_usd: float | None = Field(None, ge=0.01, le=100)
    max_tokens: int | None = Field(None, ge=10_000, le=100_000_000)
    # The workspace's MCP servers that gate trials may call unattended; others are left out of them.
    mcp_confirmed: list[Annotated[str, Field(max_length=200)]] = Field(default_factory=list, max_length=100)
    # The first turn on a model the workspace's checks never ran on starts one check run on it.
    on_new_model: bool = False

    @model_validator(mode="after")
    def _one_budget(self):
        if (self.max_cost_usd is None) == (self.max_tokens is None):
            raise ValueError("give exactly one budget: max_cost_usd or max_tokens")
        return self


class Agent(BaseModel):
    id: str
    name: str
    # The one task the user is teaching this agent, in their own words.
    job: str
    created_at: UtcDateTime
    last_used_at: UtcDateTime | None
    # "ask" shows the user each call that changes something before it runs; "yolo" runs every call.
    approval_mode: ApprovalMode = "ask"
    # Null: each review uses the key and model of the chat's last turn, at high effort.
    reviewer: Reviewer | None = None
    # Note proposals from chats that read nothing from outside the workspace are accepted without asking.
    auto_accept_notes: bool = False
    # Null: learned skills, AGENTS.md rules and user-wide changes go live when accepted, marked ungated.
    gate: Gate | None = None


# Plain text, shown as text: trimmed so a name of only spaces is refused.
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Job = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


# What a workspace is called until its first message names it.
DEFAULT_NAME = "New workspace"


class NewAgent(BaseModel):
    # Optional, so the home screen can start a workspace from a message alone.
    name: Name | None = None
    job: Job = ""
    approval_mode: ApprovalMode = "ask"


class AgentUpdate(BaseModel):
    name: Name | None = None
    job: Job | None = None
    approval_mode: ApprovalMode | None = None
    # Send null to go back to the chat's own model.
    reviewer: Reviewer | None = None
    auto_accept_notes: bool | None = None
    # Send null to turn the gate off.
    gate: Gate | None = None


class TreeEntry(BaseModel):
    path: str
    type: Literal["file", "dir", "link", "other"]


class Tree(BaseModel):
    entries: list[TreeEntry]
    # True when the workspace has more entries than the tree returns.
    truncated: bool


class FileContent(BaseModel):
    content: str
    # "base64" when the file is not valid UTF-8 text.
    encoding: Literal["utf-8", "base64"]


class AgentFile(FileContent):
    path: str


class SaveFile(BaseModel):
    path: str
    content: str = Field(max_length=MAX_FILE_BYTES)
    # A new file from the explorer: refused if the path is taken, so two tabs cannot both create it.
    create: bool = False


class NewFolder(BaseModel):
    path: str


# One upload: enough for a handful of documents or images, small enough to hold in memory.
MAX_UPLOAD_FILES = 20
MAX_UPLOAD_BYTES = 25 * 1024 * 1024


class Uploaded(BaseModel):
    written: list[str]


class GitFileStatus(BaseModel):
    path: str
    # git's porcelain status letters for the index and the working tree, such as "M", "A", "D", "?".
    index: str
    worktree: str
    original_path: str | None = None


class GitFileVersions(BaseModel):
    # null when the file is not in the last commit (new, or no commit yet), or no longer on disk.
    head: FileContent | None
    working: FileContent | None


class Usage(BaseModel):
    """Disk the agent's workspace and home take, and the most they may take."""

    used_bytes: int
    limit_bytes: int


class Process(BaseModel):
    """A long-running process in the agent's workspace, such as a dev server."""

    name: str
    command: str
    cwd: str | None
    status: Literal["running", "exited"]
    exit_code: int | None
    started_at: float = Field(description="Unix time it started")


class Processes(BaseModel):
    processes: list[Process]
    ports: list[int] = Field(description="TCP ports listening in the workspace, whichever process opened them")


class ProcessLog(BaseModel):
    name: str
    log: str = Field(description="The last lines of the process's output")
