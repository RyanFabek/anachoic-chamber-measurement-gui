"""MockSafetyLogger — SafetyLogger mock with state tracking.

Tracked state (mock rule 3): measuring (bool), channels (list of loaded
channel tuples), table_name.

Deterministic output (mock rule 4): read_channels() returns the
constructor-supplied `readings` list verbatim if given; otherwise it
synthesizes one ChannelReading per loaded channel (default 1.0 V/m,
clean flags). Overdriven readings supplied via `readings` propagate
unchanged — flagged, never dropped.
"""

from __future__ import annotations

import threading

from contracts.interfaces import ChannelReading, SafetyLogger

from ._base import MockInstrumentBase


class MockSafetyLogger(MockInstrumentBase, SafetyLogger):

    name = "MockSafetyLogger"

    def __init__(self, latency_s: float = 0.0, faults: dict | None = None,
                 abort_event: threading.Event | None = None,
                 errors: list[str] | None = None,
                 readings: list[ChannelReading] | None = None,
                 default_value: float = 1.0,
                 default_unit: str = "V/m"):
        super().__init__(latency_s=latency_s, faults=faults,
                         abort_event=abort_event, errors=errors)
        self.readings = list(readings) if readings is not None else None
        self.default_value = float(default_value)
        self.default_unit = default_unit
        self.measuring = False
        self.channels: list[tuple[str, float, float, float]] = []
        self.table_name: str | None = None

    # ------------------------------------------------------------------
    # SafetyLogger
    # ------------------------------------------------------------------

    def load_service_table(self,
                           channels: list[tuple[str, float, float, float]],
                           table_name: str) -> None:
        self._io("load_service_table")
        self.channels = list(channels)
        self.table_name = table_name

    def start_measurement(self) -> None:
        self._io("start_measurement")
        self.measuring = True

    def stop_measurement(self) -> None:
        self._io("stop_measurement")
        self.measuring = False

    def read_channels(self) -> list[ChannelReading]:
        self._io("read_channels")
        if self.readings is not None:
            return list(self.readings)
        return [
            ChannelReading(
                channel=name,
                value=self.default_value,
                unit=self.default_unit,
                noise_flag="",
                overdriven=False,
                freq_min_hz=float(f_low_hz),
                freq_max_hz=float(f_high_hz),
                rbw_hz=float(rbw_hz),
            )
            for (name, f_low_hz, f_high_hz, rbw_hz) in self.channels
        ]
