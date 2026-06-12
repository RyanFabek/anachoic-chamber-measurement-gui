"""
Pre-flight check registry, pass and fail paths.

Anchors (v1.1, ADR-001): executor_events.md check registry table incl.
sequence.hw_compatible + the real trigger.count test arc and the
§ Pre-flight Overrides channel (C-14); contracts/README.md C-13 limit
resolution chain; preflight --fail--> failed transition;
run_record.schema.json preflight block.
"""

from __future__ import annotations

import pytest

from contracts.interfaces import (
    ChannelReading,
    InstrumentConnectionError,
    InstrumentError,
)
from tests import support

pytestmark = support.requires_executor_and_mocks


def _check_results(tmp_path) -> dict:
    run = support.read_run(tmp_path)
    return {c["check_id"]: c["result"] for c in run["preflight"]["checks"]}


def _checks_by_id(tmp_path) -> dict:
    run = support.read_run(tmp_path)
    return {c["check_id"]: c for c in run["preflight"]["checks"]}


def _never_started(tmp_path) -> bool:
    """True if the run never left pre-flight (no running state)."""
    states = {to for _, to in
              support.state_transitions(support.read_events(tmp_path))}
    return "running" not in states


def _logger_with(readings):
    logger = support.load_mock_class("MockSafetyLogger")(readings=readings)
    return logger


def _reading(value: float, *, overdriven: bool = False,
             unit: str = "V/m") -> ChannelReading:
    return ChannelReading(channel="GSM900", value=value, unit=unit,
                          noise_flag="", overdriven=overdriven,
                          freq_min_hz=880e6, freq_max_hz=960e6, rbw_hz=1e5)


class TestPreflightPass:
    def test_clean_bench_passes_preflight(self, mock_instruments, short_sequence,
                                          tmp_path):
        support.run_to_terminal(mock_instruments, short_sequence, tmp_path)
        run = support.read_run(tmp_path)
        assert run["preflight"]["passed"] is True
        assert run["status"] == "completed"

    def test_required_checks_are_recorded(self, mock_instruments, short_sequence,
                                          tmp_path):
        support.run_to_terminal(mock_instruments, short_sequence, tmp_path)
        results = _check_results(tmp_path)
        # The short sequence uses signal_source, point_analyzer and positioner.
        required = {
            "ping.signal_source", "ping.point_analyzer", "ping.positioner",
            "rf.off_at_start", "positioner.limits", "positioner.velocity",
            "sequence.rf_paired",
        }
        missing = required - set(results)
        assert not missing, f"pre-flight checks never ran: {missing}"
        for check_id in required:
            assert results[check_id] == "pass", f"{check_id}: {results[check_id]}"

    def test_check_results_use_schema_enum(self, mock_instruments, short_sequence,
                                           tmp_path):
        support.run_to_terminal(mock_instruments, short_sequence, tmp_path)
        for result in _check_results(tmp_path).values():
            assert result in ("pass", "fail", "skipped", "overridden")

    def test_recorded_check_ids_match_v11_registry(self, mock_instruments,
                                                   tmp_path):
        # Tripwire: every recorded check_id must be a v1.1 registry entry,
        # a ping.<role>, or the result-only preflight.policy id.
        support.run_to_terminal(mock_instruments,
                                support.hw_angle_cut_sequence(), tmp_path)
        unknown = [cid for cid in _check_results(tmp_path)
                   if not support.is_known_check_id(cid)]
        assert not unknown, f"undocumented check_ids recorded: {unknown}"

    def test_hw_checks_do_not_run_in_software_mode(self, mock_instruments,
                                                   short_sequence, tmp_path):
        # Neither hardware-trigger check applies to a software sequence.
        support.run_to_terminal(mock_instruments, short_sequence, tmp_path)
        results = _check_results(tmp_path)
        assert "sequence.hw_compatible" not in results
        assert "trigger.count" not in results


class TestPreflightFailures:
    def test_rf_on_at_start_fails(self, mock_instruments, short_sequence, tmp_path):
        source = mock_instruments["signal_source"]
        source.connect()
        source.enable_rf()  # bench left radiating before the run
        support.run_to_terminal(mock_instruments, short_sequence, tmp_path)
        run = support.read_run(tmp_path)
        assert run["preflight"]["passed"] is False
        assert run["status"] == "failed"
        assert _check_results(tmp_path).get("rf.off_at_start") == "fail"

    def test_unpaired_rf_on_fails(self, mock_instruments, tmp_path):
        # every source.rf_on needs a downstream source.rf_off
        sequence = support.angle_cut_sequence(include_rf_off=False)
        support.run_to_terminal(mock_instruments, sequence, tmp_path)
        run = support.read_run(tmp_path)
        assert run["preflight"]["passed"] is False
        assert run["status"] == "failed"
        assert _check_results(tmp_path).get("sequence.rf_paired") == "fail"

    def test_unreachable_instrument_fails_preflight(self, mock_instruments,
                                                    short_sequence, tmp_path):
        mock_instruments["point_analyzer"] = support.load_mock_class(
            "MockPointAnalyzer"
        )(faults={"connect": InstrumentConnectionError("IDN mismatch")})
        support.run_to_terminal(mock_instruments, short_sequence, tmp_path)
        run = support.read_run(tmp_path)
        assert run["status"] == "failed"
        assert run["preflight"]["passed"] is False

    def test_failed_preflight_never_radiates_or_moves(self, mock_instruments,
                                                      tmp_path):
        sequence = support.angle_cut_sequence(include_rf_off=False)
        support.run_to_terminal(mock_instruments, sequence, tmp_path)
        # preflight state allows no RF and no production motion
        assert mock_instruments["signal_source"].get_rf_state() is False
        events = support.read_events(tmp_path)
        assert not any(e["type"] == "point_measured" for e in events)


class TestHardwareTriggerPreflight:
    """v1.1 reconciliation of the obsolete C-07 test: trigger.count is a
    REAL test-arc check now — it passes on a clean mock bench and the run
    completes (executor_events.md § Pre-flight, C-12)."""

    def test_clean_mock_bench_passes_and_run_completes(self, mock_instruments,
                                                       tmp_path):
        sequence = support.hw_angle_cut_sequence()  # 0..20 by 5, 5 points
        support.run_to_terminal(mock_instruments, sequence, tmp_path)
        run = support.read_run(tmp_path)
        assert run["preflight"]["passed"] is True
        assert run["status"] == "completed"
        results = _check_results(tmp_path)
        assert results.get("sequence.hw_compatible") == "pass"
        assert results.get("trigger.count") == "pass"

    def test_preflight_test_arc_is_4_of_4(self, mock_instruments, tmp_path):
        # min(3, expected_points) increments => 3 increments => 4 pulses,
        # reported via one trigger_capture event with context "preflight".
        support.run_to_terminal(mock_instruments,
                                support.hw_angle_cut_sequence(), tmp_path)
        captures = [e["payload"] for e in support.read_events(tmp_path)
                    if e["type"] == "trigger_capture"
                    and e["payload"]["context"] == "preflight"]
        assert len(captures) == 1
        assert captures[0]["expected"] == 4
        assert captures[0]["received"] == 4

    def test_test_arc_returns_axis_to_arc_start(self, mock_instruments,
                                                tmp_path):
        # The test arc moves 5 -> 20, then must return the axis to the arc
        # start (5).  Pre-flight runs ALL checks to completion, so pairing
        # the hw sequence with a failing sequence.rf_paired check freezes
        # the bench right after pre-flight: the run never starts and the
        # positioner must be parked at the arc start, not the test stop.
        sequence = support.hw_angle_cut_sequence(start_deg=5.0, stop_deg=25.0,
                                                 include_rf_off=False)
        support.run_to_terminal(mock_instruments, sequence, tmp_path)
        results = _check_results(tmp_path)
        assert results["sequence.rf_paired"] == "fail"
        assert results["trigger.count"] == "pass"
        assert _never_started(tmp_path)
        positioner = mock_instruments["positioner"]
        assert positioner.get_position(1) == 5.0, (
            "trigger.count must return the axis to the arc start"
        )

    def test_count_mismatch_fails_preflight_and_run_never_starts(
            self, mock_instruments, tmp_path):
        # Deterministic mismatch: the analyzer reports fewer samples than
        # the armed expectation (2 instead of the 4-pulse test arc).
        mock_instruments["point_analyzer"] = support.load_mock_class(
            "MockPointAnalyzer")(triggered_values_dbm=[-30.0, -30.0])
        support.run_to_terminal(mock_instruments,
                                support.hw_angle_cut_sequence(), tmp_path)
        run = support.read_run(tmp_path)
        assert run["preflight"]["passed"] is False
        assert run["status"] == "failed"
        checks = _checks_by_id(tmp_path)
        assert checks["trigger.count"]["result"] == "fail"
        assert "expected 4" in checks["trigger.count"]["detail"]
        assert "received 2" in checks["trigger.count"]["detail"]
        assert _never_started(tmp_path)
        assert support.read_data_rows(tmp_path) == []

    def test_positioner_trigger_fault_fails_preflight(self, mock_instruments,
                                                      tmp_path):
        # Negative twin via MockPositioner fault injection on a trigger
        # method: the test arc cannot enable the BNC output.
        mock_instruments["positioner"] = support.load_mock_class(
            "MockPositioner")(
            axis_map={"az": 1, "el": 2},
            faults={"enable_triggers": InstrumentError("BNC output dead")})
        support.run_to_terminal(mock_instruments,
                                support.hw_angle_cut_sequence(), tmp_path)
        run = support.read_run(tmp_path)
        assert run["preflight"]["passed"] is False
        assert run["status"] == "failed"
        assert _check_results(tmp_path)["trigger.count"] == "fail"
        assert _never_started(tmp_path)


def _hw_loop(body: list[dict], block_id: str = "t_loop") -> dict:
    return {"block_id": block_id, "type": "flow.angle_loop",
            "params": {"axis": "az", "start_deg": 0.0, "stop_deg": 20.0,
                       "step_deg": 5.0, "settle_s": 0.0},
            "body": body}


def _measure(block_id: str = "t_meas") -> dict:
    return {"block_id": block_id, "type": "measure.channel_power",
            "params": {}}


class TestHwCompatibleNegatives:
    """sequence.hw_compatible shape rules (executor_events.md
    § Hardware-trigger capture): every angle-loop body is exactly one
    measure.channel_power; analyzer + positioner roles present."""

    def _run(self, instruments, blocks, tmp_path):
        sequence = support.make_sequence(blocks,
                                         capture_mode="hardware_trigger")
        support.run_to_terminal(instruments, sequence, tmp_path)
        run = support.read_run(tmp_path)
        return run, _check_results(tmp_path)

    def test_nested_loop_in_body_fails(self, mock_instruments, tmp_path):
        inner = _hw_loop([_measure()], block_id="t_inner")
        run, results = self._run(mock_instruments,
                                 [_hw_loop([inner])], tmp_path)
        assert results["sequence.hw_compatible"] == "fail"
        assert run["status"] == "failed"

    def test_extra_measure_block_in_body_fails(self, mock_instruments,
                                               tmp_path):
        body = [_measure("t_meas1"), _measure("t_meas2")]
        run, results = self._run(mock_instruments, [_hw_loop(body)], tmp_path)
        assert results["sequence.hw_compatible"] == "fail"
        assert run["status"] == "failed"

    def test_motion_block_in_body_fails(self, mock_instruments, tmp_path):
        body = [{"block_id": "t_mv", "type": "motion.move_absolute",
                 "params": {"axis": "az", "position_deg": 0.0}}]
        run, results = self._run(mock_instruments, [_hw_loop(body)], tmp_path)
        assert results["sequence.hw_compatible"] == "fail"
        assert run["status"] == "failed"

    def test_no_angle_loop_fails(self, mock_instruments, tmp_path):
        run, results = self._run(mock_instruments, [_measure()], tmp_path)
        assert results["sequence.hw_compatible"] == "fail"
        assert run["status"] == "failed"

    def test_missing_positioner_role_fails(self, mock_instruments, tmp_path):
        del mock_instruments["positioner"]
        run, results = self._run(mock_instruments,
                                 [_hw_loop([_measure()])], tmp_path)
        assert results["sequence.hw_compatible"] == "fail"
        assert run["status"] == "failed"
        assert _never_started(tmp_path)

    def test_missing_analyzer_role_fails(self, mock_instruments, tmp_path):
        del mock_instruments["point_analyzer"]
        run, results = self._run(mock_instruments,
                                 [_hw_loop([_measure()])], tmp_path)
        assert results["sequence.hw_compatible"] == "fail"
        assert run["status"] == "failed"
        assert _never_started(tmp_path)


class TestLimitsResolutionChain:
    """C-13: first-class profile fields -> deprecated options.* -> executor
    defaults (±200 deg, 50 deg/s, 10 V/m)."""

    def test_first_class_axis_limits_violation_fails(self, mock_instruments,
                                                     tmp_path):
        profile = support.mock_profile()
        profile["instruments"]["positioner"]["axis_limits_deg"]["az"] = \
            {"min": -10.0, "max": 10.0}
        support.run_to_terminal(mock_instruments,
                                support.angle_cut_sequence(),  # 0..20
                                tmp_path, profile)
        run = support.read_run(tmp_path)
        assert run["status"] == "failed"
        assert _check_results(tmp_path)["positioner.limits"] == "fail"

    def test_first_class_wins_over_deprecated_options(self, mock_instruments,
                                                      tmp_path):
        # A tighter (violating) options spelling must be IGNORED when the
        # first-class field is present.
        profile = support.mock_profile()
        pos = profile["instruments"]["positioner"]
        pos.setdefault("options", {})["axis_limits_deg"] = \
            {"az": {"min": -5.0, "max": 5.0}}
        support.run_to_terminal(mock_instruments,
                                support.angle_cut_sequence(), tmp_path,
                                profile)
        assert _check_results(tmp_path)["positioner.limits"] == "pass"

    def test_deprecated_options_fallback_honored(self, mock_instruments,
                                                 tmp_path):
        profile = support.mock_profile()
        pos = profile["instruments"]["positioner"]
        del pos["axis_limits_deg"]
        pos["options"] = {"axis_limits_deg": {"az": {"min": -10.0,
                                                     "max": 10.0}}}
        support.run_to_terminal(mock_instruments,
                                support.angle_cut_sequence(), tmp_path,
                                profile)
        run = support.read_run(tmp_path)
        assert run["status"] == "failed"
        assert _check_results(tmp_path)["positioner.limits"] == "fail"

    def test_default_axis_limits_applied_when_absent(self, mock_instruments,
                                                     tmp_path):
        profile = support.mock_profile()
        pos = profile["instruments"]["positioner"]
        del pos["axis_limits_deg"]
        pos.pop("options", None)
        sequence = support.angle_cut_sequence(start_deg=250.0,
                                              stop_deg=250.0)
        support.run_to_terminal(mock_instruments, sequence, tmp_path, profile)
        checks = _checks_by_id(tmp_path)
        assert checks["positioner.limits"]["result"] == "fail"
        assert "-200.0..200.0" in checks["positioner.limits"]["detail"]

    def test_default_slew_limit_is_50(self, mock_instruments, tmp_path):
        # chamber_a pins az at 30 deg/s; with the field removed the
        # executor default (50) governs: 45 passes, 60 fails.
        profile = support.mock_profile()
        pos = profile["instruments"]["positioner"]
        del pos["max_slew_deg_per_s"]
        pos.pop("options", None)
        support.run_to_terminal(
            mock_instruments,
            support.angle_cut_sequence(slew_deg_per_s=45.0),
            tmp_path / "ok", profile)
        assert _check_results(tmp_path / "ok")["positioner.velocity"] == "pass"

        support.run_to_terminal(
            mock_instruments,
            support.angle_cut_sequence(slew_deg_per_s=60.0),
            tmp_path / "fast", profile)
        assert _check_results(
            tmp_path / "fast")["positioner.velocity"] == "fail"

    def test_first_class_slew_violation_fails(self, mock_instruments,
                                              tmp_path):
        # chamber_a first-class az limit is 30 deg/s; 45 must fail.
        support.run_to_terminal(
            mock_instruments,
            support.angle_cut_sequence(slew_deg_per_s=45.0), tmp_path)
        run = support.read_run(tmp_path)
        assert run["status"] == "failed"
        assert _check_results(tmp_path)["positioner.velocity"] == "fail"

    def test_ambient_at_threshold_fails(self, mock_instruments, tmp_path):
        # AT the configured limit is a failure, not a pass (C-13).
        profile = support.mock_profile()
        profile["instruments"]["safety_logger"]["ambient_limit_v_per_m"] = 2.5
        mock_instruments["safety_logger"] = _logger_with([_reading(2.5)])
        support.run_to_terminal(mock_instruments,
                                support.angle_cut_sequence(), tmp_path,
                                profile)
        run = support.read_run(tmp_path)
        assert run["status"] == "failed"
        assert _check_results(tmp_path)["rf.ambient"] == "fail"

    def test_ambient_options_fallback_honored(self, mock_instruments,
                                              tmp_path):
        profile = support.mock_profile()
        logger_cfg = profile["instruments"]["safety_logger"]
        del logger_cfg["ambient_limit_v_per_m"]
        logger_cfg["options"] = {"ambient_limit_v_per_m": 0.5}
        mock_instruments["safety_logger"] = _logger_with([_reading(1.0)])
        support.run_to_terminal(mock_instruments,
                                support.angle_cut_sequence(), tmp_path,
                                profile)
        assert _check_results(tmp_path)["rf.ambient"] == "fail"

    def test_ambient_default_limit_is_10(self, mock_instruments, tmp_path):
        profile = support.mock_profile()
        logger_cfg = profile["instruments"]["safety_logger"]
        del logger_cfg["ambient_limit_v_per_m"]
        logger_cfg.pop("options", None)
        mock_instruments["safety_logger"] = _logger_with([_reading(9.9)])
        support.run_to_terminal(mock_instruments,
                                support.angle_cut_sequence(),
                                tmp_path / "below", profile)
        assert _check_results(tmp_path / "below")["rf.ambient"] == "pass"

        mock_instruments["safety_logger"] = _logger_with([_reading(10.0)])
        support.run_to_terminal(mock_instruments,
                                support.angle_cut_sequence(),
                                tmp_path / "at", profile)
        assert _check_results(tmp_path / "at")["rf.ambient"] == "fail"

    def test_overdriven_reading_always_fails(self, mock_instruments,
                                             tmp_path):
        # An overdriven reading is never trusted as "below the limit",
        # however small its value (SRM landmine: the flag propagates).
        mock_instruments["safety_logger"] = _logger_with(
            [_reading(0.1, overdriven=True)])
        support.run_to_terminal(mock_instruments,
                                support.angle_cut_sequence(), tmp_path)
        run = support.read_run(tmp_path)
        assert run["status"] == "failed"
        assert _check_results(tmp_path)["rf.ambient"] == "fail"


class TestOverrides:
    """C-14: constructor-supplied overrides, mock-only, loud."""

    def test_non_mock_bench_with_overrides_fails_policy(self,
                                                        mock_instruments,
                                                        tmp_path):
        profile = support.mock_profile()
        profile["instruments"]["signal_source"]["mock"] = False
        support.run_to_terminal(mock_instruments,
                                support.angle_cut_sequence(), tmp_path,
                                profile,
                                preflight_overrides=["positioner.limits"])
        run = support.read_run(tmp_path)
        assert run["status"] == "failed"
        assert run["preflight"]["passed"] is False
        checks = _checks_by_id(tmp_path)
        assert checks["preflight.policy"]["result"] == "fail"
        assert "signal_source" in checks["preflight.policy"]["detail"]
        # the override was NOT applied — nothing recorded as overridden
        assert run["preflight"].get("overrides", []) == []
        assert _never_started(tmp_path)

    def test_unknown_override_check_id_fails_policy(self, mock_instruments,
                                                    tmp_path):
        support.run_to_terminal(mock_instruments,
                                support.angle_cut_sequence(), tmp_path,
                                preflight_overrides=["definitely.not_a_check"])
        run = support.read_run(tmp_path)
        assert run["status"] == "failed"
        checks = _checks_by_id(tmp_path)
        assert checks["preflight.policy"]["result"] == "fail"
        assert "definitely.not_a_check" in checks["preflight.policy"]["detail"]
        assert _never_started(tmp_path)

    def test_overridden_check_still_runs_with_real_outcome(self,
                                                           mock_instruments,
                                                           tmp_path):
        # rf.off_at_start would really FAIL (bench left radiating); the
        # override records "overridden" with the real outcome in detail
        # and does not count against passed — the run proceeds.
        source = mock_instruments["signal_source"]
        source.connect()
        source.enable_rf()
        support.run_to_terminal(mock_instruments,
                                support.angle_cut_sequence(), tmp_path,
                                preflight_overrides=["rf.off_at_start"])
        run = support.read_run(tmp_path)
        assert run["preflight"]["passed"] is True
        assert run["status"] == "completed"
        checks = _checks_by_id(tmp_path)
        assert checks["rf.off_at_start"]["result"] == "overridden"
        assert "real outcome: fail" in checks["rf.off_at_start"]["detail"]
        assert run["preflight"]["overrides"] == ["rf.off_at_start"]

    def test_applied_overrides_recorded_in_run_record(self, mock_instruments,
                                                      tmp_path):
        support.run_to_terminal(mock_instruments,
                                support.angle_cut_sequence(), tmp_path,
                                preflight_overrides=["positioner.limits"])
        run = support.read_run(tmp_path)
        assert run["status"] == "completed"
        checks = _checks_by_id(tmp_path)
        assert checks["positioner.limits"]["result"] == "overridden"
        assert "real outcome: pass" in checks["positioner.limits"]["detail"]
        assert run["preflight"]["overrides"] == ["positioner.limits"]
        support.assert_valid(run, "run_record.schema.json")
