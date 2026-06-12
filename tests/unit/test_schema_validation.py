"""
Contract schema validation.

Runs now (no dependency on other agents): exercises contracts/validate.py,
validates every example instance directly with jsonschema, validates every
line of the event sample, and probes each schema with known-bad mutations
so a loosened schema is caught, not just a broken example.
"""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from tests import support


# ---------------------------------------------------------------------------
# contracts/validate.py — the canonical gate
# ---------------------------------------------------------------------------


class TestValidateScript:
    def test_contract_examples_validate(self):
        """Runs contracts/validate.py as a subprocess and asserts exit code 0."""
        result = subprocess.run(
            [sys.executable, str(support.VALIDATE_PY)],
            capture_output=True, text=True, cwd=support.ROOT,
        )
        assert result.returncode == 0, result.stdout + result.stderr

    def test_validate_script_reports_all_contracts_hold(self):
        result = subprocess.run(
            [sys.executable, str(support.VALIDATE_PY)],
            capture_output=True, text=True, cwd=support.ROOT,
        )
        assert "ALL CONTRACTS HOLD" in result.stdout, result.stdout + result.stderr


# ---------------------------------------------------------------------------
# Direct example-vs-schema validation
# ---------------------------------------------------------------------------

EXAMPLE_PAIRS = [
    ("sequence.schema.json", "sequence.az_cut.json"),
    ("bench_profile.schema.json", "bench_profile.chamber_a.json"),
    ("run_record.schema.json", "run_record.paused.json"),
    ("queue.schema.json", "queue.json"),
]


class TestExamples:
    @pytest.mark.parametrize("schema_name,example_name", EXAMPLE_PAIRS)
    def test_example_validates(self, schema_name, example_name):
        support.assert_valid(support.load_example(example_name), schema_name)

    def test_every_event_sample_line_validates(self):
        validator = support.validator_for("event.schema.json")
        lines = support.load_example_jsonl("events.sample.jsonl")
        assert lines, "events.sample.jsonl is empty"
        for i, event in enumerate(lines):
            errors = list(validator.iter_errors(event))
            assert not errors, f"line {i + 1}: " + "; ".join(
                e.message for e in errors
            )

    def test_event_sample_seq_is_monotonic_from_zero(self):
        lines = support.load_example_jsonl("events.sample.jsonl")
        seqs = [e["seq"] for e in lines]
        assert seqs == list(range(len(seqs))), "seq gaps indicate lost events"

    def test_run_record_example_uses_canonical_columns(self):
        run = support.load_example("run_record.paused.json")
        assert run["data_manifest"]["columns"] == support.CANONICAL_COLUMNS

    def test_every_schema_file_is_draft_2020_12(self):
        for path in support.SCHEMA_DIR.glob("*.schema.json"):
            schema = json.loads(path.read_text())
            assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
            assert schema["$id"].startswith("chamber/")


# ---------------------------------------------------------------------------
# Cross-consistency between schemas and executor_events.md constants
# ---------------------------------------------------------------------------


class TestCrossConsistency:
    def test_event_state_enum_matches_state_machine(self):
        schema = support.load_schema("event.schema.json")
        assert set(schema["$defs"]["state"]["enum"]) == support.STATES

    def test_event_type_enum_is_frozen(self):
        schema = support.load_schema("event.schema.json")
        assert set(schema["properties"]["type"]["enum"]) == support.EVENT_TYPES

    def test_sequence_block_types_are_frozen(self):
        schema = support.load_schema("sequence.schema.json")
        enum = set(schema["$defs"]["block"]["properties"]["type"]["enum"])
        assert enum == support.BLOCK_TYPES

    def test_run_record_status_values_are_known_states(self):
        schema = support.load_schema("run_record.schema.json")
        statuses = set(schema["properties"]["status"]["enum"])
        # "created" is a persistence-only status; everything else mirrors
        # the executor state machine.
        assert statuses - {"created"} <= support.STATES

    def test_capture_modes_agree_between_sequence_and_run_record(self):
        seq_schema = support.load_schema("sequence.schema.json")
        run_schema = support.load_schema("run_record.schema.json")
        assert (
            seq_schema["properties"]["capture_mode"]["enum"]
            == run_schema["properties"]["capture_mode"]["enum"]
            == ["software", "hardware_trigger"]
        )


# ---------------------------------------------------------------------------
# Tests-agent builders must themselves emit contract-valid documents
# ---------------------------------------------------------------------------


class TestBuilders:
    def test_generated_short_sequence_is_schema_valid(self):
        support.assert_valid(support.angle_cut_sequence(), "sequence.schema.json")

    def test_generated_hw_trigger_sequence_is_schema_valid(self):
        seq = support.angle_cut_sequence(capture_mode="hardware_trigger")
        support.assert_valid(seq, "sequence.schema.json")

    def test_mock_profile_is_schema_valid(self):
        support.assert_valid(support.mock_profile(), "bench_profile.schema.json")

    def test_expected_angles_matches_72_point_example(self):
        assert len(support.expected_angles(-180.0, 175.0, 5.0)) == 72

    def test_short_sequence_has_5_points(self):
        assert support.expected_angles(0.0, 20.0, 5.0) == [0.0, 5.0, 10.0, 15.0, 20.0]


# ---------------------------------------------------------------------------
# Negative probes — each mutation MUST be rejected by its schema
# ---------------------------------------------------------------------------


def _mut_sequence(mutate):
    seq = support.load_example("sequence.az_cut.json")
    mutate(seq)
    return seq, "sequence.schema.json"


def _mut_profile(mutate):
    profile = support.load_example("bench_profile.chamber_a.json")
    mutate(profile)
    return profile, "bench_profile.schema.json"


def _mut_run(mutate):
    run = support.load_example("run_record.paused.json")
    mutate(run)
    return run, "run_record.schema.json"


def _mut_event(index, mutate):
    event = support.load_example_jsonl("events.sample.jsonl")[index]
    mutate(event)
    return event, "event.schema.json"


def _mut_queue(mutate):
    queue = support.load_example("queue.json")
    mutate(queue)
    return queue, "queue.schema.json"


SEQUENCE_MUTATIONS = {
    "missing_blocks": lambda s: s.pop("blocks"),
    "empty_blocks": lambda s: s.update(blocks=[]),
    "bad_capture_mode": lambda s: s.update(capture_mode="continuous"),
    "unknown_block_type": lambda s: s["blocks"][0].update(type="motion.dance"),
    "body_on_non_loop_block": lambda s: s["blocks"][0].update(body=[]),
    "loop_without_body": lambda s: s["blocks"][5].pop("body"),
    "revision_zero": lambda s: s.update(revision=0),
    "wrong_schema_version": lambda s: s.update(schema_version=2),
    "extra_top_level_field": lambda s: s.update(units="MHz"),
}

PROFILE_MUTATIONS = {
    "positioner_missing_axis_map": lambda p: p["instruments"]["positioner"].pop("axis_map"),
    "unknown_driver": lambda p: p["instruments"]["signal_source"].update(driver="smu9000"),
    "unknown_role": lambda p: p["instruments"].update(
        oscilloscope={"driver": "fpl1000", "mock": True}),
    "port_zero": lambda p: p["instruments"]["signal_source"].update(port=0),
    "missing_mock_flag": lambda p: p["instruments"]["signal_source"].pop("mock"),
    "unevaluated_extra_field": lambda p: p["instruments"]["signal_source"].update(
        gpib_address="GPIB0::28"),
    "axis_slot_out_of_range": lambda p: p["instruments"]["positioner"]["axis_map"].update(az=13),
}

RUN_RECORD_MUTATIONS = {
    "bad_run_id_pattern": lambda r: r.update(run_id="run_x"),
    "unknown_status": lambda r: r.update(status="exploded"),
    "timing_missing_created_at": lambda r: r["timing"].pop("created_at"),
    "abort_reason_not_in_enum": lambda r: r.update(abort_info={
        "requested_at": "2026-06-11T14:00:00Z", "reason": "boredom"}),
    "negative_time_to_safe": lambda r: r.update(abort_info={
        "requested_at": "2026-06-11T14:00:00Z", "reason": "operator",
        "time_to_safe_s": -1.0}),
    "cursor_missing_discarded_point": lambda r: r["resume_cursor"].pop("discarded_point"),
    "cursor_bad_rf_state": lambda r: r["resume_cursor"]["rf_state_on_pause"].update(
        signal_source="maybe_off"),
    "negative_row_count": lambda r: r["data_manifest"].update(row_count=-1),
    "preflight_bad_result": lambda r: r["preflight"]["checks"][0].update(result="meh"),
    "extra_top_level_field": lambda r: r.update(notes="x"),
}

EVENT_MUTATIONS = {
    "unknown_type": (0, lambda e: e.update(type="telemetry")),
    "missing_seq": (0, lambda e: e.pop("seq")),
    "negative_seq": (0, lambda e: e.update(seq=-1)),
    "extra_top_level_field": (0, lambda e: e.update(source="executor")),
    "state_changed_missing_to": (0, lambda e: e.update(payload={"from": "running"})),
    "state_changed_unknown_state": (0, lambda e: e.update(
        payload={"from": "running", "to": "warp"})),
    "point_measured_missing_row": (5, lambda e: e.update(payload={})),
    "row_bad_unit": (5, lambda e: e["payload"]["row"].update(unit="W/m2")),
    "row_missing_instrument": (5, lambda e: e["payload"]["row"].pop("instrument")),
    "progress_missing_total": (6, lambda e: e.update(payload={"points_done": 1})),
    "motion_unknown_event": (3, lambda e: e["payload"].update(event="wandered")),
    "rf_state_missing_verified": (2, lambda e: e["payload"].pop("verified")),
    "rf_state_bad_state": (2, lambda e: e["payload"].update(state="standby")),
}

QUEUE_MUTATIONS = {
    "bad_on_failure_policy": lambda q: q["policy"].update(on_failure="retry"),
    "preflight_between_runs_not_const_true": lambda q: q["policy"].update(
        preflight_between_runs=False),
    "unknown_item_status": lambda q: q["items"][0].update(status="zombie"),
    "item_missing_label": lambda q: q["items"][0].pop("label"),
    "extra_policy_field": lambda q: q["policy"].update(retries=3),
}


class TestNegativeProbes:
    @pytest.mark.parametrize("name", sorted(SEQUENCE_MUTATIONS))
    def test_sequence_rejects(self, name):
        instance, schema = _mut_sequence(SEQUENCE_MUTATIONS[name])
        assert not support.is_valid(instance, schema), f"{name}: accepted bad sequence"

    @pytest.mark.parametrize("name", sorted(PROFILE_MUTATIONS))
    def test_bench_profile_rejects(self, name):
        instance, schema = _mut_profile(PROFILE_MUTATIONS[name])
        assert not support.is_valid(instance, schema), f"{name}: accepted bad profile"

    @pytest.mark.parametrize("name", sorted(RUN_RECORD_MUTATIONS))
    def test_run_record_rejects(self, name):
        instance, schema = _mut_run(RUN_RECORD_MUTATIONS[name])
        assert not support.is_valid(instance, schema), f"{name}: accepted bad run record"

    @pytest.mark.parametrize("name", sorted(EVENT_MUTATIONS))
    def test_event_rejects(self, name):
        index, mutate = EVENT_MUTATIONS[name]
        instance, schema = _mut_event(index, mutate)
        assert not support.is_valid(instance, schema), f"{name}: accepted bad event"

    @pytest.mark.parametrize("name", sorted(QUEUE_MUTATIONS))
    def test_queue_rejects(self, name):
        instance, schema = _mut_queue(QUEUE_MUTATIONS[name])
        assert not support.is_valid(instance, schema), f"{name}: accepted bad queue"
