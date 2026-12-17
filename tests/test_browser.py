"""Browser-leg integration tests: the real headless Chromium against the
local test server. Skipped when no Chromium / puppeteer-core is present.

These are the only tests that spawn a real browser, and only against
localhost pages the test server controls.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import MARKER, LocalTestServer  # noqa: E402
from fbrouter import Router, RoutingPolicy  # noqa: E402
from fbrouter.browser_leg import CdpBridgeBrowserLeg, find_puppeteer  # noqa: E402

CHROME = shutil.which("chromium-browser") or shutil.which("chromium")
try:
    find_puppeteer()
    _PUPPETEER = True
except Exception:
    _PUPPETEER = False

BROWSER_AVAILABLE = bool(CHROME) and _PUPPETEER


@unittest.skipUnless(BROWSER_AVAILABLE,
                     "no headless Chromium / puppeteer-core on this host")
class TestRealBrowserLeg(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = LocalTestServer()
        cls.server.__enter__()
        cls.base = f"http://127.0.0.1:{cls.server.port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.__exit__(None, None, None)

    def test_browser_reads_plain_page(self):
        with CdpBridgeBrowserLeg() as leg:
            content = leg.fetch(f"{self.base}/ok", timeout_s=30)
        self.assertEqual(content.status, 200)
        self.assertIn(MARKER, content.text)
        self.assertEqual(content.title, "Test Shop - Widget")

    def test_browser_renders_js_challenge_page(self):
        # The fetch leg sees only the bot-check body; the browser runs
        # the page's JS and the marker appears in the rendered text.
        with CdpBridgeBrowserLeg() as leg:
            content = leg.fetch(f"{self.base}/challenge", timeout_s=30)
        self.assertIn(MARKER, content.text)
        self.assertNotIn("verify you are human", content.text.lower())

    def test_browser_is_lazy_and_profile_is_throwaway(self):
        leg = CdpBridgeBrowserLeg()
        try:
            self.assertIsNone(leg._proc)  # nothing spawned yet
            leg.fetch(f"{self.base}/ok", timeout_s=30)
            self.assertIsNotNone(leg._proc)
            profile = leg._user_data_dir
            self.assertTrue(profile.exists())
        finally:
            leg.close()
        self.assertFalse(profile.exists())  # throwaway profile deleted

    def test_router_end_to_end_challenge_with_real_browser(self):
        with tempfile.TemporaryDirectory() as tmp:
            policy = RoutingPolicy(
                fetch_timeout_s=1.0, browser_timeout_s=30.0,
                max_browser_attempts=2, expected_marker=MARKER)
            router = Router(policy, runs_dir=tmp)
            result = router.route(f"{self.base}/challenge",
                                  run_id="browser-e2e")
        self.assertTrue(result.ok)
        self.assertEqual(result.leg, "browser")
        self.assertEqual(result.fallback_reason, "blocked")
        self.assertIn(MARKER, result.content)

    def test_router_end_to_end_slow_with_real_browser(self):
        with tempfile.TemporaryDirectory() as tmp:
            policy = RoutingPolicy(
                fetch_timeout_s=1.0, browser_timeout_s=30.0,
                max_browser_attempts=2, expected_marker=MARKER)
            router = Router(policy, runs_dir=tmp)
            result = router.route(f"{self.base}/slow",
                                  run_id="browser-slow")
        self.assertTrue(result.ok)
        self.assertEqual(result.leg, "browser")
        self.assertEqual(result.fallback_reason, "timeout")


if __name__ == "__main__":
    unittest.main()
