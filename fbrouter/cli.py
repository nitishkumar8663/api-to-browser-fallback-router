"""CLI: route one URL through the fallback router and print the result."""

from __future__ import annotations

import argparse
import json
import sys

from .policy import RoutingPolicy
from .router import Router


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="fbrouter",
        description="Route a URL: cheap fetch first, headless browser "
                    "only on a defined fallback trigger.")
    sub = parser.add_subparsers(dest="command", required=True)

    fetch = sub.add_parser("fetch", help="route one URL")
    fetch.add_argument("url")
    fetch.add_argument("--marker", default=None,
                       help="expected content marker; absence triggers fallback")
    fetch.add_argument("--max-browser-attempts", type=int, default=2)
    fetch.add_argument("--fetch-timeout", type=float, default=10.0)
    fetch.add_argument("--browser-timeout", type=float, default=30.0)
    fetch.add_argument("--runs-dir", default="runs")
    fetch.add_argument("--run-id", default=None)

    args = parser.parse_args(argv)
    policy = RoutingPolicy(
        max_browser_attempts=args.max_browser_attempts,
        fetch_timeout_s=args.fetch_timeout,
        browser_timeout_s=args.browser_timeout,
        expected_marker=args.marker)
    result = Router(policy, runs_dir=args.runs_dir).route(
        args.url, run_id=args.run_id)
    print(result.summary())
    print(json.dumps(result.to_dict(include_content=False), indent=2))
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main())
