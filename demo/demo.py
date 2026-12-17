"""Demo: prove the router against the local test server.

Runs six URLs through one Router (fetch timeout 1s, expected marker
``PRICE: £42.00``, max 2 browser attempts) and writes the evidence:

- ``demo/evidence.txt`` - human-readable transcript of the run
- ``demo/results.json`` - the unified result dicts, one per URL

Expected, observed behaviour:

- ``/ok``        served by the fetch leg; no browser spawned.
- ``/challenge`` fetch sees the bot-check page -> fallback -> browser
                 renders the JS, marker found, served by browser.
- ``/slow``      fetch times out (1s) -> fallback -> browser waits out
                 the 3s delay, served by browser.
- ``/gone``      404 -> fallback -> browser also 404s -> honest FAIL
                 after the retry cap, reason recorded.
- ``/blocked``   bot-check body -> fallback -> browser hits the same
                 wall -> honest FAIL after the retry cap.
- ``/empty``     empty body -> fallback -> browser gets an empty page
                 -> honest FAIL after the retry cap.

No external site is touched; everything is served from localhost.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

# NOTE: import local_server directly, not as demo.local_server - when
# this file runs as `python demo/demo.py`, its own directory is on
# sys.path and `demo.py` shadows a `demo` package.
from local_server import MARKER, LocalTestServer  # noqa: E402
from fbrouter import Router, RoutingPolicy  # noqa: E402

HERE = Path(__file__).resolve().parent

CASES = [
    ("/ok", "normal page - fetch leg should serve it"),
    ("/challenge", "JS bot-check page - fetch sees the wall, browser renders it"),
    ("/slow", "3s-delay page - fetch times out at 1s, browser waits"),
    ("/gone", "404 - fallback engages, browser cannot conjure the page"),
    ("/blocked", "static bot-check - browser hits the same wall"),
    ("/empty", "empty body - fallback engages, browser gets nothing"),
]


def main() -> int:
    lines: list[str] = []
    lines.append("API-to-Browser Fallback Router: demo evidence")
    lines.append("Local test server only; no external site touched.")
    lines.append(f"Policy: fetch_timeout=1.0s, browser_timeout=30s, "
                 f"max_browser_attempts=2, marker={MARKER!r}")
    lines.append("")

    results: dict[str, dict] = {}
    with LocalTestServer() as server:
        lines.append(f"Test server: http://127.0.0.1:{server.port}")
        lines.append("")
        policy = RoutingPolicy(
            fetch_timeout_s=1.0, browser_timeout_s=30.0,
            max_browser_attempts=2, expected_marker=MARKER)
        router = Router(policy, runs_dir=HERE / "runs")
        for path, why in CASES:
            url = server.url(path)
            result = router.route(url, run_id=f"demo{path[1:]}")
            results[path] = result.to_dict(include_content=False)
            lines.append(f"== {path} - {why}")
            lines.append(f"   {result.summary()}")
            for attempt in result.attempts:
                lines.append(
                    f"   attempt: leg={attempt.leg} kind={attempt.kind} "
                    f"status={attempt.status} {attempt.elapsed_ms:.0f}ms "
                    f" -  {attempt.detail}")
            lines.append(
                f"   content: {len(result.content)} chars, "
                f"marker_found={result.marker_found}, "
                f"title={result.title!r}")
            lines.append("")

    served_fetch = [p for p, r in results.items() if r["leg"] == "fetch"]
    served_browser = [p for p, r in results.items()
                      if r["leg"] == "browser" and r["ok"]]
    failed = [p for p, r in results.items() if not r["ok"]]
    lines.append("Summary")
    lines.append(f"  served by fetch leg:   {served_fetch}")
    lines.append(f"  rescued by browser leg: {served_browser}")
    lines.append(f"  honest failures (cap reached, reason recorded): {failed}")
    lines.append("")
    lines.append("Result shape is identical across legs: url, ok, leg, "
                 "status, title, content, marker_found, fallback_reason, "
                 "attempts, fetch_ms, browser_ms, total_ms.")
    transcript = "\n".join(lines) + "\n"
    (HERE / "evidence.txt").write_text(transcript, encoding="utf-8")
    (HERE / "results.json").write_text(
        json.dumps(results, indent=2), encoding="utf-8")
    print(transcript)
    # Exit 0 even though /gone, /blocked and /empty fail: those failures
    # are the expected demo cases (fallback engaged, cap reached, reason
    # recorded), not a demo error.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
