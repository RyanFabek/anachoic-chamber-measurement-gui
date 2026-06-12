"""
SRM3006Adapter — SafetyLogger adapter over the legacy srm_safety_logger.py
driver.

SRM-3006 protocol landmines handled by the legacy driver and preserved here:
  * semicolon command terminator;
  * responses carry the error code LAST (parse_response);
  * the overdriven flag PROPAGATES on every ChannelReading — a flagged
    reading is returned flagged, never silently dropped.

The SRM has no SCPI-style queryable error queue; each command returns its
own error code. This adapter records every nonzero command error and
get_errors() drains that local queue (the closest faithful mapping to the
ABC's "drain the instrument error queue").

Units: the legacy driver already speaks Hz for channel bounds/RBW and the
instrument reports V/m — passthrough, no conversion needed (C-01).
"""

from __future__ import annotations

import logging
import threading

from contracts.interfaces import (
    ChannelReading,
    InstrumentConnectionError,
    InstrumentError,
    SafetyLogger,
)

from ..srm_safety_logger import SRM3006SafetyLogger
from ._common import check_abort, translate_io_errors

log = logging.getLogger(__name__)


class SRM3006Adapter(SafetyLogger):
    """Narda SRM-3006 selective radiation meter behind the SafetyLogger ABC."""

    name = "SRM-3006"

    def __init__(self, serial_port: str, baudrate: int = 115200,
                 timeout_s: float = 3.0,
                 abort_event: threading.Event | None = None,
                 options: dict | None = None):
        self._driver = SRM3006SafetyLogger(port=serial_port,
                                           baudrate=baudrate)
        self.timeout_s = timeout_s
        self.abort_event = abort_event
        self.options = dict(options or {})
        self._connected = False
        self._pending_errors: list[str] = []

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _command(self, command: str) -> tuple[list, int]:
        """Send a command, parse (data, error_code), record nonzero errors."""
        with translate_io_errors(self.name, f"command {command.split()[0]!r}"):
            response = self._driver.send_command(command)
            data, error = self._driver.parse_response(response)
        if error != 0:
            self._pending_errors.append(
                f"{command.split()[0]}: error {error}")
        return data, error

    # ------------------------------------------------------------------
    # Instrument lifecycle
    # ------------------------------------------------------------------

    def connect(self) -> None:
        if self._connected:
            return
        with translate_io_errors(self.name, "connect"):
            ok = self._driver.connect()
        if not ok:
            raise InstrumentConnectionError(
                f"[{self.name}] could not open serial port "
                f"{self._driver.port}")
        with translate_io_errors(self.name, "connect"):
            self._driver.ser.timeout = self.timeout_s
        _, error = self._command("REMOTE ON")
        if error != 0:
            self.disconnect()
            raise InstrumentConnectionError(
                f"[{self.name}] REMOTE ON failed (error {error})")
        self._connected = True

    def disconnect(self) -> None:
        try:
            self._driver.disconnect()  # sends REMOTE OFF, closes port
        except Exception:  # noqa: BLE001 — disconnect MUST NOT raise
            log.warning("[%s] disconnect raised; swallowed per contract",
                        self.name, exc_info=True)
        finally:
            self._connected = False

    def is_connected(self) -> bool:
        return self._connected

    def ping(self) -> bool:
        if not self._connected:
            return False
        try:
            response = self._driver.send_command("REMOTE ON")  # idempotent
            _, error = self._driver.parse_response(response)
            return error == 0
        except Exception:  # noqa: BLE001 — ping returns False, never raises
            return False

    def get_errors(self) -> list[str]:
        drained = self._pending_errors[:]
        self._pending_errors.clear()
        return drained

    # ------------------------------------------------------------------
    # SafetyLogger
    # ------------------------------------------------------------------

    def load_service_table(self,
                           channels: list[tuple[str, float, float, float]],
                           table_name: str) -> None:
        """Create + select the table, enter SAFETY mode, set V/m units.

        channels: (name, freq_low_hz, freq_high_hz, rbw_hz) — already Hz,
        passed through unchanged.
        """
        check_abort(self.abort_event, self.name)
        with translate_io_errors(self.name, "create_service_table"):
            ok = self._driver.create_service_table(list(channels), table_name)
        if not ok:
            raise InstrumentError(
                f"[{self.name}] create_service_table({table_name!r}) failed")

        check_abort(self.abort_event, self.name)
        with translate_io_errors(self.name, "select_service_table"):
            ok = self._driver.select_service_table(table_name)
        if not ok:
            raise InstrumentError(
                f"[{self.name}] select_service_table({table_name!r}) failed")

        check_abort(self.abort_event, self.name)
        with translate_io_errors(self.name, "set_safety_mode"):
            ok = self._driver.set_safety_mode()
        if not ok:
            raise InstrumentError(f"[{self.name}] MODE SAFETY failed")

        check_abort(self.abort_event, self.name)
        with translate_io_errors(self.name, "set_unit_vm"):
            ok = self._driver.set_unit_vm()
        if not ok:
            raise InstrumentError(f"[{self.name}] UNIT V/m failed")

    def start_measurement(self) -> None:
        check_abort(self.abort_event, self.name)
        with translate_io_errors(self.name, "start_measurement"):
            ok = self._driver.start_measurement()
        if not ok:
            raise InstrumentError(f"[{self.name}] MEAS_START failed")

    def stop_measurement(self) -> None:
        with translate_io_errors(self.name, "stop_measurement"):
            ok = self._driver.stop_measurement()
        if not ok:
            raise InstrumentError(f"[{self.name}] MEAS_STOP failed")

    def read_channels(self) -> list[ChannelReading]:
        check_abort(self.abort_event, self.name)
        with translate_io_errors(self.name, "read_channels"):
            measurements = self._driver.get_safety_measurements()
        if measurements is None:
            raise InstrumentError(
                f"[{self.name}] SAFETY? ACT read failed (error response "
                f"or unparseable data)")
        # Overdriven flag propagates on every reading — never dropped.
        return [
            ChannelReading(
                channel=str(m["channel"]),
                value=float(m["power_vm"]),
                unit="V/m",
                noise_flag=str(m["noise_flag"]),
                overdriven=bool(m["overdriven"]),
                freq_min_hz=float(m["freq_min_hz"]),
                freq_max_hz=float(m["freq_max_hz"]),
                rbw_hz=float(m["rbw_hz"]),
            )
            for m in measurements
        ]
