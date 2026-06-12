"""
pause_dialog.py — shown when the executor enters ``paused``.

Reads ``resume_cursor`` from the current run.json (run_record.schema.json,
read AT REST — permitted coupling) and presents:

  * the safe-state checklist — RF off verified, axes stopped, in-flight
    point discarded (C-09: pause is a recoverable abort);
  * the resume plan — ping, RF re-enable, move to step_target, retake;
  * Resume run / Abort run / Keep paused.

Resume sets ``executor.resume_event``; Abort sets ``executor.abort_event``
(the only executor methods the UI may touch are the three Events).
"""

from __future__ import annotations

from PyQt6.QtWidgets import (QDialog, QDialogButtonBox, QLabel, QPushButton,
                             QVBoxLayout, QWidget)

from ui import theme
from ui.units import format_deg

_OK = "✓"
_BAD = "✗"


class PauseDialog(QDialog):
    def __init__(self, run_record: dict, executor=None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Run paused — safe hold")
        self.setModal(True)
        self._executor = executor

        cursor = run_record.get("resume_cursor") or {}
        layout = QVBoxLayout(self)

        layout.addWidget(QLabel(
            f"<b>Run {run_record.get('run_id', '?')} is paused.</b>"))

        # ---- safe-state checklist -----------------------------------------
        rf_states = cursor.get("rf_state_on_pause", {})
        rf_safe = bool(rf_states) and all(
            s == "off_verified" for s in rf_states.values())
        rf_detail = ", ".join(f"{role}: {state}"
                              for role, state in rf_states.items()) or "unknown"
        axes_stopped = cursor.get("held_position_deg") is not None or \
            bool(cursor)  # a persisted cursor implies safe hold was reached
        held = format_deg(cursor.get("held_position_deg"))
        discarded = bool(cursor.get("discarded_point"))

        checklist = QLabel(
            "<b>Safe state</b><br>"
            f"{_OK if rf_safe else _BAD} RF off verified ({rf_detail})<br>"
            f"{_OK if axes_stopped else _BAD} Axes stopped "
            f"(held at {held})<br>"
            f"{_OK} In-flight point "
            f"{'discarded — will be retaken' if discarded else 'none in flight'}"
            "<br>")
        checklist.setWordWrap(True)
        layout.addWidget(checklist)
        if not rf_safe:
            alarm = QLabel("⚠ RF state is NOT off_verified — treat the "
                           "source as possibly still radiating.")
            alarm.setStyleSheet(
                f"color: {theme.DANGER}; font-weight: bold; "
                f"background: {theme.DANGER_TINT}; "
                "padding: 4px 6px; border-radius: 4px;")
            alarm.setWordWrap(True)
            layout.addWidget(alarm)

        # ---- resume plan ----------------------------------------------------
        target = cursor.get("step_target") or {}
        plan_move = (f"move {target.get('axis', '?')} to "
                     f"{format_deg(target.get('position_deg'))}"
                     if target else "no interrupted move to re-command")
        plan = QLabel(
            "<b>Resume plan</b><br>"
            "1. Mini pre-flight: ping all instruments<br>"
            "2. Re-enable RF (verified by read-back)<br>"
            f"3. {plan_move}<br>"
            f"4. {'Retake the discarded point' if discarded else 'Continue with the next point'}")
        plan.setWordWrap(True)
        layout.addWidget(plan)

        # ---- buttons --------------------------------------------------------
        buttons = QDialogButtonBox()
        self._resume_btn = QPushButton("Resume run")
        self._abort_btn = QPushButton("Abort run")
        self._keep_btn = QPushButton("Keep paused")
        buttons.addButton(self._resume_btn,
                          QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(self._abort_btn,
                          QDialogButtonBox.ButtonRole.DestructiveRole)
        buttons.addButton(self._keep_btn,
                          QDialogButtonBox.ButtonRole.RejectRole)
        self._resume_btn.clicked.connect(self._on_resume)
        self._abort_btn.clicked.connect(self._on_abort)
        self._keep_btn.clicked.connect(self.reject)  # run stays paused
        if executor is None:
            self._resume_btn.setEnabled(False)
            self._abort_btn.setEnabled(False)
        layout.addWidget(buttons)

    # ------------------------------------------------------------------

    def _on_resume(self) -> None:
        if self._executor is not None:
            self._executor.resume_event.set()
        self.accept()

    def _on_abort(self) -> None:
        if self._executor is not None:
            self._executor.abort_event.set()
        self.accept()
