import time

import sqlalchemy as sa
from fastapi.testclient import TestClient

from apps.chat.repositories import signals as signal_rows
from tests.chat.test_turns import CHAT, DONE, TURNS, WS, parse, shell_then_done, turn, use_model
from tests.helpers.accounts import _run, add_key, own, sign_in_as
from tests.helpers.turns import busy

SIGNALS = f"/api/agents/{WS}/chats/{CHAT}/turns/{{}}/signals"


def finished_turn(client, monkeypatch, fake_runner) -> str:
    use_model(monkeypatch, shell_then_done("pytest -q"))
    fake_runner.lines = [DONE]
    user = sign_in_as(client)
    own(client, user, WS)
    events = parse(client.post(TURNS, json=turn("go", add_key(client, user))).text)
    turn_id = events[0][1]["id"]
    # The record is written in the background just before the turn leaves memory.
    for _ in range(100):
        if client.get(SIGNALS.format(turn_id)).status_code != 409:
            break
        time.sleep(0.05)
    return turn_id


def test_the_owner_reads_a_finished_turns_signals(monkeypatch, fake_runner):
    from main import create_app

    with TestClient(create_app()) as client:
        turn_id = finished_turn(client, monkeypatch, fake_runner)
        response = client.get(SIGNALS.format(turn_id))
    assert response.status_code == 200
    body = response.json()["data"]
    assert body["turn_id"] == turn_id and body["ended"] == "done" and body["tool_calls"] == 1 and not body["tainted"]
    assert [(c["seq"], c["name"], c["input"]) for c in body["calls"]] == [(1, "shell", '{"command": "pytest -q"}')]


def test_another_users_turn_is_not_found(monkeypatch, fake_runner):
    from main import create_app

    with TestClient(create_app()) as client:
        turn_id = finished_turn(client, monkeypatch, fake_runner)
        sign_in_as(client, "eve")
        response = client.get(SIGNALS.format(turn_id))
    assert response.status_code == 404


def test_a_turn_stored_before_signals_says_so(monkeypatch, fake_runner):
    from main import create_app

    with TestClient(create_app()) as client:
        turn_id = finished_turn(client, monkeypatch, fake_runner)

        async def forget(db):
            await db.execute(sa.delete(signal_rows.turn_signals).where(signal_rows.turn_signals.c.turn_id == turn_id))

        _run(client, forget)
        response = client.get(SIGNALS.format(turn_id))
        unknown = client.get(SIGNALS.format("c" * 32))
    assert response.status_code == 404 and response.json()["error"]["code"] == "signals_not_recorded"
    assert unknown.status_code == 404 and unknown.json()["error"]["code"] == "turn_not_found"


def test_a_running_turn_answers_409(monkeypatch, fake_runner):
    from main import create_app

    with TestClient(create_app()) as client:
        own(client, sign_in_as(client), WS)
        with busy(WS, CHAT) as running:
            response = client.get(SIGNALS.format(running.id))
    assert response.status_code == 409 and response.json()["error"]["code"] == "turn_running"
