"""
run -> abort -> safe_stopped: RF off verified + data integrity
(awaiting executor agent).

Covers the `safe_stopped` terminal state. Timing-windowed test
(sleep allowed; this is the abort-budget audit).
"""

from __future__ import annotations

import time

import pytest

from tests import support

pytestmark = support.requires_executor_and_mocks


class TestAbortMidRun:
    def test_abort_reaches_safe_stopped_with_clean_data(self, mock_instruments,
                                                        tmp_path):
        sequence = support.angle_cut_sequence(start_deg=0.0, stop_deg=45.0,
                                              step_deg=5.0, settle_s=0.2)
        engine = support.make_engine(mock_instruments, sequence, run_dir=tmp_path)
        engine.start()
        time.sleep(0.6)  # mid-sweep
        t0 = time.time()
        engine.abort_event.set()
        engine.wait()
        elapsed = time.time() - t0

        run = support.read_run(tmp_path)
        assert run["status"] == "safe_stopped"
        support.assert_valid(run, "run_record.schema.json")

        # 2-second abort budget, audited and actual
        assert run["abort_info"]["time_to_safe_s"] <= support.ABORT_BUDGET_S
        assert elapsed <= 2.5

        # RF off — verified by the executor AND fresh off the mock
        assert run["abort_info"]["rf_off_verified"] is True
        assert mock_instruments["signal_source"].get_rf_state() is False
        assert run["abort_info"]["positioner_stopped"] is True
        assert mock_instruments["positioner"].aborted is True

        # data integrity: csv matches manifest, discarded point excluded
        rows = support.read_data_rows(tmp_path)
        assert len(rows) == run["data_manifest"]["row_count"]
        events = support.read_events(tmp_path)
        measured = sum(1 for e in events if e["type"] == "point_measured")
        assert len(rows) == measured

        # every transition legal; ends via aborting
        transitions = support.state_transitions(events)
        for frm, to in transitions:
            assert (frm, to) in support.ALLOWED_TRANSITIONS
        assert transitions[-1] == ("aborting", "safe_stopped")
