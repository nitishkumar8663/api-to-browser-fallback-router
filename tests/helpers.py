"""Shared test helpers: the local test server and a closed port."""

from __future__ import annotations

import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "demo"))

from local_server import MARKER, LocalTestServer  # noqa: E402

__all__ = ["MARKER", "LocalTestServer", "closed_port_url"]


def closed_port_url() -> str:
    """A localhost URL nothing listens on (deterministic refusal)."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return f"http://127.0.0.1:{port}/"
