"""
MockSignalSource behavior + fault injection (awaiting instruments agent).

Contract anchors: C-04 (RF verify by read-back), C-05 (blocking reset),
units in Hz/dBm (C-01).
"""

from __future__ import annotations

import time

import pytest

from contracts.interfaces import (
    InstrumentConnectionError,
    SignalSource,
    VerificationError,
)
from tests import support

pytestmark = support.requires_mocks


def _make(**kwargs):
    return support.load_mock_class("MockSignalSource")(**kwargs)


def _connected(**kwargs):
    mock = _make(**kwargs)
    mock.connect()
    return mock


class TestLifecycle:
    def test_is_a_signal_source(self):
        assert isinstance(_make(), SignalSource)

    def test_connect_fault_injection(self):
        mock = _make(faults={"connect": InstrumentConnectionError("no route")})
        with pytest.raises(InstrumentConnectionError):
            mock.connect()


class TestConfiguration:
    def test_configure_cw_sets_freq_and_power(self):
        mock = _connected()
        mock.configure_cw(915000000.0, -10.0)
        assert mock.get_freq_hz() == 915000000.0
        assert mock.get_power_dbm() == -10.0

    def test_configure_am_sets_carrier(self):
        mock = _connected()
        mock.configure_am(2400000000.0, -20.0, depth_pct=80.0, mod_freq_hz=1000.0)
        assert mock.get_freq_hz() == 2400000000.0
        assert mock.get_power_dbm() == -20.0

    def test_configure_cw_does_not_change_rf_state(self):
        mock = _connected()
        assert mock.get_rf_state() is False
        mock.configure_cw(915000000.0, -10.0)
        assert mock.get_rf_state() is False
        mock.enable_rf()
        mock.configure_cw(916000000.0, -12.0)
        assert mock.get_rf_state() is True, (
            "contract: configure_* MUST NOT change RF output state"
        )

    def test_configure_am_does_not_change_rf_state(self):
        mock = _connected()
        mock.configure_am(915000000.0, -10.0, depth_pct=50.0, mod_freq_hz=400.0)
        assert mock.get_rf_state() is False


class TestRfVerification:
    def test_enable_then_disable_rf(self):
        mock = _connected()
        mock.enable_rf()
        assert mock.get_rf_state() is True
        mock.disable_rf()
        assert mock.get_rf_state() is False

    def test_disable_rf_raises_on_stuck(self):
        mock = _make(faults={"disable_rf": VerificationError("RF stuck")})
        mock.connect()
        mock.enable_rf()
        with pytest.raises(VerificationError):
            mock.disable_rf()

    def test_enable_rf_raises_on_verify_failure(self):
        mock = _make(faults={"enable_rf": VerificationError("output dead")})
        mock.connect()
        with pytest.raises(VerificationError):
            mock.enable_rf()


class TestReset:
    def test_reset_blocks_until_complete(self):
        # Timing test — the only category allowed to depend on wall clock.
        mock = _make(latency_s=0.1)
        mock.connect()
        t0 = time.time()
        mock.reset()
        assert time.time() - t0 >= 0.1  # blocked, not fire-and-forget (C-05)

    def test_reset_count_is_tracked(self):
        mock = _connected()
        mock.reset()
        mock.reset()
        assert mock.reset_count == 2
