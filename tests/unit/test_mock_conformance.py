"""
Interface (ABC) structural checks — runnable now against the frozen
contracts/interfaces.py — plus mock conformance checks that run once the
instruments agent delivers instruments/mocks/.
"""

from __future__ import annotations

import dataclasses
import inspect

import pytest

from contracts import interfaces
from contracts.interfaces import (
    AbortRequested,
    ChannelReading,
    ContinuousRecorder,
    Instrument,
    InstrumentConnectionError,
    InstrumentError,
    MotionTimeout,
    PointAnalyzer,
    Positioner,
    SafetyLogger,
    SignalSource,
    TriggerCountMismatch,
    TriggeredCapture,
    VerificationError,
)

from tests import support

ABCS = {
    "SignalSource": SignalSource,
    "PointAnalyzer": PointAnalyzer,
    "ContinuousRecorder": ContinuousRecorder,
    "Positioner": Positioner,
    "SafetyLogger": SafetyLogger,
}


# ---------------------------------------------------------------------------
# Frozen interface structure (runs now)
# ---------------------------------------------------------------------------


class TestInterfaceContract:
    def test_interface_version_is_frozen_v1(self):
        assert interfaces.INTERFACE_VERSION == support.INTERFACE_VERSION_EXPECTED

    def test_instrument_lifecycle_methods_are_abstract(self):
        assert set(Instrument.__abstractmethods__) == support.INSTRUMENT_LIFECYCLE_METHODS

    @pytest.mark.parametrize("name", sorted(ABCS))
    def test_abc_subclasses_instrument(self, name):
        assert issubclass(ABCS[name], Instrument)

    @pytest.mark.parametrize("name", sorted(ABCS))
    def test_abc_abstract_method_set_is_frozen(self, name):
        expected = support.INSTRUMENT_LIFECYCLE_METHODS | support.ABC_EXTRA_ABSTRACTS[name]
        assert set(ABCS[name].__abstractmethods__) == expected

    @pytest.mark.parametrize("name", sorted(ABCS))
    def test_abc_cannot_be_instantiated(self, name):
        with pytest.raises(TypeError):
            ABCS[name]()

    def test_instrument_cannot_be_instantiated(self):
        with pytest.raises(TypeError):
            Instrument()

    def test_move_absolute_frozen_defaults(self):
        sig = inspect.signature(Positioner.move_absolute)
        assert sig.parameters["direction"].default == "A"
        assert sig.parameters["wait"].default is True
        assert sig.parameters["timeout_s"].default == 60.0

    def test_wait_motion_complete_frozen_default(self):
        sig = inspect.signature(Positioner.wait_motion_complete)
        assert sig.parameters["timeout_s"].default == 60.0

    def test_analyzer_configure_auto_defaults(self):
        sig = inspect.signature(PointAnalyzer.configure)
        assert sig.parameters["vbw_hz"].default == 0.0
        assert sig.parameters["sweep_time_s"].default == 0.0


class TestExceptionHierarchy:
    @pytest.mark.parametrize("exc", [
        InstrumentConnectionError, VerificationError, MotionTimeout,
        TriggerCountMismatch, AbortRequested,
    ])
    def test_subclasses_instrument_error(self, exc):
        assert issubclass(exc, InstrumentError)
        assert issubclass(exc, Exception)

    def test_trigger_count_mismatch_carries_counts(self):
        exc = TriggerCountMismatch(expected=72, received=70)
        assert exc.expected == 72
        assert exc.received == 70
        assert "72" in str(exc) and "70" in str(exc)


class TestSharedDataTypes:
    def _reading(self, **overrides):
        kwargs = dict(channel="GSM900", value=0.42, unit="V/m", noise_flag="",
                      overdriven=False, freq_min_hz=880e6, freq_max_hz=915e6,
                      rbw_hz=1e5)
        kwargs.update(overrides)
        return ChannelReading(**kwargs)

    def test_channel_reading_is_frozen(self):
        reading = self._reading()
        with pytest.raises(dataclasses.FrozenInstanceError):
            reading.value = 1.0

    def test_channel_reading_carries_overdriven_flag(self):
        assert self._reading(overdriven=True).overdriven is True

    def test_triggered_capture_complete(self):
        assert TriggeredCapture(expected_points=3, values_dbm=[-30.0] * 3).complete
        assert not TriggeredCapture(expected_points=3, values_dbm=[-30.0] * 2).complete
        assert TriggeredCapture(expected_points=0).complete


# ---------------------------------------------------------------------------
# Mock conformance (awaiting instruments agent)
# ---------------------------------------------------------------------------

MOCK_SPECS = [
    # (mock class name, ABC, constructor kwargs)
    ("MockSignalSource", SignalSource, {}),
    ("MockPointAnalyzer", PointAnalyzer, {}),
    ("MockContinuousRecorder", ContinuousRecorder, {}),
    ("MockPositioner", Positioner, {"axis_map": {"az": 1, "el": 2}}),
    ("MockSafetyLogger", SafetyLogger, {}),
]


def _make_mock(name: str):
    kwargs = next(k for n, _, k in MOCK_SPECS if n == name)
    return support.load_mock_class(name)(**kwargs)


@support.requires_mocks
class TestMockConformance:
    @pytest.mark.parametrize("name,abc,kwargs", MOCK_SPECS,
                             ids=[s[0] for s in MOCK_SPECS])
    def test_mock_isinstance_of_abc(self, name, abc, kwargs):
        mock = _make_mock(name)
        assert isinstance(mock, abc)
        assert isinstance(mock, Instrument)

    @pytest.mark.parametrize("name,abc,kwargs", MOCK_SPECS,
                             ids=[s[0] for s in MOCK_SPECS])
    def test_mock_has_no_remaining_abstract_methods(self, name, abc, kwargs):
        cls = support.load_mock_class(name)
        assert not getattr(cls, "__abstractmethods__", frozenset()), (
            f"{name} still abstract: {set(cls.__abstractmethods__)}"
        )

    @pytest.mark.parametrize("name,abc,kwargs", MOCK_SPECS,
                             ids=[s[0] for s in MOCK_SPECS])
    def test_mock_implements_lifecycle(self, name, abc, kwargs):
        mock = _make_mock(name)
        assert isinstance(mock.name, str) and mock.name
        mock.connect()
        assert mock.is_connected() is True
        assert mock.ping() is True
        assert mock.get_errors() == []
        mock.disconnect()
        assert mock.is_connected() is False

    @pytest.mark.parametrize("name,abc,kwargs", MOCK_SPECS,
                             ids=[s[0] for s in MOCK_SPECS])
    def test_mock_connect_is_idempotent(self, name, abc, kwargs):
        mock = _make_mock(name)
        mock.connect()
        mock.connect()  # contract: no-op on an already-connected instrument
        assert mock.is_connected() is True

    @pytest.mark.parametrize("name,abc,kwargs", MOCK_SPECS,
                             ids=[s[0] for s in MOCK_SPECS])
    def test_mock_disconnect_never_raises(self, name, abc, kwargs):
        mock = _make_mock(name)
        mock.disconnect()  # never connected; contract: MUST NOT raise
