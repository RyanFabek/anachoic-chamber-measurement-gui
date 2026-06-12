"""MockPointAnalyzer — PointAnalyzer mock with state tracking.

Tracked state (mock rule 3): configured, center_hz, last_measurement.
Deterministic output (mock rule 4): measure_channel_power() returns
`channel_power_dbm` (default -30.0 dBm).

Triggered-capture model (C-12, deterministic):

* arm_external_trigger(expected_points) stores the count and sets `armed`.
* fetch_triggered_capture() clears `armed` and returns a TriggeredCapture
  with the stored expected_points and:
    - COMPLETE capture by default: `channel_power_dbm` repeated
      expected_points times (capture.complete is True), or
    - exactly `triggered_values_dbm` when provided (constructor arg or
      assigned later) — give it FEWER values than expected_points to
      exercise the caller's TriggerCountMismatch path. The mock never
      raises the mismatch itself; per the ABC, the CALLER compares.
* Fault injection covers both methods, e.g.
  faults={"fetch_triggered_capture": TriggerCountMismatch("...")} or
  faults={"arm_external_trigger": InstrumentError("...")}.
"""

from __future__ import annotations

import threading

from contracts.interfaces import PointAnalyzer, TriggeredCapture

from ._base import MockInstrumentBase


class MockPointAnalyzer(MockInstrumentBase, PointAnalyzer):

    name = "MockPointAnalyzer"

    def __init__(self, latency_s: float = 0.0, faults: dict | None = None,
                 abort_event: threading.Event | None = None,
                 errors: list[str] | None = None,
                 channel_power_dbm: float = -30.0,
                 marker_peak: tuple[float, float] | None = None,
                 triggered_values_dbm: list[float] | None = None):
        super().__init__(latency_s=latency_s, faults=faults,
                         abort_event=abort_event, errors=errors)
        self.channel_power_dbm = float(channel_power_dbm)
        self.marker_peak = marker_peak
        self.triggered_values_dbm = triggered_values_dbm

        self.configured = False
        self.center_hz = 0.0
        self.span_hz = 0.0
        self.rbw_hz = 0.0
        self.ch_bw_hz = 0.0
        self.ref_level_dbm = 0.0
        self.vbw_hz = 0.0
        self.sweep_time_s = 0.0
        self.last_measurement: float | tuple[float, float] | None = None
        self.armed = False
        self.expected_points = 0

    # ------------------------------------------------------------------
    # PointAnalyzer
    # ------------------------------------------------------------------

    def configure(self, center_hz: float, span_hz: float, rbw_hz: float,
                  ch_bw_hz: float, ref_level_dbm: float,
                  vbw_hz: float = 0.0, sweep_time_s: float = 0.0) -> None:
        self._io("configure")
        self.center_hz = float(center_hz)
        self.span_hz = float(span_hz)
        self.rbw_hz = float(rbw_hz)
        self.ch_bw_hz = float(ch_bw_hz)
        self.ref_level_dbm = float(ref_level_dbm)
        self.vbw_hz = float(vbw_hz)
        self.sweep_time_s = float(sweep_time_s)
        self.configured = True

    def set_center_freq(self, center_hz: float) -> None:
        self._io("set_center_freq")
        self.center_hz = float(center_hz)

    def measure_channel_power(self) -> float:
        self._io("measure_channel_power")
        self.last_measurement = self.channel_power_dbm
        return self.channel_power_dbm

    def measure_marker_peak(self) -> tuple[float, float]:
        self._io("measure_marker_peak")
        if self.marker_peak is not None:
            result = (float(self.marker_peak[0]), float(self.marker_peak[1]))
        else:
            result = (self.center_hz, self.channel_power_dbm)
        self.last_measurement = result
        return result

    # ---- hardware-triggered capture --------------------------------------

    def arm_external_trigger(self, expected_points: int) -> None:
        self._io("arm_external_trigger")
        self.expected_points = int(expected_points)
        self.armed = True

    def fetch_triggered_capture(self) -> TriggeredCapture:
        self._io("fetch_triggered_capture")
        if self.triggered_values_dbm is not None:
            values = list(self.triggered_values_dbm)
        else:
            values = [self.channel_power_dbm] * self.expected_points
        self.armed = False
        return TriggeredCapture(expected_points=self.expected_points,
                                values_dbm=values)
