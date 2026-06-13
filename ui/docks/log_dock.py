"""
log_dock.py — scrolling monospace log fed by the event router
(``log`` events, plus highlighted ``error`` / ``point_discarded`` /
invalid-event lines) and UI-side messages (QueueRunner etc.).
"""

from __future__ import annotations

from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import QDockWidget, QPlainTextEdit, QWidget

_MAX_LINES = 5000


class LogDock(QDockWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Log", parent)
        self.setObjectName("log_dock")
        self._view = QPlainTextEdit()
        # ui.theme QSS targets QPlainTextEdit#log_view (monospace, darker bg)
        self._view.setObjectName("log_view")
        self._view.setReadOnly(True)
        self._view.setMaximumBlockCount(_MAX_LINES)
        font = QFont("monospace")
        font.setStyleHint(QFont.StyleHint.Monospace)
        self._view.setFont(font)
        self.setWidget(self._view)

    # ------------------------------------------------------------------

    def attach_router(self, router) -> None:
        router.log.connect(self._on_log_event)
        router.error.connect(self._on_error_event)
        router.point_discarded.connect(self._on_point_discarded)
        router.invalid_event.connect(self._on_invalid_event)
        router.seq_gap.connect(self._on_seq_gap)

    def append_line(self, text: str) -> None:
        self._view.appendPlainText(text)

    # ------------------------------------------------------------------

    def _on_log_event(self, event: dict) -> None:
        payload = event.get("payload", {})
        message = payload.get("message") or payload.get("text") or str(payload)
        self.append_line(f"{event.get('ts', '')}  {message}")

    def _on_error_event(self, event: dict) -> None:
        payload = event.get("payload", {})
        fatal = " FATAL" if payload.get("fatal") else ""
        self.append_line(
            f"{event.get('ts', '')}  ERROR{fatal} "
            f"[{payload.get('error_class', '?')}] {payload.get('message', '')}"
            + (f" (block {payload['block_id']})"
               if payload.get("block_id") else ""))

    def _on_point_discarded(self, event: dict) -> None:
        payload = event.get("payload", {})
        self.append_line(
            f"{event.get('ts', '')}  point discarded "
            f"(block {payload.get('block_id', '?')}, "
            f"step {payload.get('step_index', '?')}) — will be retaken; "
            f"never written to data.csv")

    def _on_invalid_event(self, event: dict, reason: str) -> None:
        self.append_line(f"!! INVALID EVENT dropped: {reason} :: {event}")

    def _on_seq_gap(self, expected: int, got: int) -> None:
        self.append_line(
            f"!! event seq gap: expected {expected}, got {got} "
            f"(events may have been lost)")
