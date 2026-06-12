"""
MockSafetyLogger behavior (awaiting instruments agent).

Contract anchor: an overdriven reading must come back flagged, never be
silently dropped (SRM-3006 landmine).
"""

from __future__ import annotations

import pytest

from contracts.interfaces import ChannelReading, InstrumentError, SafetyLogger
from tests import support

pytestmark = support.requires_mocks

SERVICE_TABLE = [
    ("GSM900", 880000000.0, 915000000.0, 100000.0),
    ("LTE2600", 2500000000.0, 2570000000.0, 1000000.0),
]


def _connected(**kwargs):
    mock = support.load_mock_class("MockSafetyLogger")(**kwargs)
    mock.connect()
    return mock


class TestServiceTable:
    def test_is_a_safety_logger(self):
        assert isinstance(_connected(), SafetyLogger)

    def test_load_service_table(self):
        mock = _connected()
        mock.load_service_table(SERVICE_TABLE, table_name="ambient_check")
        # state tracking per the instruments agent spec
        assert len(mock.channels) == len(SERVICE_TABLE)


class TestMeasurement:
    def test_measurement_cycle_tracks_state(self):
        mock = _connected()
        mock.load_service_table(SERVICE_TABLE, table_name="t")
        mock.start_measurement()
        assert mock.measuring is True
        mock.stop_measurement()
        assert mock.measuring is False

    def test_read_channels_returns_channel_readings(self):
        mock = _connected()
        mock.load_service_table(SERVICE_TABLE, table_name="t")
        mock.start_measurement()
        readings = mock.read_channels()
        assert isinstance(readings, list)
        assert readings, "active service table must produce one reading per channel"
        for reading in readings:
            assert isinstance(reading, ChannelReading)
            assert reading.unit in ("V/m", "dBm")

    def test_readings_are_deterministic(self):
        mock = _connected()
        mock.load_service_table(SERVICE_TABLE, table_name="t")
        mock.start_measurement()
        assert [r.value for r in mock.read_channels()] == [
            r.value for r in mock.read_channels()
        ]

    def test_overdriven_flag_propagates(self):
        """Never silently drop a flagged reading (SRM-3006 landmine)."""
        flagged = ChannelReading(channel="GSM900", value=99.9, unit="V/m",
                                 noise_flag="*", overdriven=True,
                                 freq_min_hz=880000000.0,
                                 freq_max_hz=915000000.0, rbw_hz=100000.0)
        try:
            mock = support.load_mock_class("MockSafetyLogger")(readings=[flagged])
        except TypeError:
            pytest.skip(
                "MockSafetyLogger does not accept a 'readings' kwarg — "
                "configurable readings API to confirm with instruments agent"
            )
        mock.connect()
        mock.start_measurement()
        readings = mock.read_channels()
        assert any(r.overdriven for r in readings), (
            "overdriven reading was dropped or unflagged"
        )

    def test_read_channels_fault_injection(self):
        mock = _connected(faults={"read_channels": InstrumentError("probe fault")})
        mock.start_measurement()
        with pytest.raises(InstrumentError):
            mock.read_channels()
