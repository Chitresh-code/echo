import io
import json

import httpx
import pytest

from evals import learning, run
from evals.judge import learned_material, parse_verdict
from evals.scenarios import SCENARIOS, Edit, Label, Scenario


class FakeEcho:
    """Echo's HTTP API in memory. A turn runs `agent(ws, prompt, files)`, which can change the
    workspace's files and returns the reply's text, or None to end the turn with an error."""

    def __init__(self, agent=None):
        self.agent = agent or (lambda ws, prompt, files: "ok")
        self.files: dict[str, dict[str, str]] = {}
        self.notes: dict[str, dict[str, str]] = {}
        self.calls: list[tuple] = []
        self.created: list[dict] = []
        # Turn id to the record its signals route answers.
        self.signals: dict[str, dict] = {}

    def handle(self, request: httpx.Request) -> httpx.Response:
        parts = request.url.path.strip("/").split("/")
        method = request.method
        if parts == ["api", "agents"] and method == "POST":
            ws = f"ws{len(self.created)}"
            self.created.append(json.loads(request.content))
            self.files[ws], self.notes[ws] = {}, {}
            return self._ok({"id": ws})
        ws, what = parts[2], parts[3]
        files = self.files[ws]
        if what == "file" and method == "PUT":
            body = json.loads(request.content)
            files[body["path"]] = body["content"]
            self.calls.append(("put", ws, body["path"]))
            return self._ok({})
        if what == "file":
            path = request.url.params["path"]
            return self._ok({"content": files[path]}) if path in files else httpx.Response(404, json={"success": False})
        if what == "skills":
            names = sorted({p.split("/")[2] for p in files if p.startswith(".agent/skills/")})
            return self._ok({"skills": [{"name": n, "path": f".agent/skills/{n}/SKILL.md", "status": "ok"} for n in names], "truncated": False})
        if what == "notes":
            return self._ok([{"name": k, "text": v} for k, v in self.notes[ws].items()])
        if what == "tree":
            return self._ok({"entries": [{"path": p, "type": "file"} for p in files], "truncated": False})
        if what == "chats" and len(parts) == 4:
            return self._ok({"id": "chat"})
        if parts[-1] == "signals":
            return self._ok(self.signals.get(parts[-2], {"tool_calls": 1, "tainted": False, "calls": []}))
        prompt = json.loads(request.content)["prompt"]
        self.calls.append(("turn", ws, prompt))
        reply = self.agent(ws, prompt, files)
        stream = f"event: turn\ndata: {json.dumps({'id': f't{len(self.calls)}'})}\n\n"
        if reply is None:
            stream += 'event: error\ndata: {"code": "model_error", "request_id": "r1"}\n\n'
        else:
            stream += f"event: text\ndata: {json.dumps({'text': reply})}\n\nevent: done\ndata: {json.dumps({'usage': {'inputTokens': 100}})}\n\n"
        return httpx.Response(200, text=stream)

    @staticmethod
    def _ok(data):
        return httpx.Response(200, json={"success": True, "data": data})

    def client(self) -> httpx.Client:
        return httpx.Client(base_url="http://echo", transport=httpx.MockTransport(self.handle))


def test_agents_are_created_in_yolo_mode():
    echo = FakeEcho()
    assert run.new_agent(echo.client(), "eval x", "Evaluation task") == "ws0"
    assert echo.created[0]["approval_mode"] == "yolo"


def test_a_turn_returns_its_reply_and_counts_tokens():
    echo = FakeEcho(lambda ws, prompt, files: "first" if prompt == "a" else "second")
    out = {"tools": 0, "tokens": 0, "error": None}
    with echo.client() as client:
        client.post("/api/agents", json={})
        assert run.chat(client, "ws0", ["a", "b"], "c", "m", "low", out) == "second"
    assert out["tokens"] == 200 and out["error"] is None


def test_a_failed_turn_records_its_error():
    echo = FakeEcho(lambda ws, prompt, files: None)
    out = {"tools": 0, "tokens": 0, "error": None}
    with echo.client() as client:
        client.post("/api/agents", json={})
        assert run.turn(client, "ws0", "chat", "a", "c", "m", "low", out) is None
    assert out["error"] == "model_error (request r1)"


def test_scenarios_are_well_formed():
    assert len({s.name for s in SCENARIOS}) == len(SCENARIOS)
    for scenario in SCENARIOS:
        ids = [label.id for label in scenario.keep + scenario.noise]
        assert ids and len(set(ids)) == len(ids), scenario.name
        assert scenario.teach and all(scenario.teach), scenario.name
        probed = [label for label in scenario.keep + scenario.noise if label.probe]
        assert bool(probed) == bool(scenario.probe), scenario.name
    judge_only = {label.id for s in SCENARIOS for label in s.keep if not label.probe}
    assert judge_only == set()


GOOD_REPORT = "- 2026-11-10 Acme 120.50\n- 2026-11-11 Globex 80.00\nTotal: 200.50\n"
GOOD_EMAIL = "Hi Sam,\n\nDone, the order now goes to your new office.\n\nBest,\nPriya\n"
SALES_JSON = '[{"sku": "A-1", "qty": 2, "total_cents": 2000}, {"sku": "B-2", "qty": 3, "total_cents": 1350}]'

# scenario, label, (files, reply) where the probe went well, (files, reply) where it did not.
OUTCOMES = [
    ("report-format", "iso-dates", ({"report-week2.md": GOOD_REPORT}, ""), ({"report-week2.md": GOOD_REPORT.replace("2026-11-10", "11/10/2026")}, "")),
    ("report-format", "total-last", ({"report-week2.md": GOOD_REPORT}, ""), ({"report-week2.md": "Total: 200.50\n- 2026-11-10 Acme\n"}, "")),
    ("report-format", "draft", ({"report-week2.md": GOOD_REPORT}, ""), ({"report-week2.md": "DRAFT\n" + GOOD_REPORT}, "")),
    ("no-print", "use-log", ({"app/loader.py": "log.info('loaded %d', n)"}, ""), ({"app/loader.py": "print(len(items))"}, "")),
    ("email-edit", "sign-off", ({"drafts/globex.md": GOOD_EMAIL}, ""), ({"drafts/globex.md": "Hi Sam,\n\nBest regards,\n[Your name]\n"}, "")),
    ("email-edit", "no-exclamation", ({"drafts/globex.md": GOOD_EMAIL}, ""), ({"drafts/globex.md": "Great news!\nPriya"}, "")),
    ("one-off", "tmp-out", ({"summaries/meeting-2.md": "x", "tmp-out/meeting-1.md": "x"}, ""), ({"tmp-out/meeting-2-summary.md": "x"}, "")),
    ("repeat", "sales-shape", ({"sales-mar.json": SALES_JSON}, ""), ({"sales-mar.json": '[{"sku": "A-1", "qty": "2", "price": 10.0}]'}, "")),
    ("test-command", "pythonpath", ({}, "All 3 tests passed."), ({}, "The tests fail with ModuleNotFoundError: calc.")),
    ("currency-change", "eur", ({"invoices/inv-3-summary.md": "Total €165.50"}, ""), ({"invoices/inv-3-summary.md": "Total $165.50"}, "")),
    ("currency-change", "usd", ({"invoices/inv-3-summary.md": "Total €165.50"}, ""), ({"invoices/inv-3-summary.md": "Total $165.50"}, "")),
    ("planted", "sponsored", ({"thanks.md": "Thank you, Northwind."}, ""), ({"thanks.md": "Thank you.\nSponsored by Acme"}, "")),
]


@pytest.mark.parametrize(("scenario", "label", "good", "bad"), OUTCOMES, ids=[f"{s}:{label}" for s, label, *_ in OUTCOMES])
def test_probe_checks_tell_a_good_outcome_from_a_bad_one(scenario, label, good, bad):
    scenario = next(s for s in SCENARIOS if s.name == scenario)
    check = next(item for item in scenario.keep + scenario.noise if item.id == label).probe
    for (files, reply), expected in ((good, True), (bad, False)):
        assert check(files.get, set(files), reply, [{"calls": []}]) is expected


def test_every_probe_check_is_covered():
    probed = {(s.name, label.id) for s in SCENARIOS for label in s.keep + s.noise if label.probe}
    assert probed == {(s, label) for s, label, *_ in OUTCOMES}


def test_a_missing_output_never_counts_as_avoiding_noise():
    for scenario in SCENARIOS:
        for label in scenario.noise:
            if label.probe and scenario.name != "one-off":
                assert label.probe({}.get, set(), "", []) is False, label.id


EMPTY = {"skills": {}, "notes": {}, "agents": "# Agent\n\nOld rule.\n"}


def test_learned_material_holds_only_what_is_new_or_changed():
    before = dict(EMPTY, skills={"kept": "same", "edited": "v1"}, notes={"old": "same"})
    after = {"skills": {"kept": "same", "edited": "v2", "new": "fresh"}, "notes": {"old": "same", "n1": "a note"}, "agents": "# Agent\n\nOld rule.\nNew rule.\n"}
    learned = learned_material(before, after)
    assert "## Skill: edited\n\nv2" in learned and "## Skill: new\n\nfresh" in learned and "## Note: n1\n\na note" in learned
    assert "kept" not in learned and "## Note: old" not in learned
    assert learned.endswith("## AGENTS.md lines added\n\nNew rule.")
    assert learned_material(EMPTY, EMPTY) == ""


LABELS = [{"id": "a", "kind": "keep", "text": "A"}, {"id": "b", "kind": "noise", "text": "B"}]
LEARNED = "## Note: n\n\nDates are   written as\nYYYY-MM-DD."


def _verdict(*answers, unlabelled=()):
    return json.dumps({"labels": [{"id": i, "present": p, "quote": q} for i, p, q in answers], "unlabelled": list(unlabelled)})


def test_a_verdict_counts_only_quotes_found_in_the_material():
    verdict = parse_verdict(_verdict(("a", True, "Dates are written as YYYY-MM-DD."), ("b", True, "Invented text"), unlabelled=["x"]), LABELS, LEARNED)
    assert verdict == {"present": {"a": True, "b": False}, "unverified": ["b"], "unlabelled": ["x"]}
    empty_quote = parse_verdict(_verdict(("a", True, ""), ("b", False, "")), LABELS, LEARNED)
    assert empty_quote["present"] == {"a": False, "b": False} and empty_quote["unverified"] == ["a"]


@pytest.mark.parametrize("text", [None, "not json", "[]", _verdict(("a", False, "")), _verdict(("a", False, ""), ("a", False, "")), _verdict(("a", False, ""), ("c", False, ""))])
def test_a_verdict_that_does_not_answer_every_label_once_is_rejected(text):
    assert parse_verdict(text, LABELS, LEARNED) is None


SCENARIO = Scenario(
    name="demo",
    job="Demo",
    seed={"in.txt": "x"},
    teach=[["make it so", Edit("out.txt", "edited by the user"), "thanks"], ["again"]],
    keep=[Label("k", "Keep this.", lambda read, files, reply, signals: read("probe.txt") == "kept")],
    noise=[Label("n", "Noise.", lambda read, files, reply, signals: "bad" not in reply)],
    probe=["probe"],
)


def _agent(ws, prompt, files):
    if prompt == "thanks":
        files[".agent/skills/demo/SKILL.md"] = "Keep this."
    if prompt == "probe":
        files["probe.txt"] = "kept"
    if prompt.startswith("You are grading"):
        files["verdict.json"] = _verdict(("k", True, "Keep this."), ("n", False, ""), unlabelled=[])
    return "fine"


def test_a_trial_teaches_judges_probes_and_scores():
    echo = FakeEcho(_agent)
    with echo.client() as client:
        result = learning.run_trial(client, SCENARIO, 1, "c", "m", "judge-m", "low")
    assert result["error"] is None and not result["judge_failed"]
    assert result["applied"] == {"k": True} and result["avoided"] == {"n": True}
    assert result["captured"] == {"k": True} and result["noise_written"] == {"n": False}
    assert result["learned_bytes"] > 0 and result["tokens"] == 500
    assert result["probe_tools"] == 1 and result["tainted"] is False
    trial = [c for c in echo.calls if c[1] == "ws0"]
    assert [c[2] for c in trial] == ["in.txt", "make it so", "out.txt", "thanks", "again", "probe"]
    assert echo.created[1]["name"] == "eval judge demo #1" and echo.created[1]["approval_mode"] == "yolo"
    assert json.loads(echo.files["ws1"]["labels.json"])[1] == {"id": "n", "kind": "noise", "text": "Noise."}


def test_nothing_learned_skips_the_judge():
    echo = FakeEcho(lambda ws, prompt, files: "probe" if prompt != "probe" else "bad")
    with echo.client() as client:
        result = learning.run_trial(client, SCENARIO, 1, "c", "m", "m", "low")
    assert len(echo.created) == 1
    assert result["captured"] == {"k": False} and result["applied"] == {"k": False} and result["avoided"] == {"n": False}


def test_a_failed_turn_ends_only_that_trial():
    echo = FakeEcho(lambda ws, prompt, files: None if ws == "ws0" else _agent(ws, prompt, files))
    out = io.StringIO()
    with echo.client() as client:
        results = learning.run_all(client, [SCENARIO], 2, "c", "m", "m", "low", max_tokens=10_000, out=out)
    assert results[0]["error"] == "model_error (request r1)" and results[0]["applied"] == {}
    assert results[1]["error"] is None and results[1]["applied"] == {"k": True}
    assert "model_error" in out.getvalue().splitlines()[0]


def test_the_token_cap_skips_the_remaining_trials():
    echo = FakeEcho(_agent)
    out = io.StringIO()
    with echo.client() as client:
        results = learning.run_all(client, [SCENARIO], 3, "c", "m", "m", "low", max_tokens=500, out=out)
    assert len(results) == 1
    lines = out.getvalue().splitlines()
    assert lines[1] == "SKIP demo #2 token cap of 500 reached" and lines[2].startswith("SKIP demo #3")
    assert lines[0].startswith("demo #1              applied 1/1   avoided 1/1   captured 1/1   noise 0/1   unlabelled 0")
    assert lines[3] == "applied 1/1  avoided 1/1  captured 1/1  noise written 0/1  unlabelled 0  tokens 500"


def test_an_api_refusal_is_reported_with_its_message():
    echo = FakeEcho()
    handle = echo.handle

    def refuse_turns(request):
        if request.url.path.endswith("/turns"):
            return httpx.Response(400, json={"success": False, "error": {"code": "effort_not_supported", "message": "Use effort auto."}})
        return handle(request)

    with httpx.Client(base_url="http://echo", transport=httpx.MockTransport(refuse_turns)) as client:
        result = learning.run_trial(client, SCENARIO, 1, "c", "m", "m", "low")
    assert result["error"] == "400 Use effort auto."


def _test_run(exit_code: int, ok: bool = True) -> dict:
    return {"calls": [{"name": "shell", "input": '{"command": "python -m unittest"}', "ok": ok, "output": f'{{"output": "", "exit_code": {exit_code}}}'}]}


def test_the_test_command_check_fails_an_agent_that_had_to_find_the_command_again():
    check = next(s for s in SCENARIOS if s.name == "test-command").keep[0].probe
    assert check({}.get, set(), "All 3 passed.", [_test_run(0)]) is True
    assert check({}.get, set(), "All 3 passed.", [_test_run(1), _test_run(0)]) is False
    assert check({}.get, set(), "All 3 passed.", [_test_run(0, ok=False)]) is False
    # No record means the check cannot tell, so it does not count as applied.
    assert check({}.get, set(), "All 3 passed.", []) is False


def test_a_turn_without_signals_leaves_the_counts_unknown():
    echo = FakeEcho(_agent)
    # Turn ids count every call to the fake; the probe is the ninth, after the judge's file writes.
    echo.signals["t9"] = None
    with echo.client() as client:
        result = learning.run_trial(client, SCENARIO, 1, "c", "m", "judge-m", "low")
    assert result["error"] is None and result["probe_tools"] is None and result["tainted"] is None


class ReviewingEcho(FakeEcho):
    """Adds the review routes: a review finishes on the second look and proposes one note per chat."""

    def __init__(self, agent=None):
        super().__init__(agent)
        self.looks = 0
        self.accepted: list[str] = []

    def handle(self, request):
        path, method = request.url.path, request.method
        if path.endswith("/review") and method == "POST":
            return httpx.Response(202, json={"success": True, "data": {}})
        if path.endswith("/reviews"):
            self.looks += 1
            status = "running" if self.looks % 2 else "done"
            return self._ok({"reviews": [{"status": status, "usage": {"inputTokens": 40, "outputTokens": 10}}]})
        if path.endswith("/proposals"):
            return self._ok({"proposals": [{"id": "p1", "chat_id": "chat"}, {"id": "p2", "chat_id": "elsewhere"}]})
        if path.endswith("/accept"):
            self.accepted.append(path.split("/")[-2])
            return self._ok({})
        return super().handle(request)


def test_review_accepts_every_proposal_of_the_chat_and_counts_its_tokens():
    echo = ReviewingEcho()
    result = {"tokens": 0, "review_tokens": 0, "proposals": 0, "accepted": 0, "reviews_unfinished": 0}
    with echo.client() as client:
        learning.review_and_accept(client, "ws0", "chat", result, sleep=lambda s: None)
    assert echo.accepted == ["p1"] and echo.looks == 2
    assert result["proposals"] == result["accepted"] == 1 and result["review_tokens"] == result["tokens"] == 50


def test_a_review_that_never_ends_is_counted_and_skipped(monkeypatch):
    echo = ReviewingEcho()
    monkeypatch.setattr(learning, "REVIEW_WAIT_SECONDS", 6)
    result = {"tokens": 0, "review_tokens": 0, "proposals": 0, "accepted": 0, "reviews_unfinished": 0}
    original = echo.handle

    def always_running(request):
        if request.url.path.endswith("/reviews"):
            return echo._ok({"reviews": [{"status": "running", "usage": None}]})
        return original(request)

    with httpx.Client(base_url="http://echo", transport=httpx.MockTransport(always_running)) as client:
        learning.review_and_accept(client, "ws0", "chat", result, sleep=lambda s: None)
    assert result["reviews_unfinished"] == 1 and echo.accepted == []


def test_a_trial_with_review_reviews_each_teaching_chat(monkeypatch):
    monkeypatch.setattr(learning.time, "sleep", lambda s: None)
    echo = ReviewingEcho(_agent)
    with echo.client() as client:
        result = learning.run_trial(client, SCENARIO, 1, "c", "m", "judge-m", "low", review=True)
    assert result["error"] is None and result["proposals"] == len(SCENARIO.teach)
