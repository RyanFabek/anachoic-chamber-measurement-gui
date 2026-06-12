"""
dev_replayer.py — DEV SCAFFOLDING ONLY. NOT part of the product.

There is no executor/ yet. This replayer quacks like one — it exposes the
contract surface the UI codes against (``event_emitted(dict)`` plus the
pause/abort/resume threading.Events) and replays
``contracts/examples/events.sample.jsonl`` on a timer so the docks,
transport bar and pause dialog can be exercised end to end.

Delete or ignore once the executor agent delivers the real RunEngine.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from ui.schemas import EXAMPLES_DIR

DEFAULT_SAMPLE = EXAMPLES_DIR / "events.sample.jsonl"


class DevEventReplayer(QObject):
    """Quacks like ExecutorLike for development without an executor."""

    event_emitted = pyqtSignal(dict)
    finished = pyqtSignal()

    def __init__(self, jsonl_path: Path | None = None,
                 interval_ms: int = 400,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.pause_event = threading.Event()
        self.abort_event = threading.Event()
        self.resume_event = threading.Event()
        self._events = [
            json.loads(line)
            for line in Path(jsonl_path or DEFAULT_SAMPLE)
            .read_text().strip().splitlines() if line.strip()
        ]
        self._index = 0
        self._timer = QTimer(self)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self._tick)

    # -- ExecutorLike duck-typing ------------------------------------------

    def run(self, sequence: dict, bench_profile: dict, *,
            queue_item_id: str | None = None,
            operator_note: str = "") -> str:
        """Pretend to start a run: replays the sample stream."""
        self.start()
        return "run_00000000_000000_dev0"

    # -- replay control ----------------------------------------------------

    def start(self) -> None:
        self._index = 0
        for ev in (self.pause_event, self.abort_event, self.resume_event):
            ev.clear()
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def _tick(self) -> None:
        if self._index >= len(self._events):
            self._timer.stop()
            self.finished.emit()
            return
        self.event_emitted.emit(self._events[self._index])
        self._index += 1
