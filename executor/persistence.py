"""Run artifact persistence (C-03).

- run.json     atomic: temp file in the run dir + os.replace().
- events.jsonl append-only, flushed after every line; each line is the
  exact dict carried by the engine's event signal (event.schema.json).
- data.csv     append-only canonical rows, header written once.
"""

from __future__ import annotations

import csv
import json
import os
import random
import string
import tempfile
from datetime import datetime, timezone
from pathlib import Path

#: Frozen canonical column order — contracts/README.md "Canonical data row".
CANONICAL_COLUMNS = [
    "timestamp", "az_deg", "el_deg", "freq_hz", "source_power_dbm",
    "channel", "value", "unit", "noise_flag", "overdriven",
    "instrument", "block_id", "step_index",
]


def utc_now_iso() -> str:
    """RFC 3339 / JSON-schema date-time, UTC, millisecond resolution."""
    return (datetime.now(timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"))


def new_run_id(now: datetime | None = None) -> str:
    """run_<YYYYMMDD>_<HHMMSS>_<4-char suffix> per run_record.schema.json."""
    now = now or datetime.now(timezone.utc)
    suffix = "".join(random.choices(string.ascii_lowercase + string.digits, k=4))
    return f"run_{now.strftime('%Y%m%d')}_{now.strftime('%H%M%S')}_{suffix}"


def write_json_atomic(path: Path, obj: dict) -> None:
    """Temp file + os.replace — a crash never leaves a half-written file."""
    path = Path(path)
    fd, tmp_name = tempfile.mkstemp(prefix=".atomic_", suffix=".swap",
                                    dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


class EventLog:
    """events.jsonl writer + signal mirror. Single-thread (worker) use only."""

    def __init__(self, path: Path, mirror=None) -> None:
        self._path = Path(path)
        self._mirror = mirror
        self._fh = open(self._path, "a", encoding="utf-8")
        self._seq = 0

    def emit(self, event_type: str, payload: dict) -> dict:
        event = {
            "seq": self._seq,
            "ts": utc_now_iso(),
            "type": event_type,
            "payload": payload,
        }
        self._seq += 1
        self._fh.write(json.dumps(event) + "\n")
        self._fh.flush()
        if self._mirror is not None:
            try:
                self._mirror(event)
            except Exception:  # noqa: BLE001 — a bad consumer never kills the run
                pass
        return event

    def close(self) -> None:
        try:
            self._fh.close()
        except Exception:  # noqa: BLE001
            pass


class DataWriter:
    """data.csv writer: canonical header once, append + flush per row."""

    def __init__(self, path: Path, columns: list[str] | None = None) -> None:
        self._path = Path(path)
        self.columns = list(columns or CANONICAL_COLUMNS)
        self._fh = None
        self._writer = None
        self.count = 0

    def start(self) -> None:
        """Create the file and write the header (idempotent)."""
        if self._fh is not None:
            return
        self._fh = open(self._path, "a", newline="", encoding="utf-8")
        self._writer = csv.DictWriter(self._fh, fieldnames=self.columns)
        if self._fh.tell() == 0:
            self._writer.writeheader()
            self._fh.flush()

    def append(self, row: dict) -> None:
        if self._fh is None:
            self.start()
        out = {k: ("" if row.get(k) is None else row.get(k)) for k in self.columns}
        self._writer.writerow(out)
        self._fh.flush()
        self.count += 1

    def close(self) -> None:
        if self._fh is not None:
            try:
                self._fh.close()
            except Exception:  # noqa: BLE001
                pass
            self._fh = None
            self._writer = None
