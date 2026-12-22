"""A whole turn against the real runner and real jails, with a scripted model in place of a
provider: run with `docker compose -f compose.test.yml run --rm api-test`."""

import pytest

from tests.chat.test_turns import parse, turn, use_model
from tests.helpers.accounts import add_key
from tests.helpers.scripted_model import ScriptedModel

pytestmark = pytest.mark.stack


def test_turn_edits_and_commits_in_the_jail(client, user, monkeypatch):
    # Yolo, so the scripted write and shell run without waiting for an approval.
    ws = client.post("/api/agents", json={"name": "Test agent", "approval_mode": "yolo"}).json()["data"]["id"]
    client.put(f"/api/agents/{ws}/file", json={"path": "AGENTS.md", "content": "Use tabs.\n"})
    model = ScriptedModel([
        [("tool", "write", {"path": f"/data/workspaces/{ws}/hello.txt", "content": "hello\n"})],
        [("tool", "shell", {"command": "git add -A && git commit -qm hello && git log --oneline | wc -l"})],
        [("text", "Committed.")],
    ])
    use_model(monkeypatch, model)
    chat = client.post(f"/api/agents/{ws}/chats").json()["data"]["id"]

    events = parse(client.post(f"/api/agents/{ws}/chats/{chat}/turns", json=turn("go", add_key(client, user))).text)

    assert [e for e, _ in events if not e.startswith("tool_")] == ["turn", "tool", "tool", "text", "text", "done", "changed"]
    # Counted between the turn's own start and end, so the commit it made does not hide the file.
    assert events[-1][1]["files"] == [{"path": "hello.txt", "status": "A", "added": 1, "removed": 0}]
    # Both calls ran in the jail and succeeded.
    assert [d["ok"] for e, d in events if e == "tool_result"] == [True, True]
    assert client.get(f"/api/agents/{ws}/file?path=hello.txt").json()["data"]["content"] == "hello\n"
    assert client.get(f"/api/agents/{ws}/git/status").json()["data"] == []
    # The environment plugin read AGENTS.md through the jail and gave it to the model.
    assert "Use tabs." in str(model.first_messages)
    # The real delete removes the workspace the turn wrote to.
    assert client.delete(f"/api/agents/{ws}").json()["data"] == {"deleted": True}
