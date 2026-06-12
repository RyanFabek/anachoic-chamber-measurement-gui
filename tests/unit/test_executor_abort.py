"""
Abort -> safe_stopped within the 2-second budget (awaiting executor agent).

Anchors: executor_events.md hard rules 2, 5, 6; abort budget <= 2.0 s
recorded as abort_info.time_to_safe_s. Timing tests — time.sleep allowed.
"""

from __future__ import annotations

import time

import pytest

from tests import support

pytestmark = support.requires_executor_and_mocks


def _slow_sequence():
    return support.angle_cut_sequence(start_deg=0.0, stop_deg=45.0, step_deg=5.0,
                                      settle_s=0.2)


class TestAbortTiming:
    def test_abort_within_budget(self, mock_instruments, sample_sequence, tmp_path):
        engine = support.make_engine(mock_instruments, sample_sequence,
                                     run_dir=tmp_path)
        engine.start()
        time.sleep(0.3)
        t0 = time.time()
        engine.abort_event.set()
        engine.wait()
        elapsed = time.time() - t0

        run = support.read_run(tmp_path)
        assert run["status"] == "safe_stopped"
        assert run["abort_info"]["time_to_safe_s"] <= support.ABORT_BUDGET_S
        assert elapsed <= 2.5  # generous wall-clock margin


class TestAbortSafety:
    def test_abort_reaches_safe_state(self, mock_instruments, tmp_path):
        engine = support.make_engine(mock_instruments, _slow_sequence(),
                                     run_dir=tmp_path)
        engine.start()
        time.sleep(0.3)
        engine.abort_event.set()
        engine.wait()

        run = support.read_run(tmp_path)
        assert run["status"] == "safe_stopped"
        assert run["abort_info"]["rf_off_verified"] is True
        assert run["abort_info"]["positioner_stopped"] is True
        # physical check straight off the mocks
        assert mock_instruments["signal_source"].get_rf_state() is False
        assert mock_instruments["positioner"].aborted is True, (
            "abort must hard-stop via abort_motion(), not a graceful stop"
        )

    def test_abort_data_integrity(self, mock_instruments, tmp_path):
        # Discarded in-flight point never reaches data.csv (hard rule 5).
        engine = support.make_engine(mock_instruments, _slow_sequence(),
                                     run_dir=tmp_path)
        engine.start()
        time.sleep(0.5)
        engine.abort_event.set()
        engine.wait()

        run = support.read_run(tmp_path)
        rows = support.read_data_rows(tmp_path)
        assert len(rows) == run["data_manifest"]["row_count"]
        events = support.read_events(tmp_path)
        measured = sum(1 for e in events if e["type"] == "point_measured")
        assert len(rows) == measured, (
            "data.csv rows must match point_measured events exactly "
            "(discarded points appear only as point_discarded events)"
        )

    def test_aborted_run_record_is_schema_valid(self, mock_instruments, tmp_path):
        engine = support.make_engine(mock_instruments, _slow_sequence(),
                                     run_dir=tmp_path)
        engine.start()
        time.sleep(0.3)
        engine.abort_event.set()
        engine.wait()
        support.assert_valid(support.read_run(tmp_path), "run_record.schema.json")

    def test_abort_from_paused_reaches_safe_stopped(self, mock_instruments,
                                                    tmp_path):
        # paused --abort--> aborting --> safe_stopped (transition diagram)
        engine = support.make_engine(mock_instruments, _slow_sequence(),
                                     run_dir=tmp_path)
        engine.start()
        time.sleep(0.5)
        engine.pause_event.set()
        engine.wait()
        assert support.read_run(tmp_path)["status"] == "paused"

        engine.abort_event.set()
        engine.wait()
        run = support.read_run(tmp_path)
        assert run["status"] == "safe_stopped"
        for frm, to in support.state_transitions(support.read_events(tmp_path)):
            assert (frm, to) in support.ALLOWED_TRANSITIONS
