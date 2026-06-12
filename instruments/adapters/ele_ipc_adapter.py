"""
ELEIPCAdapter — Positioner adapter over the legacy ele_ipc_controller.py
driver.

C-06 (landmine, encoded as contract): the ELE-IPC halts motion if it does
not receive a command at least every 3 seconds. The keep-alive is serviced
INSIDE the blocking calls here — wait_motion_complete() polls *STB? (which
doubles as the keep-alive) every KEEPALIVE_POLL_S <= 2 s. Callers never
manage keep-alive themselves.

wait_motion_complete() raises MotionTimeout — it never returns a bool
(the legacy driver's bool return is translated away here).

Abort: blocking motion methods poll the executor's abort event each poll
cycle; on abort they issue abort_motion() (*ABOR) FIRST, then raise
AbortRequested. The poll interval keeps abort latency well inside the
2-second abort budget.
"""

from __future__ import annotations

import logging
import threading
import time

from contracts.interfaces import (
    AbortRequested,
    InstrumentConnectionError,
    InstrumentError,
    MotionTimeout,
    Positioner,
)

from ..ele_ipc_controller import ELEIPCController
from ._common import translate_io_errors

log = logging.getLogger(__name__)

_VALID_DIRECTIONS = ("P", "N", "A")


class ELEIPCAdapter(Positioner):
    """NSI-MI ELE-IPC position controller behind the Positioner ABC."""

    name = "ELE-IPC"

    #: Poll/keep-alive interval inside blocking motion calls. MUST stay
    #: <= 2 s: the ELE-IPC halts motion after 3 s of command silence (C-06),
    #: and the abort budget is 2 s end-to-end.
    KEEPALIVE_POLL_S = 0.5

    def __init__(self, ip: str, port: int = 850, timeout_s: float = 5.0,
                 abort_event: threading.Event | None = None,
                 options: dict | None = None):
        self._driver = ELEIPCController(ip_address=ip, port=port,
                                        timeout=timeout_s)
        self.abort_event = abort_event
        self.options = dict(options or {})

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _check_abort_motion(self) -> None:
        """On abort: hard-stop all axes FIRST, then raise AbortRequested."""
        if self.abort_event is not None and self.abort_event.is_set():
            try:
                self.abort_motion()
            finally:
                raise AbortRequested(f"[{self.name}] abort requested — "
                                     f"*ABOR issued")

    # ------------------------------------------------------------------
    # Instrument lifecycle
    # ------------------------------------------------------------------

    def connect(self) -> None:
        if self._driver.connected:
            return
        with translate_io_errors(self.name, "connect"):
            ok = self._driver.connect()
        if not ok:
            raise InstrumentConnectionError(
                f"[{self.name}] connection to "
                f"{self._driver.ip_address}:{self._driver.port} failed")

    def disconnect(self) -> None:
        try:
            self._driver.disconnect()
        except Exception:  # noqa: BLE001 — disconnect MUST NOT raise
            log.warning("[%s] disconnect raised; swallowed per contract",
                        self.name, exc_info=True)

    def is_connected(self) -> bool:
        return bool(self._driver.connected)

    def ping(self) -> bool:
        if not self._driver.connected:
            return False
        try:
            return bool(self._driver.query("*IDN?"))
        except Exception:  # noqa: BLE001 — ping returns False, never raises
            return False

    def get_errors(self) -> list[str]:
        with translate_io_errors(self.name, "get_errors"):
            return self._driver.check_errors()

    # ------------------------------------------------------------------
    # Axis enable / status
    # ------------------------------------------------------------------

    def enable_axis(self, axis: int) -> None:
        with translate_io_errors(self.name, f"enable_axis({axis})"):
            # SELE is required for sequential axes and harmless for
            # simultaneous ones, so always select first.
            self._driver.select_axis(axis)
            self._driver.enable_axis(axis)

    def disable_axis(self, axis: int) -> None:
        with translate_io_errors(self.name, f"disable_axis({axis})"):
            self._driver.disable_axis(axis)

    def get_position(self, axis: int) -> float:
        with translate_io_errors(self.name, f"get_position({axis})"):
            return self._driver.get_position(axis)

    def get_axis_status(self, axis: int) -> int:
        with translate_io_errors(self.name, f"get_axis_status({axis})"):
            return self._driver.get_axis_status(axis)

    # ------------------------------------------------------------------
    # Motion
    # ------------------------------------------------------------------

    def move_absolute(self, axis: int, position_deg: float,
                      direction: str = "A", wait: bool = True,
                      timeout_s: float = 60.0) -> None:
        if direction not in _VALID_DIRECTIONS:
            raise InstrumentError(
                f"[{self.name}] invalid direction {direction!r} "
                f"(must be one of {_VALID_DIRECTIONS})")
        self._check_abort_motion()
        with translate_io_errors(self.name, f"move_absolute({axis})"):
            # Issue TYPE/POSI/ENAB only; the blocking wait (keep-alive,
            # abort polling, MotionTimeout) is owned by this adapter.
            self._driver.move_absolute(axis, position_deg,
                                       direction=direction, wait=False)
        if wait:
            self.wait_motion_complete(timeout_s=timeout_s)

    def wait_motion_complete(self, timeout_s: float = 60.0) -> None:
        deadline = time.monotonic() + timeout_s
        while True:
            self._check_abort_motion()

            # *STB? doubles as the <=3 s keep-alive required by the manual
            # (C-06) — every loop iteration services it.
            with translate_io_errors(self.name,
                                     "motion status poll (keep-alive)"):
                status = self._driver.get_status()

            if status & ELEIPCController.STATUS_MOTION_COMPLETE:
                return
            if not (status & ELEIPCController.STATUS_MOTION_IN_PROGRESS):
                return

            if time.monotonic() >= deadline:
                raise MotionTimeout(
                    f"[{self.name}] motion did not complete within "
                    f"{timeout_s:.1f} s")

            time.sleep(min(self.KEEPALIVE_POLL_S,
                           max(0.0, deadline - time.monotonic())))

    def stop_axis(self, axis: int) -> None:
        with translate_io_errors(self.name, f"stop_axis({axis})"):
            self._driver.stop_axis(axis)

    def abort_motion(self) -> None:
        """Hard stop, all axes (*ABOR). Non-blocking; thread-safe write."""
        with translate_io_errors(self.name, "abort_motion"):
            self._driver.abort()

    def set_slew_velocity(self, axis: int, deg_per_s: float) -> None:
        with translate_io_errors(self.name, f"set_slew_velocity({axis})"):
            self._driver.set_slew_velocity(axis, deg_per_s)

    # ------------------------------------------------------------------
    # Position-based hardware triggers
    # ------------------------------------------------------------------

    def configure_position_triggers(self, axis: int, start_deg: float,
                                    stop_deg: float,
                                    increment_deg: float) -> None:
        with translate_io_errors(self.name, "configure_position_triggers"):
            # Contract: programs the trigger output but does NOT enable it.
            self._driver.configure_triggers(axis, start_deg, stop_deg,
                                            increment_deg, enable=False)

    def enable_triggers(self) -> None:
        with translate_io_errors(self.name, "enable_triggers"):
            self._driver.enable_triggers()

    def disable_triggers(self) -> None:
        with translate_io_errors(self.name, "disable_triggers"):
            self._driver.disable_triggers()
