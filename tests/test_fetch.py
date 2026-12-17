"""Fetch-leg classification: every failure class must be detected."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import MARKER, LocalTestServer, closed_port_url  # noqa: E402
from fbrouter.fetch_leg import classify, fetch_url  # noqa: E402


class TestFetchClassification(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = LocalTestServer()
        cls.server.__enter__()
        cls.base = f"http://127.0.0.1:{cls.server.port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.__exit__(None, None, None)

    def test_ok_page(self):
        outcome = fetch_url(f"{self.base}/ok", expected_marker=MARKER)
        self.assertEqual(outcome.kind, "ok")
        self.assertEqual(outcome.status, 200)
        self.assertTrue(outcome.ok)
        self.assertTrue(outcome.marker_found)
        self.assertIn(MARKER, outcome.body)
        self.assertEqual(outcome.title, "Test Shop - Widget")

    def test_ok_page_without_marker_requirement(self):
        outcome = fetch_url(f"{self.base}/ok")
        self.assertEqual(outcome.kind, "ok")
        self.assertIsNone(outcome.marker_found)

    def test_marker_missing(self):
        outcome = fetch_url(f"{self.base}/ok",
                            expected_marker="NO SUCH MARKER HERE")
        self.assertEqual(outcome.kind, "marker_missing")
        self.assertFalse(outcome.ok)
        self.assertFalse(outcome.marker_found)

    def test_not_found(self):
        outcome = fetch_url(f"{self.base}/gone", expected_marker=MARKER)
        self.assertEqual(outcome.kind, "not_found")
        self.assertEqual(outcome.status, 404)

    def test_blocked_by_status(self):
        outcome = fetch_url(f"{self.base}/blocked", expected_marker=MARKER)
        self.assertEqual(outcome.kind, "blocked")
        self.assertEqual(outcome.status, 403)

    def test_blocked_by_body_markers(self):
        # /challenge is 200, but its raw body is a bot-check page.
        outcome = fetch_url(f"{self.base}/challenge",
                            expected_marker=MARKER)
        self.assertEqual(outcome.kind, "blocked")
        self.assertEqual(outcome.status, 200)
        self.assertNotIn(MARKER, outcome.body)

    def test_timeout(self):
        outcome = fetch_url(f"{self.base}/slow", timeout_s=0.5,
                            expected_marker=MARKER)
        self.assertEqual(outcome.kind, "timeout")
        self.assertIsNone(outcome.status)

    def test_connection_error(self):
        outcome = fetch_url(closed_port_url(), timeout_s=2.0)
        self.assertEqual(outcome.kind, "connection_error")
        self.assertIsNone(outcome.status)

    def test_empty_body(self):
        outcome = fetch_url(f"{self.base}/empty", expected_marker=MARKER)
        self.assertEqual(outcome.kind, "empty_body")
        self.assertEqual(outcome.status, 200)

    def test_http_error_other_status(self):
        outcome = fetch_url(f"{self.base}/teapot")
        self.assertEqual(outcome.kind, "http_error")
        self.assertEqual(outcome.status, 418)

    def test_fetch_never_raises_for_http_failures(self):
        # 404 / 403 / 418 all return outcomes, never exceptions.
        for path in ("/gone", "/blocked", "/teapot"):
            outcome = fetch_url(f"{self.base}{path}")
            self.assertFalse(outcome.ok)
            self.assertIsNotNone(outcome.status)


class TestClassifyPure(unittest.TestCase):
    def test_403_without_body_is_blocked(self):
        out = classify(url="http://x/", status=403, body="",
                       elapsed_ms=1.0)
        self.assertEqual(out.kind, "blocked")

    def test_429_is_blocked(self):
        out = classify(url="http://x/", status=429, body="slow down",
                       elapsed_ms=1.0)
        self.assertEqual(out.kind, "blocked")

    def test_500_is_http_error(self):
        out = classify(url="http://x/", status=500, body="boom",
                       elapsed_ms=1.0)
        self.assertEqual(out.kind, "http_error")

    def test_empty_beats_marker_missing(self):
        out = classify(url="http://x/", status=200, body="   ",
                       elapsed_ms=1.0, expected_marker="PRICE")
        self.assertEqual(out.kind, "empty_body")

    def test_blocked_marker_beats_marker_missing(self):
        out = classify(url="http://x/", status=200,
                       body="Please verify you are human",
                       elapsed_ms=1.0, expected_marker="PRICE")
        self.assertEqual(out.kind, "blocked")

    def test_custom_blocked_markers(self):
        out = classify(url="http://x/", status=200, body="sign in to view",
                       elapsed_ms=1.0, blocked_markers=("sign in to view",))
        self.assertEqual(out.kind, "blocked")


if __name__ == "__main__":
    unittest.main()
