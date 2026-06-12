"""MockPositioner — Positioner mock with state tracking.

Tracked state (mock rule 3): positions (dict axis->deg), in_motion
(dict axis->bool), aborted (bool), triggers_configured (bool); plus
enabled_axes, triggers_enabled, slew_velocities and trigger parameters.

Motion model: move_absolute() marks the axis in motion and records the
pending target; the target is committed by wait_motion_complete() (called
internally when wait=True). abort_motion() drops pending targets — an
aborted move never reaches `positions`, mirroring the discarded-point rule.

Abort semantics mirror the real adapter: when the abort event is set
inside a blocking motion call, the mock calls abort_motion() first, then
raises AbortRequested.

Inject faults={"wait_motion_complete": MotionTimeout("stuck axis")} to
exercise timeout paths.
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

    def disable_triggers(self) -> None:
        self._io("disable_triggers")
        self.triggers_enabled = False
