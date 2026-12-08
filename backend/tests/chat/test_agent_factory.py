import builtins
import os

from apps.chat.services import agent_factory
from apps.chat.services.delegation import Delegation
from apps.credentials.services import providers
from core.config import get_settings
from sandbox.runner_sandbox import RunnerSandbox

WS, CHAT = "a" * 32, "b" * 32


def test_build_agent(monkeypatch):
    calls = []
    real = agent_factory.create_harness
    monkeypatch.setattr(agent_factory, "create_harness", lambda **kw: calls.append(kw) or real(**kw))
    settings = get_settings()

    side = providers.build_side_model("anthropic", "test-key", None, None)
    delegation = Delegation(lambda sse: None)
    agent = agent_factory.build_agent(
        settings, WS, CHAT, providers.build_model("anthropic", "test-key", None, "claude-sonnet-5-5"), "anthropic/claude-sonnet-5-5", side, "Payouts", "Reconcile weekly payouts", delegation=delegation
    )

    kw = calls[0]
    assert isinstance(agent.sandbox, RunnerSandbox) and agent.sandbox.workspace_id == WS
    assert kw["session"] == {"id": CHAT, "dir": str(settings.data_dir / "sessions" / WS)}
    # The harness's own store layout, so earlier notes are found, but nothing extracts notes on its own.
    [store] = kw["memory"]["stores"]
    assert store.name == "memory" and store.extraction is None and store.writable
    assert agent.sandbox.protect_learned
    assert kw["skills"] == [f"/data/workspaces/{WS}/.agent/skills"]
    assert kw["builtin_tools"]["web_fetch"] == {"transport": "curl", "model": side}
    # No programmatic_tool_caller, which would run model-written Python in the api process.
    assert sorted(agent.tool_names) == sorted([
        "shell", "read", "write", "edit", "web_fetch", "skills", "search_memory", "retrieve_context", "strands_manage_background_task",
        "subagent", "todo_write", "process",
    ])
    # Subagents cannot delegate again, at most two run at once, and no other tool goes to the background.
    assert kw["builtin_tools"]["subagent"] == {"max_depth": 1}
    assert kw["background_tasks"] == {"agentic": [], "max_concurrency": 2, "timeout": settings.turn_timeout}
    assert kw["hooks"] == [delegation] and delegation.parent is agent
    assert "# Untrusted content" in delegation.rules and f"/data/workspaces/{WS}" in delegation.rules
    assert "# Delegating and planning" in agent.system_prompt and "# Delegating" not in delegation.rules
    shell = agent.tool_registry.registry["shell"].tool_spec
    assert shell["inputSchema"]["json"]["properties"]["timeout"]["default"] == settings.command_timeout
    assert f"at most {settings.command_timeout_max}" in shell["description"]
    assert f"/data/workspaces/{WS}" in agent.system_prompt
    # The limits the agent is told are the configured ones.
    assert f"{settings.command_timeout} seconds" in agent.system_prompt and f"up to {settings.command_timeout_max}" in agent.system_prompt
    assert "Untrusted content" in agent.system_prompt
    # Servers go through the process tool, and the agent and its subagents are told so.
    assert "with the process tool" in delegation.rules and "never with & or nohup" in delegation.rules
    assert "localhost and private addresses are not" not in agent.system_prompt
    assert "use the process tool" in shell["description"]
    # The harness injects AGENTS.md every turn, so the prompt does not ask for it to be read.
    assert "Read AGENTS.md" not in agent.system_prompt
    # The agent knows which one it is and the job it is learning.
    assert 'You are "Payouts"' in agent.system_prompt and "<job>\nReconcile weekly payouts\n</job>" in agent.system_prompt
    assert "# Learning the job" in agent.system_prompt and "---\n   name: <name, the same as the folder>" in agent.system_prompt
    # The agent no longer decides what to learn: learned files are read-only and only remember changes them.
    assert "make it last" not in agent.system_prompt and "what you learned" not in agent.system_prompt
    assert "read-only to you" in agent.system_prompt and "use the remember tool" in agent.system_prompt


def test_instructions_without_a_job():
    prompt = agent_factory.instructions("/data/workspaces/x", get_settings(), "Untitled agent", "")
    assert "<job>" not in prompt and "has not written down your job" in prompt


def test_agent_never_touches_the_workspace_on_the_api_side(monkeypatch, fake_runner):
    """Skills and AGENTS.md live in the sandbox container. Reading them from the api's own
    filesystem would read the wrong machine, or a path an attacker planted there."""
    from tests.chat.test_turns import run_turn, shell_then_done

    touched = []
    for module, name in [(os, "stat"), (os, "lstat"), (os, "scandir"), (os, "listdir"), (builtins, "open")]:
        real = getattr(module, name)

        def spy(path=".", *a, _real=real, **kw):
            if "/data/workspaces" in str(path):
                touched.append(str(path))
            return _real(path, *a, **kw)

        monkeypatch.setattr(module, name, spy)

    events = run_turn(monkeypatch, fake_runner, shell_then_done())
    assert events[-1][0] == "done"
    assert touched == []
    assert any(".agent/skills" in r["command"] for r in fake_runner.requests)


def test_only_a_recorded_turn_gets_remember_and_it_needs_approval():
    from apps.chat.services.approvals import FREE
    from apps.chat.services.signals import TurnSignals

    delegation = Delegation(lambda sse: None)
    side = providers.build_side_model("anthropic", "test-key", None, None)
    model = providers.build_model("anthropic", "test-key", None, "claude-sonnet-5-5")
    agent = agent_factory.build_agent(get_settings(), WS, CHAT, model, "anthropic/claude-sonnet-5-5", side, "A", "", delegation=delegation, signals=TurnSignals(delegation))
    assert "remember" in agent.tool_names and "remember" not in FREE


def test_a_trial_reads_its_sources_notes_only_in_the_with_arm(monkeypatch):
    from apps.chat.services.signals import TurnSignals

    calls = []
    real = agent_factory.create_harness
    monkeypatch.setattr(agent_factory, "create_harness", lambda **kw: calls.append(kw) or real(**kw))
    side = providers.build_side_model("anthropic", "test-key", None, None)
    model = providers.build_model("anthropic", "test-key", None, "claude-sonnet-5-5")
    copy = "c" * 32
    for learned in (True, False):
        delegation = Delegation(lambda sse: None)
        agent = agent_factory.build_agent(
            get_settings(), copy, CHAT, model, "anthropic/claude-sonnet-5-5", side, "A", "", delegation=delegation,
            user_id="e" * 32, signals=TurnSignals(delegation), trial_of=WS, learned=learned,
        )
        kw = calls.pop()
        assert agent.sandbox.workspace_id == copy and kw["session"] is False and "remember" not in agent.tool_names
        assert kw["interventions"] is None
        if learned:
            assert [s.writable for s in kw["memory"]["stores"]] == [False, False]
            assert kw["skills"][0] == agent_factory.USER_SKILLS_DIR and agent.sandbox.user_id == "e" * 32
        else:
            assert kw["memory"] is False and kw["skills"] == [f"/data/workspaces/{copy}/.agent/skills"] and agent.sandbox.user_id is None
            assert "search_memory" not in agent.tool_names
