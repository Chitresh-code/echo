"""The Strands sandbox for a workspace: every command goes to the runner in the sandbox container,
which starts it in that workspace's jail. The api never touches workspace files itself."""

import json
import math
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

import httpx
from strands.sandbox import ExecutionResult, PosixShellSandbox, StreamChunk
from strands.sandbox.errors import SandboxTimeoutError
from strands.sandbox.posix_shell import validate_env_keys

from core.errors import AppError

# Where workspaces live in the sandbox container. A jail sees its workspace at this same path, so a
# path the api sends means the same thing inside the jail.
WORKSPACES_ROOT = "/data/workspaces"

# Commands can run for many minutes with no output, so only connecting has a limit; the runner
# enforces the command's own time limit.
_TIMEOUT = httpx.Timeout(None, connect=5.0)


def runner_client(socket_path: Path) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=str(socket_path)), base_url="http://runner", timeout=_TIMEOUT)


async def raise_for_runner_error(response: httpx.Response) -> None:
    """Turn a runner error envelope into an AppError with the same status and code. The runner's
    messages are its own fixed strings, so they are safe to show."""
    if response.is_success:
        return
    await response.aread()
    try:
        error = response.json()["error"]
        code, message = error["code"], error["message"]
    except (ValueError, KeyError, TypeError):
        code, message = "runner_error", "The runner failed."
    raise AppError(response.status_code, code, message)


class RunnerSandbox(PosixShellSandbox):
    def __init__(self, workspace_id: str, socket_path: Path, default_timeout: int, protect_learned: bool = False, user_id: str | None = None):
        """`protect_learned` is for the agent's own sandbox: its commands see the workspace's
        learned files (`.agent/`, `AGENTS.md`) read-only, so only Echo changes them. The user's
        routes and Echo's own reads and writes leave it off. `user_id`, the workspace's owner, adds
        that user's own skills read-only at /user-skills in a protected sandbox."""
        self.workspace_id = workspace_id
        self.protect_learned = protect_learned
        self.user_id = user_id
        self.root = f"{WORKSPACES_ROOT}/{workspace_id}"
        self.socket_path = socket_path
        self.default_timeout = default_timeout

    async def execute_streaming(
        self,
        command: str,
        *,
        timeout: float | None = None,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> AsyncGenerator[StreamChunk | ExecutionResult, None]:
        if env:
            validate_env_keys(env)
        # The agent's shell sends its own timeout; file tools and the Workspaces API send none.
        seconds = math.ceil(timeout) if timeout else self.default_timeout
        body = {"command": command, "timeout": seconds, "cwd": cwd, "env": env}
        if self.protect_learned:
            body["protect_learned"] = True
            if self.user_id:
                body["user_id"] = self.user_id
        # shortcut: output is kept in full for the tool result, so a command printing gigabytes grows api memory; cap it before multi-user hosting.
        stdout: list[str] = []
        stderr: list[str] = []
        # Leaving this block early (the turn was cancelled) closes the connection, and the runner
        # kills the jail when its client goes away.
        async with runner_client(self.socket_path) as client:
            async with client.stream("POST", f"/workspaces/{self.workspace_id}/exec", json=body) as response:
                await raise_for_runner_error(response)
                async for line in response.aiter_lines():
                    if not line:
                        continue
                    item = json.loads(line)
                    if "exit_code" in item:
                        if item["timed_out"]:
                            raise SandboxTimeoutError(seconds, "".join(stdout), "".join(stderr))
                        yield ExecutionResult(item["exit_code"], "".join(stdout), "".join(stderr))
                        return
                    (stderr if item["stream"] == "stderr" else stdout).append(item["data"])
                    yield StreamChunk(item["data"], item["stream"])
        raise OSError("The runner stream ended before the command finished.")


# Copying a large repository is bounded by the runner's own limit (300 seconds); this is a backstop.
_COPY_TIMEOUT = httpx.Timeout(330.0, connect=5.0)


async def new_copy(socket_path: Path, workspace_id: str, source: str, tree: str, learned: bool) -> None:
    """Makes `workspace_id`, a throwaway workspace no agent row points at, and fills it with `tree`
    from `source`'s git, with `source`'s current learned files when `learned`. Raises AppError."""
    async with runner_client(socket_path) as client:
        client.timeout = _COPY_TIMEOUT
        await raise_for_runner_error(await client.post(f"/workspaces/{workspace_id}"))
        body = {"source": source, "tree": tree, "learned": learned}
        await raise_for_runner_error(await client.post(f"/workspaces/{workspace_id}/copy", json=body))


async def delete_copy(socket_path: Path, workspace_id: str) -> None:
    """Deletes a throwaway workspace; one already gone is fine."""
    async with runner_client(socket_path) as client:
        response = await client.delete(f"/workspaces/{workspace_id}")
        if response.status_code != 404:
            await raise_for_runner_error(response)
