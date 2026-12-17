"""Score the frozen API-to-Browser Fallback Router eval set (100 cases).

Usage, from this directory (or via `evalkit ci <eval_dir>`):
    python3 score.py --split dev|holdout|all

Exit 0 only when every case in the split passes. Every case drives the
real code in-process (fbrouter modules plus tests/fake_browser.py and
demo/local_server.py): a localhost test server on an ephemeral port and
a fake browser leg. No live browser, no external network, no model
calls. The live-browser path (real headless Chromium through the Node
CDP bridge) is exercised by the demo and by tests/test_browser.py,
not by this set: a live browser cannot be frozen.

Results are written to runs/results-<UTC stamp>.json, never edited.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parent
PROJECT_DIR = EVAL_DIR.parent
sys.path.insert(0, str(PROJECT_DIR))
sys.path.insert(0, str(PROJECT_DIR / "tests"))
sys.path.insert(0, str(PROJECT_DIR / "demo"))

from fbrouter import Router, RoutingPolicy, RunRecorder  # noqa: E402
from fbrouter.browser_leg import (  # noqa: E402
    EXTRACT_JS, BrowserError, CdpBridgeBrowserLeg)
from fbrouter.errors import BrowserError as _BrowserError  # noqa: E402
from fbrouter.fetch_leg import (  # noqa: E402
    DEFAULT_BLOCKED_MARKERS, FetchOutcome, classify)
from fbrouter.result import Attempt, RouterResult  # noqa: E402
from fake_browser import FakeBrowserLeg  # noqa: E402
from helpers import LocalTestServer, closed_port_url  # noqa: E402
from local_server import BLOCKED_BODY  # noqa: E402

ENV = dict(os.environ, PYTHONPATH=str(PROJECT_DIR))
TIMEOUT_S = 30
SERVER = None  # LocalTestServer, set in main()

RESULT_KEYS = sorted(["url", "ok", "leg", "status", "title", "marker_found",
                      "fallback_reason", "attempts", "fetch_ms",
                      "browser_ms", "total_ms", "content"])


def load_set():
    with open(EVAL_DIR / "eval_set.json") as fh:
        return json.load(fh)["cases"]


# ---------------------------------------------------------------- compare
def _compare(got, exp):
    """Exact compare, with error/message_contains support."""
    problems = []
    if "error" in exp:
        if got.get("error") != exp["error"]:
            problems.append(f"error {got.get('error')!r} != {exp['error']!r}")
            return problems
        if "message" in exp and got.get("message") != exp["message"]:
            problems.append(f"message {got.get('message')!r} "
                            f"!= {exp['message']!r}")
        return problems
    if got != exp:
        problems.append(f"{got} != {exp}")
    return problems


def _subset_compare(got, exp):
    """Compare only the keys the case expects; *_contains is a substring."""
    problems = []
    for key, want in exp.items():
        if key.endswith("_contains"):
            base = key[: -len("_contains")]
            actual = got.get(base) or ""
            if want not in actual:
                problems.append(
                    f"{base} {actual!r} does not contain {want!r}")
        elif got.get(key) != want:
            problems.append(f"{key} {got.get(key)!r} != {want!r}")
    return problems


# ---------------------------------------------------------------- classify
def check_classify(case):
    inp, exp = case["input"], case["expected"]
    outcome = classify(
        url="http://eval.invalid/",
        status=inp["status"], body=inp["body"], elapsed_ms=1.0,
        expected_marker=inp.get("expected_marker"),
        blocked_markers=tuple(inp["blocked_markers"])
        if inp.get("blocked_markers") else DEFAULT_BLOCKED_MARKERS)
    got = {"kind": outcome.kind, "status": outcome.status,
           "title": outcome.title, "marker_found": outcome.marker_found,
           "note": outcome.note}
    return _compare(got, exp)


# ---------------------------------------------------------------- policy
def check_policy(case):
    inp, exp = case["input"], case["expected"]
    kwargs = dict(inp.get("policy", {}))
    if "fallback_triggers" in kwargs:
        kwargs["fallback_triggers"] = frozenset(kwargs["fallback_triggers"])
    if inp.get("op") == "dict":
        return _compare(RoutingPolicy(**kwargs).to_dict(),
                        exp["to_dict"])
    if "kinds" in inp:
        policy = RoutingPolicy(**kwargs)
        got = {}
        for kind in inp["kinds"]:
            outcome = FetchOutcome(url="u", kind=kind, status=None,
                                   body="", elapsed_ms=0.0)
            got[kind] = policy.fallback_reason(outcome)
        return _compare({"reasons": got}, exp)
    try:
        policy = RoutingPolicy(**kwargs)
    except ValueError as exc:
        return _compare({"error": "ValueError", "message": str(exc)}, exp)
    outcome = FetchOutcome(url="u", kind=inp["kind"], status=None,
                           body="", elapsed_ms=0.0)
    return _compare({"fallback_reason": policy.fallback_reason(outcome)},
                    exp)


# ---------------------------------------------------------------- router
def _fake_page(spec):
    """One fake-browser page spec -> FakeBrowserLeg entry."""
    if spec is None:
        return None
    kind = spec["kind"]
    if kind == "text":
        return spec["value"]
    if kind == "error":
        return BrowserError("browser failed")
    if kind == "missing":
        return None  # omitted from the pages dict -> 404 page
    if kind == "empty":
        return ""
    if kind == "blocked":
        return BLOCKED_BODY
    raise ValueError(f"unknown fake page kind {kind!r}")


def _build_fake(inp, url_for):
    pages = {}
    for path, spec in inp.get("fake", {}).items():
        entries = spec if isinstance(spec, list) else [spec]
        converted = [_fake_page(s) for s in entries]
        value = converted if isinstance(spec, list) else converted[0]
        if value is None:
            continue  # "missing": leave the URL out of the pages dict
        pages[url_for(path)] = value
    return FakeBrowserLeg(pages)


def _attempts_summary(result):
    return [{"leg": a.leg, "kind": a.kind, "status": a.status}
            for a in result.attempts]


def _run_one_route(inp, tmpdir, run_id):
    policy_kwargs = dict(inp.get("policy", {}))
    if "fallback_triggers" in policy_kwargs:
        policy_kwargs["fallback_triggers"] = frozenset(
            policy_kwargs["fallback_triggers"])
    if "blocked_markers" in policy_kwargs:
        policy_kwargs["blocked_markers"] = tuple(
            policy_kwargs["blocked_markers"])
    policy = RoutingPolicy(**policy_kwargs)
    if inp.get("closed_port"):
        base = closed_port_url()
        url = base
        url_for = lambda p: base if p == "/" else SERVER.url(p)  # noqa: E731
    else:
        url = SERVER.url(inp["path"])
        url_for = SERVER.url
    fake = _build_fake(inp, url_for)
    if inp.get("factory") == "explode":
        def _explode():
            raise BrowserError("factory boom")
        router = Router(policy, browser_leg_factory=_explode,
                        runs_dir=tmpdir)
        fake = None
    else:
        router = Router(policy, browser_leg_factory=lambda: fake,
                        runs_dir=tmpdir)
    result = router.route(url, run_id=run_id)
    return result, fake, tmpdir


def check_router(case):
    inp, exp = case["input"], case["expected"]
    problems = []
    with tempfile.TemporaryDirectory() as tmpdir:
        run_id = inp.get("run_id", f"eval-{case['id']}")
        result, fake, _ = _run_one_route(inp, tmpdir, run_id)
        if inp.get("two_runs"):
            result2, _, _ = _run_one_route(
                inp, tmpdir, f"{run_id}-b")
            result = result2
        got = {"ok": result.ok, "leg": result.leg, "status": result.status,
               "marker_found": result.marker_found,
               "fallback_reason": result.fallback_reason,
               "attempts": _attempts_summary(result),
               "content": result.content,
               "title": result.title,
               "browser_ms": result.browser_ms}
        if fake is not None:
            got["browser_launched"] = fake.launched
            got["browser_closed"] = fake.closed
        else:
            got["browser_launched"] = False
        core = {k: v for k, v in exp.items()
                if k not in ("state_events", "state_leg", "shape_keys",
                             "title_is")}
        problems += _subset_compare(got, core)
        if "title_is" in exp and result.title != exp["title_is"]:
            problems.append(f"title {result.title!r} != {exp['title_is']!r}")
        if "shape_keys" in exp:
            keys = sorted(result.to_dict().keys())
            if keys != RESULT_KEYS:
                problems.append(f"result keys {keys} != {RESULT_KEYS}")
        if "state_events" in exp or "state_leg" in exp:
            run_dir = Path(tmpdir) / run_id
            if inp.get("two_runs"):
                run_dir = Path(tmpdir) / f"{run_id}-b"
            state_path = run_dir / "state.json"
            ledger_path = run_dir / "ledger.jsonl"
            if not state_path.exists():
                problems.append(f"missing state.json in {run_dir}")
            elif not ledger_path.exists():
                problems.append(f"missing ledger.jsonl in {run_dir}")
            else:
                state = json.loads(state_path.read_text())
                ledger = [json.loads(line) for line in
                          ledger_path.read_text().splitlines() if line.strip()]
                events = [e["event"] for e in ledger]
                if "state_events" in exp and events != exp["state_events"]:
                    problems.append(
                        f"ledger events {events} != {exp['state_events']}")
                if ("state_leg" in exp
                        and state["result"]["leg"] != exp["state_leg"]):
                    problems.append(
                        f"state leg {state['result']['leg']!r} "
                        f"!= {exp['state_leg']!r}")
                if inp.get("two_runs"):
                    first_dir = Path(tmpdir) / run_id
                    if not (first_dir / "state.json").exists():
                        problems.append("first of two runs has no state.json")
    return problems


# ---------------------------------------------------------------- result
def _result_from_spec(spec):
    attempts = [Attempt(**a) for a in spec.get("attempts", [])]
    return RouterResult(
        url=spec["url"], ok=spec["ok"], leg=spec["leg"],
        status=spec["status"], title=spec["title"],
        content=spec["content"], marker_found=spec["marker_found"],
        fallback_reason=spec["fallback_reason"], attempts=attempts,
        fetch_ms=spec.get("fetch_ms", 0.0),
        browser_ms=spec.get("browser_ms", 0.0),
        total_ms=spec.get("total_ms", 0.0))


def check_result(case):
    inp, exp = case["input"], case["expected"]
    if "summary" in inp:
        result = _result_from_spec(inp["summary"])
        return _compare({"summary": result.summary()}, exp)
    if "fell_back" in inp:
        result = _result_from_spec({
            "url": "http://x/", "ok": True, "leg": "browser", "status": 200,
            "title": None, "content": "",
            "marker_found": None,
            "fallback_reason": inp["fell_back"]["fallback_reason"]})
        return _compare({"fell_back": result.fell_back}, exp)
    if "attempt_dict" in inp:
        return _compare({"attempt_dict": Attempt(**inp["attempt_dict"]).to_dict()},
                        exp)
    if "to_dict_no_content" in inp:
        result = _result_from_spec(inp["to_dict_no_content"])
        data = result.to_dict(include_content=False)
        got = {"content_excerpt_len": len(data.get("content_excerpt", "")),
               "content_chars": data.get("content_chars"),
               "has_content_key": "content" in data}
        return _compare(got, exp)
    if "to_dict_content" in inp:
        result = _result_from_spec(inp["to_dict_content"])
        data = result.to_dict(include_content=True)
        got = {"content": data.get("content"),
               "has_excerpt_key": "content_excerpt" in data}
        return _compare(got, exp)
    return ["unknown result op"]


# ---------------------------------------------------------------- state
def _finish_result(leg="fetch"):
    return RouterResult(
        url="http://x/", ok=True, leg=leg, status=200, title="T",
        content="hello", marker_found=True, fallback_reason=None,
        attempts=[Attempt("fetch", "ok", 200, 1.0, "served")],
        fetch_ms=1.0, total_ms=1.0)


def check_state(case):
    inp, exp = case["input"], case["expected"]
    problems = []
    with tempfile.TemporaryDirectory() as tmpdir:
        rec = RunRecorder(tmpdir, "eval-state")
        op = inp["op"]
        if op == "event":
            rec.record_event(inp["event"], **inp.get("fields", {}))
            ledger = rec.read_ledger()
            got = {"ledger_events": [e["event"] for e in ledger]}
            first = ledger[0]
            got["first_line_sorted_keys"] = (
                list(first.keys()) == sorted(first.keys()))
            return _subset_compare(got, exp)
        if op == "finish":
            rec.record_event("run_started", url="http://x/")
            state = rec.finish(url="http://x/", policy=RoutingPolicy(),
                               result=_finish_result(inp.get("leg", "fetch")))
            got = {"state_keys": sorted(state.keys()),
                   "events": state["events"],
                   "result_leg": state["result"]["leg"]}
            return _subset_compare(got, exp)
        if op == "read_back":
            rec.record_event("run_started", url="http://x/")
            state = rec.finish(url="http://x/", policy=RoutingPolicy(),
                               result=_finish_result())
            return _compare({"read_matches_written":
                             rec.read_state() == state}, exp)
        if op == "finish_excerpt":
            rec.record_event("run_started", url="http://x/")
            state = rec.finish(url="http://x/", policy=RoutingPolicy(),
                               result=_finish_result())
            got = {"content_excerpt_present":
                   "content_excerpt" in state["result"],
                   "content_chars": state["result"].get("content_chars")}
            return _subset_compare(got, exp)
        if op == "ledger_jsonl":
            rec.record_event("run_started", url="http://x/")
            rec.record_attempt(Attempt("fetch", "ok", 200, 1.0, "served"))
            rec.finish(url="http://x/", policy=RoutingPolicy(),
                       result=_finish_result())
            lines = rec.ledger_path.read_text().splitlines()
            got = {"lines_are_json_objects": all(
                isinstance(json.loads(line), dict) for line in lines),
                "line_count": len(lines)}
            return _subset_compare(got, exp)
        if op == "no_temp_files":
            rec.record_event("run_started", url="http://x/")
            rec.finish(url="http://x/", policy=RoutingPolicy(),
                       result=_finish_result())
            leftovers = [p.name for p in rec.run_dir.iterdir()
                         if p.name.startswith("state.json.")
                         or p.suffix == ".tmp"]
            return _compare({"temp_files_left": leftovers}, exp)
    return problems or ["unknown state op"]


# ---------------------------------------------------------------- browser
def check_browser(case):
    inp, exp = case["input"], case["expected"]
    if inp["op"] == "fake_list":
        leg = FakeBrowserLeg({"http://x/": [BrowserError("boom"), "text"]})
        try:
            leg.fetch("http://x/", 5.0)
            first = "no error"
        except BrowserError:
            first = "BrowserError"
        second = leg.fetch("http://x/", 5.0)
        leg.close()
        return _compare(
            {"first_raises": first, "second_text": second.text,
             "calls": len(leg.calls), "closed": leg.closed}, exp)
    if inp["op"] == "missing_bridge":
        try:
            CdpBridgeBrowserLeg(bridge_js=inp["bridge_js"])
            return ["no error raised"]
        except BrowserError as exc:
            return _compare({"error": "BrowserError", "message": str(exc)},
                            exp)
    if inp["op"] == "extract_js":
        return _compare(
            {"has_response_status": "responseStatus" in EXTRACT_JS,
             "has_inner_text": "innerText" in EXTRACT_JS}, exp)
    return ["unknown browser op"]


# ---------------------------------------------------------------- cli
def check_cli(case):
    inp = case["input"]["cli"]
    exp = case["expected"]
    args = list(inp["args"])
    with tempfile.TemporaryDirectory() as tmpdir:
        if "$URL" in args:
            if inp.get("closed_port"):
                url = closed_port_url()
            else:
                url = SERVER.url(inp["path"])
            args = [url if a == "$URL" else a for a in args]
        args = args + ["--runs-dir", tmpdir]
        proc = subprocess.run(
            [sys.executable, "-m", "fbrouter", *args],
            cwd=str(PROJECT_DIR), env=ENV, capture_output=True, text=True,
            timeout=TIMEOUT_S)
        output = proc.stdout + proc.stderr
        problems = []
        if proc.returncode != exp["exit_code"]:
            problems.append(
                f"exit_code {proc.returncode} != {exp['exit_code']}")
        if exp["output_contains"] not in output:
            problems.append(
                f"output does not contain {exp['output_contains']!r}")
        return problems


CHECKS = {"classify": check_classify, "policy": check_policy,
          "router": check_router, "result": check_result,
          "state": check_state, "browser": check_browser,
          "cli": check_cli}


def run_split(cases, split):
    selected = [c for c in cases if split == "all" or c["split"] == split]
    results = []
    for case in selected:
        try:
            problems = CHECKS[case["kind"]](case)
        except Exception as exc:  # noqa: BLE001 - a crashing case fails
            problems = [f"scorer crashed: {type(exc).__name__}: {exc}"]
        ok = not problems
        results.append({"id": case["id"], "kind": case["kind"],
                        "split": case["split"], "ok": ok,
                        "problems": problems})
        print(("PASS " if ok else "FAIL ") + case["id"]
              + ("" if ok else ": " + "; ".join(problems)))
    passed = sum(1 for r in results if r["ok"])
    return results, passed, len(results)


def main(argv=None):
    global SERVER
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=["dev", "holdout", "all"],
                        default="all")
    args = parser.parse_args(argv)
    cases = load_set()
    with LocalTestServer() as server:
        SERVER = server
        results, passed, total = run_split(cases, args.split)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%M%SZ")
    runs_dir = EVAL_DIR / "runs"
    runs_dir.mkdir(exist_ok=True)
    out_path = runs_dir / f"results-{stamp}.json"
    out_path.write_text(json.dumps(
        {"split": args.split, "passed": passed, "total": total,
         "verdict": "GO" if passed == total else "NO-GO",
         "cases": results}, indent=2) + "\n")
    print(f"{args.split}: {passed}/{total} "
          f"{'GO' if passed == total else 'NO-GO'}  ({out_path.name})")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
