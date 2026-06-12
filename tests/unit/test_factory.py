"""
instruments/factory.py — role + bench profile config -> mock instance
(awaiting instruments agent).
"""

from __future__ import annotations

import pytest

from contracts.interfaces import (
    ContinuousRecorder,
    Instrument,
    PointAnalyzer,
    Positioner,
    SafetyLogger,
    SignalSource,
)
from tests import support

pytestmark = support.requires_factory

ROLE_CASES = [
    ("signal_source", SignalSource,
     {"driver": "smu200a", "mock": True, "ip": "192.168.2.75", "port": 5025,
      "timeout_s": 10.0}),
    ("point_analyzer", PointAnalyzer,
     {"driver": "fpl1000", "mock": True, "ip": "192.168.2.76", "port": 5025,
      "timeout_s": 10.0}),
    ("continuous_recorder", ContinuousRecorder,
     {"driver": "fieldfox", "mock": True, "ip": "192.168.2.77", "port": 5025,
      "timeout_s": 10.0}),
    ("positioner", Positioner,
     {"driver": "ele_ipc", "mock": True, "ip": "192.168.10.130", "port": 850,
      "timeout_s": 5.0, "axis_map": {"az": 1, "el": 2}}),
    ("safety_logger", SafetyLogger,
     {"driver": "srm3006", "mock": True, "serial_port": "COM15"}),
]


def _create(role, config):
    from instruments.factory import create_instrument

    return create_instrument(role, config)


class TestMockFactory:
    @pytest.mark.parametrize("role,abc,config", ROLE_CASES,
                             ids=[c[0] for c in ROLE_CASES])
    def test_mock_true_returns_correct_abc(self, role, abc, config):
        inst = _create(role, config)
        assert isinstance(inst, abc)
        assert isinstance(inst, Instrument)

    @pytest.mark.parametrize("role,abc,config", ROLE_CASES,
                             ids=[c[0] for c in ROLE_CASES])
    def test_factory_returns_unconnected_instance(self, role, abc, config):
        # Contract: factory returns a concrete instance, NOT connected.
        inst = _create(role, config)
        assert inst.is_connected() is False

    def test_sample_profile_roles_resolve(self, sample_profile):
        for role, config in sample_profile["instruments"].items():
            inst = _create(role, config)
            assert isinstance(inst, Instrument)

    def test_unknown_role_raises(self):
        with pytest.raises(Exception):
            _create("oscilloscope", {"driver": "fpl1000", "mock": True})

    def test_unknown_driver_raises(self):
        with pytest.raises(Exception):
            _create("signal_source", {"driver": "hp8648", "mock": True})
