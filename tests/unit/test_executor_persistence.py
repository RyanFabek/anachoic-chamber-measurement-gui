"""
run.json atomic writes, events.jsonl append semantics, data.csv layout
(awaiting executor agent).

Anchors: C-03 (append-only events, atomic run.json), README canonical
data row + on-disk layout, event.schema.json seq monotonicity.
"""

from __future__ import annotations

import time

import pytest

from tests import support

pytestmark = support.requires_executor_and_mocks


class TestRunRecord:
    def test_completed_run_json_is_schema_valid(self, mock_instruments,
                                                short_sequence, tmp_path):
        support.run_to_terminal(mock_instruments, short_sequence, tmp_path)
        support.assert_valid(support.read_run(tmp_path), "run_record.schema.json")

    def test_run_record_embeds_sequence_snapshot(self, mock_instruments,
                                                 short_sequence, tmp_path):
        # C-02: snapshots, not references
        support.run_to_terminal(mock_instruments, short_sequence, tmp_path)
        run = support.read_run(tmp_path)
        assert run["sequence"]["sequence_id"] == short_sequence["sequence_id"]
        assert run["sequence"]["blocks"] == short_sequence["blocks"]
        assert run["bench_profile"]["instruments"], "bench profile not embedded"

    def test_no_temp_files_left_behind(self, mock_instruments, short_sequence,
                                       tmp_path):
        # atomic write = temp file + rename; a finished run dir is clean
        support.run_to_terminal(mock_instruments, short_sequence, tmp_path)
        run_dir = support.resolve_run_dir(tmp_path)
        leftovers = [p.name for p in run_dir.iterdir()
                     if p.name.endswith((".tmp", ".part"))
                     or p.name.startswith("tmp")]
        assert not leftovers, f"non-atomic write leftovers: {leftovers}"


class TestEventsLog:
    def test_every_event_line_is_schema_valid(self, mock_instruments,
                                              short_sequence, tmp_path,
                                              event_validator):
        support.run_to_terminal(mock_instruments, short_sequence, tmp_path)
        events = support.read_events(tmp_path)
        assert events
        for i, event in enumerate(events):
            errors = list(event_validator.iter_errors(event))
            assert not errors, f"events.jsonl line {i + 1}: " + "; ".join(
                e.message for e in errors
            )

    def test_seq_is_monotonic_without_gaps(self, mock_instruments,
                                           short_sequence, tmp_path):
        support.run_to_terminal(mock_instruments, short_sequence, tmp_path)
        seqs = [e["seq"] for e in support.read_events(tmp_path)]
        assert seqs == list(range(len(seqs))), "seq gaps indicate lost events"

    def test_run_summary_or_final_state_present(self, mock_instruments,
                                                short_sequence, tmp_path):
        support.run_to_terminal(mock_instruments, short_sequence, tmp_path)
        events = support.read_events(tmp_path)
        last_states = [e["payload"]["to"] for e in events
                       if e["type"] == "state_changed"]
        assert last_states[-1] in support.TERMINAL_STATES


class TestDataCsv:
    def test_header_is_canonical_column_order(self, mock_instruments,
                                              short_sequence, tmp_path):
        support.run_to_terminal(mock_instruments, short_sequence, tmp_path)
        assert support.read_data_header(tmp_path) == support.CANONICAL_COLUMNS

    def test_row_count_matches_manifest(self, mock_instruments, short_sequence,
                                        tmp_path):
        support.run_to_terminal(mock_instruments, short_sequence, tmp_path)
        run = support.read_run(tmp_path)
        rows = support.read_data_rows(tmp_path)
        assert len(rows) == run["data_manifest"]["row_count"] == 5

    def test_manifest_names_standard_files(self, mock_instruments,
                                           short_sequence, tmp_path):
        support.run_to_terminal(mock_instruments, short_sequence, tmp_path)
        manifest = support.read_run(tmp_path)["data_manifest"]
        assert manifest["events_file"] == "events.jsonl"
        assert manifest["rows_file"] == "data.csv"
        assert manifest["columns"] == support.CANONICAL_COLUMNS


class TestPausedPersistence:
    def test_paused_run_json_survives_for_restart(self, mock_instruments,
                                                  tmp_path):
        # Hard rule 4: entering paused atomically writes run.json with
        # status=paused and a populated resume_cursor, so an app restart can
        # offer "resume previous run". Timing-windowed test (sleep allowed).
        sequence = support.angle_cut_sequence(start_deg=0.0, stop_deg=45.0,
                                              step_deg=5.0, settle_s=0.2)
        engine = support.make_engine(mock_instruments, sequence, run_dir=tmp_path)
        engine.start()
        time.sleep(0.5)
        engine.pause_event.set()
        engine.wait()
        try:
            run = support.read_run(tmp_path)
            assert run["status"] == "paused"
            cursor = run["resume_cursor"]
            assert cursor is not None
            assert cursor["block_id"]
            assert cursor["loop_indices"]
            support.assert_valid(run, "run_record.schema.json")
        finally:
            engine.abort_event.set()
            engine.wait()
