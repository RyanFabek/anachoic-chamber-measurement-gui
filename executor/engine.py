"""RunEngine — the single-run executor state machine.

Implements contracts/executor_events.md exactly:

- worker thread (QThread when a Qt binding exists, a threading fallback
  otherwise); every instrument call happens in run();
- UI -> engine: pause_event / abort_event (threading.Event) + resume();
- engine -> UI: one signal, event_emitted(dict), payload identical to
  the events.jsonl line (event.schema.json);
- pause is a recoverable abort (C-09); abort budget 2.0 s, audited.

The engine is written against the ABCs in contracts/interfaces.py only;
it never imports or constructs a concrete driver.  Instruments arrive
pre-built as {role: Instrument}.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

from contracts.interfaces import (
    AbortRequested,
    InstrumentError,
    SignalSource,
    TriggerCountMismatch,
    VerificationError,
)

from ._qt_compat import Signal, ThreadBase
from .block_runner import BlockRunner, count_points
from .errors import AbortControl, ExecutorError, PauseControl
from .persistence import (
    CANONICAL_COLUMNS,
    DataWriter,
    EventLog,
    new_run_id,
    utc_now_iso,
    write_json_atomic,
)
from .preflight import run_preflight

TERMINAL_STATES = ("completed", "safe_stopped", "failed")

#: Abort budget (seconds) from request to safe, audited in abort_info.
ABORT_BUDGET_S = 2.0

_POLL_S = 0.01


class RunEngine(ThreadBase):
    """Executes one (sequence, bench_profile) pair to a terminal state."""

    event_emitted = Signal(dict)

    def __init__(self, instruments: dict, sequence: dict, bench_profile: dict,
                 *, runs_dir, operator_note: str = "",
                 queue_item_id: str | None = None,
                 preflight_overrides: list[str] | None = None,
                 parent=None) -> None:
        super().__init__(parent)
        self.instruments = dict(instruments)
        self.sequence = sequence
        self.bench_profile = bench_profile
        self.operator_note = operator_note
        self.queue_item_id = queue_item_id
        self.preflight_overrides = list(preflight_overrides or [])

        # C-11: run_id doubles as the run directory name; the engine
        # creates runs_dir/<run_id>/ itself — callers never compose or
        # reassign run directories.
        self.run_id = new_run_id()
        self.runs_dir = Path(runs_dir)
        self.run_dir = self.runs_dir / self.run_id
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.state = "idle"
        self.points_done = 0
        self.points_total = count_points(sequence["blocks"])

        # UI -> engine control surface (executor_events.md threading model)
        self.pause_event = self._pause_event = threading.Event()
        self.abort_event = self._abort_event = threading.Event()
        self.resume_event = self._resume_event = threading.Event()

        # Worker-side bookkeeping
        self.events: EventLog | None = None
        self.csv: DataWriter | None = None
        self._frames: list[dict] = []          # live loop frames (cursor source)
        self._current_block_id: str | None = None
        self._enabled_axes: set[str] = set()
        self._at_safe_hold = threading.Event() # set only while parked in paused
        self._preflight: dict | None = None
        self._cursor: dict | None = None
        self._abort_info: dict | None = None
        self._rf_restore: set[str] = set()
        self._held_path: list = []
        # True when a hardware arc already emitted its own point_discarded
        # (with the discarded-sample count) — suppresses the generic one.
        self._hw_discard_emitted = False
        self._created_at = utc_now_iso()
        self._started_at: str | None = None
        self._ended_at: str | None = None
        self._paused_total_s = 0.0
        self._start_consumed = False  # single-run guard (see start())

    # ------------------------------------------------------------------
    # Control surface (callable from any thread)
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Begin the single run. A RunEngine executes exactly once
        (executor_events.md rule 8: terminal states never re-enter the
        machine) — restarting a finished engine would reuse run_dir,
        reset the seq counter and corrupt the artifacts. Construct a new
        engine for a new run."""
        if self._start_consumed:
            raise ExecutorError(
                f"RunEngine is single-run (state={self.state!r}); "
                "construct a new RunEngine for a new run", fatal=True)
        self._start_consumed = True
        super().start()

    def pause(self) -> None:
        self.pause_event.set()

    def abort(self) -> None:
        self.abort_event.set()
        # Pre-emptive hard stop per executor_events.md rule 2:
        # abort_motion() is contractually non-blocking and thread-safe.
        positioner = self.instruments.get("positioner")
        if positioner is not None:
            try:
                positioner.abort_motion()
            except Exception:  # noqa: BLE001 — cooperative path still runs
                pass

    def resume(self) -> None:
        """Valid only in paused (executor_events.md threading model)."""
        if self.state == "paused":
            self.resume_event.set()

    def wait(self, timeout_s: float | None = None) -> bool:
        """Block until the run reaches a terminal state OR a stable
        paused hold (so callers can inspect the paused run, then
        resume() or abort and wait() again).
        """
        deadline = None if timeout_s is None else time.monotonic() + timeout_s
        while self.isRunning():
            if (self._at_safe_hold.is_set()
                    and not self.abort_event.is_set()
                    and not self.resume_event.is_set()):
                return True
            if deadline is not None and time.monotonic() >= deadline:
                return False
            time.sleep(_POLL_S)
        return True

    # ------------------------------------------------------------------
    # Worker thread
    # ------------------------------------------------------------------

    def run(self) -> None:  # noqa: PLR0912 — the state machine lives here
        try:
            self._run_impl()
        except Exception as exc:  # noqa: BLE001 — last-resort safety net
            try:
                self.events.emit("error", {
                    "error_class": type(exc).__name__,
                    "message": str(exc),
                    "block_id": self._current_block_id,
                    "fatal": True,
                })
                if self.state not in TERMINAL_STATES:
                    self._try_make_safe()
                    self._set_state("failed", reason="internal error")
                    self._finish("failed")
            except Exception:  # noqa: BLE001
                pass
        finally:
            if self.csv is not None:
                self.csv.close()
            if self.events is not None:
                self.events.close()

    def _run_impl(self) -> None:
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.events = EventLog(self.run_dir / "events.jsonl",
                               mirror=self.event_emitted.emit)
        self.csv = DataWriter(self.run_dir / "data.csv", CANONICAL_COLUMNS)
        self._write_record("created")

        # idle -> preflight
        self._set_state("preflight", reason="run loaded")
        self._write_record("preflight")
        passed, checks, applied_overrides = run_preflight(
            self.instruments, self.sequence, self.bench_profile,
            self.events.emit, overrides=self.preflight_overrides)
        self._preflight = {
            "passed": passed,
            "completed_at": utc_now_iso(),
            "checks": checks,
            "overrides": applied_overrides,
        }
        if not passed:
            self._set_state("failed", reason="preflight failed")
            self._finish("failed")
            return

        self._set_state("ready", reason="preflight passed")

        # ready -> running (start() is the operator's start action)
        self._started_at = utc_now_iso()
        self._set_state("running", reason="start")
        self._write_record("running")
        self.csv.start()

        runner = BlockRunner(self)
        self._runner = runner
        path: list | None = None
        try:
            while True:
                try:
                    runner.exec_blocks(self.sequence["blocks"], path)
                    break  # sequence body done
                except PauseControl as pc:
                    self._enter_pausing(pc, runner)
                    while True:
                        action = self._hold()
                        if action == "abort":
                            raise AbortControl("operator")
                        if self._do_resuming(runner):
                            break
                    path = self._held_path

            # running -> completing -> completed
            self._set_state("completing", reason="sequence body done")
            self._final_rf_off(runner)
            self._set_state("completed")
            self._finish("completed")

        except AbortControl as ac:
            self._abort_path(reason=ac.reason, detail=ac.detail)
        except AbortRequested as exc:
            self._abort_path(reason="operator", detail=str(exc))
        except (InstrumentError, ExecutorError) as exc:
            payload = {
                "error_class": type(exc).__name__,
                "message": str(exc),
                "block_id": getattr(exc, "block_id", None)
                or self._current_block_id,
                "fatal": True,
            }
            if isinstance(exc, TriggerCountMismatch):
                # C-12: the error event carries expected/received.
                payload["expected"] = exc.expected
                payload["received"] = exc.received
            self.events.emit("error", payload)
            self._abort_path(reason="instrument_error", detail=str(exc))

    # ------------------------------------------------------------------
    # Cooperative checkpoints
    # ------------------------------------------------------------------

    def _checkpoint(self) -> None:
        """Called between instrument operations (executor_events.md rule 2).

        Abort wins over pause.  PauseControl carries a snapshot of the
        live loop frames so the cursor reflects exactly where we stood.
        """
        if self.abort_event.is_set():
            raise AbortControl("operator")
        if self.pause_event.is_set():
            raise PauseControl(*self._snapshot())

    def _sleep(self, duration_s: float) -> None:
        """Interruptible sleep: never waits without an escape."""
        end = time.monotonic() + float(duration_s)
        while True:
            self._checkpoint()
            remaining = end - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(0.05, remaining))

    def _snapshot(self) -> tuple[list, dict | None]:
        path = [("loop", f["block_id"], f["index"]) for f in self._frames]
        current = self._current_block_id
        loop_ids = {f["block_id"] for f in self._frames}
        if current and current not in loop_ids:
            path.append(("block", current))
        step_target = None
        for frame in reversed(self._frames):
            if frame.get("axis") is not None and frame.get("target_deg") is not None:
                step_target = {"axis": frame["axis"],
                               "position_deg": float(frame["target_deg"])}
                break
        return path, step_target

    # ------------------------------------------------------------------
    # State + events
    # ------------------------------------------------------------------

    def _set_state(self, to: str, reason: str | None = None) -> None:
        payload = {"from": self.state, "to": to}
        if reason:
            payload["reason"] = reason
        self.state = to
        self.events.emit("state_changed", payload)

    def _emit_rf(self, role: str, state: str, verified: bool) -> None:
        self.events.emit("rf_state", {"role": role, "state": state,
                                      "verified": verified})

    def _sources(self):
        return [(role, inst) for role, inst in self.instruments.items()
                if isinstance(inst, SignalSource)]

    def axis_slot(self, axis: str) -> int:
        axis_map = ((self.bench_profile or {}).get("instruments", {})
                    .get("positioner", {}) or {}).get("axis_map") or {}
        if axis not in axis_map:
            raise ExecutorError(
                f"logical axis '{axis}' not in bench profile axis_map",
                fatal=True)
        return int(axis_map[axis])

    # ------------------------------------------------------------------
    # Pause / hold / resume (C-09: pause is a recoverable abort)
    # ------------------------------------------------------------------

    def _enter_pausing(self, pc: PauseControl, runner: BlockRunner) -> None:
        self._set_state("pausing", reason="operator pause")
        self.pause_event.clear()

        # (a) RF off, verified, for every source. A VerificationError here
        # means STILL RADIATING: it propagates and escalates to aborting
        # with reason=instrument_error (hard rule 3).
        rf_states: dict[str, str] = {}
        self._rf_restore = set(runner.rf_on_roles)
        for role, source in self._sources():
            try:
                source.disable_rf()
            except VerificationError:
                self._emit_rf(role, "off", False)
                raise
            self._emit_rf(role, "off", True)
            rf_states[role] = "off_verified"
            runner.rf_on_roles.discard(role)

        # (b) all axes stopped (graceful per-axis stop).
        positioner = self.instruments.get("positioner")
        held_position = None
        if positioner is not None:
            axes = self._enabled_axes or set(
                ((self.bench_profile or {}).get("instruments", {})
                 .get("positioner", {}) or {}).get("axis_map", {}))
            for axis in sorted(axes):
                slot = self.axis_slot(axis)
                positioner.stop_axis(slot)
                self.events.emit("motion", {
                    "axis": axis, "event": "stopped",
                    "target_deg": None,
                    "position_deg": positioner.get_position(slot),
                })
            if pc.step_target is not None:
                held_position = positioner.get_position(
                    self.axis_slot(pc.step_target["axis"]))

        # In-flight point: discarded, retaken on resume, never in data.csv.
        # A hardware arc emits its own point_discarded (with the
        # discarded-sample count) — exactly ONE event either way (C-12).
        if not self._hw_discard_emitted:
            self.events.emit("point_discarded", {
                "block_id": pc.innermost, "step_index": self.points_done,
            })
        self._hw_discard_emitted = False

        cursor = {
            "block_id": pc.innermost,
            "loop_indices": {entry[1]: entry[2] for entry in pc.path
                             if entry[0] == "loop"},
            "discarded_point": True,
            "held_position_deg": held_position,
            "paused_at": utc_now_iso(),
            "rf_state_on_pause": rf_states,
            "recorder_segment_open": False,
        }
        if pc.step_target is not None:
            cursor["step_target"] = pc.step_target
        self._cursor = cursor
        self._held_path = pc.path

        # Cursor persisted atomically BEFORE paused is reported (rule 4).
        self._write_record("paused")
        self._set_state("paused", reason="safe hold reached")

    def _hold(self) -> str:
        """Park in paused until resume or abort. Never waits without an
        escape: polls both events with a short timeout."""
        t0 = time.monotonic()
        self._at_safe_hold.set()
        try:
            while True:
                if self.abort_event.is_set():
                    self._at_safe_hold.clear()
                    return "abort"
                if self.resume_event.is_set():
                    # Clear hold first so wait() can't observe a stale hold
                    # after the resume request is consumed.
                    self._at_safe_hold.clear()
                    self.resume_event.clear()
                    return "resume"
                time.sleep(_POLL_S)
        finally:
            self._at_safe_hold.clear()
            self._paused_total_s += time.monotonic() - t0

    def _do_resuming(self, runner: BlockRunner) -> bool:
        """paused -> resuming -> running, or back to paused on failure."""
        self._set_state("resuming", reason="operator resume")
        try:
            # Mini pre-flight: re-ping every instrument before any command.
            for role, inst in self.instruments.items():
                if not inst.ping():
                    raise ExecutorError(
                        f"resume pre-flight failed: ping.{role}")
            # Re-enable RF (verified) for sources active at pause.
            for role in sorted(self._rf_restore):
                self.instruments[role].enable_rf()
                self._emit_rf(role, "on", True)
                runner.rf_on_roles.add(role)
            # Re-command the interrupted move.
            step_target = (self._cursor or {}).get("step_target")
            if step_target is not None:
                runner.move(step_target["axis"],
                            self.axis_slot(step_target["axis"]),
                            float(step_target["position_deg"]))
        except (InstrumentError, ExecutorError) as exc:
            self.events.emit("error", {
                "error_class": type(exc).__name__,
                "message": str(exc),
                "block_id": None,
                "fatal": False,
            })
            self._set_state("paused", reason="mini pre-flight failed")
            return False

        self._rf_restore = set()
        self._cursor = None  # cleared on successful resume
        self._set_state("running", reason="resumed")
        self._write_record("running")
        return True

    # ------------------------------------------------------------------
    # Abort / failure
    # ------------------------------------------------------------------

    def _abort_path(self, reason: str, detail: str = "") -> None:
        requested_at = utc_now_iso()
        t0 = time.monotonic()
        self._set_state("aborting", reason=reason)

        positioner_stopped = True
        positioner = self.instruments.get("positioner")
        if positioner is not None:
            try:
                positioner.abort_motion()  # hard stop, all axes, non-blocking
                self.events.emit("motion", {
                    "axis": "all", "event": "aborted",
                    "target_deg": None, "position_deg": None,
                })
            except Exception:  # noqa: BLE001
                positioner_stopped = False

        rf_off_verified = True
        for role, source in self._sources():
            try:
                source.disable_rf()
                self._emit_rf(role, "off", True)
            except VerificationError as exc:
                rf_off_verified = False
                self._emit_rf(role, "off", False)
                self.events.emit("error", {
                    "error_class": type(exc).__name__,
                    "message": f"RF off could not be verified: {exc}",
                    "block_id": None,
                    "fatal": True,
                })
            except Exception:  # noqa: BLE001
                rf_off_verified = False
                self._emit_rf(role, "off", False)

        time_to_safe_s = time.monotonic() - t0
        abort_info = {
            "requested_at": requested_at,
            "reason": reason,
            "rf_off_verified": rf_off_verified,
            "positioner_stopped": positioner_stopped,
            "time_to_safe_s": round(time_to_safe_s, 6),
        }
        if detail:
            abort_info["detail"] = detail
        self._abort_info = abort_info

        if reason == "operator" and rf_off_verified and positioner_stopped:
            self._set_state("safe_stopped", reason="abort complete")
            self._finish("safe_stopped")
        else:
            self._set_state("failed",
                            reason="unsafe abort" if not rf_off_verified
                            else reason)
            self._finish("failed")

    def _try_make_safe(self) -> None:
        """Best-effort safe state for the last-resort handler."""
        positioner = self.instruments.get("positioner")
        if positioner is not None:
            try:
                positioner.abort_motion()
            except Exception:  # noqa: BLE001
                pass
        for role, source in self._sources():
            try:
                source.disable_rf()
                self._emit_rf(role, "off", True)
            except Exception:  # noqa: BLE001
                self._emit_rf(role, "off", False)

    # ------------------------------------------------------------------
    # Completion
    # ------------------------------------------------------------------

    def _final_rf_off(self, runner: BlockRunner) -> None:
        """completing: final RF-off verify for every source."""
        for role, source in self._sources():
            source.disable_rf()
            self._emit_rf(role, "off", True)
            runner.rf_on_roles.discard(role)

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def _finish(self, status: str) -> None:
        self._ended_at = utc_now_iso()
        self._write_record(status)
        self.events.emit("run_summary", {
            "status": status,
            "points_done": self.points_done,
            "points_total": self.points_total,
            "paused_total_s": round(self._paused_total_s, 3),
        })

    def _write_record(self, status: str) -> None:
        record = {
            "schema_version": 1,
            "run_id": self.run_id,
            "status": status,
            "capture_mode": self.sequence["capture_mode"],
            "queue_item_id": self.queue_item_id,
            "operator_note": self.operator_note,
            "sequence": self.sequence,
            "bench_profile": self.bench_profile,
            "timing": {
                "created_at": self._created_at,
                "started_at": self._started_at,
                "ended_at": self._ended_at,
                "paused_total_s": round(self._paused_total_s, 3),
            },
            "resume_cursor": self._cursor,
            "abort_info": self._abort_info,
            "data_manifest": {
                "events_file": "events.jsonl",
                "rows_file": "data.csv",
                "columns": list(CANONICAL_COLUMNS),
                "row_count": self.csv.count if self.csv is not None else 0,
                "recorder_segments": list(
                    getattr(getattr(self, "_runner", None),
                            "recorder_segments", [])),
            },
        }
        if self._preflight is not None:
            record["preflight"] = self._preflight
        write_json_atomic(self.run_dir / "run.json", record)
