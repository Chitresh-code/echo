from apps.learning.services.triggers import find_triggers


def turn(n, prompt="do it", ended="done", failures=0, tool_calls=1, user_changed=None, retries=None):
    signals = {"ended": ended, "command_failures": failures, "tool_calls": tool_calls, "user_changed": user_changed, "retries": retries or []}
    return {"n": n, "id": str(n), "prompt": prompt, "signals": signals}


def kinds(found):
    return [t["kind"] for t in found]


def test_a_single_quiet_turn_has_no_trigger():
    assert find_triggers([turn(1)], 1, []) == []


def test_a_user_edit_of_an_agent_file():
    found = find_triggers([turn(1, user_changed=[{"path": "a.py", "agent_file": True}, {"path": "b.py", "agent_file": False}])], 1, [])
    assert found == [{"kind": "user_edit", "turn_id": "1", "detail": "a.py"}]


def test_a_failure_fixed_later_and_a_follow_up():
    found = find_triggers([turn(1, ended="failed"), turn(2)], 1, [])
    assert kinds(found) == ["fixed_failure", "follow_up"]


def test_a_failure_alone_is_no_trigger():
    assert find_triggers([turn(1, failures=2, ended="failed")], 1, []) == []


def test_a_retry_after_failure_in_a_turn_that_ended_well():
    assert kinds(find_triggers([turn(1, retries=[{"after_failure": True}])], 1, [])) == ["fixed_failure"]


def test_turns_before_the_review_only_give_context():
    assert kinds(find_triggers([turn(1, ended="failed"), turn(2, tool_calls=0), turn(3)], 3, [])) == ["fixed_failure"]


def test_a_follow_up_needs_the_turn_before_to_have_done_work():
    assert find_triggers([turn(1, tool_calls=0), turn(2)], 1, []) == []


def test_a_repeated_request():
    first = "Generate the weekly sales report from orders csv grouped by region"
    other = "generate weekly sales report grouped by region from the orders csv please"
    assert kinds(find_triggers([turn(1, prompt=first)], 1, [other])) == ["repeat"]
    assert find_triggers([turn(1, prompt=first)], 1, ["fix the login page css"]) == []
