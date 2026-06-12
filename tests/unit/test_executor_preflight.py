"""
Pre-flight check registry, pass and fail paths (awaiting executor agent).

Anchors: executor_events.md check registry table; preflight --fail--> failed
transition; run_record.schema.json preflight block.
"""

from __future__ import annotations

import pytest

from contracts.interfaces import InstrumentConnectionError
from tests import support

pytestmark = support.requires_executor_and_mocks


def _check_results(tmp_path) -> dict:
    run = support.read_run(tmp_path)
    return {c["check_id"]: c["result"] for c in run["preflight"]["checks"]}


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

    def test_hardware_trigger_mode_fails_in_v1(self, mock_instruments, tmp_path):
        # C-07: selecting hardware_trigger without executor support is a
        # pre-flight failure (trigger.count), not a crash.
        sequence = support.angle_cut_sequence(capture_mode="hardware_trigger")
        support.run_to_terminal(mock_instruments, sequence, tmp_path)
        run = support.read_run(tmp_path)
        assert run["preflight"]["passed"] is False
        assert run["status"] == "failed"
        assert _check_results(tmp_path).get("trigger.count") == "fail"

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
