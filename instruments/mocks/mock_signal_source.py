"""MockSignalSource — SignalSource mock with state tracking.

Tracked state (mock rule 3): rf_on, freq_hz, power_dbm, reset_count
(plus AM parameters).
"""

from __future__ import annotations

import threading

from contracts.interfaces import SignalSource

from ._base import MockInstrumentBase

_DEFAULT_FREQ_HZ = 1e9
_DEFAULT_POWER_DBM = -30.0


class MockSignalSource(MockInstrumentBase, SignalSource):

    name = "MockSignalSource"

    def __init__(self, latency_s: float = 0.0, faults: dict | None = None,
                 abort_event: threading.Event | None = None,
                 errors: list[str] | None = None):
        super().__init__(latency_s=latency_s, faults=faults,
                         abort_event=abort_event, errors=errors)
        self.rf_on = False
        self.freq_hz = _DEFAULT_FREQ_HZ
        self.power_dbm = _DEFAULT_POWER_DBM
        self.reset_count = 0
        self.am_enabled = False
        self.am_depth_pct = 0.0
        self.am_mod_freq_hz = 0.0

    # ------------------------------------------------------------------
    # SignalSource
    # ------------------------------------------------------------------

    def reset(self) -> None:
        """Simulated *RST + *OPC? — returns with the instrument at defaults."""
        self._io("reset")
        self.reset_count += 1
        self.rf_on = False
        self.am_enabled = False
        self.am_depth_pct = 0.0
        self.am_mod_freq_hz = 0.0
        self.freq_hz = _DEFAULT_FREQ_HZ
        self.power_dbm = _DEFAULT_POWER_DBM

    def configure_cw(self, freq_hz: float, power_dbm: float) -> None:
        self._io("configure_cw")
        self.freq_hz = float(freq_hz)
        self.power_dbm = float(power_dbm)
        self.am_enabled = False  # CW config disables modulation

    def configure_am(self, freq_hz: float, power_dbm: float,
                     depth_pct: float, mod_freq_hz: float) -> None:
        self._io("configure_am")
        self.freq_hz = float(freq_hz)
        self.power_dbm = float(power_dbm)
        self.am_depth_pct = float(depth_pct)
        self.am_mod_freq_hz = float(mod_freq_hz)
        self.am_enabled = True

    def enable_rf(self) -> None:
        self._io("enable_rf")
        self.rf_on = True

    def disable_rf(self) -> None:
        # Inject faults={"disable_rf": VerificationError("RF stuck on")}
        # to exercise the still-radiating escalation path.
        self._io("disable_rf")
        self.rf_on = False

    def get_rf_state(self) -> bool:
        self._io("get_rf_state")
        return self.rf_on

    def get_power_dbm(self) -> float:
        self._io("get_power_dbm")
        return self.power_dbm

    def get_freq_hz(self) -> float:
        self._io("get_freq_hz")
        return self.freq_hz
