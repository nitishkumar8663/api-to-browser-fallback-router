"""The router: cheap leg first, browser leg only on a defined trigger.

Flow for one URL:

1. Fetch leg (``urllib``). Record the attempt.
2. If the policy says serve as-is - success, or a failure kind outside
   the trigger set - return the fetch result in the unified shape.
3. Otherwise fall back: open the browser leg (same URL, same expected
   marker) and retry it up to ``max_browser_attempts`` times, judging
   each browser attempt by the *same* classification rules as the fetch
   leg. The first browser attempt that classifies ``ok`` wins; if none
   does, the run fails honestly with the original fallback reason and
   every attempt on the record.

The browser leg is created lazily, inside step 3, and closed when the
route finishes - a fetch success never spawns a browser.
"""

from __future__ import annotations

import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .browser_leg import BrowserError, BrowserLeg, CdpBridgeBrowserLeg
from .fetch_leg import classify, fetch_url
from .policy import RoutingPolicy
from .result import Attempt, RouterResult
from .state import RunRecorder

BrowserFactory = Callable[[], BrowserLeg]


def _run_id() -> str:
    return datetime.now(timezone.utc).strftime("run-%Y%m%d-%H%M%S")


class Router:
    """Routes one URL through the fetch leg, falling back to a browser."""

    def __init__(self, policy: RoutingPolicy | None = None,
                 browser_leg_factory: BrowserFactory | None = None,
                 runs_dir: str | Path | None = None):
        self.policy = policy or RoutingPolicy()
        self._factory: BrowserFactory = (
            browser_leg_factory or (lambda: CdpBridgeBrowserLeg()))
        self.runs_dir = Path(runs_dir or "runs")

    # -- public -------------------------------------------------------
    def route(self, url: str, *, run_id: str | None = None) -> RouterResult:
        started = time.monotonic()
        recorder = RunRecorder(self.runs_dir, run_id or _run_id())
        recorder.record_event("run_started", url=url)
        attempts: list[Attempt] = []

        outcome = fetch_url(
            url, timeout_s=self.policy.fetch_timeout_s,
            expected_marker=self.policy.expected_marker,
            blocked_markers=self.policy.blocked_markers)
        fetch_attempt = Attempt("fetch", outcome.kind, outcome.status,
                                outcome.elapsed_ms, outcome.note)
        attempts.append(fetch_attempt)
        recorder.record_attempt(fetch_attempt)

        reason = self.policy.fallback_reason(outcome)
        if reason is None:
            result = RouterResult(
                url=url, ok=outcome.ok, leg="fetch", status=outcome.status,
                title=outcome.title, content=outcome.body,
                marker_found=outcome.marker_found, fallback_reason=None,
                attempts=attempts, fetch_ms=outcome.elapsed_ms,
                total_ms=(time.monotonic() - started) * 1000)
        else:
            browser_ms, served = self._run_browser(
                url, reason, attempts, recorder)
            if served is not None:
                result = served
            else:
                result = RouterResult(
                    url=url, ok=False, leg="browser", status=None,
                    title=None, content="", marker_found=None,
                    fallback_reason=reason, attempts=attempts,
                    fetch_ms=outcome.elapsed_ms, browser_ms=browser_ms,
                    total_ms=(time.monotonic() - started) * 1000)
        result = replace(result,
                         total_ms=(time.monotonic() - started) * 1000)
        recorder.finish(url=url, policy=self.policy, result=result)
        return result

    # -- browser leg --------------------------------------------------
    def _run_browser(self, url: str, reason: str, attempts: list[Attempt],
                     recorder: RunRecorder,
                     ) -> tuple[float, RouterResult | None]:
        """Run the browser leg up to the retry cap. Returns (ms, result).

        ``result`` is set only when a browser attempt classifies ``ok``;
        otherwise None, and the caller reports the honest failure.
        """
        browser_ms = 0.0
        try:
            leg = self._factory()
        except BrowserError as exc:
            attempt = Attempt("browser", "browser_error", None, 0.0,
                              f"browser leg could not start: {exc}")
            attempts.append(attempt)
            recorder.record_attempt(attempt)
            return 0.0, None
        with leg:
            for n in range(1, self.policy.max_browser_attempts + 1):
                label = (f"browser attempt {n}/"
                         f"{self.policy.max_browser_attempts}")
                attempt_started = time.monotonic()
                try:
                    content = leg.fetch(
                        url, timeout_s=self.policy.browser_timeout_s)
                    browser_ms += content.elapsed_ms
                    outcome = classify(
                        url=content.url, status=content.status,
                        body=content.text, elapsed_ms=content.elapsed_ms,
                        expected_marker=self.policy.expected_marker,
                        blocked_markers=self.policy.blocked_markers)
                    if outcome.kind == "ok":
                        detail = label + ": content read OK"
                    else:
                        detail = label + (f": {outcome.note}"
                                          if outcome.note else "")
                    attempt = Attempt(
                        "browser", outcome.kind, content.status,
                        content.elapsed_ms, detail)
                    attempts.append(attempt)
                    recorder.record_attempt(attempt)
                    if outcome.kind == "ok":
                        return browser_ms, RouterResult(
                            url=url, ok=True, leg="browser",
                            status=content.status, title=content.title,
                            content=content.text,
                            marker_found=outcome.marker_found,
                            fallback_reason=reason, attempts=list(attempts),
                            fetch_ms=attempts[0].elapsed_ms,
                            browser_ms=browser_ms, total_ms=0.0)
                except BrowserError as exc:
                    elapsed = (time.monotonic() - attempt_started) * 1000
                    browser_ms += elapsed
                    attempt = Attempt("browser", "browser_error", None,
                                      elapsed, f"{label} failed: {exc}")
                    attempts.append(attempt)
                    recorder.record_attempt(attempt)
        return browser_ms, None
