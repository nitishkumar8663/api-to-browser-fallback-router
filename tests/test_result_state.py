"""Result-shape unification and per-run state records."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from fbrouter.policy import RoutingPolicy
from fbrouter.result import Attempt, RouterResult
from fbrouter.state import RunRecorder


def _result(leg: str, ok: bool = True) -> RouterResult:
    return RouterResult(
        url="http://127.0.0.1:9/ok", ok=ok, leg=leg, status=200,
        title="Widget", content="PRICE: £42.00 - in stock.",
        marker_found=True,
        fallback_reason=None if leg == "fetch" else "blocked",
        attempts=[Attempt(leg, "ok", 200, 12.0, "served")],
        fetch_ms=12.0, browser_ms=0.0 if leg == "fetch" else 900.0,
        total_ms=15.0)


class TestResultShape(unittest.TestCase):
    def test_same_fields_regardless_of_leg(self):
        fetch_dict = _result("fetch").to_dict()
        browser_dict = _result("browser").to_dict()
        self.assertEqual(set(fetch_dict), set(browser_dict))
        self.assertEqual(
            set(fetch_dict),
            {"url", "ok", "leg", "status", "title", "content",
             "marker_found", "fallback_reason", "attempts", "fetch_ms",
             "browser_ms", "total_ms"})

    def test_only_leg_and_reason_differ_between_legs(self):
        fetch_dict = _result("fetch").to_dict()
        browser_dict = _result("browser").to_dict()
        for key in ("url", "status", "title", "content", "marker_found"):
            self.assertEqual(fetch_dict[key], browser_dict[key], key)

    def test_summary_names_leg_and_fallback(self):
        self.assertIn("leg=browser", _result("browser").summary())
        self.assertIn("fallback=blocked", _result("browser").summary())
        self.assertNotIn("fallback=", _result("fetch").summary())

    def test_fell_back_flag(self):
        self.assertFalse(_result("fetch").fell_back)
        self.assertTrue(_result("browser").fell_back)

    def test_attempt_round_trips_through_json(self):
        data = _result("browser").to_dict()
        self.assertEqual(json.loads(json.dumps(data))["attempts"][0]["leg"],
                         "browser")

    def test_to_dict_without_content_keeps_excerpt(self):
        data = _result("fetch").to_dict(include_content=False)
        self.assertNotIn("content", data)
        self.assertIn("PRICE", data["content_excerpt"])
        self.assertEqual(data["content_chars"], len("PRICE: £42.00 - in stock."))


class TestRunRecorder(unittest.TestCase):
    def test_state_and_ledger_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder = RunRecorder(tmp, "run-test")
            recorder.record_event("run_started", url="http://x/")
            recorder.record_attempt(Attempt("fetch", "ok", 200, 5.0, "ok"))
            result = _result("fetch")
            state = recorder.finish(url="http://x/", policy=RoutingPolicy(),
                                    result=result)
            self.assertTrue((Path(tmp) / "run-test" / "state.json").exists())
            ledger = recorder.read_ledger()
            kinds = [e["event"] for e in ledger]
            self.assertEqual(kinds, ["run_started", "attempt",
                                     "run_finished"])
            self.assertEqual(state["result"]["leg"], "fetch")
            self.assertEqual(state["policy"]["max_browser_attempts"], 2)

    def test_read_state_matches_written_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder = RunRecorder(tmp, "run-test")
            recorder.finish(url="http://x/", policy=RoutingPolicy(),
                            result=_result("browser"))
            saved = recorder.read_state()
            self.assertEqual(saved["result"]["fallback_reason"], "blocked")
            self.assertEqual(saved["run_id"], "run-test")
            self.assertNotIn("content", saved["result"])
            self.assertIn("content_excerpt", saved["result"])

    def test_ledger_is_append_only_jsonl(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder = RunRecorder(tmp, "run-test")
            recorder.record_event("attempt", leg="fetch", kind="ok")
            recorder.record_event("attempt", leg="browser", kind="ok")
            raw = (Path(tmp) / "run-test" / "ledger.jsonl").read_text()
            lines = [json.loads(line) for line in raw.splitlines()]
            self.assertEqual(len(lines), 2)
            self.assertEqual(lines[1]["leg"], "browser")


if __name__ == "__main__":
    unittest.main()
