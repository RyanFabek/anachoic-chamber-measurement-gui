"""
FPL1000Adapter — PointAnalyzer adapter over the legacy fpl1000.py driver.

Owns (per adapter rules):
  * Unit conversion: ABC speaks Hz / s (C-01); the legacy driver speaks
    MHz / kHz / ms. Conversions happen here and nowhere else.
  * Exception translation to contract exceptions.
  * Abort flag checks between I/O operations.

External-trigger capture: the FPL1000 bench unit has no BNC ext-trigger
capture path in the legacy driver; per the PointAnalyzer contract,
arm_external_trigger() raises InstrumentError (v1 executor is software
capture only, C-07).
"""

from __future__ import annotations

import logging
import threading

from contracts.interfaces import (
    InstrumentError,
    PointAnalyzer,
    TriggeredCapture,
)

from ..fpl1000 import FPL1000
from ._common import check_abort, translate_io_errors

log = logging.getLogger(__name__)

_MAX_ERROR_DRAIN = 50


class FPL1000Adapter(PointAnalyzer):
    """R&S FPL1000 spectrum analyzer behind the PointAnalyzer ABC."""

    name = "FPL1000"

    def __init__(self, ip: str, port: int = 5025, timeout_s: float = 10.0,
                 abort_event: threading.Event | None = None,
                 options: dict | None = None):
        self._driver = FPL1000(ip_addr=ip, port=port,
                               timeout_ms=int(timeout_s * 1000))
        self.abort_event = abort_event
        self.options = dict(options or {})
        self._connected = False

    # ------------------------------------------------------------------
    # Instrument lifecycle
    # ------------------------------------------------------------------

    def connect(self) -> None:
        if self._connected:
            return
        with translate_io_errors(self.name, "connect"):
            self._driver.connect()
        self._connected = True

    def disconnect(self) -> None:
        try:
            self._driver.disconnect()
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
            return bool(self._driver.query("*IDN?"))
        except Exception:  # noqa: BLE001 — ping returns False, never raises
            return False

    def get_errors(self) -> list[str]:
        errors: list[str] = []
        with translate_io_errors(self.name, "get_errors"):
            for _ in range(_MAX_ERROR_DRAIN):
                resp = self._driver.get_errors().strip()
                if resp.startswith(("0", "+0")):  # "0,No error"
                    break
                errors.append(resp)
        return errors

    # ------------------------------------------------------------------
    # PointAnalyzer
    # ------------------------------------------------------------------

    def configure(self, center_hz: float, span_hz: float, rbw_hz: float,
                  ch_bw_hz: float, ref_level_dbm: float,
                  vbw_hz: float = 0.0, sweep_time_s: float = 0.0) -> None:
        check_abort(self.abort_event, self.name)
        with translate_io_errors(self.name, "configure"):
            # Hz -> MHz/kHz, s -> ms: legacy driver API (0.0 stays 0.0 = auto)
            self._driver.configure(center_mhz=center_hz / 1e6,
                                   span_mhz=span_hz / 1e6,
                                   ref_level_dbm=ref_level_dbm,
                                   rbw_khz=rbw_hz / 1e3,
                                   vbw_khz=vbw_hz / 1e3,
                                   ch_bw_hz=ch_bw_hz,
                                   sweep_time_ms=sweep_time_s * 1e3)

    def set_center_freq(self, center_hz: float) -> None:
        check_abort(self.abort_event, self.name)
        with translate_io_errors(self.name, "set_center_freq"):
            self._driver.set_center_freq(center_mhz=center_hz / 1e6)

    def measure_channel_power(self) -> float:
        check_abort(self.abort_event, self.name)
        with translate_io_errors(self.name, "measure_channel_power"):
            return self._driver.measure_tx_power(mode="chpwr")

    def measure_marker_peak(self) -> tuple[float, float]:
        check_abort(self.abort_event, self.name)
        with translate_io_errors(self.name, "measure_marker_peak"):
            freq_hz, level_dbm = self._driver.get_peak_marker()  # already Hz
            return float(freq_hz), float(level_dbm)

    # ---- hardware-triggered capture (not supported on this bench) --------

    def arm_external_trigger(self, expected_points: int) -> None:
        raise InstrumentError(
            f"[{self.name}] external-trigger capture is not supported by "
            f"the FPL1000 driver (v1 is software capture only, C-07)")

    def fetch_triggered_capture(self) -> TriggeredCapture:
        raise InstrumentError(
            f"[{self.name}] external-trigger capture is not supported by "
            f"the FPL1000 driver (v1 is software capture only, C-07)")
