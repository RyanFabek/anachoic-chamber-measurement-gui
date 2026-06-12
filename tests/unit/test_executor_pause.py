"""
Pause -> safe hold -> resume -> retake (awaiting executor agent).

Anchors: C-09 (pause is a recoverable abort), executor_events.md hard
rules 3-5. These are timing-sensitive scenario tests — the only place
time.sleep is permitted by the test discipline.
"""

from __future__ import annotations

import time

import pytest

from contracts.interfaces import VerificationError
from tests import support

pytestmark = support.requires_executor_and_mocks


def _slow_sequence():
    # 10 points with a 0.2 s settle gives a comfortable pause window.
    return support.angle_cut_sequence(start_deg=0.0, stop_deg=45.0, step_deg=5.0,
                                      settle_s=0.2)


def _drain(engine):
    """Make sure a paused engine thread terminates before the test exits."""
    try:
        engine.abort_event.set()
        engine.wait()
    except Exception:
        pass


class TestPause:
    def test_pause_produces_valid_cursor(self, mock_instruments, sample_sequence,
                                         tmp_path):
        engine = support.make_engine(mock_instruments, sample_sequence,
                                     run_dir=tmp_path)
        engine.start()
        time.sleep(0.5)  # let it get a few points in
        engine.pause_event.set()
        engine.wait()  # blocks until paused
        try:
            run = support.read_run(tmp_path)
            assert run["status"] == "paused"
            assert run["resume_cursor"] is not None
            assert run["resume_cursor"]["discarded_point"] is True

            # RF must be off — verified (hard rule 3)
            assert (run["resume_cursor"]["rf_state_on_pause"]["signal_source"]
                    == "off_verified")

            # data.csv must NOT contain the discarded point (hard rule 5)
            rows = support.read_data_rows(tmp_path)
            assert len(rows) == run["data_manifest"]["row_count"]
        finally:
            _drain(engine)

    def test_paused_run_record_is_schema_valid(self, mock_instruments, tmp_path):
        engine = support.make_engine(mock_instruments, _slow_sequence(),
                                     run_dir=tmp_path)
        engine.start()
        time.sleep(0.5)
        engine.pause_event.set()
        engine.wait()
        try:
            support.assert_valid(support.read_run(tmp_path),
                                 "run_record.schema.json")
        finally:
            _drain(engine)

    def test_pause_is_physically_safe(self, mock_instruments, tmp_path):
        engine = support.make_engine(mock_instruments, _slow_sequence(),
                                     run_dir=tmp_path)
        engine.start()
        time.sleep(0.5)
        engine.pause_event.set()
        engine.wait()
        try:
            # read the mocks directly: RF actually off, fresh read-back
            assert mock_instruments["signal_source"].get_rf_state() is False
            events = support.read_events(tmp_path)
            assert any(e["type"] == "point_discarded" for e in events), (
                "in-flight point must be emitted as point_discarded"
            )
        finally:
            _drain(engine)


class TestResume:
    def test_pause_resume_completes_with_full_data(self, mock_instruments,
                                                   tmp_path):
        sequence = _slow_sequence()
        engine = support.make_engine(mock_instruments, sequence, run_dir=tmp_path)
        engine.start()
        time.sleep(0.5)
        engine.pause_event.set()
        engine.wait()  # paused
        assert support.read_run(tmp_path)["status"] == "paused"

        engine.resume()
        engine.wait()  # runs to completion

        run = support.read_run(tmp_path)
        assert run["status"] == "completed"
        assert run["resume_cursor"] is None, "cursor must be cleared on resume"

        # the discarded point was retaken: every angle exactly once
        rows = support.read_data_rows(tmp_path)
        expected = support.expected_angles(0.0, 45.0, 5.0)
        measured = sorted(float(r["az_deg"]) for r in rows)
        assert measured == expected, (
            f"expected one row per angle {expected}, got {measured}"
        )
        assert run["data_manifest"]["row_count"] == len(expected)


class TestPauseEscalation:
    def test_rf_stuck_on_pause_escalates_to_abort(self, mock_instruments,
                                                  tmp_path):
        # Hard rule 3: if disable_rf() raises VerificationError during
        # pausing, the run goes to aborting with reason=instrument_error —
        # never to paused (the source may still be radiating).
        mock_instruments["signal_source"] = support.load_mock_class(
            "MockSignalSource"
        )(faults={"disable_rf": VerificationError("RF stuck on")})
        engine = support.make_engine(mock_instruments, _slow_sequence(),
                                     run_dir=tmp_path)
        engine.start()
        time.sleep(0.5)
        engine.pause_event.set()
        engine.wait()
        try:
            run = support.read_run(tmp_path)
            assert run["status"] != "paused", (
                "entered paused with RF off-verify failed — still-radiating hazard"
            )
            assert run["status"] in ("failed", "safe_stopped")
            assert run["abort_info"] is not None
            assert run["abort_info"]["reason"] == "instrument_error"
            assert run["abort_info"].get("rf_off_verified") is False
        finally:
            _drain(engine)
