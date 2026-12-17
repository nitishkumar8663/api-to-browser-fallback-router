"""The cheap leg: a plain HTTP fetch with explicit failure classification.

This is the ``browser.open`` half of the Spark's live-page-checks pattern:
a cheap text fetch first, with the failure named precisely instead of a
bare exception. The router decides on :attr:`FetchOutcome.kind`, never on
an exception type.

Classification rules (in order):

- transport failure while waiting -> ``timeout``
- transport failure otherwise -> ``connection_error``
- HTTP 404 -> ``not_found``
- HTTP 403 / 429, or a bot-check marker in the body -> ``blocked``
- HTTP 200 with an empty/whitespace-only body -> ``empty_body``
- HTTP 200 with an expected marker configured but absent -> ``marker_missing``
- any other non-200 status -> ``http_error``
- otherwise -> ``ok``

A failed fetch says nothing about the target (live-page-checks rule): it
is a statement about the fetch, and only the routing policy decides
whether it is worth spending a browser on.
"""

from __future__ import annotations

import re
import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

#: Body phrases that mark a page as a bot-check / access wall rather than
#: the content asked for. Matched case-insensitively against the body.
#: Deliberately phrases, not single words: a lone "blocked" appears in
#: legitimate pages ("ad-blocked content", "blocked drains").
DEFAULT_BLOCKED_MARKERS: tuple[str, ...] = (
    "verify you are human",
    "are you a robot",
    "captcha",
    "access denied",
    "robot check",
    "please verify",
    "unusual traffic",
    "checking your browser",
    "attention required",
    "enable javascript",
)

#: Every kind :func:`classify` can return.
OUTCOME_KINDS: frozenset[str] = frozenset(
    {
        "ok",
        "not_found",
        "blocked",
        "timeout",
        "connection_error",
        "empty_body",
        "marker_missing",
        "http_error",
    }
)

MAX_BODY_BYTES = 2_000_000
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")


def extract_title(html: str) -> str | None:
    """Best-effort ``<title>`` extraction from raw HTML, or None."""
    match = _TITLE_RE.search(html or "")
    if not match:
        return None
    title = _TAG_RE.sub("", match.group(1)).strip()
    return title or None


def _contains_marker(body: str, markers: tuple[str, ...]) -> str | None:
    lowered = body.lower()
    for marker in markers:
        if marker.lower() in lowered:
            return marker
    return None


@dataclass(frozen=True)
class FetchOutcome:
    """The classified result of one cheap-leg fetch."""

    url: str
    kind: str
    status: int | None
    body: str
    elapsed_ms: float
    title: str | None = None
    marker_found: bool | None = None
    note: str = ""

    @property
    def ok(self) -> bool:
        return self.kind == "ok"


def classify(
    *,
    url: str,
    status: int | None,
    body: str,
    elapsed_ms: float,
    expected_marker: str | None = None,
    blocked_markers: tuple[str, ...] = DEFAULT_BLOCKED_MARKERS,
) -> FetchOutcome:
    """Classify a completed fetch (status + body) without doing I/O.

    ``status=None`` means the transport never produced an HTTP status;
    callers use :func:`fetch_url` for that path. This pure function is
    what the router and the browser leg both reuse, so both legs judge
    content by the same rules.
    """
    body = body or ""
    marker_found: bool | None = None
    if expected_marker is not None:
        marker_found = expected_marker in body
    if status == 404:
        return FetchOutcome(url, "not_found", status, body, elapsed_ms,
                            extract_title(body), marker_found,
                            "HTTP 404")
    if status in (403, 429):
        return FetchOutcome(url, "blocked", status, body, elapsed_ms,
                            extract_title(body), marker_found,
                            f"HTTP {status} (access wall)")
    hit = _contains_marker(body, blocked_markers)
    if hit is not None:
        return FetchOutcome(url, "blocked", status, body, elapsed_ms,
                            extract_title(body), marker_found,
                            f"bot-check marker in body: {hit!r}")
    if status is not None and status != 200:
        return FetchOutcome(url, "http_error", status, body, elapsed_ms,
                            extract_title(body), marker_found,
                            f"HTTP {status}")
    if not body.strip():
        return FetchOutcome(url, "empty_body", status, body, elapsed_ms,
                            extract_title(body), marker_found,
                            "HTTP 200 with an empty body")
    if expected_marker is not None and not marker_found:
        return FetchOutcome(url, "marker_missing", status, body, elapsed_ms,
                            extract_title(body), marker_found,
                            f"expected marker {expected_marker!r} absent")
    return FetchOutcome(url, "ok", status, body, elapsed_ms,
                        extract_title(body), marker_found, "served by fetch")


def fetch_url(
    url: str,
    *,
    timeout_s: float = 10.0,
    expected_marker: str | None = None,
    blocked_markers: tuple[str, ...] = DEFAULT_BLOCKED_MARKERS,
    user_agent: str = "fbrouter/0.1 (cheap fetch leg; +local)",
) -> FetchOutcome:
    """Fetch ``url`` once with ``urllib`` and classify the result.

    Never raises for HTTP or transport failures: those are outcomes,
    not exceptions. Only a malformed URL (``ValueError`` from urllib)
    propagates, since there is nothing to classify.
    """
    started = time.monotonic()
    request = urllib.request.Request(
        url, headers={"User-Agent": user_agent, "Accept": "text/html,*/*"})
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as resp:
            raw = resp.read(MAX_BODY_BYTES + 1)
            status = resp.status
    except urllib.error.HTTPError as exc:
        raw = exc.read(MAX_BODY_BYTES + 1) if exc.fp is not None else b""
        status = exc.code
    except (TimeoutError, socket.timeout) as exc:
        elapsed = (time.monotonic() - started) * 1000
        return FetchOutcome(url, "timeout", None, "", elapsed, None, None,
                            f"fetch timed out after {timeout_s}s: {exc}")
    except urllib.error.URLError as exc:
        elapsed = (time.monotonic() - started) * 1000
        reason = exc.reason
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return FetchOutcome(url, "timeout", None, "", elapsed, None,
                                None,
                                f"fetch timed out after {timeout_s}s: {reason}")
        return FetchOutcome(url, "connection_error", None, "", elapsed,
                            None, None, f"connection failed: {reason}")
    except (OSError, socket.error) as exc:
        elapsed = (time.monotonic() - started) * 1000
        return FetchOutcome(url, "connection_error", None, "", elapsed,
                            None, None, f"connection failed: {exc}")
    elapsed = (time.monotonic() - started) * 1000
    if len(raw) > MAX_BODY_BYTES:
        raw = raw[:MAX_BODY_BYTES]
    body = raw.decode("utf-8", errors="replace")
    return classify(url=url, status=status, body=body, elapsed_ms=elapsed,
                    expected_marker=expected_marker,
                    blocked_markers=blocked_markers)
