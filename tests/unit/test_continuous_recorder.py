"""
MockContinuousRecorder behavior (awaiting instruments agent).

Contract anchors: C-10 — start/stop datalog protocol distinct from the
per-point analyzer; the post-save settle delay lives INSIDE the driver
(stop_and_fetch blocks through it).
"""

from __future__ import annotations

import time

import pytest

from contracts.interfaces import ContinuousRecorder, InstrumentError
from tests import support

pytestmark = support.requires_mocks


def _connected(**kwargs):
    mock = support.load_mock_class("MockContinuousRecorder")(**kwargs)
    mock.connect()
    return mock


class TestRecordingCycle:
    def test_is_a_continuous_recorder(self):
        assert isinstance(_connected(), ContinuousRecorder)

    def test_not_recording_initially(self):
        assert _connected().is_recording() is False

    def test_start_sets_recording(self):
        mock = _connected()
        mock.start_recording()
        assert mock.is_recording() is True

    def test_double_start_raises(self):
        mock = _connected()
        mock.start_recording()
        with pytest.raises(InstrumentError):
            mock.start_recording()  # contract: raises if one is already running

    def test_stop_and_fetch_returns_csv_text(self):
        mock = _connected()
        mock.start_recording()
        csv_text = mock.stop_and_fetch()
        assert isinstance(csv_text, str) and csv_text
        assert mock.is_recording() is False

    def test_stop_and_save_returns_device_path(self):
        mock = _connected()
        mock.start_recording()
        device_path = mock.stop_and_save("seg_1.csv")
        assert isinstance(device_path, str)
        assert "seg_1.csv" in device_path
        assert mock.is_recording() is False

    def test_can_record_again_after_stop(self):
        mock = _connected()
        mock.start_recording()
        mock.stop_and_fetch()
        mock.start_recording()
        assert mock.is_recording() is True


class TestTimingAndFaults:
    def test_stop_and_fetch_blocks_through_settle_delay(self):
        # Timing test: stop_and_fetch includes the post-save settle (C-10).
        mock = _connected(latency_s=0.1)
        mock.start_recording()
        t0 = time.time()
        mock.stop_and_fetch()
        assert time.time() - t0 >= 0.1

    def test_start_recording_fault_injection(self):
        mock = _connected(faults={"start_recording": InstrumentError("datalog busy")})
        with pytest.raises(InstrumentError):
            mock.start_recording()
