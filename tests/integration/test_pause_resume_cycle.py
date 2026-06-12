"""
run -> pause mid-sweep -> resume -> complete (awaiting executor agent).

Anchors: C-09 — pause is a recoverable abort; the discarded point is
retaken and never duplicated. Timing-windowed test (sleep allowed).
"""

from __future__ import annotations

import time

import pytest

from tests import support

pytestmark = support.requires_executor_and_mocks


class TestPauseResumeCycle:
    def test_pause_mid_sweep_resume_complete(self, mock_instruments, tmp_path):
        sequence = support.angle_cut_sequence(start_deg=0.0, stop_deg=45.0,
                                              step_deg=5.0, settle_s=0.2)
        engine = support.make_engine(mock_instruments, sequence, run_dir=tmp_path)
        engine.start()
        time.sleep(0.6)  # mid-sweep
        engine.pause_event.set()
        engine.wait()  # safe hold reached

        paused = support.read_run(tmp_path)
        assert paused["status"] == "paused"
        assert paused["resume_cursor"]["discarded_point"] is True
        assert mock_instruments["signal_source"].get_rf_state() is False

        engine.resume()
        engine.wait()  # runs to completion

        run = support.read_run(tmp_path)
        assert run["status"] == "completed"
        assert run["resume_cursor"] is None
        assert run["timing"]["paused_total_s"] > 0.0

        # full pause machinery exercised, in order
        visited = [to for _, to in
                   support.state_transitions(support.read_events(tmp_path))]
        for state in ("pausing", "paused", "resuming"):
            assert state in visited, f"never entered {state}"
        assert visited[-1] == "completed"

        events = support.read_events(tmp_path)
        assert any(e["type"] == "point_discarded" for e in events)

        # discarded point retaken, no angle measured twice
        rows = support.read_data_rows(tmp_path)
        expected = support.expected_angles(0.0, 45.0, 5.0)
        assert sorted(float(r["az_deg"]) for r in rows) == expected
        assert run["data_manifest"]["row_count"] == len(expected)
