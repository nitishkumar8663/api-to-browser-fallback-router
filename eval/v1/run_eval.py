"""Thin wrapper kept for the old command line; calls score.py."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import score  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(score.main())
