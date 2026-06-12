"""
SMU200AAdapter — SignalSource adapter over the legacy smu200a.py driver.

Owns (per adapter rules):
  * Unit conversion: ABC speaks Hz (C-01); the legacy driver speaks MHz/kHz.
    The conversions below are the ONLY place that translation happens.
  * C-05: reset() is *RST followed by a blocking *OPC? (the legacy reset()
    omits *OPC? — fixed here, in the adapter).
  * C-04: enable_rf()/disable_rf() verify by read-back and raise
    VerificationError on mismatch (the legacy driver writes blind).
  * Exception translation to contract exceptions.
  * Abort flag checks between I/O operations.
"""

from __future__ import annotations

import logging
import threading

from contracts.interfaces import SignalSource, VerificationError

from ..smu200a import SMU200A
from ._common import check_abort, translate_io_errors

log = logging.getLogger(__name__)

#: How many :SYST:ERR? reads get_errors() will issue before giving up
#: (guards against an instrument that never returns "0,No error").
_MAX_ERROR_DRAIN = 50


class SMU200AAdapter(SignalSource):
    """R&S SMU200A vector signal generator behind the SignalSource ABC."""

    name = "SMU200A"

    def __init__(self, ip: str, port: int = 5025, timeout_s: float = 10.0,
                 abort_event: threading.Event | None = None,
                 options: dict | None = None):
        self._driver = SMU200A(ip_addr=ip, port=port,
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
    # SignalSource
    # ------------------------------------------------------------------

    def reset(self) -> None:
        """*RST + blocking *OPC? (C-05 — fixes the legacy reset())."""
        check_abort(self.abort_event, self.name)
        with translate_io_errors(self.name, "reset"):
            self._driver.write("*RST")
            self._driver.query("*OPC?")  # block until reset completes

    def configure_cw(self, freq_hz: float, power_dbm: float) -> None:
        check_abort(self.abort_event, self.name)
        with translate_io_errors(self.name, "configure_cw"):
            # Hz -> MHz: legacy driver API (the only sanctioned conversion site)
            self._driver.config_cw_signal(cf_mhz=freq_hz / 1e6,
                                          ampl_dbm=power_dbm)

    def configure_am(self, freq_hz: float, power_dbm: float,
                     depth_pct: float, mod_freq_hz: float) -> None:
        check_abort(self.abort_event, self.name)
        with translate_io_errors(self.name, "configure_am"):
            # Hz -> MHz (carrier), Hz -> kHz (mod source): legacy driver API
            self._driver.config_am_signal(cf_mhz=freq_hz / 1e6,
                                          ampl_dbm=power_dbm,
                                          depth_pct=depth_pct,
                                          mod_freq_khz=mod_freq_hz / 1e3)

    def enable_rf(self) -> None:
        """RF ON, then verify by read-back (C-04)."""
        check_abort(self.abort_event, self.name)
        with translate_io_errors(self.name, "enable_rf"):
            self._driver.enable_rf_output()
            state = self._driver.get_rf_output_state()
        if not state:
            raise VerificationError(
                f"[{self.name}] RF output read-back is OFF after enable_rf()")

    def disable_rf(self) -> None:
        """RF OFF, then verify by read-back (C-04, safety-critical)."""
        # NOTE: no abort check here — RF-off is part of reaching the safe
        # state and must run even while an abort is in progress.
        with translate_io_errors(self.name, "disable_rf"):
            self._driver.disable_rf_output()
            state = self._driver.get_rf_output_state()
        if state:
            raise VerificationError(
                f"[{self.name}] RF output read-back is still ON after "
                f"disable_rf() — treat the source as STILL RADIATING")

    def get_rf_state(self) -> bool:
        with translate_io_errors(self.name, "get_rf_state"):
            return self._driver.get_rf_output_state()

    def get_power_dbm(self) -> float:
        with translate_io_errors(self.name, "get_power_dbm"):
            return self._driver.get_power_level()

    def get_freq_hz(self) -> float:
        with translate_io_errors(self.name, "get_freq_hz"):
            # legacy driver returns MHz
            return self._driver.get_freq() * 1e6
