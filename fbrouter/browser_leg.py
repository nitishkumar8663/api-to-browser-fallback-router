"""The browser leg: a headless browser behind a thin CDP bridge.

The browser leg exists for exactly the pages the cheap leg cannot read:
JS-rendered content, bot-check pages a real browser gets past, and
endpoints that hang the fetch but answer a browser. It starts from the
same goal as the fetch leg (same URL, same expected marker) and returns
its result in the same shape, so the caller cannot tell which leg served
it - the browser leg continues the same goal in the same shape.

Rules, taken from the Computer-Use GUI Agent:

- The bridge launches its *own* headless Chromium with its *own*
  throwaway profile directory. It never connects to a signed-in headed
  browser and never touches live sessions.
- The bridge is transport only: it navigates and evaluates JavaScript
  the Python side hands it. Every decision (what counts as content,
  whether the marker is present) is made here, in Python.
- The browser is launched lazily, on the first fallback fetch, and only
  then. A fetch-leg success never spawns a browser.
"""

from __future__ import annotations

import itertools
import json
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from .errors import BrowserError

#: In-page extraction. Runs in the page, where ``document`` exists.
#: ``responseStatus`` (Chromium navigation timing) gives the browser leg a
#: real HTTP status, so its result carries the same fields as the fetch
#: leg's. Falls back to null where the browser does not report one.
EXTRACT_JS = r"""(() => {
  const nav = performance.getEntriesByType('navigation')[0];
  return {
    url: location.href,
    title: document.title || null,
    text: document.body ? document.body.innerText : '',
    status: (nav && typeof nav.responseStatus === 'number')
      ? nav.responseStatus : null
  };
})()"""


@dataclass(frozen=True)
class BrowserContent:
    """What the browser leg extracted from a page."""

    url: str
    title: str | None
    text: str
    status: int | None
    elapsed_ms: float


class BrowserLeg(ABC):
    """Interface the router drives. Real leg: :class:`CdpBridgeBrowserLeg`."""

    @abstractmethod
    def fetch(self, url: str, timeout_s: float) -> BrowserContent:
        """Navigate to ``url`` and extract its rendered text."""

    @abstractmethod
    def close(self) -> None:
        """Shut the browser down and release its profile."""

    def __enter__(self) -> "BrowserLeg":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def find_chrome() -> str:
    """Locate a Chromium binary, honouring ``FBRO_CHROME_PATH`` first."""
    return (
        os.environ.get("FBRO_CHROME_PATH")
        or shutil.which("chromium-browser")
        or shutil.which("chromium")
        or "/usr/bin/chromium-browser"
    )


def find_puppeteer() -> str:
    """Locate the shared puppeteer-core install, or raise BrowserError.

    Besides FBRO_PUPPETEER_PATH, this looks for the sibling
    team/medium-puppeteer install in the same Spark checkout, resolved
    relative to this file so no absolute home path is baked in.
    """
    spark_root = Path(__file__).resolve().parents[3]
    candidates = [
        os.environ.get("FBRO_PUPPETEER_PATH"),
        str(spark_root / "team" / "medium-puppeteer" / "node_modules"
            / "puppeteer-core"),
    ]
    for candidate in candidates:
        if candidate and Path(candidate, "package.json").exists():
            return candidate
    raise BrowserError(
        "puppeteer-core not found (tried FBRO_PUPPETEER_PATH and the "
        "sibling team/medium-puppeteer install)")


class CdpBridgeBrowserLeg(BrowserLeg):
    """A browser leg backed by the vendored Node CDP bridge.

    Spawns ``node cdp_bridge.js`` and speaks NDJSON over its stdin/stdout:
    one request per line, one reply per line. The bridge owns the
    Puppeteer connection; this class owns every decision.
    """

    def __init__(self, *, bridge_js: str | Path | None = None,
                 chrome_path: str | None = None,
                 user_data_dir: str | Path | None = None,
                 width: int = 1280, height: int = 800):
        self._bridge_js = Path(bridge_js or Path(__file__).with_name(
            "cdp_bridge.js"))
        if not self._bridge_js.exists():
            raise BrowserError(f"CDP bridge not found: {self._bridge_js}")
        self._chrome_path = chrome_path or find_chrome()
        self._own_profile = user_data_dir is None
        self._user_data_dir = Path(user_data_dir or tempfile.mkdtemp(
            prefix="fbrouter-chrome-"))
        self._width = width
        self._height = height
        self._proc: subprocess.Popen | None = None
        self._ids = itertools.count(1)
        self._replies: queue.Queue = queue.Queue()
        self._reader: threading.Thread | None = None
        self._closed = False

    # -- lifecycle ----------------------------------------------------
    def _launch(self) -> None:
        if self._proc is not None:
            return
        try:
            self._proc = subprocess.Popen(
                ["node", str(self._bridge_js)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, bufsize=1,
                env={**os.environ,
                     "FBRO_PUPPETEER_PATH": find_puppeteer()})
        except OSError as exc:
            raise BrowserError(f"could not start node bridge: {exc}") from exc
        self._reader = threading.Thread(target=self._pump, daemon=True)
        self._reader.start()
        result = self._call("launch", {
            "executable_path": self._chrome_path,
            "user_data_dir": str(self._user_data_dir),
            "width": self._width, "height": self._height}, timeout=60)
        if not result.get("ok"):
            self._kill()
            raise BrowserError(
                f"headless Chromium launch failed: "
                f"{result.get('error', 'unknown error')} "
                f"(chrome={self._chrome_path})")

    def _pump(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        for line in self._proc.stdout:
            try:
                self._replies.put(json.loads(line))
            except json.JSONDecodeError:
                continue

    def _call(self, cmd: str, params: dict, timeout: float = 30) -> dict:
        assert self._proc is not None and self._proc.stdin is not None
        req_id = next(self._ids)
        try:
            self._proc.stdin.write(
                json.dumps({"id": req_id, "cmd": cmd, "params": params}) + "\n")
            self._proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise BrowserError(f"bridge stdin closed on {cmd}: {exc}") from exc
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise BrowserError(f"bridge timed out on {cmd} ({timeout}s)")
            try:
                reply = self._replies.get(timeout=remaining)
            except queue.Empty:
                raise BrowserError(f"bridge timed out on {cmd} ({timeout}s)")
            if reply.get("id") == req_id:
                return reply

    def fetch(self, url: str, timeout_s: float) -> BrowserContent:
        """Navigate and extract, launching the browser on first use."""
        self._launch()
        started = time.monotonic()
        result = self._call("goto", {
            "url": url, "timeout": int(timeout_s * 1000)},
            timeout=timeout_s + 15)
        if not result.get("ok"):
            raise BrowserError(
                f"browser navigation failed for {url}: "
                f"{result.get('error', 'unknown error')}")
        extracted = self._call("eval", {"js": EXTRACT_JS, "args": []},
                               timeout=timeout_s + 15)
        if not extracted.get("ok"):
            raise BrowserError(
                f"browser extraction failed for {url}: "
                f"{extracted.get('error', 'unknown error')}")
        data = extracted["result"] or {}
        return BrowserContent(
            url=data.get("url") or url,
            title=data.get("title"),
            text=data.get("text") or "",
            status=data.get("status"),
            elapsed_ms=(time.monotonic() - started) * 1000)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self._proc is not None and self._proc.poll() is None:
                try:
                    self._call("close", {}, timeout=10)
                except Exception:
                    pass
                self._kill()
        finally:
            if self._own_profile:
                shutil.rmtree(self._user_data_dir, ignore_errors=True)

    def _kill(self) -> None:
        if self._proc is None:
            return
        try:
            self._proc.kill()
            self._proc.wait(timeout=10)
        except Exception:
            pass
        for stream in (self._proc.stdin, self._proc.stdout,
                       self._proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except Exception:
                pass
        self._proc = None
