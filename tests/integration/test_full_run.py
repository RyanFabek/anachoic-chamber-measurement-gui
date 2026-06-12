"""
End-to-end: load sequence -> preflight -> run -> complete
(awaiting executor agent).

Covers the `completed` and `failed` terminal states; `safe_stopped` is
covered by test_abort_mid_run.py.
"""

from __future__ import annotations

import pytest
from jsonschema import validate

from contracts.interfaces import InstrumentError
from tests import support

pytestmark = support.requires_executor_and_mocks


class TestAzCutCompletes:
    def test_az_cut_completes(self, mock_instruments, sample_sequence, tmp_path):
        engine = support.make_engine(mock_instruments, sample_sequence,
                                     run_dir=tmp_path)
        engine.start()
        engine.wait()

        run = support.read_run(tmp_path)
        assert run["status"] == "completed"
        assert run["data_manifest"]["row_count"] == 72  # -180 to 175 by 5

        # Every event in the log must validate against event.schema.json
        schema = support.load_schema("event.schema.json")
        for event in support.read_events(tmp_path):
            validate(event, schema)

    def test_full_run_artifacts_are_consistent(self, mock_instruments,
                                               sample_sequence, tmp_path):
        support.run_to_terminal(mock_instruments, sample_sequence, tmp_path)
        run = support.read_run(tmp_path)
        rows = support.read_data_rows(tmp_path)
        events = support.read_events(tmp_path)

        support.assert_valid(run, "run_record.schema.json")
        assert len(rows) == run["data_manifest"]["row_count"]
        measured = [e for e in events if e["type"] == "point_measured"]
        assert len(measured) == len(rows)
        # every measured angle from the 72-point cut, exactly once
        assert sorted(float(r["az_deg"]) for r in rows) == support.expected_angles(
            -180.0, 175.0, 5.0
        )
        # ends physically safe
        assert mock_instruments["signal_source"].get_rf_state() is False


class TestFailedTerminal:
    def test_mid_run_instrument_death_ends_failed_and_safe(self, mock_instruments,
                                                           tmp_path):
        mock_instruments["point_analyzer"] = support.load_mock_class(
            "MockPointAnalyzer"
        )(faults={"measure_channel_power": InstrumentError("sweep engine died")})
        sequence = support.angle_cut_sequence()  # 5 points
        support.run_to_terminal(mock_instruments, sequence, tmp_path)

        run = support.read_run(tmp_path)
        assert run["status"] == "failed"
        support.assert_valid(run, "run_record.schema.json")
        assert mock_instruments["signal_source"].get_rf_state() is False
        for frm, to in support.state_transitions(support.read_events(tmp_path)):
            assert (frm, to) in support.ALLOWED_TRANSITIONS
