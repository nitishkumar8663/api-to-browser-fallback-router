"""Router behaviour: policy enforcement, retry cap, unified shape."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fake_browser import FakeBrowserLeg  # noqa: E402
from helpers import MARKER, LocalTestServer, closed_port_url  # noqa: E402
from fbrouter import Router, RoutingPolicy  # noqa: E402
from fbrouter.errors import BrowserError  # noqa: E402


class RouterTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = LocalTestServer()
        cls.server.__enter__()
        cls.base = f"http://127.0.0.1:{cls.server.port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.__exit__(None, None, None)

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.factories_called = 0
        self.last_leg: FakeBrowserLeg | None = None

    def _router(self, pages=None, **policy_kwargs):
        policy = RoutingPolicy(expected_marker=MARKER, **policy_kwargs)
        outer = self

        def factory():
            outer.factories_called += 1
            outer.last_leg = FakeBrowserLeg(pages)
            return outer.last_leg

        return Router(policy, browser_leg_factory=factory,
                      runs_dir=self._tmp.name)

    def test_success_never_spawns_a_browser(self):
        router = self._router()
        result = router.route(f"{self.base}/ok", run_id="t1")
        self.assertTrue(result.ok)
        self.assertEqual(result.leg, "fetch")
        self.assertIsNone(result.fallback_reason)
        self.assertEqual(len(result.attempts), 1)
        self.assertEqual(self.factories_called, 0)

    def test_404_falls_back_and_browser_serves(self):
        url = f"{self.base}/gone"
        router = self._router(pages={url: f"{MARKER} - in stock."})
        result = router.route(url, run_id="t2")
        self.assertTrue(result.ok)
        self.assertEqual(result.leg, "browser")
        self.assertEqual(result.fallback_reason, "not_found")
        self.assertIn(MARKER, result.content)
        self.assertTrue(result.marker_found)
        self.assertEqual([a.leg for a in result.attempts],
                         ["fetch", "browser"])
        self.assertEqual(self.factories_called, 1)
        self.assertTrue(self.last_leg.closed)

    def test_blocked_page_falls_back(self):
        url = f"{self.base}/blocked"
        router = self._router(pages={url: f"{MARKER} - in stock."})
        result = router.route(url, run_id="t3")
        self.assertTrue(result.ok)
        self.assertEqual(result.leg, "browser")
        self.assertEqual(result.fallback_reason, "blocked")

    def test_timeout_falls_back(self):
        url = f"{self.base}/slow"
        router = self._router(pages={url: f"{MARKER} - in stock."},
                              fetch_timeout_s=0.5)
        result = router.route(url, run_id="t4")
        self.assertTrue(result.ok)
        self.assertEqual(result.fallback_reason, "timeout")

    def test_marker_missing_falls_back(self):
        url = f"{self.base}/ok"
        # The fetch leg gets /ok but the policy expects a marker the
        # fetch page lacks; the fake browser page HAS it.
        policy = RoutingPolicy(expected_marker="SECOND MARKER")

        def factory():
            return FakeBrowserLeg({url: f"SECOND MARKER {MARKER}"})

        result = Router(policy, browser_leg_factory=factory,
                        runs_dir=self._tmp.name).route(url, run_id="t5")
        self.assertTrue(result.ok)
        self.assertEqual(result.fallback_reason, "marker_missing")

    def test_empty_body_falls_back(self):
        url = f"{self.base}/empty"
        router = self._router(pages={url: f"{MARKER} - in stock."})
        result = router.route(url, run_id="t6")
        self.assertTrue(result.ok)
        self.assertEqual(result.fallback_reason, "empty_body")

    def test_connection_error_does_not_fall_back_by_default(self):
        router = self._router()
        result = router.route(closed_port_url(), run_id="t7")
        self.assertFalse(result.ok)
        self.assertEqual(result.leg, "fetch")
        self.assertIsNone(result.fallback_reason)
        self.assertEqual(self.factories_called, 0)

    def test_http_error_does_not_fall_back_by_default(self):
        router = self._router()
        result = router.route(f"{self.base}/teapot", run_id="t8")
        self.assertFalse(result.ok)
        self.assertEqual(result.leg, "fetch")
        self.assertEqual(self.factories_called, 0)

    def test_retry_cap_respected_on_browser_errors(self):
        url = f"{self.base}/gone"
        err = BrowserError("chromium crashed")
        router = self._router(pages={url: [err, err, err]},
                              max_browser_attempts=2)
        result = router.route(url, run_id="t9")
        self.assertFalse(result.ok)
        self.assertEqual(result.fallback_reason, "not_found")
        self.assertEqual(len(self.last_leg.calls), 2)
        browser_attempts = [a for a in result.attempts
                            if a.leg == "browser"]
        self.assertEqual(len(browser_attempts), 2)
        self.assertTrue(all(a.kind == "browser_error"
                            for a in browser_attempts))

    def test_retry_then_success_within_cap(self):
        url = f"{self.base}/gone"
        router = self._router(
            pages={url: [BrowserError("flaky launch"),
                         f"{MARKER} - in stock."]},
            max_browser_attempts=2)
        result = router.route(url, run_id="t10")
        self.assertTrue(result.ok)
        self.assertEqual(len(self.last_leg.calls), 2)
        self.assertEqual(result.attempts[-1].kind, "ok")

    def test_browser_still_blocked_fails_after_cap(self):
        url = f"{self.base}/blocked"
        router = self._router(
            pages={url: "Please verify you are human - captcha"},
            max_browser_attempts=2)
        result = router.route(url, run_id="t11")
        self.assertFalse(result.ok)
        self.assertEqual(result.fallback_reason, "blocked")
        self.assertEqual(len(self.last_leg.calls), 2)
        self.assertTrue(all(a.kind == "blocked" for a in result.attempts
                            if a.leg == "browser"))

    def test_browser_marker_missing_fails_after_cap(self):
        url = f"{self.base}/gone"
        router = self._router(pages={url: "a page with no price"},
                              max_browser_attempts=2)
        result = router.route(url, run_id="t12")
        self.assertFalse(result.ok)
        self.assertEqual(len(self.last_leg.calls), 2)

    def test_max_one_browser_attempt(self):
        url = f"{self.base}/gone"
        router = self._router(pages={url: [BrowserError("x")]},
                              max_browser_attempts=1)
        result = router.route(url, run_id="t13")
        self.assertFalse(result.ok)
        self.assertEqual(len(self.last_leg.calls), 1)

    def test_factory_failure_is_recorded_not_raised(self):
        def factory():
            raise BrowserError("no chromium installed")

        router = Router(RoutingPolicy(expected_marker=MARKER),
                        browser_leg_factory=factory,
                        runs_dir=self._tmp.name)
        result = router.route(f"{self.base}/gone", run_id="t14")
        self.assertFalse(result.ok)
        self.assertEqual(result.fallback_reason, "not_found")
        self.assertEqual(result.attempts[-1].kind, "browser_error")

    def test_extended_policy_falls_back_on_connection_error(self):
        policy = RoutingPolicy(
            expected_marker=MARKER,
            fallback_triggers=frozenset(
                {"not_found", "blocked", "timeout", "marker_missing",
                 "empty_body", "connection_error"}))
        # FakeBrowserLeg returns a 404-style page for unknown URLs, so
        # the browser leg cannot rescue a closed-port URL - assert the
        # policy decision instead: the router must *attempt* the browser
        # leg on connection_error when the policy says so.
        calls = {"n": 0}

        def counting_factory():
            calls["n"] += 1
            return FakeBrowserLeg({})

        router = Router(policy, browser_leg_factory=counting_factory,
                        runs_dir=self._tmp.name)
        result = router.route(closed_port_url(), run_id="t15")
        self.assertEqual(calls["n"], 1)
        self.assertEqual(result.fallback_reason, "connection_error")
        self.assertFalse(result.ok)  # fake browser has no such page

    def test_state_record_shows_which_leg_served(self):
        url = f"{self.base}/gone"
        router = self._router(pages={url: f"{MARKER} - in stock."})
        router.route(url, run_id="t16")
        state_path = Path(self._tmp.name) / "t16" / "state.json"
        state = json.loads(state_path.read_text())
        self.assertEqual(state["result"]["leg"], "browser")
        self.assertEqual(state["result"]["fallback_reason"], "not_found")
        self.assertEqual(len(state["result"]["attempts"]), 2)
        ledger = (Path(self._tmp.name) / "t16" / "ledger.jsonl").read_text()
        self.assertIn('"browser"', ledger)
        self.assertIn('"fetch"', ledger)

    def test_result_shape_identical_across_legs(self):
        fetch_result = self._router().route(
            f"{self.base}/ok", run_id="t17a")
        browser_result = self._router(
            pages={f"{self.base}/gone": f"{MARKER} - in stock."}).route(
                f"{self.base}/gone", run_id="t17b")
        self.assertEqual(set(fetch_result.to_dict()),
                         set(browser_result.to_dict()))


if __name__ == "__main__":
    unittest.main()
