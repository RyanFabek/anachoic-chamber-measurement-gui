"""
queue_dock.py — UI for the QueueRunner: item list with drag-reorder,
policy controls, enqueue/remove, start/stop.

All persistence and run-feeding logic lives in ``ui.queue_runner`` (the
QueueRunner owns queue.json); this dock is a thin view over it.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox,
                             QDockWidget, QDoubleSpinBox, QHBoxLayout,
                             QLabel, QListWidget, QListWidgetItem,
                             QPushButton, QVBoxLayout, QWidget)

from ui import theme
from ui.queue_runner import QueueRunner

_STATUS_GLYPH = {
    "queued": "○", "running": "▶", "paused": "⏸",
    "done": "✓", "failed": "✗", "skipped": "↷",
}


class QueueDock(QDockWidget):
    #: operator pressed "Enqueue current" — main window supplies the
    #: current (sequence, profile) and calls runner.enqueue
    enqueue_requested = pyqtSignal()

    def __init__(self, runner: QueueRunner,
                 parent: QWidget | None = None) -> None:
        super().__init__("Queue", parent)
        self.setObjectName("queue_dock")
        self._runner = runner

        body = QWidget()
        outer = QVBoxLayout(body)

        # ---- item list (internal drag-drop = reorder) ---------------------
        self._list = QListWidget()
        self._list.setDragDropMode(
            QAbstractItemView.DragDropMode.InternalMove)
        self._list.model().rowsMoved.connect(self._on_rows_moved)
        outer.addWidget(self._list)

        # ---- policy controls ----------------------------------------------
        policy_row = QHBoxLayout()
        policy_row.addWidget(QLabel("On failure:"))
        self._on_failure = QComboBox()
        self._on_failure.addItems(["halt", "skip"])
        self._on_failure.currentTextChanged.connect(
            lambda v: self._runner.set_policy(on_failure=v))
        policy_row.addWidget(self._on_failure)
        self._park = QCheckBox("Park between runs at")
        self._park.toggled.connect(
            lambda v: self._runner.set_policy(park_between_runs=v))
        policy_row.addWidget(self._park)
        self._park_pos = QDoubleSpinBox()
        self._park_pos.setRange(-360.0, 360.0)
        self._park_pos.setSuffix(" °")
        self._park_pos.valueChanged.connect(
            lambda v: self._runner.set_policy(park_position_deg=v))
        policy_row.addWidget(self._park_pos)
        policy_row.addStretch(1)
        outer.addLayout(policy_row)
        note = QLabel("Mini pre-flight (ping + RF-off verify) always runs "
                      "between items — not configurable.")
        note.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 11px;")
        note.setWordWrap(True)
        outer.addWidget(note)

        # ---- buttons -------------------------------------------------------
        buttons = QHBoxLayout()
        enqueue_btn = QPushButton("Enqueue current")
        enqueue_btn.setToolTip(
            "Snapshot the current sequence + profile into a new item (C-02)")
        enqueue_btn.clicked.connect(self.enqueue_requested)
        remove_btn = QPushButton("Remove")
        remove_btn.clicked.connect(self._on_remove)
        self._start_btn = QPushButton("Start queue")
        self._start_btn.clicked.connect(self._on_start)
        self._stop_btn = QPushButton("Stop after current")
        self._stop_btn.clicked.connect(self._runner.stop)
        self._stop_btn.setEnabled(False)
        for b in (enqueue_btn, remove_btn, self._start_btn, self._stop_btn):
            buttons.addWidget(b)
        outer.addLayout(buttons)

        self._message = QLabel("")
        self._message.setWordWrap(True)
        outer.addWidget(self._message)

        self.setWidget(body)

        runner.queue_changed.connect(self._refresh)
        runner.queue_message.connect(self._message.setText)
        runner.queue_halted.connect(self._on_halted)
        runner.queue_finished.connect(self._on_finished)
        runner.item_started.connect(lambda *_: self._refresh())
        self._refresh()

    # ------------------------------------------------------------------

    def _refresh(self) -> None:
        policy = self._runner.policy
        for w in (self._on_failure, self._park, self._park_pos):
            w.blockSignals(True)
        self._on_failure.setCurrentText(policy["on_failure"])
        self._park.setChecked(policy["park_between_runs"])
        self._park_pos.setValue(float(policy.get("park_position_deg", 0.0)))
        for w in (self._on_failure, self._park, self._park_pos):
            w.blockSignals(False)

        selected = self._selected_item_id()
        self._list.blockSignals(True)
        self._list.clear()
        for it in self._runner.items():
            glyph = _STATUS_GLYPH.get(it["status"], "?")
            text = f"{glyph} {it['label']}  [{it['status']}]"
            if it.get("run_id"):
                text += f"  → {it['run_id']}"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, it["item_id"])
            if it["status"] != "queued":
                # only queued items may be dragged into a new slot
                item.setFlags(item.flags()
                              & ~Qt.ItemFlag.ItemIsDragEnabled)
            self._list.addItem(item)
            if it["item_id"] == selected:
                self._list.setCurrentItem(item)
        self._list.blockSignals(False)
        active = self._runner.is_active()
        self._start_btn.setEnabled(not active)
        self._stop_btn.setEnabled(active)

    def _selected_item_id(self) -> str | None:
        item = self._list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    # ------------------------------------------------------------------

    def _on_rows_moved(self, *_args) -> None:
        order = [self._list.item(i).data(Qt.ItemDataRole.UserRole)
                 for i in range(self._list.count())]
        try:
            self._runner.reorder(order)
        except Exception as exc:  # noqa: BLE001
            self._message.setText(f"reorder rejected: {exc}")
            self._refresh()

    def _on_remove(self) -> None:
        item_id = self._selected_item_id()
        if item_id is None:
            return
        try:
            self._runner.remove(item_id)
        except Exception as exc:  # noqa: BLE001
            self._message.setText(str(exc))

    def _on_start(self) -> None:
        try:
            self._runner.start()
        except Exception as exc:  # noqa: BLE001
            self._message.setText(str(exc))
            return
        self._refresh()

    def _on_halted(self, reason: str) -> None:
        self._message.setText(f"QUEUE HALTED: {reason}")
        self._refresh()

    def _on_finished(self) -> None:
        self._message.setText("queue finished")
        self._refresh()
