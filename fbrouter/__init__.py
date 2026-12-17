"""API-to-Browser Fallback Router.

Formalises the Spark's live-page-checks pattern as a library: try the
cheap HTTP fetch first; fall back to a headless browser only on a defined
trigger set (404, blocked/bot-check page, fetch timeout, content missing
the expected marker, empty body). The caller cannot tell which leg served
a request: both legs return the same result shape, and one per-run state
record shows exactly which leg served each step.

Stdlib-only Python. The browser leg spawns its own headless Chromium
through a thin vendored Node/CDP bridge (``cdp_bridge.js``) with a
throwaway profile - it never touches a signed-in browser session.
"""

from __future__ import annotations

from .browser_leg import BrowserContent, BrowserError, BrowserLeg, CdpBridgeBrowserLeg
from .fetch_leg import DEFAULT_BLOCKED_MARKERS, FetchOutcome, fetch_url
from .policy import DEFAULT_FALLBACK_TRIGGERS, RoutingPolicy
from .result import Attempt, RouterResult
from .router import Router
from .state import RunRecorder

__all__ = [
    "Attempt",
    "BrowserContent",
    "BrowserError",
    "BrowserLeg",
    "CdpBridgeBrowserLeg",
    "DEFAULT_BLOCKED_MARKERS",
    "DEFAULT_FALLBACK_TRIGGERS",
    "FetchOutcome",
    "Router",
    "RouterResult",
    "RoutingPolicy",
    "RunRecorder",
    "fetch_url",
]

__version__ = "0.1.0"
