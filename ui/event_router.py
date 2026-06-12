"""
event_router.py — the UI's ONE input from a running executor.

The executor exposes a single Qt signal, ``event_emitted(dict)``, whose
payload validates against ``contracts/schemas/event.schema.json``. The
router connects to that signal, validates each event, and re-emits it on
a per-type Qt signal. Docks subscribe to the router; no dock ever touches
the executor (except the three threading.Events set from the toolbar).

Every event ``type`` in the v1.1 enum has a handler here. Per the v1.1
event contract (event.schema.json description, ADR-001), consumers MUST
ignore event types they do not recognize: an event whose type has no
handler is surfaced on ``unknown_event`` and otherwise dropped — the
router never raises on it.

Handler -> consumer map:

    state_changed    -> transport bar, run dock, pause/pre-flight dialogs,
                        plot docks (clear on ready->running), QueueRunner
    preflight_check  -> pre-flight dialog
    block_started    -> run dock
    block_finished   -> run dock
    step_started     -> run dock
    point_measured   -> plot docks (canonical row by name), run dock
    point_discarded  -> run dock, log dock
    rf_state         -> toolbar RF pill, run dock; off+unverified => alarm
    motion           -> run dock
    keepalive        -> run dock heartbeat indicator
    progress         -> transport bar (progress + ETA)
    log              -> log dock
    error            -> log dock (highlighted), main window alarm if fatal
    run_summary      -> results dock refresh
    trigger_capture  -> v1.1 (ADR-001): context "preflight" -> pre-flight
                        dialog (trigger.count test arc); context "run" ->
                        run log line ("arc capture az: 72/72")
"""

from __future__ import annotations

from PyQt6.QtCore import QObject, pyqtSignal

from ui.schemas import validator_for


class EventRouter(QObject):
    """Receives ``event_emitted(dict)``, validates, dispatches by type."""

    # ---- one Qt signal per frozen event type (payload = full event dict) --
    state_changed = pyqtSignal(dict)
    preflight_check = pyqtSignal(dict)
    block_started = pyqtSignal(dict)
    block_finished = pyqtSignal(dict)
    step_started = pyqtSignal(dict)
    point_measured = pyqtSignal(dict)
    point_discarded = pyqtSignal(dict)
    rf_state = pyqtSignal(dict)
    motion = pyqtSignal(dict)
    keepalive = pyqtSignal(dict)
    progress = pyqtSignal(dict)
    log = pyqtSignal(dict)
    error = pyqtSignal(dict)
    run_summary = pyqtSignal(dict)
    trigger_capture = pyqtSignal(dict)

    #: catch-all, emitted for every VALID event after the per-type signal
    event_received = pyqtSignal(dict)
    #: event of a type this router does not recognize — ignored per the
    #: v1.1 event contract (surfaced here for optional logging only)
    unknown_event = pyqtSignal(dict)
    #: (event_dict, reason) — schema-invalid input; logged, never dispatched
    invalid_event = pyqtSignal(dict, str)
    #: (expected_seq, got_seq) — gap in the per-run monotonic counter
    seq_gap = pyqtSignal(int, int)

    def __init__(self, parent: QObject | None = None,
                 validate: bool = True) -> None:
        super().__init__(parent)
        self._validate = validate
        self._validator = validator_for("event.schema.json")
        self._next_seq: int | None = None

        # type -> handler. Covers the v1.1 schema enum; a type without a
        # handler is IGNORED at route() time (v1.1 event contract:
        # consumers MUST ignore unknown event types), so an additive
        # contract bump cannot break the UI.
        self._handlers = {
            "state_changed": self._on_state_changed,
            "preflight_check": self._on_preflight_check,
            "block_started": self._on_block_started,
            "block_finished": self._on_block_finished,
            "step_started": self._on_step_started,
            "point_measured": self._on_point_measured,
            "point_discarded": self._on_point_discarded,
            "rf_state": self._on_rf_state,
            "motion": self._on_motion,
            "keepalive": self._on_keepalive,
            "progress": self._on_progress,
            "log": self._on_log,
            "error": self._on_error,
            "run_summary": self._on_run_summary,
            "trigger_capture": self._on_trigger_capture,
        }

    # ------------------------------------------------------------------
    # Entry point — connect executor.event_emitted to this slot.
    # ------------------------------------------------------------------

    def route(self, event: dict) -> None:
        if not isinstance(event, dict):
            self.invalid_event.emit({}, f"non-dict event: {event!r}")
            return
        handler = self._handlers.get(event.get("type"))
        if handler is None:
            # v1.1 event contract: consumers MUST ignore event types they
            # do not recognize (additive bumps must not break the UI).
            # Not validated — our schema copy cannot know future types.
            self.unknown_event.emit(event)
            return
        if self._validate and self._validator is not None:
            errors = list(self._validator.iter_errors(event))
            if errors:
                self.invalid_event.emit(
                    event, "; ".join(e.message for e in errors[:3]))
                return
        self._track_seq(event)
        handler(event)
        self.event_received.emit(event)

    def reset_run(self) -> None:
        """Call when a new run/executor is attached (seq restarts at 0)."""
        self._next_seq = None

    def _track_seq(self, event: dict) -> None:
        seq = event.get("seq")
        if not isinstance(seq, int):
            return
        if self._next_seq is not None and seq != self._next_seq:
            self.seq_gap.emit(self._next_seq, seq)
        self._next_seq = seq + 1

    # ------------------------------------------------------------------
    # One handler per frozen event type (no-ops simply re-emit).
    # ------------------------------------------------------------------

    def _on_state_changed(self, event: dict) -> None:
        self.state_changed.emit(event)

    def _on_preflight_check(self, event: dict) -> None:
        self.preflight_check.emit(event)

    def _on_block_started(self, event: dict) -> None:
        self.block_started.emit(event)

    def _on_block_finished(self, event: dict) -> None:
        self.block_finished.emit(event)

    def _on_step_started(self, event: dict) -> None:
        self.step_started.emit(event)

    def _on_point_measured(self, event: dict) -> None:
        self.point_measured.emit(event)

    def _on_point_discarded(self, event: dict) -> None:
        self.point_discarded.emit(event)

    def _on_rf_state(self, event: dict) -> None:
        self.rf_state.emit(event)

    def _on_motion(self, event: dict) -> None:
        self.motion.emit(event)

    def _on_keepalive(self, event: dict) -> None:
        self.keepalive.emit(event)

    def _on_progress(self, event: dict) -> None:
        self.progress.emit(event)

    def _on_log(self, event: dict) -> None:
        self.log.emit(event)

    def _on_error(self, event: dict) -> None:
        self.error.emit(event)

    def _on_run_summary(self, event: dict) -> None:
        self.run_summary.emit(event)

    def _on_trigger_capture(self, event: dict) -> None:
        self.trigger_capture.emit(event)

    # ------------------------------------------------------------------

    def handled_types(self) -> list[str]:
        """The event types this router dispatches (unlisted types are
        ignored gracefully per the v1.1 event contract)."""
        return sorted(self._handlers)
