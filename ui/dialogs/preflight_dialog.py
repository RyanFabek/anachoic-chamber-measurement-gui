"""
preflight_dialog.py — go/no-go checklist between ``preflight`` and
``ready``.

Each ``preflight_check`` event updates a row (pass/fail/skipped). When
the executor reaches ``ready`` the Start button enables. On failures the
dialog offers Abort — and Override ONLY when every instrument in the
profile is mocked (executor_events.md: overrides are mock-only and are
recorded in ``preflight.overrides``); each override is emitted for the log.
"""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QPushButton,
                             QTableWidget, QTableWidgetItem, QVBoxLayout,
                             QWidget)

from ui import theme

_RESULT_COLOR = {
    "pass": theme.OK,
    "fail": theme.DANGER,
    "skipped": theme.TEXT_MUTED,
    "overridden": theme.WARN,
}


class PreflightDialog(QDialog):
    start_requested = pyqtSignal()
    abort_requested = pyqtSignal()
    #: list of failed check_ids the operator overrode (mock-only; logged)
    override_logged = pyqtSignal(list)

    def __init__(self, all_mock: bool = False,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Pre-flight checklist")
        self._all_mock = bool(all_mock)
        self._results: dict[str, str] = {}  # check_id -> result

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<b>Pre-flight checks</b>"))
        self._table = QTableWidget(0, 3)
        self._table.setHorizontalHeaderLabels(["check", "result", "detail"])
        self._table.horizontalHeader().setStretchLastSection(True)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self._table)

        self._status = QLabel("running checks…")
        layout.addWidget(self._status)

        buttons = QHBoxLayout()
        self._start_btn = QPushButton("Start")
        self._start_btn.setEnabled(False)
        self._start_btn.clicked.connect(self._on_start)
        self._override_btn = QPushButton("Override (mock only)")
        self._override_btn.setEnabled(False)
        self._override_btn.clicked.connect(self._on_override)
        self._abort_btn = QPushButton("Abort")
        self._abort_btn.clicked.connect(self._on_abort)
        buttons.addWidget(self._start_btn)
        buttons.addWidget(self._override_btn)
        buttons.addWidget(self._abort_btn)
        layout.addLayout(buttons)

    # ------------------------------------------------------------------
    # Feed from the event router
    # ------------------------------------------------------------------

    def attach_router(self, router) -> None:
        router.preflight_check.connect(self._on_preflight_event)
        router.state_changed.connect(self._on_state_changed)
        router.trigger_capture.connect(self._on_trigger_capture)

    def _on_preflight_event(self, event: dict) -> None:
        payload = event.get("payload", {})
        self.update_check(payload.get("check_id", "?"),
                          payload.get("result", "?"),
                          payload.get("detail", ""))

    def _on_trigger_capture(self, event: dict) -> None:
        """v1.1: the trigger.count check runs a short test arc and emits a
        trigger_capture event with context "preflight" — show it in the
        checks display. (context "run" events belong to the run log.)"""
        payload = event.get("payload", {})
        if payload.get("context") == "preflight":
            self.show_trigger_capture(payload)

    def _on_state_changed(self, event: dict) -> None:
        if event.get("payload", {}).get("to") == "ready":
            self.set_ready()

    # ------------------------------------------------------------------

    def update_check(self, check_id: str, result: str,
                     detail: str = "") -> None:
        self._results[check_id] = result
        row = self._find_row(check_id)
        if row is None:
            row = self._table.rowCount()
            self._table.insertRow(row)
            self._table.setItem(row, 0, QTableWidgetItem(check_id))
        result_item = QTableWidgetItem(result)
        color = _RESULT_COLOR.get(result)
        if color:
            from PyQt6.QtGui import QBrush, QColor
            result_item.setForeground(QBrush(QColor(color)))
        self._table.setItem(row, 1, result_item)
        self._table.setItem(row, 2, QTableWidgetItem(detail))
        self._update_buttons()

    def set_ready(self) -> None:
        """Executor reached ``ready`` — all checks passed."""
        self._status.setText("all checks passed — ready to start")
        self._start_btn.setEnabled(True)
        self._override_btn.setEnabled(False)

    def failed_checks(self) -> list[str]:
        return [c for c, r in self._results.items() if r == "fail"]

    def show_trigger_capture(self, payload: dict) -> None:
        """Render the trigger.count test-arc result (executor_events.md:
        a short arc of ≤3 increments with triggers enabled). Updates the
        trigger.count row's detail when present, else the status line;
        the pass/fail verdict still comes from the preflight_check event."""
        text = (f"test arc {payload.get('axis', '?')}: "
                f"{payload.get('received', '?')}"
                f"/{payload.get('expected', '?')} pulses")
        row = self._find_row("trigger.count")
        if row is not None:
            self._table.setItem(row, 2, QTableWidgetItem(text))
        else:
            self._status.setText(f"trigger.count {text}")

    # ------------------------------------------------------------------

    def _find_row(self, check_id: str) -> int | None:
        for row in range(self._table.rowCount()):
            item = self._table.item(row, 0)
            if item is not None and item.text() == check_id:
                return row
        return None

    def _update_buttons(self) -> None:
        failed = self.failed_checks()
        if failed:
            names = ", ".join(failed)
            self._status.setText(f"FAILED: {names}")
            self._status.setStyleSheet(
                f"color: {theme.DANGER}; font-weight: bold;")
            self._start_btn.setEnabled(False)
            # Override only exists for all-mock profiles; with real
            # hardware Abort is the only option.
            self._override_btn.setEnabled(self._all_mock)
        else:
            self._status.setStyleSheet("")
            self._status.setText("running checks…")

    def _on_start(self) -> None:
        self.start_requested.emit()
        self.accept()

    def _on_override(self) -> None:
        failed = self.failed_checks()
        self.override_logged.emit(failed)  # recorded in the log dock
        self._status.setText(
            f"OVERRIDDEN (mock-only): {', '.join(failed)}")
        self._start_btn.setEnabled(True)

    def _on_abort(self) -> None:
        self.abort_requested.emit()
        self.reject()
