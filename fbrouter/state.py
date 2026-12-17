"""Unified state management: one record per run, one ledger of attempts.

Per-run layout (mirrors the Durable Agent State Machine's checkpoint style, minus the DAG)::

    runs/<run_id>/
        state.json    # run record: policy, result summary, attempts
        ledger.jsonl  # append-only event history (one JSON object/line)

Writes are atomic where they must be: ``state.json`` is written to a
temp file, fsynced, then ``os.replace``d, so a crash mid-write leaves
either the old or the new record intact - never a torn file. Ledger
lines are appended and fsynced per event.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .policy import RoutingPolicy
from .result import Attempt, RouterResult


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _atomic_write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        dir_fd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class RunRecorder:
    """Records one routed run: attempts as they happen, state at the end."""

    def __init__(self, runs_dir: str | Path, run_id: str):
        self.run_id = run_id
        self.run_dir = Path(runs_dir) / run_id
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.state_path = self.run_dir / "state.json"
        self.ledger_path = self.run_dir / "ledger.jsonl"
        self._events: list[dict[str, Any]] = []

    def record_event(self, event: str, **fields: Any) -> None:
        entry = {"ts": _now_iso(), "run_id": self.run_id,
                 "event": event, **fields}
        self._events.append(entry)
        with open(self.ledger_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, sort_keys=True) + "\n")
            fh.flush()
            os.fsync(fh.fileno())

    def record_attempt(self, attempt: Attempt) -> None:
        self.record_event("attempt", **attempt.to_dict())

    def finish(self, *, url: str, policy: RoutingPolicy,
               result: RouterResult) -> dict:
        """Write the final state record and return it."""
        self.record_event(
            "run_finished", url=url, ok=result.ok, leg=result.leg,
            fallback_reason=result.fallback_reason)
        state = {
            "run_id": self.run_id,
            "url": url,
            "finished_at": _now_iso(),
            "policy": policy.to_dict(),
            "result": result.to_dict(include_content=False),
            "events": len(self._events),
        }
        _atomic_write(self.state_path, state)
        return state

    def read_state(self) -> dict:
        with open(self.state_path, encoding="utf-8") as fh:
            return json.load(fh)

    def read_ledger(self) -> list[dict]:
        if not self.ledger_path.exists():
            return []
        with open(self.ledger_path, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]
