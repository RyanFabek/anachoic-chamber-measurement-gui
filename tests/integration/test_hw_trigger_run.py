"""
Hardware-trigger capture runs (C-12, executor_events.md § Hardware-trigger
capture): happy path, fatal count mismatch, atomic-arc pause/abort, and
flow.freq_loop wrapping hardware arcs.

Deterministic discipline: mid-run actions are driven off the engine's own
event stream (support.on_event — the event mirror is synchronous in the
worker thread), so there are no sleeps and no race windows.  The only
timing assertion is the contract's own abort budget, read from
abort_info.time_to_safe_s.
"""

from __future__ import annotations

import pytest

from tests import support

pytestmark = support.requires_executor_and_mocks

ARC_BLOCK_ID = "t_loop"
MEASURE_BLOCK_ID = "t_meas"
ANGLES = support.expected_angles(0.0, 20.0, 5.0)  # [0, 5, 10, 15, 20]


def _captures(events: list[dict], context: str) -> list[dict]:
    return [e["payload"] for e in events
            if e["type"] == "trigger_capture"
            and e["payload"]["context"] == context]


def _discards(events: list[dict]) -> list[dict]:
    return [e["payload"] for e in events if e["type"] == "point_discarded"]


def _arc_started(event: dict) -> bool:
    return (event["type"] == "step_started"
            and event["payload"].get("block_id") == ARC_BLOCK_ID)


def _entered_running(event: dict) -> bool:
    return (event["type"] == "state_changed"
            and event["payload"]["to"] == "running")


class TestHappyPath:
    def test_hw_run_completes_with_one_row_per_angle(self, mock_instruments,
                                                     tmp_path):
        engine = support.run_to_terminal(
            mock_instruments, support.hw_angle_cut_sequence(), tmp_path)
        run = support.read_run(engine.run_dir)
        assert run["status"] == "completed"

        rows = support.read_data_rows(engine.run_dir)
        assert [float(r["az_deg"]) for r in rows] == ANGLES
        assert run["data_manifest"]["row_count"] == len(ANGLES)
        # canonical rows come from the capture, stamped per angle
        assert all(r["unit"] == "dBm" for r in rows)
        assert all(r["block_id"] == MEASURE_BLOCK_ID for r in rows)

    def test_step_index_is_continuous(self, mock_instruments, tmp_path):
        engine = support.run_to_terminal(
            mock_instruments, support.hw_angle_cut_sequence(), tmp_path)
        rows = support.read_data_rows(engine.run_dir)
        assert [int(r["step_index"]) for r in rows] == list(range(len(ANGLES)))
        events = support.read_events(engine.run_dir)
        measured = [e for e in events if e["type"] == "point_measured"]
        assert len(measured) == len(rows)

    def test_trigger_capture_events_for_both_contexts(self, mock_instruments,
                                                      tmp_path):
        engine = support.run_to_terminal(
            mock_instruments, support.hw_angle_cut_sequence(), tmp_path)
        events = support.read_events(engine.run_dir)

        preflight = _captures(events, "preflight")
        assert len(preflight) == 1
        assert preflight[0]["expected"] == 4  # min(3, 5) increments + 1
        assert preflight[0]["received"] == 4

        run_caps = _captures(events, "run")
        assert len(run_caps) == 1
        assert run_caps[0]["expected"] == len(ANGLES)
        assert run_caps[0]["received"] == len(ANGLES)
        assert run_caps[0]["arc_start_deg"] == 0.0
        assert run_caps[0]["arc_stop_deg"] == 20.0

    def test_triggers_disabled_at_end_and_pulse_audit(self, mock_instruments,
                                                      tmp_path):
        support.run_to_terminal(mock_instruments,
                                support.hw_angle_cut_sequence(), tmp_path)
        positioner = mock_instruments["positioner"]
        assert positioner.triggers_enabled is False
        # enable_triggers() reset the counter at the run arc; the single
        # committed 0..20-by-5 move crossed all 5 trigger positions and
        # disable_triggers() preserved the count (pulse model).
        assert positioner.pulses_emitted == len(ANGLES)
        # disabled on every exit path: at least preflight arc + run arc
        assert positioner.call_log.count("disable_triggers") >= 2


class TestCountMismatchIsFatal:
    def test_shortfall_routes_running_aborting_failed(self, mock_instruments,
                                                      tmp_path):
        analyzer = mock_instruments["point_analyzer"]
        engine = support.make_engine(mock_instruments,
                                     support.hw_angle_cut_sequence(),
                                     tmp_path)
        # Inject the shortfall only after pre-flight passed: the run arc
        # fetch returns 3 samples against an armed expectation of 5.
        support.on_event(
            engine, _entered_running,
            lambda _e: setattr(analyzer, "triggered_values_dbm",
                               [-31.0, -31.0, -31.0]))
        engine.start()
        engine.wait()

        run = support.read_run(engine.run_dir)
        assert run["status"] == "failed"
        assert run["abort_info"]["reason"] == "instrument_error"

        transitions = support.state_transitions(
            support.read_events(engine.run_dir))
        assert ("running", "aborting") in transitions
        assert ("aborting", "failed") in transitions
        for frm, to in transitions:
            assert (frm, to) in support.ALLOWED_TRANSITIONS

    def test_error_event_carries_expected_and_received(self, mock_instruments,
                                                       tmp_path):
        analyzer = mock_instruments["point_analyzer"]
        engine = support.make_engine(mock_instruments,
                                     support.hw_angle_cut_sequence(),
                                     tmp_path)
        support.on_event(
            engine, _entered_running,
            lambda _e: setattr(analyzer, "triggered_values_dbm",
                               [-31.0, -31.0, -31.0]))
        engine.start()
        engine.wait()

        events = support.read_events(engine.run_dir)
        errors = [e["payload"] for e in events if e["type"] == "error"]
        mismatch = [p for p in errors
                    if p.get("error_class") == "TriggerCountMismatch"]
        assert len(mismatch) == 1
        assert mismatch[0]["expected"] == 5
        assert mismatch[0]["received"] == 3

        # the truncated capture is never silently written (C-12)
        assert support.read_data_rows(engine.run_dir) == []
        # the run-context capture event reported the real counts first
        run_caps = _captures(events, "run")
        assert len(run_caps) == 1
        assert (run_caps[0]["expected"], run_caps[0]["received"]) == (5, 3)
        # triggers were still disabled on the error exit path
        assert mock_instruments["positioner"].triggers_enabled is False


class TestPauseMidArcIsAtomic:
    def _pause_mid_arc(self, mock_instruments, tmp_path):
        engine = support.make_engine(mock_instruments,
                                     support.hw_angle_cut_sequence(),
                                     tmp_path)
        # The arc's step_started fires between enable_triggers() and the
        # arc move; the pause is observed at the in-arc checkpoint.
        support.on_event(engine, _arc_started, lambda _e: engine.pause())
        engine.start()
        assert engine.wait(timeout_s=30.0), "never reached a stable hold"
        return engine

    def test_partial_capture_discarded_entirely(self, mock_instruments,
                                                tmp_path):
        engine = self._pause_mid_arc(mock_instruments, tmp_path)
        try:
            run = support.read_run(engine.run_dir)
            assert run["status"] == "paused"
            events = support.read_events(engine.run_dir)
            discards = _discards(events)
            assert len(discards) == 1, (
                "exactly ONE point_discarded per interrupted arc (C-12)")
            assert discards[0]["block_id"] == ARC_BLOCK_ID
            assert discards[0]["discarded_samples"] == len(ANGLES)
            # nothing reached data.csv
            assert support.read_data_rows(engine.run_dir) == []
            assert mock_instruments["positioner"].triggers_enabled is False
        finally:
            engine.abort_event.set()
            engine.wait()

    def test_cursor_targets_arc_start_and_counts_arcs(self, mock_instruments,
                                                      tmp_path):
        engine = self._pause_mid_arc(mock_instruments, tmp_path)
        try:
            cursor = support.read_run(engine.run_dir)["resume_cursor"]
            assert cursor is not None
            assert cursor["step_target"] == {"axis": "az",
                                             "position_deg": 0.0}, (
                "resume_cursor.step_target must be the ARC START")
            assert cursor["loop_indices"] == {ARC_BLOCK_ID: 0}, (
                "a hardware loop's loop_indices counts arcs, not points")
            assert cursor["discarded_point"] is True
        finally:
            engine.abort_event.set()
            engine.wait()

    def test_resume_reruns_whole_arc_every_angle_once(self, mock_instruments,
                                                      tmp_path):
        engine = self._pause_mid_arc(mock_instruments, tmp_path)
        engine.resume()
        engine.wait()

        run = support.read_run(engine.run_dir)
        assert run["status"] == "completed"
        assert run["resume_cursor"] is None, "cursor cleared on resume"

        rows = support.read_data_rows(engine.run_dir)
        assert [float(r["az_deg"]) for r in rows] == ANGLES, (
            "resume re-runs the whole arc: every angle exactly once")
        events = support.read_events(engine.run_dir)
        assert len(_discards(events)) == 1
        # exactly one successful run-context capture (the re-run arc)
        assert len(_captures(events, "run")) == 1


class TestAbortMidArc:
    def test_abort_mid_arc_safe_stopped_zero_rows(self, mock_instruments,
                                                  tmp_path):
        engine = support.make_engine(mock_instruments,
                                     support.hw_angle_cut_sequence(),
                                     tmp_path)
        support.on_event(engine, _arc_started, lambda _e: engine.abort())
        engine.start()
        engine.wait()

        run = support.read_run(engine.run_dir)
        assert run["status"] == "safe_stopped"
        assert run["abort_info"]["reason"] == "operator"
        assert run["abort_info"]["rf_off_verified"] is True
        assert run["abort_info"]["positioner_stopped"] is True
        assert run["abort_info"]["time_to_safe_s"] <= support.ABORT_BUDGET_S

        assert support.read_data_rows(engine.run_dir) == []
        events = support.read_events(engine.run_dir)
        discards = _discards(events)
        assert len(discards) == 1
        assert discards[0]["discarded_samples"] == len(ANGLES)

        positioner = mock_instruments["positioner"]
        assert positioner.triggers_enabled is False
        assert positioner.aborted is True
        for frm, to in support.state_transitions(events):
            assert (frm, to) in support.ALLOWED_TRANSITIONS


class TestFreqLoopWrapsArcs:
    def test_rows_carry_the_right_freq_per_arc(self, mock_instruments,
                                               tmp_path):
        freqs = [1.0e9, 2.0e9]
        sequence = support.hw_freq_wrapped_sequence(freqs, 0.0, 10.0, 5.0)
        engine = support.run_to_terminal(mock_instruments, sequence, tmp_path)

        run = support.read_run(engine.run_dir)
        assert run["status"] == "completed"

        arc_angles = support.expected_angles(0.0, 10.0, 5.0)  # 3 points
        rows = support.read_data_rows(engine.run_dir)
        assert len(rows) == len(freqs) * len(arc_angles)
        for arc_idx, freq in enumerate(freqs):
            arc_rows = rows[arc_idx * len(arc_angles):
                            (arc_idx + 1) * len(arc_angles)]
            assert [float(r["freq_hz"]) for r in arc_rows] == \
                [freq] * len(arc_angles)
            assert [float(r["az_deg"]) for r in arc_rows] == arc_angles
        assert [int(r["step_index"]) for r in rows] == list(range(len(rows)))

        events = support.read_events(engine.run_dir)
        run_caps = _captures(events, "run")
        assert len(run_caps) == len(freqs), "one arc capture per frequency"
        for cap in run_caps:
            assert cap["expected"] == len(arc_angles)
            assert cap["received"] == len(arc_angles)

        # the analyzer was retuned BETWEEN arcs, never inside one
        analyzer = mock_instruments["point_analyzer"]
        assert analyzer.center_hz == freqs[-1]
