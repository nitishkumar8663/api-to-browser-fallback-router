"""Local test server for the demo and tests: every page the router must
handle, served from the Spark itself. No external site is ever touched.

Routes (all on 127.0.0.1, ephemeral port):

- ``/ok``        200, plain HTML containing the expected marker.
- ``/challenge`` 200, a bot-check page whose real content is built by
                 JavaScript after load: the raw HTML contains the
                 challenge text ("verify you are human") and the price
                 split across JS string parts, so the contiguous marker
                 ``PRICE: £42.00`` is absent from the raw bytes but
                 present in the rendered DOM. This is the honest model
                 of a JS-challenge page: the fetch leg cannot read it,
                 a real browser can.
- ``/slow``      Sleeps 3s, then 200 with the marker. The fetch leg
                 (1s timeout in the demo) times out; the browser waits.
- ``/gone``      404. Nothing can conjure the page: the browser leg
                 fails too, and the run must fail honestly.
- ``/blocked``   200 with a static bot-check body. The browser gets the
                 same wall, so the fallback fails too - honestly.
- ``/empty``     200 with an empty body.
- ``/teapot``    418, for the ``http_error`` classification (tests only).
"""

from __future__ import annotations

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MARKER = "PRICE: £42.00"

OK_BODY = f"""<!doctype html><html><head><title>Test Shop - Widget</title></head>
<body><h1>Widget</h1><p>{MARKER} - in stock. Free delivery.</p></body></html>"""

# The price is assembled by JS from parts, so the contiguous marker never
# appears in the raw HTML the fetch leg reads.
CHALLENGE_BODY = """<!doctype html><html><head><title>Checking your browser</title></head>
<body><div id="main"><h1>Please verify you are human</h1>
<p>Complete the captcha below to continue.</p></div>
<script>
setTimeout(function () {
  document.getElementById('main').innerHTML =
    '<h1>Widget</h1><p>' + 'PRICE' + ': £' + '42.00'
    + ' - in stock. Free delivery.</p>';
}, 300);
</script></body></html>"""

BLOCKED_BODY = """<!doctype html><html><head><title>Access denied</title></head>
<body><h1>Please verify you are human</h1>
<p>Complete the captcha below to continue. Unusual traffic detected.</p>
</body></html>"""

SLOW_BODY = f"""<!doctype html><html><head><title>Slow Shop - Widget</title></head>
<body><h1>Widget</h1><p>{MARKER} - in stock. Free delivery.</p></body></html>"""


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, status: int, body: str,
              content_type: str = "text/html; charset=utf-8") -> None:
        raw = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError):
                pass  # client went away (e.g. fetch leg timed out); nothing to do

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler naming
        if self.path == "/ok":
            self._send(200, OK_BODY)
        elif self.path == "/challenge":
            self._send(200, CHALLENGE_BODY)
        elif self.path == "/slow":
            time.sleep(3.0)
            self._send(200, SLOW_BODY)
        elif self.path == "/gone":
            self._send(404, "<html><body><h1>Not Found</h1>"
                            "<p>The page you asked for does not exist.</p>"
                            "</body></html>")
        elif self.path == "/blocked":
            self._send(403, BLOCKED_BODY)
        elif self.path == "/empty":
            self._send(200, "")
        elif self.path == "/teapot":
            self._send(418, "I'm a teapot")
        elif self.path == "/":
            links = "".join(
                f'<li><a href="{p}">{p}</a></li>' for p in
                ("/ok", "/challenge", "/slow", "/gone", "/blocked",
                 "/empty", "/teapot"))
            self._send(200, f"<html><body><h1>fbrouter test server</h1>"
                            f"<ul>{links}</ul></body></html>")
        else:
            self._send(404, "<html><body><h1>Not Found</h1></body></html>")

    def log_message(self, *args) -> None:  # keep the demo transcript clean
        pass


class LocalTestServer:
    """A test server on an ephemeral localhost port (context manager)."""

    def __init__(self) -> None:
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever,
                                        daemon=True)
        self.port = self._httpd.server_address[1]

    def __enter__(self) -> "LocalTestServer":
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()

    def url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"
