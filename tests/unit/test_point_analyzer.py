"""
MockPointAnalyzer behavior + fault injection (awaiting instruments agent).
"""

from __future__ import annotations

import pytest

from contracts.interfaces import (
    InstrumentError,
    PointAnalyzer,
    TriggerCountMismatch,
    TriggeredCapture,
)
from tests import support

pytestmark = support.requires_mocks


def _connected(**kwargs):
    mock = support.load_mock_class("MockPointAnalyzer")(**kwargs)
    mock.connect()
    return mock


def _configure(mock):
    mock.configure(center_hz=915000000.0, span_hz=10000000.0, rbw_hz=100000.0,
                   ch_bw_hz=200000.0, ref_level_dbm=10.0)


class TestConfiguration:
    def test_is_a_point_analyzer(self):
        assert isinstance(_connected(), PointAnalyzer)

    def test_configure_tracks_state(self):
        mock = _connected()
        _configure(mock)
        assert mock.configured is True
        assert mock.center_hz == 915000000.0

    def test_set_center_freq_retunes_only(self):
        mock = _connected()
        _configure(mock)
        mock.set_center_freq(920000000.0)
        assert mock.center_hz == 920000000.0
        assert mock.configured is True


class TestMeasurement:
    def test_measure_channel_power_is_deterministic_default(self):
        mock = _connected()
        _configure(mock)
        value = mock.measure_channel_power()
        assert isinstance(value, float)
        assert value == -30.0  # documented deterministic default
        assert mock.measure_channel_power() == value  # no randomness

    def test_last_measurement_is_tracked(self):
        mock = _connected()
        _configure(mock)
        value = mock.measure_channel_power()
        assert mock.last_measurement == value

    def test_measure_marker_peak_returns_freq_level_pair(self):
        mock = _connected()
        _configure(mock)
        result = mock.measure_marker_peak()
        assert isinstance(result, tuple) and len(result) == 2
        freq_hz, level_dbm = result
        assert isinstance(freq_hz, float)
        assert isinstance(level_dbm, float)

    def test_measure_fault_injection(self):
        mock = _connected(faults={"measure_channel_power": InstrumentError("sweep failed")})
        _configure(mock)
        with pytest.raises(InstrumentError):
            mock.measure_channel_power()


class TestTriggeredCapture:
    def test_arm_and_fetch_roundtrip(self):
        mock = _connected()
        _configure(mock)
        mock.arm_external_trigger(expected_points=5)
        capture = mock.fetch_triggered_capture()
        assert isinstance(capture, TriggeredCapture)
        assert capture.expected_points == 5
        assert capture.complete, "deterministic mock must deliver a complete capture by default"
        assert all(isinstance(v, float) for v in capture.values_dbm)

    def test_trigger_count_mismatch_fault(self):
        mock = _connected(
            faults={"fetch_triggered_capture": TriggerCountMismatch(5, 3)}
        )
        mock.arm_external_trigger(expected_points=5)
        with pytest.raises(TriggerCountMismatch) as excinfo:
            mock.fetch_triggered_capture()
        assert excinfo.value.expected == 5
        assert excinfo.value.received == 3
