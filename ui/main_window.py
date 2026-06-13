"""
main_window.py — the QMainWindow shell.

Layout rules (ui agent spec):
  * everything is a dockable/floatable/closable QDockWidget, EXCEPT
  * the TOP TOOLBAR (instrument status pills + Pause/Abort — the operator
    must never lose the abort button) and
  * the BOTTOM TRANSPORT BAR (progress + ETA + state label),
    which are non-movable, non-floatable and excluded from the dock
    context menu so they cannot be hidden.

Executor coupling: ONE input — ``executor.event_emitted(dict)`` routed
through ``EventRouter`` — plus ``run.json`` read at rest. Outbound the UI
touches only ``pause_event`` / ``abort_event`` / ``resume_event``.
"""

from __future__ import annotations

import json
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (QLabel, QMainWindow, QMenu, QMessageBox,
                             QProgressBar, QSizePolicy, QToolBar,
                             QToolButton, QWidget)

from ui import paths, theme
from ui.dialogs.pause_dialog import PauseDialog
from ui.dialogs.preflight_dialog import PreflightDialog
from ui.dialogs.run_config_dialog import RunConfigDialog
from ui.docks.instruments_dock import InstrumentsDock
from ui.docks.log_dock import LogDock
from ui.docks.positioner_dock import PositionerDock
from ui.docks.queue_dock import QueueDock
from ui.docks.results_dock import ResultsDock
from ui.docks.run_dock import RunDock
from ui.docks.sequence_dock import SequenceDock
from ui.event_router import EventRouter
from ui.perspectives import PERSPECTIVES, PerspectiveManager
from ui.plots.heatmap_plot import HeatmapPlotDock
from ui.plots.polar_plot import PolarPlotDock
from ui.plots.rect_plot import RectPlotDock
from ui.queue_runner import QueueRunner
from ui.units import format_duration_s

_ROLES = ("signal_source", "point_analyzer", "continuous_recorder",
          "positioner", "safety_logger")

_PILL_STYLE = {
    "disconnected": f"background:{theme.BG_RAISED}; color:{theme.TEXT_MUTED};",
    "connected": f"background:{theme.OK}; color:{theme.TEXT_BRIGHT};",
    "error": f"background:{theme.DANGER}; color:{theme.TEXT_BRIGHT};",
    "rf_on": (f"background:{theme.DANGER}; color:{theme.TEXT_BRIGHT}; "
              "font-weight:bold;"),
}

#: transport-bar state label color per executor state (default: TEXT)
_STATE_COLOR = {
    "running": theme.ACCENT,
    "paused": theme.WARN,
    "failed": theme.DANGER,
    "aborting": theme.DANGER,
    "completed": theme.OK,
}


class MainWindow(QMainWindow):
    def __init__(self, app_data: Path | None = None,
                 executor_factory=None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Chamber measurements")
        self.setObjectName("main_window")
        self.setDockNestingEnabled(True)
        self.setDockOptions(self.dockOptions()
                            | QMainWindow.DockOption.AllowTabbedDocks)

        self._app_data = Path(app_data) if app_data else paths.app_data_dir()
        self._executor = None
        self._preflight_dialog: PreflightDialog | None = None
        self._current_run_dir: Path | None = None
        self._operator_note = ""
        self._direct_instruments: dict = {}

        # --- event router: the ONE executor input -------------------------
        self.router = EventRouter(self)

        # --- docks ----------------------------------------------------------
        profiles = self._app_data / "profiles"
        sequences = self._app_data / "sequences"
        runs = self._app_data / "runs"
        self.instruments_dock = InstrumentsDock(profiles)
        self.positioner_dock = PositionerDock(self.instruments_dock)
        self.sequence_dock = SequenceDock(sequences)
        self.run_dock = RunDock()
        self.results_dock = ResultsDock(runs)
        self.log_dock = LogDock()
        self.polar_dock = PolarPlotDock()
        self.rect_dock = RectPlotDock()
        self.heatmap_dock = HeatmapPlotDock()

        self.queue_runner = QueueRunner(self._app_data / "queue.json",
                                        executor_factory=executor_factory,
                                        parent=self,
                                        runs_dir=runs)
        self.queue_dock = QueueDock(self.queue_runner)

        self._docks = (self.instruments_dock, self.positioner_dock,
                       self.sequence_dock, self.run_dock, self.results_dock,
                       self.queue_dock, self.log_dock, self.polar_dock,
                       self.rect_dock, self.heatmap_dock)
        for dock in self._docks:
            dock.setFeatures(
                dock.features()
                | dock.DockWidgetFeature.DockWidgetClosable
                | dock.DockWidgetFeature.DockWidgetMovable
                | dock.DockWidgetFeature.DockWidgetFloatable)

        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea,
                           self.instruments_dock)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea,
                           self.positioner_dock)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea,
                           self.queue_dock)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea,
                           self.sequence_dock)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea,
                           self.run_dock)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea,
                           self.results_dock)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea,
                           self.log_dock)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea,
                           self.polar_dock)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea,
                           self.rect_dock)
        self.tabifyDockWidget(self.polar_dock, self.rect_dock)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea,
                           self.heatmap_dock)
        self.tabifyDockWidget(self.rect_dock, self.heatmap_dock)

        # --- fixed chrome (NOT dockable, NOT closable) ----------------------
        self._build_toolbar()
        self._build_transport_bar()
        self._build_menus()

        # --- wiring ----------------------------------------------------------
        self._wire_router()
        self.instruments_dock.role_status_changed.connect(
            self._on_role_status)
        self.results_dock.replay_rows.connect(self._on_replay_rows)
        self.queue_dock.enqueue_requested.connect(self._on_enqueue_current)
        self.queue_runner.queue_message.connect(self.log_dock.append_line)
        self.queue_runner.item_started.connect(self._on_queue_item_started)

        # --- perspectives -----------------------------------------------------
        self.perspectives = PerspectiveManager(
            self, self._app_data / "ui_state.json", parent=self)
        self.perspectives.apply_startup()

        self._check_for_paused_run()

    # ==================================================================
    # Fixed chrome
    # ==================================================================

    def _build_toolbar(self) -> None:
        bar = QToolBar("Status & safety", self)
        bar.setObjectName("status_toolbar")
        bar.setMovable(False)
        bar.setFloatable(False)
        bar.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        bar.toggleViewAction().setVisible(False)  # cannot be hidden
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, bar)

        self._pills: dict[str, QLabel] = {}
        for role in _ROLES:
            pill = QLabel(role.replace("_", " "))
            pill.setStyleSheet(
                f"QLabel {{ {_PILL_STYLE['disconnected']} "
                f"border-radius: 8px; padding: 3px 10px; margin: 2px; }}")
            pill.setToolTip(f"{role}: disconnected")
            bar.addWidget(pill)
            self._pills[role] = pill

        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding,
                             QSizePolicy.Policy.Preferred)
        bar.addWidget(spacer)

        self._pause_btn = QToolButton()
        self._pause_btn.setText("Pause")
        self._pause_btn.setToolTip(
            "Reach safe hold: RF off verified, axes stopped, "
            "cursor persisted (C-09)")
        self._pause_btn.clicked.connect(self._on_pause_clicked)
        self._pause_btn.setEnabled(False)
        bar.addWidget(self._pause_btn)

        self._abort_btn = QToolButton()
        self._abort_btn.setText("ABORT")
        self._abort_btn.setProperty("variant", "danger")  # QSS drives style
        self._abort_btn.setToolTip("Hard stop, ≤2 s to safe")
        self._abort_btn.clicked.connect(self._on_abort_clicked)
        self._abort_btn.setEnabled(False)
        bar.addWidget(self._abort_btn)
        self._toolbar = bar

    def _build_transport_bar(self) -> None:
        bar = QToolBar("Transport", self)
        bar.setObjectName("transport_bar")
        bar.setMovable(False)
        bar.setFloatable(False)
        bar.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        bar.toggleViewAction().setVisible(False)  # cannot be hidden
        self.addToolBar(Qt.ToolBarArea.BottomToolBarArea, bar)

        self._state_label = QLabel("idle")
        self._style_state_label("idle")
        bar.addWidget(self._state_label)

        self._progress = QProgressBar()
        self._progress.setRange(0, 1)
        self._progress.setValue(0)
        self._progress.setFormat("%v / %m points")
        self._progress.setMinimumWidth(280)
        bar.addWidget(self._progress)

        self._eta_label = QLabel("ETA --:--")
        self._eta_label.setStyleSheet(
            f"color: {theme.TEXT_MUTED}; padding: 0 12px;")
        bar.addWidget(self._eta_label)
        self._transport_bar = bar

    def _style_state_label(self, state: str) -> None:
        """Color the transport-bar state label per executor state."""
        color = _STATE_COLOR.get(state, theme.TEXT)
        self._state_label.setStyleSheet(
            f"color: {color}; font-weight: bold; padding: 0 12px;")

    def createPopupMenu(self) -> QMenu:  # noqa: N802 (Qt override)
        """Dock context menu: dock toggles only. The toolbar and transport
        bar are deliberately excluded so they can never be hidden."""
        menu = QMenu(self)
        for dock in self._docks:
            menu.addAction(dock.toggleViewAction())
        return menu

    def _build_menus(self) -> None:
        view_menu = self.menuBar().addMenu("&View")
        for dock in self._docks:
            view_menu.addAction(dock.toggleViewAction())

        persp_menu = self.menuBar().addMenu("&Perspective")
        for name in PERSPECTIVES:
            action = QAction(name, self)
            action.triggered.connect(
                lambda _checked=False, n=name: self.perspectives.switch_to(n))
            persp_menu.addAction(action)
        persp_menu.addSeparator()
        reset = QAction("Reset current to default", self)
        reset.triggered.connect(lambda: self.perspectives.reset())
        persp_menu.addAction(reset)

        run_menu = self.menuBar().addMenu("&Run")
        cfg = QAction("Run configuration…", self)
        cfg.triggered.connect(self._on_run_config)
        run_menu.addAction(cfg)

    # ==================================================================
    # Executor attachment (pinned v1.1 surface, C-11; see
    # queue_runner.ExecutorLike)
    # ==================================================================

    def attach_executor(self, executor) -> None:
        """Connect the ONE input signal and arm Pause/Abort."""
        self.detach_executor()
        self._executor = executor
        self.router.reset_run()
        executor.event_emitted.connect(self.router.route)
        self._pause_btn.setEnabled(True)
        self._abort_btn.setEnabled(True)

    def detach_executor(self) -> None:
        if self._executor is not None:
            try:
                self._executor.event_emitted.disconnect(self.router.route)
            except (TypeError, RuntimeError):
                pass
        self._executor = None
        self._pause_btn.setEnabled(False)
        self._abort_btn.setEnabled(False)

    def set_current_run_dir(self, run_dir: Path | None) -> None:
        self._current_run_dir = Path(run_dir) if run_dir else None

    def _on_pause_clicked(self) -> None:
        if self._executor is not None:
            self._executor.pause_event.set()

    def _on_abort_clicked(self) -> None:
        # No confirmation dialog: abort must never wait on the operator.
        # An operator abort also halts the queue after the current item —
        # otherwise on_failure="skip" would auto-start the NEXT item's
        # motion seconds after STOP ALL/ABORT (policy must never override
        # the operator's stop).
        if self.queue_runner.is_active():
            self.queue_runner.stop()
        if self._executor is not None:
            self._executor.abort_event.set()

    # ==================================================================
    # Router wiring
    # ==================================================================

    def _wire_router(self) -> None:
        router = self.router
        self.run_dock.attach_router(router)
        self.positioner_dock.attach_router(router)
        self.positioner_dock.abort_requested.connect(self._on_abort_clicked)
        self.log_dock.attach_router(router)
        self.results_dock.attach_router(router)
        for plot in (self.polar_dock, self.rect_dock, self.heatmap_dock):
            plot.attach_router(router)
        router.state_changed.connect(self._on_state_changed)
        router.progress.connect(self._on_progress)
        router.rf_state.connect(self._on_rf_state)
        router.error.connect(self._on_error)
        router.trigger_capture.connect(self._on_trigger_capture)

    def _on_state_changed(self, event: dict) -> None:
        payload = event.get("payload", {})
        to_state = payload.get("to", "?")
        self._state_label.setText(to_state)
        self._style_state_label(to_state)
        if to_state == "preflight":
            self._open_preflight_dialog()
        elif to_state == "ready" and self._preflight_dialog is not None:
            self._preflight_dialog.set_ready()
        elif to_state == "paused":
            self._open_pause_dialog()
        elif to_state == "aborting" and \
                payload.get("reason") == "instrument_error":
            self._raise_radiating_alarm(payload.get("reason", ""))
        if to_state in ("completed", "safe_stopped", "failed"):
            self.results_dock.refresh_runs()
            self._disconnect_direct_instruments()

    def _on_progress(self, event: dict) -> None:
        payload = event.get("payload", {})
        total = int(payload.get("points_total", 0))
        done = int(payload.get("points_done", 0))
        self._progress.setRange(0, max(total, 1))
        self._progress.setValue(done)
        self._eta_label.setText(
            f"ETA {format_duration_s(payload.get('eta_s'))}")

    def _on_rf_state(self, event: dict) -> None:
        payload = event.get("payload", {})
        role = payload.get("role", "signal_source")
        pill = self._pills.get(role)
        if pill is None:
            return
        if payload.get("state") == "on":
            self._style_pill(role, "rf_on", "RF ON")
        elif payload.get("verified"):
            self._style_pill(role, "connected", "RF off (verified)")
        else:
            # off but NOT verified — contractually still-radiating
            self._style_pill(role, "error", "RF off UNVERIFIED")
            self._raise_radiating_alarm(
                f"{role}: RF off could not be verified")

    def _on_trigger_capture(self, event: dict) -> None:
        """v1.1 (ADR-001) trigger_capture: context "preflight" feeds the
        pre-flight checks display (the trigger.count test arc); context
        "run" is rendered as a run-log line ("arc capture az: 72/72")."""
        payload = event.get("payload", {})
        line = (f"arc capture {payload.get('axis', '?')}: "
                f"{payload.get('received', '?')}"
                f"/{payload.get('expected', '?')}")
        if payload.get("context") == "preflight":
            if self._preflight_dialog is not None:
                self._preflight_dialog.show_trigger_capture(payload)
            else:  # dialog gone — keep the result visible somewhere
                self.log_dock.append_line(f"pre-flight {line}")
        else:
            self.log_dock.append_line(line)

    def _on_error(self, event: dict) -> None:
        payload = event.get("payload", {})
        if payload.get("fatal"):
            QMessageBox.critical(
                self, "Executor error",
                f"{payload.get('error_class', '?')}: "
                f"{payload.get('message', '')}")

    def _raise_radiating_alarm(self, detail: str) -> None:
        QMessageBox.critical(
            self, "STILL-RADIATING ALARM",
            "RF off could not be verified — treat the source as STILL "
            f"RADIATING.\n\n{detail}\n\nDo not approach the chamber until "
            "the source is confirmed safe.")

    def _on_role_status(self, role: str, status: str) -> None:
        self._style_pill(role, status, status)

    def _style_pill(self, role: str, style_key: str, tooltip: str) -> None:
        pill = self._pills.get(role)
        if pill is None:
            return
        style = _PILL_STYLE.get(style_key, _PILL_STYLE["disconnected"])
        pill.setStyleSheet(
            f"QLabel {{ {style} border-radius: 8px; "
            f"padding: 3px 10px; margin: 2px; }}")
        pill.setToolTip(f"{role}: {tooltip}")

    # ==================================================================
    # Dialogs
    # ==================================================================

    def _open_preflight_dialog(self) -> None:
        if self._preflight_dialog is not None:
            self._preflight_dialog.close()
        dialog = PreflightDialog(
            all_mock=self.instruments_dock.all_mock(), parent=self)
        dialog.attach_router(self.router)
        dialog.abort_requested.connect(self._on_abort_clicked)
        dialog.start_requested.connect(self._on_preflight_start)
        dialog.override_logged.connect(
            lambda checks: self.log_dock.append_line(
                f"pre-flight OVERRIDE (mock-only) for: {', '.join(checks)}"))
        self._preflight_dialog = dialog
        dialog.show()  # modeless: checks stream in via events

    def _on_preflight_start(self) -> None:
        # v1.1 (C-11): start() begins the worker, which runs pre-flight
        # and proceeds ready -> running itself. (The v1 "contract gap"
        # note about a missing start API is resolved by the pinned
        # construction/lifecycle API, ADR-001.)
        # Single-run guard: a finished engine must never be restarted (it
        # would reuse run_dir and reset the event seq counter — observed
        # corrupting a run record). Only a fresh engine may start.
        if (self._executor is not None
                and self._executor.state == "idle"
                and not self._executor.isRunning()):
            self._executor.start()
        elif self._executor is not None:
            self.log_dock.append_line(
                "start ignored: engine already ran "
                f"(state={self._executor.state!r}); open Run Config "
                "to start a new run")

    def _open_pause_dialog(self) -> None:
        record = self._read_current_run_record()
        if record is None:
            self.log_dock.append_line(
                "paused, but no run.json found to read resume_cursor from")
            record = {}
        dialog = PauseDialog(record, executor=self._executor, parent=self)
        dialog.exec()

    def _read_current_run_record(self) -> dict | None:
        """Read run.json AT REST (the run is paused/terminal)."""
        candidates = []
        if self._current_run_dir is not None:
            candidates.append(self._current_run_dir / "run.json")
        runs = self._app_data / "runs"
        if runs.exists():
            candidates.extend(sorted(runs.glob("*/run.json"),
                                     key=lambda p: p.stat().st_mtime,
                                     reverse=True))
        for path in candidates:
            try:
                record = json.loads(path.read_text())
            except (OSError, json.JSONDecodeError):
                continue
            if self._current_run_dir is not None or \
                    record.get("status") == "paused":
                return record
        return None

    def _check_for_paused_run(self) -> None:
        """On startup, a run.json with status=paused and a resume_cursor is
        offered for resume (run_record contract). Without an executor the
        dialog is informational (resume disabled)."""
        runs = self._app_data / "runs"
        if not runs.exists():
            return
        for path in sorted(runs.glob("*/run.json"),
                           key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                record = json.loads(path.read_text())
            except (OSError, json.JSONDecodeError):
                continue
            if record.get("status") == "paused" and \
                    record.get("resume_cursor"):
                self.log_dock.append_line(
                    f"found paused run {record.get('run_id')} — "
                    "offering resume")
                PauseDialog(record, executor=self._executor,
                            parent=self).exec()
                return

    def _on_run_config(self) -> None:
        dialog = RunConfigDialog(self._app_data / "profiles", parent=self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        profile = dialog.selected_profile()
        if not profile:
            return
        self.instruments_dock.load_profile(profile)
        self._operator_note = dialog.operator_note()
        self._start_direct_run(profile, dialog.preflight_overrides())

    def _start_direct_run(self, profile: dict,
                          preflight_overrides: list[str]) -> None:
        """Direct (non-queue) run: construct the pinned v1.1 RunEngine
        (C-11) — the engine creates runs_dir/<run_id>/ itself. This is the
        one path that passes ``preflight_overrides`` (C-14, mock-only;
        the QueueRunner passes none)."""
        sequence = self.sequence_dock.current_sequence()
        if sequence is None:
            self.log_dock.append_line(
                "run configuration stored; direct run not started "
                "(load a valid sequence in the Sequence dock first)")
            return
        instruments: dict = {}
        try:
            from executor.engine import RunEngine  # lazy — UI opens without it
            from instruments.factory import create_instrument  # lazy, ABCs only
            for role, config in profile.get("instruments", {}).items():
                instruments[role] = create_instrument(role, config)
            engine = RunEngine(
                instruments, sequence, profile,
                runs_dir=self._app_data / "runs",
                operator_note=self._operator_note,
                preflight_overrides=preflight_overrides or None)
        except Exception as exc:  # noqa: BLE001 — operator-facing report
            self._disconnect_instruments(instruments)
            self.log_dock.append_line(
                f"direct run not started: {type(exc).__name__}: {exc}")
            return
        self._direct_instruments = instruments
        self.attach_executor(engine)
        self.set_current_run_dir(engine.run_dir)
        if preflight_overrides:
            self.log_dock.append_line(
                "pre-flight overrides (mock-only, C-14): "
                + ", ".join(preflight_overrides))
        self.log_dock.append_line(f"direct run {engine.run_id} started")
        engine.start()

    @staticmethod
    def _disconnect_instruments(instruments: dict) -> None:
        for instr in instruments.values():
            try:
                instr.disconnect()  # MUST NOT raise per contract
            except Exception:  # noqa: BLE001
                pass

    def _disconnect_direct_instruments(self) -> None:
        self._disconnect_instruments(self._direct_instruments)
        self._direct_instruments = {}

    # ==================================================================
    # Queue + results glue
    # ==================================================================

    def _on_enqueue_current(self) -> None:
        sequence = self.sequence_dock.current_sequence()
        profile = self.instruments_dock.current_profile()
        if sequence is None or profile is None:
            self.log_dock.append_line(
                "enqueue refused: need a valid sequence (Sequence dock) "
                "and a bench profile (Instruments dock)")
            return
        item_id = self.queue_runner.enqueue(
            label=sequence.get("name", "run"), sequence=sequence,
            bench_profile=profile,
            operator_note=self._operator_note)
        self.log_dock.append_line(
            f"enqueued {item_id} (sequence + profile snapshotted, C-02)")

    def _on_queue_item_started(self, item_id: str, run_id: str) -> None:
        executor = self.queue_runner.current_executor()
        if executor is not None:
            self.attach_executor(executor)
            # C-11: the engine owns its run directory (runs_dir/<run_id>/).
            self.set_current_run_dir(executor.run_dir)
        elif run_id:
            self.set_current_run_dir(self._app_data / "runs" / run_id)
        self.log_dock.append_line(f"queue item {item_id} started ({run_id})")

    def _on_replay_rows(self, rows: list) -> None:
        for plot in (self.polar_dock, self.rect_dock, self.heatmap_dock):
            plot.clear()
            for row in rows:
                plot.add_point(plot.normalize_row(row))

    # ==================================================================
    # Perspectives
    # ==================================================================

    def _apply_default_dock_sizes(self) -> None:
        """Give the stock layouts breathing room. QMainWindow otherwise
        sizes docks from content sizeHints, which left the left column
        (instruments/positioner/queue) too narrow to read."""
        left = [self.instruments_dock, self.positioner_dock,
                self.queue_dock]
        self.resizeDocks(left, [430] * len(left),
                         Qt.Orientation.Horizontal)
        # Vertical split of the left column: instruments needs the most.
        self.resizeDocks(left, [430, 290, 220], Qt.Orientation.Vertical)
        right = [self.sequence_dock, self.run_dock, self.results_dock,
                 self.polar_dock, self.rect_dock, self.heatmap_dock]
        self.resizeDocks(right, [540] * len(right),
                         Qt.Orientation.Horizontal)
        self.resizeDocks([self.log_dock], [190], Qt.Orientation.Vertical)

    def apply_default_perspective(self, name: str) -> None:
        """Stock layouts; PerspectiveManager calls this when no saved
        state exists for ``name``."""
        for dock in self._docks:
            dock.setVisible(True)
        self._apply_default_dock_sizes()
        if name == "Authoring":
            # sequence + instruments prominent, plots hidden
            for dock in (self.polar_dock, self.rect_dock,
                         self.heatmap_dock, self.run_dock,
                         self.results_dock, self.positioner_dock):
                dock.setVisible(False)
            self.instruments_dock.raise_()
            self.sequence_dock.raise_()
        elif name == "Running":
            # run dock + plots prominent, sequence collapsed; manual
            # positioner controls stay at hand (run-gated to read-only)
            for dock in (self.sequence_dock, self.results_dock):
                dock.setVisible(False)
            self.run_dock.raise_()
            self.polar_dock.raise_()
            self.positioner_dock.raise_()
        elif name == "Review":
            # results + plots prominent, queue hidden
            for dock in (self.queue_dock, self.sequence_dock,
                         self.run_dock, self.positioner_dock):
                dock.setVisible(False)
            self.results_dock.raise_()
            self.rect_dock.raise_()

    # ==================================================================

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self.perspectives.save_current()
        # Stop (join) the positioner dock's I/O worker BEFORE the sessions
        # it borrows are torn down by disconnect_all().
        self.positioner_dock.shutdown()
        self.instruments_dock.disconnect_all()
        super().closeEvent(event)


def main() -> int:
    """Entry point: ``python -m ui``."""
    import sys
    from PyQt6.QtWidgets import QApplication
    paths.ensure_layout()
    app = QApplication(sys.argv)
    theme.apply_theme(app)
    window = MainWindow()
    window.resize(1520, 960)
    window.show()
    return app.exec()
