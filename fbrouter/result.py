"""The unified result shape: identical whichever leg served the request.

The caller cannot tell which leg served a request from the fields: the
same ``RouterResult`` carries the URL, status, title, content, marker
check, timings, fallback reason and per-attempt history for both legs.
The only field that names the leg is ``leg`` itself, for observability.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Attempt:
    """One leg's one try at the URL."""

    leg: str  # "fetch" | "browser"
    kind: str  # fetch-outcome kind, or "browser_error"
    status: int | None
    elapsed_ms: float
    detail: str = ""

    def to_dict(self) -> dict:
        return {
            "leg": self.leg,
            "kind": self.kind,
            "status": self.status,
            "elapsed_ms": round(self.elapsed_ms, 1),
            "detail": self.detail,
        }


@dataclass(frozen=True)
class RouterResult:
    """One routed fetch, in the same shape regardless of leg."""

    url: str
    ok: bool
    leg: str  # "fetch" | "browser" - which leg served it
    status: int | None
    title: str | None
    content: str
    marker_found: bool | None
    fallback_reason: str | None  # None when no fallback happened
    attempts: list[Attempt] = field(default_factory=list)
    fetch_ms: float = 0.0
    browser_ms: float = 0.0
    total_ms: float = 0.0

    @property
    def fell_back(self) -> bool:
        """True when the browser leg was engaged for this URL."""
        return self.fallback_reason is not None

    def summary(self) -> str:
        leg = f"leg={self.leg}"
        status = f"status={self.status}" if self.status is not None else "status=?"
        reason = (f" fallback={self.fallback_reason}"
                  if self.fallback_reason else "")
        return (f"{'OK ' if self.ok else 'FAIL'} {self.url} "
                f"[{leg} {status}{reason} "
                f"attempts={len(self.attempts)} "
                f"{self.total_ms:.0f}ms]")

    def to_dict(self, include_content: bool = True) -> dict:
        data = {
            "url": self.url,
            "ok": self.ok,
            "leg": self.leg,
            "status": self.status,
            "title": self.title,
            "marker_found": self.marker_found,
            "fallback_reason": self.fallback_reason,
            "attempts": [a.to_dict() for a in self.attempts],
            "fetch_ms": round(self.fetch_ms, 1),
            "browser_ms": round(self.browser_ms, 1),
            "total_ms": round(self.total_ms, 1),
        }
        if include_content:
            data["content"] = self.content
        else:
            data["content_excerpt"] = self.content[:2000]
            data["content_chars"] = len(self.content)
        return data
