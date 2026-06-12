"""
positioner_dock.py — manual positioner control (jog / absolute moves).

Axis rows are rebuilt from the bench profile's
``instruments.positioner.axis_map`` (InstrumentsDock.profile_changed);
limits come from ``axis_limits_deg`` when present, else ±200°. Units are
degrees end to end — spinbox and jog values feed the driver unconverted
(C-01).

THREADING (the load-bearing part):

* The dock NEVER creates its own session — it borrows the live instance
  the InstrumentsDock card owns (``InstrumentsDock.instrument(role)``),
  started/stopped on ``role_status_changed``.
* ALL blocking driver I/O runs on one ``threading.Thread`` command loop
  fed by a ``queue.Queue``. ``move_absolute(wait=True)`` services the
  ELE-IPC ≤3 s keep-alive INTERNALLY (C-06), so it must run off the GUI
  thread, and no other socket I/O may be issued concurrently — hence the
  single serialized queue. The one contractual exception is
  ``abort_motion()`` (thread-safe, non-blocking), which STOP ALL calls
  directly from the GUI thread, after draining the pending queue.
* The worker reports back only through ``_WorkerBridge`` pyqtSignals
  (cross-thread emission is queued by Qt); it never touches widgets.
* ``MotionTimeout`` / ``AbortRequested`` from a move become per-axis
  status text, never a crash.

RUN GATING: while the executor is in any non-terminal active state
(router ``state_changed``), manual controls lock, polling stops and the
readouts follow router ``motion`` events (logical axis names) instead.
STOP ALL stays armed as a safety control; during a run it defers to the
run's own abort path via ``abort_requested`` (MainWindow._on_abort_clicked).
"""

from __future__ import annotations

import queue
import threading

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (QComboBox, QDockWidget, QDoubleSpinBox, QFrame,
                             QHBoxLayout, QLabel, QPushButton, QScrollArea,
                             QVBoxLayout, QWidget)

from contracts.interfaces import AbortRequested, MotionTimeout

#: executor states during which manual control is locked (run owns the bench)
_ACTIVE_STATES = frozenset({
    "preflight", "ready", "running", "pausing", "paused", "resuming",
    "aborting", "completing"})
#: states in which the bench is back under manual control
_INACTIVE_STATES = frozenset({"idle", "completed", "safe_stopped", "failed"})

_JOG_STEPS_DEG = (0.5, 1.0, 5.0, 10.0)
_DEFAULT_LIMIT_DEG = 200.0
_POLL_INTERVAL_MS = 500
_JOIN_TIMEOUT_S = 2.0


class _WorkerBridge(QObject):
    """Worker-thread -> GUI-thread reporting. Emitted from the worker;
    Qt queues the delivery into the GUI thread (auto connection)."""

    position_changed = pyqtSignal(str, float)   # logical axis, degrees
    axis_status = pyqtSignal(str, str)          # logical axis, status text
    worker_error = pyqtSignal(str)


class _AxisRow(QFrame):
    """One logical axis: readout + enable toggle + absolute move + jog."""

    move_requested = pyqtSignal(str, float)     # logical, target deg
    enable_requested = pyqtSignal(str, bool)    # logical, want-enabled
    stop_requested = pyqtSignal(str)            # logical

    def __init__(self, logical: str, slot: int, lo_deg: float, hi_deg: float,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.logical = logical
        self.slot = slot
        self._lo = float(lo_deg)
        self._hi = float(hi_deg)
        self._known: float | None = None
        self._connected = False
        self._locked = False

        outer = QVBoxLayout(self)

        top = QHBoxLayout()
        name = QLabel(f"<b>{logical}</b> (slot {slot})")
        top.addWidget(name)
        self._readout = QLabel("—")
        self._readout.setStyleSheet("font-size: 20px; font-weight: bold;")
        self._readout.setAlignment(Qt.AlignmentFlag.AlignRight
                                   | Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self._readout, stretch=1)
        outer.addLayout(top)

        self._status = QLabel("—")
        self._status.setStyleSheet("color: #808080; font-size: 11px;")
        self._status.setWordWrap(True)
        outer.addWidget(self._status)

        controls = QHBoxLayout()
        self._enable_btn = QPushButton("Enable")
        self._enable_btn.setCheckable(True)
        self._enable_btn.toggled.connect(self._on_enable_toggled)
        controls.addWidget(self._enable_btn)

        self._spin = QDoubleSpinBox()
        self._spin.setDecimals(2)
        self._spin.setRange(self._lo, self._hi)
        self._spin.setSuffix(" °")
        self._spin.setSingleStep(1.0)
        controls.addWidget(self._spin)

        self._go_btn = QPushButton("Go")
        self._go_btn.clicked.connect(
            lambda: self.move_requested.emit(self.logical,
                                             float(self._spin.value())))
        controls.addWidget(self._go_btn)

        self._jog_left = QPushButton("◀")
        self._jog_left.setToolTip("Jog negative by the step")
        self._jog_left.clicked.connect(lambda: self._jog(-1.0))
        controls.addWidget(self._jog_left)

        self._step_combo = QComboBox()
        for step in _JOG_STEPS_DEG:
            self._step_combo.addItem(f"{step:g}°", step)
        controls.addWidget(self._step_combo)

        self._jog_right = QPushButton("▶")
        self._jog_right.setToolTip("Jog positive by the step")
        self._jog_right.clicked.connect(lambda: self._jog(1.0))
        controls.addWidget(self._jog_right)

        self._stop_btn = QPushButton("Stop")
        self._stop_btn.setToolTip("Graceful per-axis stop (stop_axis)")
        self._stop_btn.clicked.connect(
            lambda: self.stop_requested.emit(self.logical))
        controls.addWidget(self._stop_btn)
        outer.addLayout(controls)

        self._refresh_enabled()

    # ------------------------------------------------------------------

    def _on_enable_toggled(self, checked: bool) -> None:
        self._enable_btn.setText("Disable" if checked else "Enable")
        self.enable_requested.emit(self.logical, bool(checked))

    def _jog(self, sign: float) -> None:
        if self._known is None:
            return  # buttons are disabled until a position is known
        step = float(self._step_combo.currentData())
        target = max(self._lo, min(self._hi, self._known + sign * step))
        self.move_requested.emit(self.logical, target)

    # ------------------------------------------------------------------

    def position_text(self) -> str:
        return self._readout.text()

    def known_position(self) -> float | None:
        return self._known

    def set_position(self, deg: float) -> None:
        self._known = float(deg)
        self._readout.setText(f"{deg:.2f}°")
        self._refresh_enabled()

    def reset_position(self) -> None:
        self._known = None
        self._readout.setText("—")
        self._refresh_enabled()

    def set_status(self, text: str) -> None:
        self._status.setText(text)

    def set_connected(self, connected: bool) -> None:
        self._connected = bool(connected)
        self._refresh_enabled()

    def set_locked(self, locked: bool) -> None:
        self._locked = bool(locked)
        self._refresh_enabled()

    def _refresh_enabled(self) -> None:
        base = self._connected and not self._locked
        for widget in (self._enable_btn, self._spin, self._go_btn,
                       self._step_combo, self._stop_btn):
            widget.setEnabled(base)
        jog_ok = base and self._known is not None
        self._jog_left.setEnabled(jog_ok)
        self._jog_right.setEnabled(jog_ok)


class PositionerDock(QDockWidget):
    """Manual positioner control over the InstrumentsDock's live session."""

    #: during a run STOP ALL defers to the run's abort path (MainWindow
    #: connects this to _on_abort_clicked)
    abort_requested = pyqtSignal()

    def __init__(self, instruments_dock,
                 parent: QWidget | None = None) -> None:
        super().__init__("Positioner", parent)
        self.setObjectName("positioner_dock")
        self._instruments_dock = instruments_dock

        self._rows: dict[str, _AxisRow] = {}
        #: plain data snapshot for the worker thread (replaced atomically,
        #: never mutated in place — the worker only reads the reference)
        self._axes: list[tuple[str, int]] = []
        self._axis_config = None        # last-built config fingerprint
        self._instrument = None
        self._cmd_queue: queue.Queue | None = None
        self._worker_thread: threading.Thread | None = None
        self._outstanding = 0           # queued-but-unfinished commands
        self._pending_lock = threading.Lock()
        self._run_active = False

        self._bridge = _WorkerBridge(self)
        self._bridge.position_changed.connect(self._on_position_changed)
        self._bridge.axis_status.connect(self._on_axis_status)
        self._bridge.worker_error.connect(self._on_worker_error)

        # ---- UI ----------------------------------------------------------
        body = QWidget()
        outer = QVBoxLayout(body)

        self._banner = QLabel("run active — manual control locked")
        self._banner.setStyleSheet(
            "background: #c98a1b; color: #1a1a1a; font-weight: bold; "
            "padding: 2px 8px;")
        self._banner.setVisible(False)
        outer.addWidget(self._banner)

        self._error_label = QLabel("")
        self._error_label.setStyleSheet(
            "color: #ed4014; font-size: 11px;")
        self._error_label.setWordWrap(True)
        self._error_label.setVisible(False)
        outer.addWidget(self._error_label)

        self._empty_label = QLabel("No positioner in the loaded profile.")
        self._empty_label.setStyleSheet("color: #808080; font-style: italic;")
        outer.addWidget(self._empty_label)

        self._rows_holder = QWidget()
        self._rows_layout = QVBoxLayout(self._rows_holder)
        self._rows_layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self._rows_holder)
        outer.addWidget(scroll, stretch=1)

        self._stop_all_btn = QPushButton("STOP ALL MOTION")
        self._stop_all_btn.setProperty("variant", "danger")
        self._stop_all_btn.setStyleSheet(
            "QPushButton { background: #ed4014; color: white; "
            "font-weight: bold; padding: 6px; }")
        self._stop_all_btn.setToolTip(
            "Hard stop, all axes (abort_motion — thread-safe, never queued)")
        self._stop_all_btn.clicked.connect(self._on_stop_all)
        self._stop_all_btn.setEnabled(False)
        outer.addWidget(self._stop_all_btn)

        self.setWidget(body)

        # ---- poll timer (GUI thread; only ever ENQUEUES) -------------------
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(_POLL_INTERVAL_MS)
        self._poll_timer.timeout.connect(self._on_poll_tick)

        # ---- wiring --------------------------------------------------------
        instruments_dock.profile_changed.connect(self._on_profile_changed)
        instruments_dock.role_status_changed.connect(self._on_role_status)

        # The InstrumentsDock may have loaded a profile (and even connected)
        # before this dock existed — catch up now.
        self._on_profile_changed(instruments_dock.current_profile() or {})

    # ==================================================================
    # Profile -> rows
    # ==================================================================

    def _on_profile_changed(self, profile: dict) -> None:
        config = (profile or {}).get("instruments", {}).get("positioner")
        fingerprint = self._fingerprint(config)
        if fingerprint != self._axis_config:
            self._axis_config = fingerprint
            self._rebuild_rows(config)
        # Re-check the connection (e.g. profile_changed after a connect, or
        # a mock toggle that left the session up).
        instrument = self._instruments_dock.instrument("positioner")
        if instrument is not None and instrument is not self._instrument:
            self._start_worker(instrument)
        elif instrument is None and self._instrument is not None:
            self._on_role_status("positioner", "disconnected")

    @staticmethod
    def _fingerprint(config: dict | None):
        if not config:
            return None
        axis_map = config.get("axis_map") or {}
        limits = config.get("axis_limits_deg") or {}
        return (
            tuple(sorted((str(k), int(v)) for k, v in axis_map.items())),
            tuple(sorted((str(k), (float(v.get("min", -_DEFAULT_LIMIT_DEG)),
                                   float(v.get("max", _DEFAULT_LIMIT_DEG))))
                         for k, v in limits.items())))

    def _rebuild_rows(self, config: dict | None) -> None:
        for row in self._rows.values():
            row.setParent(None)
            row.deleteLater()
        self._rows.clear()
        self._axes = []

        axis_map = (config or {}).get("axis_map") or {}
        limits = (config or {}).get("axis_limits_deg") or {}
        for logical in sorted(axis_map):
            slot = int(axis_map[logical])
            lim = limits.get(logical) or {}
            lo = float(lim.get("min", -_DEFAULT_LIMIT_DEG))
            hi = float(lim.get("max", _DEFAULT_LIMIT_DEG))
            row = _AxisRow(logical, slot, lo, hi)
            row.move_requested.connect(self._on_row_move)
            row.enable_requested.connect(self._on_row_enable)
            row.stop_requested.connect(self._on_row_stop)
            row.set_connected(self._instrument is not None)
            row.set_locked(self._run_active)
            self._rows_layout.insertWidget(self._rows_layout.count() - 1, row)
            self._rows[logical] = row
        self._axes = [(name, self._rows[name].slot)
                      for name in sorted(self._rows)]
        self._empty_label.setVisible(not self._rows)

    def axis_rows(self) -> dict[str, _AxisRow]:
        return dict(self._rows)

    # ==================================================================
    # Connection lifecycle (borrowed session — never our own)
    # ==================================================================

    def _on_role_status(self, role: str, status: str) -> None:
        if role != "positioner":
            return
        if status == "connected":
            instrument = self._instruments_dock.instrument("positioner")
            if instrument is not None:
                self._start_worker(instrument)
        else:
            self._stop_worker()
            for row in self._rows.values():
                row.set_connected(False)
                row.reset_position()
                row.set_status("—")
            self._update_stop_all()

    def _start_worker(self, instrument) -> None:
        self._stop_worker()
        self._instrument = instrument
        self._cmd_queue = queue.Queue()
        self._worker_thread = threading.Thread(
            target=self._worker_loop, args=(instrument, self._cmd_queue),
            name="positioner-dock-io", daemon=True)
        self._worker_thread.start()
        self._error_label.setVisible(False)
        for row in self._rows.values():
            row.set_connected(True)
            row.set_status("idle")
        self._enqueue("poll")           # immediate first readout
        if not self._run_active:
            self._poll_timer.start()
        self._update_stop_all()

    def _stop_worker(self) -> None:
        self._poll_timer.stop()
        thread = self._worker_thread
        cmd_queue = self._cmd_queue
        self._worker_thread = None
        self._cmd_queue = None
        self._instrument = None
        if cmd_queue is not None:
            self._drain(cmd_queue)
            cmd_queue.put(None)         # sentinel
        if thread is not None and thread.is_alive():
            thread.join(timeout=_JOIN_TIMEOUT_S)

    def shutdown(self) -> None:
        """Stop the worker (joined) — call before InstrumentsDock
        disconnect_all() on window close."""
        self._stop_worker()
        self._update_stop_all()

    # ==================================================================
    # Command queue (GUI side)
    # ==================================================================

    def _enqueue(self, *cmd) -> None:
        cmd_queue = self._cmd_queue
        if cmd_queue is None:
            return
        with self._pending_lock:
            self._outstanding += 1
        cmd_queue.put(tuple(cmd))

    def _drain(self, cmd_queue: queue.Queue) -> None:
        while True:
            try:
                cmd_queue.get_nowait()
            except queue.Empty:
                return
            with self._pending_lock:
                self._outstanding -= 1

    def _on_poll_tick(self) -> None:
        if self._instrument is None or self._run_active:
            return
        with self._pending_lock:
            busy = self._outstanding > 0
        if not busy:
            self._enqueue("poll")

    # ---- row actions ---------------------------------------------------

    def _on_row_move(self, logical: str, target_deg: float) -> None:
        row = self._rows.get(logical)
        if row is not None:
            self._enqueue("move", row.slot, float(target_deg))

    def _on_row_enable(self, logical: str, want_enabled: bool) -> None:
        row = self._rows.get(logical)
        if row is not None:
            self._enqueue("enable" if want_enabled else "disable", row.slot)

    def _on_row_stop(self, logical: str) -> None:
        row = self._rows.get(logical)
        if row is not None:
            self._enqueue("stop", row.slot)

    def _on_stop_all(self) -> None:
        if self._run_active:
            # The run owns the bench: use its abort path (RF off + verified,
            # full safe-stop accounting), not a bare *ABOR.
            self.abort_requested.emit()
            return
        instrument = self._instrument
        if instrument is None:
            return
        try:
            instrument.abort_motion()   # contract: any-thread, non-blocking
        except Exception as exc:        # noqa: BLE001 — surface, never crash
            self._on_worker_error(
                f"abort_motion failed: {type(exc).__name__}: {exc}")
        if self._cmd_queue is not None:
            self._drain(self._cmd_queue)
        for row in self._rows.values():
            row.set_status("STOP ALL sent (abort_motion)")

    # ==================================================================
    # Worker thread — the ONLY place blocking driver I/O happens
    # ==================================================================

    def _worker_loop(self, instrument, cmd_queue: queue.Queue) -> None:
        while True:
            cmd = cmd_queue.get()
            if cmd is None:
                return
            try:
                self._execute(instrument, cmd)
            except Exception as exc:    # noqa: BLE001 — report, keep serving
                self._bridge.worker_error.emit(
                    f"{type(exc).__name__}: {exc}")
            finally:
                with self._pending_lock:
                    self._outstanding -= 1

    def _execute(self, instrument, cmd: tuple) -> None:
        bridge = self._bridge
        kind = cmd[0]
        if kind == "poll":
            for logical, slot in self._axes:   # plain data, GUI-safe
                bridge.position_changed.emit(
                    logical, float(instrument.get_position(slot)))
        elif kind == "enable":
            slot = cmd[1]
            instrument.enable_axis(slot)
            bridge.axis_status.emit(self._logical_for(slot), "axis enabled")
        elif kind == "disable":
            slot = cmd[1]
            instrument.disable_axis(slot)
            bridge.axis_status.emit(self._logical_for(slot), "axis disabled")
        elif kind == "stop":
            slot = cmd[1]
            instrument.stop_axis(slot)
            logical = self._logical_for(slot)
            bridge.axis_status.emit(logical, "stopped")
            bridge.position_changed.emit(
                logical, float(instrument.get_position(slot)))
        elif kind == "move":
            slot, target_deg = cmd[1], float(cmd[2])
            logical = self._logical_for(slot)
            bridge.axis_status.emit(logical, f"moving to {target_deg:.2f}°")
            try:
                # Blocking: services the ELE-IPC keep-alive internally
                # (C-06); raises rather than silently timing out.
                instrument.move_absolute(slot, target_deg, wait=True)
            except (MotionTimeout, AbortRequested) as exc:
                bridge.axis_status.emit(
                    logical, f"{type(exc).__name__}: {exc}")
            else:
                bridge.axis_status.emit(logical, "move complete")
            bridge.position_changed.emit(
                logical, float(instrument.get_position(slot)))

    def _logical_for(self, slot: int) -> str:
        for logical, axis_slot in self._axes:
            if axis_slot == slot:
                return logical
        return str(slot)

    # ==================================================================
    # Bridge handlers (GUI thread, queued delivery)
    # ==================================================================

    def _on_position_changed(self, logical: str, deg: float) -> None:
        if self._run_active:
            # Queued delivery can lag the run lock: a stale poll result
            # must not overwrite the executor-driven readout (the run's
            # motion events are authoritative while it owns the bench).
            return
        row = self._rows.get(logical)
        if row is not None:
            row.set_position(deg)

    def _on_axis_status(self, logical: str, text: str) -> None:
        if self._run_active:
            return
        row = self._rows.get(logical)
        if row is not None:
            row.set_status(text)

    def _on_worker_error(self, text: str) -> None:
        self._error_label.setText(text)
        self._error_label.setVisible(True)

    # ==================================================================
    # Run gating (router = the ONE executor input)
    # ==================================================================

    def attach_router(self, router) -> None:
        router.state_changed.connect(self._on_state_changed)
        router.motion.connect(self._on_motion)

    def _on_state_changed(self, event: dict) -> None:
        to_state = event.get("payload", {}).get("to")
        if to_state in _ACTIVE_STATES:
            self._set_run_active(True)
        elif to_state in _INACTIVE_STATES:
            self._set_run_active(False)

    def _set_run_active(self, active: bool) -> None:
        if active == self._run_active:
            return
        self._run_active = active
        self._banner.setVisible(active)
        for row in self._rows.values():
            row.set_locked(active)
        if active:
            self._poll_timer.stop()
        elif self._instrument is not None:
            self._poll_timer.start()
        self._update_stop_all()

    def _on_motion(self, event: dict) -> None:
        """During a run the readouts follow executor motion events.
        ``axis`` is the LOGICAL name (event contract)."""
        payload = event.get("payload", {})
        row = self._rows.get(payload.get("axis"))
        if row is None:
            return
        position = payload.get("position_deg")
        if position is None and payload.get("event") == "move_started":
            position = payload.get("target_deg")
        if position is not None:
            row.set_position(float(position))
        kind = payload.get("event")
        if kind:
            row.set_status(f"run: {kind}")

    # ==================================================================

    def _update_stop_all(self) -> None:
        # Safety control: armed whenever there is anything to stop — a
        # live manual session OR an active run (routed to the run abort).
        self._stop_all_btn.setEnabled(
            self._run_active or self._instrument is not None)
