"""
MockPositioner behavior, abort, triggers, fault injection
(awaiting instruments agent).

Contract anchors: C-06 — keep-alive serviced inside blocking calls (so the
caller never does anything for it); MotionTimeout raised, never a bool
return; abort_motion() callable from any thread and non-blocking.
"""

from __future__ import annotations

import time

import pytest

from contracts.interfaces import AbortRequested, MotionTimeout, Positioner
from tests import support

pytestmark = support.requires_mocks

AXIS_MAP = {"az": 1, "el": 2}
AZ, EL = 1, 2


def _connected(**kwargs):
    kwargs.setdefault("axis_map", AXIS_MAP)
    mock = support.load_mock_class("MockPositioner")(**kwargs)
    mock.connect()
    return mock


class TestAxes:
    def test_is_a_positioner(self):
        assert isinstance(_connected(), Positioner)

    def test_enable_and_disable_axis(self):
        mock = _connected()
        mock.enable_axis(AZ)
        mock.disable_axis(AZ)  # no raise

    def test_get_axis_status_is_int(self):
        mock = _connected()
        mock.enable_axis(AZ)
        assert isinstance(mock.get_axis_status(AZ), int)

    def test_set_slew_velocity(self):
        mock = _connected()
        mock.enable_axis(AZ)
        mock.set_slew_velocity(AZ, 10.0)  # deg/s per C-01; no raise


class TestMotion:
    def test_move_absolute_updates_position(self):
        mock = _connected()
        mock.enable_axis(AZ)
        mock.move_absolute(AZ, 30.0)
        assert mock.get_position(AZ) == 30.0

    def test_axes_are_independent(self):
        mock = _connected()
        mock.enable_axis(AZ)
        mock.enable_axis(EL)
        mock.move_absolute(AZ, 45.0)
        mock.move_absolute(EL, -10.0)
        assert mock.get_position(AZ) == 45.0
        assert mock.get_position(EL) == -10.0

    def test_move_nowait_then_wait_motion_complete(self):
        mock = _connected()
        mock.enable_axis(AZ)
        mock.move_absolute(AZ, 90.0, wait=False)
        mock.wait_motion_complete()  # raises on timeout, never returns bool
        assert mock.get_position(AZ) == 90.0

    def test_wait_motion_complete_returns_none_not_bool(self):
        # C-06: a silent timeout must not be ignorable — completion returns
        # None, failure raises MotionTimeout. Never a truthy/falsy bool.
        mock = _connected()
        mock.enable_axis(AZ)
        mock.move_absolute(AZ, 5.0, wait=False)
        assert mock.wait_motion_complete() is None

    def test_stop_axis_is_graceful_no_raise(self):
        mock = _connected()
        mock.enable_axis(AZ)
        mock.move_absolute(AZ, 10.0)
        mock.stop_axis(AZ)  # PAUSE path

    def test_motion_timeout_fault(self):
        mock = _connected(faults={"move_absolute": MotionTimeout("axis stalled")})
        mock.enable_axis(AZ)
        with pytest.raises(MotionTimeout):
            mock.move_absolute(AZ, 30.0)

    def test_abort_requested_fault(self):
        mock = _connected(faults={"wait_motion_complete": AbortRequested("abort flag set")})
        mock.enable_axis(AZ)
        mock.move_absolute(AZ, 30.0, wait=False)
        with pytest.raises(AbortRequested):
            mock.wait_motion_complete()


class TestAbort:
    def test_abort_motion_sets_aborted_state(self):
        mock = _connected()
        mock.enable_axis(AZ)
        mock.abort_motion()
        assert mock.aborted is True

    def test_abort_motion_does_not_block(self):
        # Timing test: abort_motion MUST NOT block even when the mock
        # simulates slow I/O everywhere else (interface contract for ABORT).
        mock = _connected(latency_s=0.2)
        mock.enable_axis(AZ)
        t0 = time.time()
        mock.abort_motion()
        assert time.time() - t0 < 0.15, "abort_motion must not honor I/O latency"


class TestPulseModel:
    """Deterministic hardware-trigger pulse semantics (C-12; instruments
    agent handoff): pulses count trigger positions p_k = start + k*increment
    crossed by a COMMITTED move within the closed swept interval."""

    def _armed(self, start=-180.0, stop=175.0, inc=5.0):
        mock = _connected()
        mock.enable_axis(AZ)
        mock.configure_position_triggers(AZ, start, stop, inc)
        mock.move_absolute(AZ, start)  # to the arc start, triggers off
        mock.enable_triggers()
        return mock

    def test_full_arc_emits_72_pulses(self):
        mock = self._armed(-180.0, 175.0, 5.0)
        mock.move_absolute(AZ, 175.0)
        assert mock.pulses_emitted == 72

    def test_three_increment_test_arc_emits_4_pulses(self):
        mock = self._armed(0.0, 20.0, 5.0)
        mock.move_absolute(AZ, 15.0)  # 3-increment preflight test arc
        assert mock.pulses_emitted == 4

    def test_enable_resets_disable_preserves(self):
        mock = self._armed(0.0, 20.0, 5.0)
        mock.move_absolute(AZ, 20.0)
        assert mock.pulses_emitted == 5
        mock.disable_triggers()
        assert mock.pulses_emitted == 5, "disable_triggers preserves count"
        mock.enable_triggers()
        assert mock.pulses_emitted == 0, "enable_triggers starts a fresh arc"

    def test_move_without_enable_emits_nothing(self):
        mock = _connected()
        mock.enable_axis(AZ)
        mock.configure_position_triggers(AZ, 0.0, 20.0, 5.0)
        mock.move_absolute(AZ, 20.0)  # configured but never enabled
        assert mock.pulses_emitted == 0

    def test_aborted_move_emits_no_pulses(self):
        mock = self._armed(0.0, 20.0, 5.0)
        mock.move_absolute(AZ, 20.0, wait=False)
        mock.abort_motion()
        mock.wait_motion_complete()  # aborted target never commits
        assert mock.pulses_emitted == 0
        assert mock.get_position(AZ) == 0.0

    def test_stopped_move_emits_no_pulses(self):
        mock = self._armed(0.0, 20.0, 5.0)
        mock.move_absolute(AZ, 20.0, wait=False)
        mock.stop_axis(AZ)  # graceful stop drops the pending target
        mock.wait_motion_complete()
        assert mock.pulses_emitted == 0
        assert mock.get_position(AZ) == 0.0

    def test_nonpositive_increment_emits_nothing(self):
        mock = self._armed(0.0, 20.0, 0.0)
        mock.move_absolute(AZ, 20.0)
        assert mock.pulses_emitted == 0

    def test_other_axis_motion_emits_nothing(self):
        mock = self._armed(0.0, 20.0, 5.0)
        mock.enable_axis(EL)
        mock.move_absolute(EL, 20.0)  # triggers configured on AZ only
        assert mock.pulses_emitted == 0

    def test_partial_committed_move_counts_only_crossed_positions(self):
        mock = self._armed(0.0, 20.0, 5.0)
        mock.move_absolute(AZ, 12.0)  # closed interval [0, 12]: 0, 5, 10
        assert mock.pulses_emitted == 3

    def test_reverse_arc_counts_toward_stop(self):
        mock = self._armed(20.0, 0.0, 5.0)  # p_k step TOWARD stop: 20..0
        mock.move_absolute(AZ, 0.0)
        assert mock.pulses_emitted == 5

    def test_pulses_accumulate_across_committed_moves(self):
        # Two committed legs of the same enabled arc sum their crossings
        # (the closed-interval rule double-counts the shared boundary
        # only if a leg actually crosses it; 0->10 then 10->20 crosses
        # p=10 in both legs).
        mock = self._armed(0.0, 20.0, 5.0)
        mock.move_absolute(AZ, 10.0)   # 0, 5, 10
        mock.move_absolute(AZ, 20.0)   # 10, 15, 20
        assert mock.pulses_emitted == 6


class TestPositionTriggers:
    def test_configure_triggers_tracks_state(self):
        mock = _connected()
        mock.enable_axis(AZ)
        mock.configure_position_triggers(AZ, start_deg=-180.0, stop_deg=175.0,
                                         increment_deg=5.0)
        assert mock.triggers_configured is True

    def test_configure_does_not_enable(self):
        # Contract: configure_position_triggers programs the BNC output but
        # does NOT enable it; enable/disable are explicit calls.
        mock = _connected()
        mock.enable_axis(AZ)
        mock.configure_position_triggers(AZ, -180.0, 175.0, 5.0)
        mock.enable_triggers()
        mock.disable_triggers()  # full explicit cycle; no raise
