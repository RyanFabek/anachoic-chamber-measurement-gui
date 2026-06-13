"""
run_dock.py — live run panel: current state, block/step progress,
keep-alive heartbeat indicator, last RF/motion events.

Pure event consumer: everything arrives via the event router. The
keep-alive lamp goes green on each ``keepalive`` event and decays to
stale after 3 s without one WHILE motion is in progress (the ELE-IPC
≤3 s rule, C-06 — serviced inside the driver; this is display only).
"""

from __future__ import annotations

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import (QDockWidget, QFormLayout, QLabel, QWidget)

from ui import theme
from ui.units import format_deg

_KEEPALIVE_STALE_MS = 3000


class RunDock(QDockWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Run", parent)
        self.setObjectName("run_dock")

        body = QWidget()
        form = QFormLayout(body)
        self._state = QLabel("idle")
        self._state.setStyleSheet("font-weight: bold;")
        self._block = QLabel("—")
        self._step = QLabel("—")
        self._points = QLabel("0 / 0")
        self._rf = QLabel("—")
        self._motion = QLabel("—")
        self._keepalive = QLabel("● no motion")
        self._discarded = QLabel("0")
        form.addRow("State:", self._state)
        form.addRow("Block:", self._block)
        form.addRow("Step:", self._step)
        form.addRow("Points:", self._points)
        form.addRow("RF:", self._rf)
        form.addRow("Motion:", self._motion)
        form.addRow("Keep-alive:", self._keepalive)
        form.addRow("Discarded points:", self._discarded)
        self.setWidget(body)

        self._discard_count = 0
        self._motion_active = False
        self._stale_timer = QTimer(self)
        self._stale_timer.setSingleShot(True)
        self._stale_timer.setInterval(_KEEPALIVE_STALE_MS)
        self._stale_timer.timeout.connect(self._on_keepalive_stale)
        self._set_keepalive_idle()

    # ------------------------------------------------------------------

    def attach_router(self, router) -> None:
        router.state_changed.connect(self._on_state_changed)
        router.block_started.connect(self._on_block_started)
        router.block_finished.connect(self._on_block_finished)
        router.step_started.connect(self._on_step_started)
        router.progress.connect(self._on_progress)
        router.rf_state.connect(self._on_rf_state)
        router.motion.connect(self._on_motion)
        router.keepalive.connect(self._on_keepalive)
        router.point_discarded.connect(self._on_point_discarded)

    # ------------------------------------------------------------------

    def _on_state_changed(self, event: dict) -> None:
        payload = event.get("payload", {})
        to_state = payload.get("to", "?")
        self._state.setText(to_state)
        if payload.get("from") == "ready" and to_state == "running":
            self._discard_count = 0
            self._discarded.setText("0")

    def _on_block_started(self, event: dict) -> None:
        self._block.setText(str(event.get("payload", {}).get("block_id", "—")))

    def _on_block_finished(self, event: dict) -> None:
        block_id = event.get("payload", {}).get("block_id", "—")
        self._block.setText(f"{block_id} (finished)")

    def _on_step_started(self, event: dict) -> None:
        payload = event.get("payload", {})
        self._step.setText(", ".join(f"{k}={v}" for k, v in payload.items())
                           or "—")

    def _on_progress(self, event: dict) -> None:
        payload = event.get("payload", {})
        self._points.setText(
            f"{payload.get('points_done', 0)} / "
            f"{payload.get('points_total', 0)}")

    def _on_rf_state(self, event: dict) -> None:
        payload = event.get("payload", {})
        state = payload.get("state", "?").upper()
        verified = payload.get("verified")
        text = f"{payload.get('role', '?')}: {state}" + \
            (" (verified)" if verified else " (UNVERIFIED)")
        self._rf.setText(text)
        if state == "ON":
            self._rf.setStyleSheet(
                f"color: {theme.DANGER}; font-weight: bold;")
        elif verified:
            self._rf.setStyleSheet(f"color: {theme.OK};")
        else:
            self._rf.setStyleSheet(
                f"color: {theme.DANGER}; font-weight: bold; "
                f"background: {theme.DANGER_TINT};")

    def _on_motion(self, event: dict) -> None:
        payload = event.get("payload", {})
        kind = payload.get("event", "?")
        self._motion.setText(
            f"{payload.get('axis', '?')}: {kind} "
            f"target {format_deg(payload.get('target_deg'))} "
            f"pos {format_deg(payload.get('position_deg'))}")
        if kind == "move_started":
            self._motion_active = True
            self._stale_timer.start()
        elif kind in ("move_complete", "stopped", "aborted", "timeout"):
            self._motion_active = False
            self._stale_timer.stop()
            self._set_keepalive_idle()

    def _on_keepalive(self, event: dict) -> None:
        self._keepalive.setText("● alive")
        self._keepalive.setStyleSheet(
            f"color: {theme.OK}; font-weight: bold;")
        self._stale_timer.start()

    def _on_keepalive_stale(self) -> None:
        if self._motion_active:
            self._keepalive.setText("● STALE (>3 s without keep-alive)")
            self._keepalive.setStyleSheet(
                f"color: {theme.DANGER}; font-weight: bold;")

    def _set_keepalive_idle(self) -> None:
        self._keepalive.setText("● no motion")
        self._keepalive.setStyleSheet(f"color: {theme.TEXT_MUTED};")

    def _on_point_discarded(self, event: dict) -> None:
        self._discard_count += 1
        self._discarded.setText(
            f"{self._discard_count} (retaken on resume; never in data.csv)")
