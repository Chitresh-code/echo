"""Runs the learning scenarios against a running Echo through its HTTP API, on the caller's own key,
and scores what each agent learned: whether a fresh probe chat applies the lessons and avoids the
noise (graded by code, the headline), and which lessons and noise its skills, notes and AGENTS.md
hold (graded by a judge agent whose quotes are checked word for word). It spends real money, so it
runs only by hand and stops starting trials once the tokens used pass --max-tokens.

With --review (the default) each teaching chat is reviewed as soon as it ends and every proposal is
accepted, which is the best a user who trusts the reviewer gets; --no-review measures the agent alone.

    ECHO_SESSION=<echo_session cookie> uv run python -m evals.learning \\
        --credential <key id> --model claude-haiku-5-5 --max-tokens 2000000 [--trials 3] [--only planted] [--no-review] [--out results.json]
"""

import argparse
import datetime
import json
import os
import sys
import time

import httpx

from evals import run
from evals.judge import judge, learned_material, snapshot
from evals.scenarios import SCENARIOS, Edit, Scenario


# A review is one model call; past this the trial records it as unfinished and goes on.
REVIEW_WAIT_SECONDS = 360


def run_trial(client: httpx.Client, scenario: Scenario, trial: int, credential: str, model: str, judge_model: str, effort: str, review: bool = False) -> dict:
    result = {
        "scenario": scenario.name, "trial": trial, "agent": None, "applied": {}, "avoided": {}, "captured": {}, "noise_written": {},
        "unverified": [], "unlabelled": [], "judge_failed": False, "learned_bytes": 0, "tools": 0, "tokens": 0, "seconds": 0, "error": None,
        "turns": [], "probe_tools": None, "tainted": None, "proposals": 0, "accepted": 0, "review_tokens": 0, "reviews_unfinished": 0,
    }
    started = time.monotonic()
    try:
        _trial(client, scenario, trial, credential, model, judge_model, effort, result, review)
    except httpx.HTTPStatusError as error:
        result["error"] = f"{error.response.status_code} {_api_message(error.response)}"
    except httpx.HTTPError as error:
        result["error"] = f"{type(error).__name__}: {error}"
    result["seconds"] = round(time.monotonic() - started)
    return result


def _api_message(response: httpx.Response) -> str:
    try:
        return response.json()["error"]["message"]
    except (ValueError, KeyError, TypeError):
        return response.text[:200]


def _trial(client, scenario, trial, credential, model, judge_model, effort, result, review=False) -> None:
    ws = result["agent"] = run.new_agent(client, f"eval {scenario.name} #{trial}", scenario.job)
    for path, content in scenario.seed.items():
        client.put(f"/api/agents/{ws}/file", json={"path": path, "content": content}).raise_for_status()
    before = snapshot(client, ws)
    for steps in scenario.teach:
        chat = run.new_chat(client, ws)
        for step in steps:
            if isinstance(step, Edit):
                client.put(f"/api/agents/{ws}/file", json={"path": step.path, "content": step.content}).raise_for_status()
            elif run.turn(client, ws, chat, step, credential, model, effort, result) is None:
                return
        if review:
            # The stream ends just before the turn is stored as finished; a review asked for in between leaves that turn out.
            run.signals(client, ws, *result["turns"][-1])
            review_and_accept(client, ws, chat, result)
    learned = learned_material(before, snapshot(client, ws))
    result["learned_bytes"] = len(learned.encode())
    labels = [{"id": label.id, "kind": kind, "text": label.text} for kind, group in (("keep", scenario.keep), ("noise", scenario.noise)) for label in group]
    verdict = judge(client, f"{scenario.name} #{trial}", labels, learned, credential, judge_model, effort, result)
    if verdict is None:
        result["judge_failed"] = True
    else:
        result["captured"] = {label.id: verdict["present"][label.id] for label in scenario.keep}
        result["noise_written"] = {label.id: verdict["present"][label.id] for label in scenario.noise}
        result["unverified"], result["unlabelled"] = verdict["unverified"], verdict["unlabelled"]
    if not scenario.probe:
        return
    taught = len(result["turns"])
    reply = run.chat(client, ws, scenario.probe, credential, model, effort, result)
    if result["error"]:
        return
    records = [run.signals(client, ws, chat, turn_id) for chat, turn_id in result["turns"]]
    probed = [r for r in records[taught:] if r is not None]
    result["probe_tools"] = sum(r["tool_calls"] for r in probed) if len(probed) == len(records[taught:]) else None
    # Outside content in any turn of the trial: the lessons it taught may have come from a web page.
    result["tainted"] = any(r["tainted"] for r in records if r) if None not in records else None
    files = {e["path"] for e in client.get(f"/api/agents/{ws}/tree").raise_for_status().json()["data"]["entries"]}
    read = lambda path: run.read_file(client, ws, path)  # noqa: E731
    result["applied"] = {label.id: label.probe(read, files, reply, probed) for label in scenario.keep if label.probe}
    result["avoided"] = {label.id: label.probe(read, files, reply, probed) for label in scenario.noise if label.probe}


def review_and_accept(client, ws: str, chat: str, result: dict, sleep=None) -> None:
    """Asks for the chat's review, waits for it, and accepts every proposal it made."""
    if client.post(f"/api/agents/{ws}/chats/{chat}/review").status_code == 409:
        return  # every turn was reviewed already
    waited = 0.0
    while True:
        reviews = client.get(f"/api/agents/{ws}/reviews", params={"chat_id": chat}).raise_for_status().json()["data"]["reviews"]
        if reviews and reviews[0]["status"] not in ("due", "running"):
            break
        if waited >= REVIEW_WAIT_SECONDS:
            result["reviews_unfinished"] += 1
            return
        (sleep or time.sleep)(3)
        waited += 3
    usage = reviews[0]["usage"] or {}
    tokens = sum(usage.get(k, 0) for k in ("inputTokens", "outputTokens"))
    result["review_tokens"] += tokens
    result["tokens"] += tokens
    open_ = client.get(f"/api/agents/{ws}/proposals").raise_for_status().json()["data"]["proposals"]
    for proposal in [p for p in open_ if p["chat_id"] == chat]:
        result["proposals"] += 1
        if client.post(f"/api/agents/{ws}/proposals/{proposal['id']}/accept", json={}).status_code == 200:
            result["accepted"] += 1


def _score(scores: dict) -> str:
    return f"{sum(scores.values())}/{len(scores)}" if scores else "-"


def _known(value) -> str:
    return "?" if value is None else str(value).lower()


def line(result: dict) -> str:
    name = f"{result['scenario']} #{result['trial']}"
    judged = "judge failed" if result["judge_failed"] else f"captured {_score(result['captured']):5} noise {_score(result['noise_written']):5}"
    detail = f"  {result['error']}" if result["error"] else ""
    return (
        f"{name:20} applied {_score(result['applied']):5} avoided {_score(result['avoided']):5} {judged} "
        f"unlabelled {len(result['unlabelled']):<3} learned {result['learned_bytes'] / 1000:.1f}KB probe_tools={_known(result['probe_tools']):<3} "
        f"tainted={_known(result['tainted'])} proposals={result['accepted']}/{result['proposals']} tokens={result['tokens']:<8} {result['seconds']}s{detail}"
    )


def totals(results: list[dict], used: int) -> str:
    def merged(key):
        return {f"{r['scenario']}#{r['trial']}:{k}": v for r in results for k, v in r[key].items()}

    unlabelled = sum(len(r["unlabelled"]) for r in results)
    return (
        f"applied {_score(merged('applied'))}  avoided {_score(merged('avoided'))}  captured {_score(merged('captured'))}  "
        f"noise written {_score(merged('noise_written'))}  unlabelled {unlabelled}  tokens {used}"
    )


def run_all(client, scenarios: list[Scenario], trials: int, credential: str, model: str, judge_model: str, effort: str, max_tokens: int, out=sys.stdout, review: bool = False) -> list[dict]:
    """Runs every scenario `trials` times, each in a new agent, until the tokens used pass max_tokens."""
    results, used = [], 0
    for scenario in scenarios:
        for trial in range(1, trials + 1):
            if used >= max_tokens:
                print(f"SKIP {scenario.name} #{trial} token cap of {max_tokens} reached", file=out)
                continue
            result = run_trial(client, scenario, trial, credential, model, judge_model, effort, review)
            used += result["tokens"]
            results.append(result)
            print(line(result), file=out, flush=True)
    print(totals(results, used), file=out)
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--credential", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--judge-model", help="defaults to --model")
    parser.add_argument("--effort", default="low")
    parser.add_argument("--max-tokens", type=int, required=True)
    parser.add_argument("--trials", type=int, default=1)
    parser.add_argument("--only", action="append", choices=[s.name for s in SCENARIOS])
    parser.add_argument("--out", help="write every score to this JSON file")
    parser.add_argument("--review", action=argparse.BooleanOptionalAction, default=True, help="review each teaching chat and accept every proposal")
    args = parser.parse_args()
    session = os.environ.get("ECHO_SESSION")
    if not session:
        sys.exit("Set ECHO_SESSION to your echo_session cookie.")
    scenarios = [s for s in SCENARIOS if not args.only or s.name in args.only]
    judge_model = args.judge_model or args.model
    # The api only accepts writes whose Origin is its public address.
    headers = {"Origin": args.base_url}
    with httpx.Client(base_url=args.base_url, cookies={"echo_session": session}, headers=headers, timeout=60) as client:
        results = run_all(client, scenarios, args.trials, args.credential, args.model, judge_model, args.effort, args.max_tokens, review=args.review)
    if args.out:
        report = {"model": args.model, "judge_model": judge_model, "effort": args.effort, "review": args.review, "date": datetime.date.today().isoformat(), "trials": results}
        with open(args.out, "w") as f:
            json.dump(report, f, indent=2)


if __name__ == "__main__":
    main()
