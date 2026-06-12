"""
Executor state machine transitions (awaiting executor agent).

Anchors: contracts/executor_events.md — state table, transition diagram,
hard rule 1 (state_changed first), terminal states.
"""

from __future__ import annotations

import pytest

from contracts.interfaces import InstrumentError
from tests import support

pytestmark = support.requires_executor_and_mocks


class TestHappyPath:
    def test_short_run_reaches_completed(self, mock_instruments, short_sequence, tmp_path):
        support.run_to_terminal(mock_instruments, short_sequence, tmp_path)
        assert support.read_run(tmp_path)["status"] == "completed"

    def test_every_observed_transition_is_allowed(self, mock_instruments,
                                                  short_sequence, tmp_path):
        support.run_to_terminal(mock_instruments, short_sequence, tmp_path)
        transitions = support.state_transitions(support.read_events(tmp_path))
        assert transitions, "no state_changed events emitted"
        for frm, to in transitions:
            assert (frm, to) in support.ALLOWED_TRANSITIONS, (
                f"illegal transition {frm} -> {to}"
            )

    def test_happy_path_visits_expected_states_in_order(self, mock_instruments,
                                                        short_sequence, tmp_path):
        support.run_to_terminal(mock_instruments, short_sequence, tmp_path)
        visited = [to for _, to in
                   support.state_transitions(support.read_events(tmp_path))]
        # preflight/ready/running/completing/completed must appear in order
        expected = ["preflight", "ready", "running", "completing", "completed"]
        indices = []
        for state in expected:
            assert state in visited, f"state {state} never entered"
            indices.append(visited.index(state))
        assert indices == sorted(indices), f"states out of order: {visited}"

    def test_first_event_is_state_changed(self, mock_instruments, short_sequence,
                                          tmp_path):
        support.run_to_terminal(mock_instruments, short_sequence, tmp_path)
        events = support.read_events(tmp_path)
        assert events[0]["type"] == "state_changed"  # hard rule 1

    def test_state_chain_is_contiguous(self, mock_instruments, short_sequence,
                                       tmp_path):
        # Each state_changed must depart from the state the previous one
        # arrived at — no teleporting.
        support.run_to_terminal(mock_instruments, short_sequence, tmp_path)
        transitions = support.state_transitions(support.read_events(tmp_path))
        for (_, prev_to), (frm, _) in zip(transitions, transitions[1:]):
            assert frm == prev_to, f"chain break: arrived {prev_to}, departed {frm}"


class TestFailurePath:
    def test_instrument_error_ends_in_failed(self, mock_instruments,
                                             short_sequence, tmp_path):
        mock_instruments["point_analyzer"] = support.load_mock_class(
            "MockPointAnalyzer"
        )(faults={"measure_channel_power": InstrumentError("sweep engine died")})
        support.run_to_terminal(mock_instruments, short_sequence, tmp_path)
        run = support.read_run(tmp_path)
        assert run["status"] == "failed"

    def test_failure_emits_error_event(self, mock_instruments, short_sequence,
                                       tmp_path):
        mock_instruments["point_analyzer"] = support.load_mock_class(
            "MockPointAnalyzer"
        )(faults={"measure_channel_power": InstrumentError("sweep engine died")})
        support.run_to_terminal(mock_instruments, short_sequence, tmp_path)
        events = support.read_events(tmp_path)
        errors = [e for e in events if e["type"] == "error"]
        assert errors, "failed run must emit at least one error event"
        assert any(e["payload"]["error_class"] == "InstrumentError" for e in errors)

    def test_failure_path_transitions_are_legal(self, mock_instruments,
                                                short_sequence, tmp_path):
        mock_instruments["point_analyzer"] = support.load_mock_class(
            "MockPointAnalyzer"
        )(faults={"measure_channel_power": InstrumentError("sweep engine died")})
        support.run_to_terminal(mock_instruments, short_sequence, tmp_path)
        for frm, to in support.state_transitions(support.read_events(tmp_path)):
            assert (frm, to) in support.ALLOWED_TRANSITIONS

    def test_rf_is_off_after_failure(self, mock_instruments, short_sequence,
                                     tmp_path):
        mock_instruments["point_analyzer"] = support.load_mock_class(
            "MockPointAnalyzer"
        )(faults={"measure_channel_power": InstrumentError("sweep engine died")})
        support.run_to_terminal(mock_instruments, short_sequence, tmp_path)
        assert mock_instruments["signal_source"].get_rf_state() is False, (
            "failed run left RF radiating"
        )


class TestSingleRunGuard:
    """Regression: a finished engine restarted via the UI reused run_dir,
    reset the seq counter (illegal completed->preflight transition) and
    corrupted the manifest (run_20260612_205035_53zr). One engine = one
    run, per executor_events.md rule 8."""

    def test_restarting_terminal_engine_raises(self, mock_instruments,
                                               short_sequence, tmp_path):
        from executor.errors import ExecutorError

        engine = support.run_to_terminal(mock_instruments, short_sequence,
                                         tmp_path)
        assert support.read_run(tmp_path)["status"] == "completed"
        with pytest.raises(ExecutorError):
            engine.start()

    def test_restart_attempt_leaves_artifacts_intact(self, mock_instruments,
                                                     short_sequence, tmp_path):
        from executor.errors import ExecutorError

        engine = support.run_to_terminal(mock_instruments, short_sequence,
                                         tmp_path)
        events_before = support.read_events(tmp_path)
        rows_before = support.read_data_rows(tmp_path)
        try:
            engine.start()
        except ExecutorError:
            pass
        engine.wait(timeout_s=2.0)
        assert support.read_events(tmp_path) == events_before
        assert support.read_data_rows(tmp_path) == rows_before
        seqs = [e["seq"] for e in events_before]
        assert seqs == sorted(set(seqs)), "seq must stay monotonic"
