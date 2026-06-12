"""MockPositioner — Positioner mock with state tracking.

Tracked state (mock rule 3): positions (dict axis->deg), in_motion
(dict axis->bool), aborted (bool), triggers_configured (bool); plus
enabled_axes, triggers_enabled, slew_velocities, trigger parameters and
pulses_emitted.

Motion model: move_absolute() marks the axis in motion and records the
pending target; the target is committed by wait_motion_complete() (called
internally when wait=True). abort_motion() drops pending targets — an
aborted move never reaches `positions`, mirroring the discarded-point rule.

Abort semantics mirror the real adapter: when the abort event is set
inside a blocking motion call, the mock calls abort_motion() first, then
raises AbortRequested.

Hardware-trigger pulse model (C-12, deterministic):

* configure_position_triggers() stores the parameters and does NOT enable.
* enable_triggers() sets triggers_enabled and RESETS pulses_emitted to 0;
  disable_triggers() clears triggers_enabled but PRESERVES pulses_emitted
  so post-arc assertions can read it.
* When a move COMMITS (wait_motion_complete) on the trigger-configured
  axis while triggers_enabled, pulses_emitted increases by the number of
  configured trigger positions crossed: trigger positions are
  p_k = start_deg + k*increment_deg stepping toward stop_deg for
  k = 0 .. floor(|stop_deg - start_deg| / increment_deg), and a move from
  `a` to `b` counts every p_k inside the closed interval
  [min(a, b), max(a, b)] (1e-9 deg tolerance).
* Consequently a full-arc move start_deg -> stop_deg emits exactly
  floor((stop_deg - start_deg) / increment_deg) + 1 pulses — e.g. 72 for
  -180..175 step 5 — and a partial test arc of N increments starting at
  start_deg emits N + 1 pulses.
* Aborted/stopped moves never commit, so they emit no pulses (the partial
  capture is the executor's to discard). increment_deg <= 0 emits nothing.

Inject faults={"wait_motion_complete": MotionTimeout("stuck axis")} to
exercise timeout paths; all trigger methods honor fault injection too
(e.g. faults={"enable_triggers": InstrumentError(...)}).
"""

from __future__ import annotations

import threading

from contracts.interfaces import AbortRequested, Positioner

from ._base import MockInstrumentBase

# Axis status word bits (mirror ELEIPCController constants)
_STAT_INSTALLED = 0x0001
_STAT_ENABLED = 0x0020
_STAT_IN_MOTION = 0x0080


class MockPositioner(MockInstrumentBase, Positioner):

    name = "MockPositioner"

    def __init__(self, latency_s: float = 0.0, faults: dict | None = None,
                 abort_event: threading.Event | None = None,
                 errors: list[str] | None = None,
                 axis_map: dict | None = None):
        super().__init__(latency_s=latency_s, faults=faults,
                         abort_event=abort_event, errors=errors)
        #: bench-profile axis name -> axis number (e.g. {"az": 1, "el": 2})
        self.axis_map: dict = dict(axis_map) if axis_map else {}
        self.positions: dict[int, float] = {}
        self.in_motion: dict[int, bool] = {}
        self.aborted = False
        self.triggers_configured = False
        self.triggers_enabled = False
        self.enabled_axes: set[int] = set()
        self.slew_velocities: dict[int, float] = {}
        self.trigger_params: dict | None = None
        #: pulses emitted since the last enable_triggers() (see module
        #: docstring for the exact crossing model).
        self.pulses_emitted = 0
        self._pending: dict[int, float] = {}

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _check_abort_motion(self, method: str) -> None:
        """Mirror the real adapter: *ABOR first, then AbortRequested."""
        if self.abort_event is not None and self.abort_event.is_set():
            self.abort_motion()
            raise AbortRequested(
                f"[{self.name}] abort requested during {method}")

    def _count_pulses(self, axis: int, from_deg: float,
                      to_deg: float) -> int:
        """Trigger positions crossed by a committed move (module docstring).

        Deterministic: counts p_k = start + k*increment (stepping toward
        stop) lying within the closed swept interval [from, to], with a
        1e-9 deg tolerance against float drift.
        """
        params = self.trigger_params
        if (not self.triggers_enabled or params is None
                or params["axis"] != axis):
            return 0
        increment = params["increment_deg"]
        if increment <= 0:
            return 0
        start, stop = params["start_deg"], params["stop_deg"]
        span = abs(stop - start)
        sign = 1.0 if stop >= start else -1.0
        k_max = int((span + 1e-9) // increment)
        lo = min(from_deg, to_deg) - 1e-9
        hi = max(from_deg, to_deg) + 1e-9
        return sum(
            1 for k in range(k_max + 1)
            if lo <= start + sign * k * increment <= hi)

    # ------------------------------------------------------------------
    # Axis enable / status
    # ------------------------------------------------------------------

    def enable_axis(self, axis: int) -> None:
        self._io("enable_axis")
        self.enabled_axes.add(axis)

    def disable_axis(self, axis: int) -> None:
        self._io("disable_axis")
        self.enabled_axes.discard(axis)

    def get_position(self, axis: int) -> float:
        self._io("get_position")
        return self.positions.get(axis, 0.0)

    def get_axis_status(self, axis: int) -> int:
        self._io("get_axis_status")
        status = _STAT_INSTALLED
        if axis in self.enabled_axes:
            status |= _STAT_ENABLED
        if self.in_motion.get(axis, False):
            status |= _STAT_IN_MOTION
        return status

    # ------------------------------------------------------------------
    # Motion
    # ------------------------------------------------------------------

    def move_absolute(self, axis: int, position_deg: float,
                      direction: str = "A", wait: bool = True,
                      timeout_s: float = 60.0) -> None:
        self._fault("move_absolute")
        self._check_abort_motion("move_absolute")
        self.in_motion[axis] = True
        self._pending[axis] = float(position_deg)
        if wait:
            self.wait_motion_complete(timeout_s=timeout_s)

    def wait_motion_complete(self, timeout_s: float = 60.0) -> None:
        self._io("wait_motion_complete")  # latency = simulated travel time
        self._check_abort_motion("wait_motion_complete")
        for axis, target in self._pending.items():
            self.pulses_emitted += self._count_pulses(
                axis, self.positions.get(axis, 0.0), target)
            self.positions[axis] = target
            self.in_motion[axis] = False
        self._pending.clear()

    def stop_axis(self, axis: int) -> None:
        self._io("stop_axis")
        # Graceful stop: the pending target is dropped, position holds.
        self._pending.pop(axis, None)
        self.in_motion[axis] = False

    def abort_motion(self) -> None:
        # Hard stop, all axes. MUST NOT block: fault check only, no latency.
        self._fault("abort_motion")
        self.aborted = True
        self._pending.clear()  # aborted targets are never committed
        for axis in self.in_motion:
            self.in_motion[axis] = False

    def set_slew_velocity(self, axis: int, deg_per_s: float) -> None:
        self._io("set_slew_velocity")
        self.slew_velocities[axis] = float(deg_per_s)

    # ------------------------------------------------------------------
    # Position-based hardware triggers
    # ------------------------------------------------------------------

    def configure_position_triggers(self, axis: int, start_deg: float,
                                    stop_deg: float,
                                    increment_deg: float) -> None:
        self._io("configure_position_triggers")
        self.trigger_params = {
            "axis": axis,
            "start_deg": float(start_deg),
            "stop_deg": float(stop_deg),
            "increment_deg": float(increment_deg),
        }
        self.triggers_configured = True
        # Contract: configuring does NOT enable.

    def enable_triggers(self) -> None:
        self._io("enable_triggers")
        self.triggers_enabled = True
        self.pulses_emitted = 0  # fresh arc

    def disable_triggers(self) -> None:
        self._io("disable_triggers")
        self.triggers_enabled = False
        # pulses_emitted is preserved for post-arc assertions.
