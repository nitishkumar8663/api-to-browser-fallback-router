"""Fake browser leg for unit tests: serves canned content per URL.

``pages`` maps a URL to one of:

- a string: the rendered text the browser would extract (status 200);
- a ``BrowserError``: the fetch raises it (simulates a browser failure);
- a list: consumed one entry per browser attempt, so a test can model
  "fails once, then serves" or "fails up to the retry cap".

Unknown URLs return a 404-style page (no marker), like a real browser
landing on a missing page.
"""

from __future__ import annotations

from fbrouter.browser_leg import BrowserContent, BrowserLeg
from fbrouter.errors import BrowserError


class FakeBrowserLeg(BrowserLeg):
    def __init__(self, pages: dict | None = None):
        self.pages = dict(pages or {})
        self.calls: list[str] = []
        self.closed = False
        self.launched = False

    def fetch(self, url: str, timeout_s: float) -> BrowserContent:
        self.launched = True
        self.calls.append(url)
        entry = self.pages.get(url, "missing")
        if isinstance(entry, list):
            entry = entry.pop(0) if entry else "missing"
        if isinstance(entry, Exception):
            raise entry
        if entry == "missing":
            return BrowserContent(url=url, title="Not Found",
                                  text="Not Found", status=404,
                                  elapsed_ms=5.0)
        return BrowserContent(url=url, title="Fake page", text=entry,
                              status=200, elapsed_ms=5.0)

    def close(self) -> None:
        self.closed = True


class ExplodingBrowserLeg(BrowserLeg):
    """A browser leg that fails at construction time (factory-level)."""

    def fetch(self, url: str, timeout_s: float) -> BrowserContent:  # pragma: no cover
        raise BrowserError("never launched")

    def close(self) -> None:
        pass
