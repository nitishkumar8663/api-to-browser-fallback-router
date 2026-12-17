"""Routing policy: the explicit, inspectable rules for falling back.

This is the formalisation of the Spark's live-page-checks skill:

- cheap text fetch first, always;
- live browser only when the fetch failed, the page is a robot check /
  sign-in wall / error page, or its text does not settle the question;
- a failed fetch says nothing about the target - it is never reported
  as the target being gone.

The policy is data, not code hidden in the router: the trigger set, the
retry cap and the timeouts are all fields on :class:`RoutingPolicy`,
visible in every run's state record.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .fetch_leg import DEFAULT_BLOCKED_MARKERS, OUTCOME_KINDS, FetchOutcome

#: Fallback triggers, by fetch-outcome kind. A 404, a blocked/bot-check
#: page, a fetch timeout, content missing the expected marker, and an
#: empty body are all "the cheap leg could not read this" - worth a
#: browser. Deliberately NOT in the default set:
#: - ``connection_error``: the host is unreachable; a browser on the same
#:   machine would fail the same way. (Callers may add it.)
#: - ``http_error`` (other 4xx/5xx): a server-side error is not evidence
#:   a browser would do better. (Callers may add it.)
DEFAULT_FALLBACK_TRIGGERS: frozenset[str] = frozenset(
    {"not_found", "blocked", "timeout", "marker_missing", "empty_body"})


@dataclass(frozen=True)
class RoutingPolicy:
    """One router's rules. Immutable so a run's policy is unambiguous."""

    fallback_triggers: frozenset[str] = field(
        default=DEFAULT_FALLBACK_TRIGGERS)
    max_browser_attempts: int = 2
    fetch_timeout_s: float = 10.0
    browser_timeout_s: float = 30.0
    expected_marker: str | None = None
    blocked_markers: tuple[str, ...] = DEFAULT_BLOCKED_MARKERS

    def __post_init__(self) -> None:
        if self.max_browser_attempts < 1:
            raise ValueError("max_browser_attempts must be >= 1")
        if self.fetch_timeout_s <= 0 or self.browser_timeout_s <= 0:
            raise ValueError("timeouts must be positive")
        unknown = set(self.fallback_triggers) - set(OUTCOME_KINDS)
        if unknown:
            raise ValueError(f"unknown fallback trigger(s): {sorted(unknown)}")

    def fallback_reason(self, outcome: FetchOutcome) -> str | None:
        """Why the router should fall back - or None to serve as-is.

        Returns None for a successful fetch (never fall back on success)
        and for failure kinds outside the trigger set (the failure
        stands; no browser is spent on it).
        """
        if outcome.kind == "ok":
            return None
        if outcome.kind in self.fallback_triggers:
            return outcome.kind
        return None

    def to_dict(self) -> dict:
        return {
            "fallback_triggers": sorted(self.fallback_triggers),
            "max_browser_attempts": self.max_browser_attempts,
            "fetch_timeout_s": self.fetch_timeout_s,
            "browser_timeout_s": self.browser_timeout_s,
            "expected_marker": self.expected_marker,
            "blocked_markers": list(self.blocked_markers),
        }
