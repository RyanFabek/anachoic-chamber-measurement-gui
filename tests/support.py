"""
Shared helpers and frozen-contract constants for the test suite.

The tests agent owns tests/ only. Everything here is derived from the
frozen contracts in contracts/ (v1 2026-06-11; v1.1 re-frozen 2026-06-12,
ADR-001: C-11..C-14):
  - contracts/interfaces.py
  - contracts/schemas/*.schema.json
  - contracts/executor_events.md
  - contracts/README.md  (canonical data row, block parameter reference)

Skips: code from other agents (instruments mocks/factory, executor, ui
queue runner) may not be delivered yet. Availability is probed once at
import time and exposed as skipif marks with the agreed reasons:
    "awaiting instruments agent" / "awaiting executor agent" / "awaiting ui agent"
All Phase-3 deliverables are merged, so every gate is satisfiable; a skip
showing up in a full-suite run is a regression.
"""

from __future__ import annotations

import copy
import csv
import importlib
import json
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "contracts"
SCHEMA_DIR = CONTRACTS / "schemas"
EXAMPLE_DIR = CONTRACTS / "examples"
VALIDATE_PY = CONTRACTS / "validate.py"

# ---------------------------------------------------------------------------
# Frozen contract constants (mirrors of the contracts, used as tripwires)
# ---------------------------------------------------------------------------

INTERFACE_VERSION_EXPECTED = 1

# README "Canonical data row" — frozen column order.
CANONICAL_COLUMNS = [
    "timestamp", "az_deg", "el_deg", "freq_hz", "source_power_dbm",
    "channel", "value", "unit", "noise_flag", "overdriven",
    "instrument", "block_id", "step_index",
]

# executor_events.md state table.
STATES = {
    "idle", "preflight", "ready", "running", "pausing", "paused",
    "resuming", "aborting", "safe_stopped", "completing", "completed",
    "failed",
}

TERMINAL_STATES = {"completed", "safe_stopped", "failed"}

# executor_events.md transition diagram (plus terminal -> idle acknowledge).
ALLOWED_TRANSITIONS = {
    ("idle", "preflight"),
    ("preflight", "ready"),
    ("preflight", "failed"),
    ("ready", "running"),
    ("running", "completing"),
    ("running", "pausing"),
    ("running", "aborting"),
    ("completing", "completed"),
    ("pausing", "paused"),
    ("pausing", "aborting"),     # RF-off verify failure during pause (rule 3)
    ("paused", "resuming"),
    ("paused", "aborting"),
    ("resuming", "running"),
    ("resuming", "paused"),      # mini pre-flight failure stays safe
    ("aborting", "safe_stopped"),
    ("aborting", "failed"),
    ("completed", "idle"),
    ("safe_stopped", "idle"),
    ("failed", "idle"),
}

# event.schema.json "type" enum.
EVENT_TYPES = {
    "state_changed", "preflight_check", "block_started", "block_finished",
    "step_started", "point_measured", "point_discarded", "rf_state",
    "motion", "keepalive", "progress", "log", "error", "run_summary",
    "trigger_capture",  # v1.1 (ADR-001): hardware_trigger capture report
}

# sequence.schema.json block "type" enum.
BLOCK_TYPES = {
    "source.configure_cw", "source.configure_am", "source.rf_on",
    "source.rf_off", "analyzer.configure", "analyzer.set_center",
    "motion.enable_axis", "motion.move_absolute", "motion.set_slew_velocity",
    "flow.angle_loop", "flow.freq_loop", "flow.repeat", "flow.wait",
    "measure.channel_power", "measure.marker_peak", "measure.srm_read",
    "measure.continuous_record", "data.tag", "data.note",
}

# executor_events.md pre-flight registry (role-independent ids), v1.1.
PREFLIGHT_CHECK_IDS = {
    "rf.off_at_start", "rf.ambient", "positioner.limits",
    "positioner.velocity", "sequence.rf_paired", "sequence.hw_compatible",
    "trigger.count",
}

# check_ids that appear only in RESULTS, never in the override registry:
# preflight.policy is emitted when the C-14 override policy itself is
# violated (non-mock bench, or an unknown override check_id).
PREFLIGHT_RESULT_ONLY_IDS = {"preflight.policy"}

# bench_profile.schema.json role names (ping.<role> ids derive from these).
PROFILE_ROLES = {
    "signal_source", "point_analyzer", "continuous_recorder",
    "positioner", "safety_logger",
}


def is_known_check_id(check_id: str) -> bool:
    """True if a recorded check_id is legal per the v1.1 registry
    (registry ids + ping.<role> + result-only policy ids)."""
    if check_id in PREFLIGHT_CHECK_IDS or check_id in PREFLIGHT_RESULT_ONLY_IDS:
        return True
    return (check_id.startswith("ping.")
            and check_id[len("ping."):] in PROFILE_ROLES)

ABORT_BUDGET_S = 2.0

# interfaces.py — frozen abstract-method sets per ABC.
INSTRUMENT_LIFECYCLE_METHODS = {
    "connect", "disconnect", "is_connected", "ping", "get_errors",
}

ABC_EXTRA_ABSTRACTS = {
    "SignalSource": {
        "reset", "configure_cw", "configure_am", "enable_rf", "disable_rf",
        "get_rf_state", "get_power_dbm", "get_freq_hz",
    },
    "PointAnalyzer": {
        "configure", "set_center_freq", "measure_channel_power",
        "measure_marker_peak", "arm_external_trigger",
        "fetch_triggered_capture",
    },
    "ContinuousRecorder": {
        "start_recording", "stop_and_fetch", "stop_and_save", "is_recording",
    },
    "Positioner": {
        "enable_axis", "disable_axis", "get_position", "get_axis_status",
        "move_absolute", "wait_motion_complete", "stop_axis", "abort_motion",
        "set_slew_velocity", "configure_position_triggers", "enable_triggers",
        "disable_triggers",
    },
    "SafetyLogger": {
        "load_service_table", "start_measurement", "stop_measurement",
        "read_channels",
    },
}

# ---------------------------------------------------------------------------
# JSON schema plumbing (same registry approach as contracts/validate.py)
# ---------------------------------------------------------------------------


def load_schema(name: str) -> dict:
    return json.loads((SCHEMA_DIR / name).read_text())


def load_example(name: str) -> dict:
    """Fresh deep-independent instance every call."""
    return json.loads((EXAMPLE_DIR / name).read_text())


def load_example_jsonl(name: str) -> list[dict]:
    lines = (EXAMPLE_DIR / name).read_text().strip().splitlines()
    return [json.loads(line) for line in lines]


def build_registry():
    from referencing import Registry, Resource

    registry = Registry()
    for path in SCHEMA_DIR.glob("*.schema.json"):
        schema = json.loads(path.read_text())
        registry = registry.with_resource(
            uri=schema["$id"], resource=Resource.from_contents(schema)
        )
    return registry


def validator_for(schema_name: str):
    from jsonschema import Draft202012Validator

    return Draft202012Validator(load_schema(schema_name), registry=build_registry())


def schema_errors(instance: dict, schema_name: str) -> list[str]:
    validator = validator_for(schema_name)
    return [
        f"{err.json_path}: {err.message}"
        for err in sorted(validator.iter_errors(instance), key=lambda e: e.json_path)
    ]


def assert_valid(instance: dict, schema_name: str) -> None:
    errors = schema_errors(instance, schema_name)
    assert not errors, f"instance invalid against {schema_name}:\n" + "\n".join(errors)


def is_valid(instance: dict, schema_name: str) -> bool:
    return not schema_errors(instance, schema_name)


# ---------------------------------------------------------------------------
# Availability probing for other agents' deliverables
# ---------------------------------------------------------------------------

_MOCK_CLASS_MODULES = {
    "MockSignalSource": "instruments.mocks.mock_signal_source",
    "MockPointAnalyzer": "instruments.mocks.mock_point_analyzer",
    "MockContinuousRecorder": "instruments.mocks.mock_continuous_recorder",
    "MockPositioner": "instruments.mocks.mock_positioner",
    "MockSafetyLogger": "instruments.mocks.mock_safety_logger",
}


def load_mock_class(class_name: str):
    """Load a mock class, accepting either package-level re-exports
    (instruments.mocks.MockX) or the per-class module layout from the
    instruments agent definition."""
    pkg = importlib.import_module("instruments.mocks")
    if hasattr(pkg, class_name):
        return getattr(pkg, class_name)
    module = importlib.import_module(_MOCK_CLASS_MODULES[class_name])
    return getattr(module, class_name)


def _probe_mocks() -> bool:
    try:
        for name in _MOCK_CLASS_MODULES:
            load_mock_class(name)
        return True
    except (ImportError, AttributeError):
        return False


def _probe_factory() -> bool:
    try:
        module = importlib.import_module("instruments.factory")
        return hasattr(module, "create_instrument")
    except ImportError:
        return False


def _probe_executor() -> bool:
    try:
        module = importlib.import_module("executor.engine")
        return hasattr(module, "RunEngine")
    except ImportError:
        return False


def _probe_queue_runner() -> bool:
    try:
        importlib.import_module("ui.queue_runner")
        return True
    except ImportError:
        return False


MOCKS_AVAILABLE = _probe_mocks()
FACTORY_AVAILABLE = _probe_factory()
EXECUTOR_AVAILABLE = _probe_executor()
QUEUE_RUNNER_AVAILABLE = _probe_queue_runner()

requires_mocks = pytest.mark.skipif(
    not MOCKS_AVAILABLE, reason="awaiting instruments agent"
)
requires_factory = pytest.mark.skipif(
    not FACTORY_AVAILABLE, reason="awaiting instruments agent"
)
requires_executor = pytest.mark.skipif(
    not EXECUTOR_AVAILABLE, reason="awaiting executor agent"
)
requires_executor_and_mocks = pytest.mark.skipif(
    not (EXECUTOR_AVAILABLE and MOCKS_AVAILABLE),
    reason=(
        "awaiting executor agent"
        if not EXECUTOR_AVAILABLE
        else "awaiting instruments agent"
    ),
)
requires_queue_runner = pytest.mark.skipif(
    not QUEUE_RUNNER_AVAILABLE, reason="awaiting ui agent"
)

# ---------------------------------------------------------------------------
# Sequence / profile builders (deterministic, schema-valid by construction)
# ---------------------------------------------------------------------------


def make_sequence(blocks: list[dict], *, name: str = "tests generated sequence",
                  capture_mode: str = "software") -> dict:
    return {
        "schema_version": 1,
        "sequence_id": "00000000-0000-4000-8000-0000000000ts",
        "name": name,
        "revision": 1,
        "created": "2026-06-11T00:00:00Z",
        "modified": "2026-06-11T00:00:00Z",
        "description": "Generated by the tests agent. Deterministic.",
        "capture_mode": capture_mode,
        "blocks": blocks,
    }


def angle_cut_sequence(start_deg: float = 0.0, stop_deg: float = 20.0,
                       step_deg: float = 5.0, settle_s: float = 0.0,
                       measure_type: str = "measure.channel_power",
                       capture_mode: str = "software",
                       include_rf_off: bool = True,
                       slew_deg_per_s: float = 10.0) -> dict:
    """Small azimuth cut (default 5 points: 0,5,10,15,20) for fast tests."""
    blocks = [
        {"block_id": "t_enable_az", "type": "motion.enable_axis",
         "params": {"axis": "az"}},
        {"block_id": "t_slew", "type": "motion.set_slew_velocity",
         "params": {"axis": "az", "deg_per_s": slew_deg_per_s}},
        {"block_id": "t_src_cw", "type": "source.configure_cw",
         "params": {"freq_hz": 915000000.0, "power_dbm": -10.0}},
        {"block_id": "t_ana_cfg", "type": "analyzer.configure",
         "params": {"center_hz": 915000000.0, "span_hz": 10000000.0,
                    "rbw_hz": 100000.0, "ch_bw_hz": 200000.0,
                    "ref_level_dbm": 10.0}},
        {"block_id": "t_rf_on", "type": "source.rf_on", "params": {}},
        {"block_id": "t_loop", "type": "flow.angle_loop",
         "params": {"axis": "az", "start_deg": start_deg, "stop_deg": stop_deg,
                    "step_deg": step_deg, "settle_s": settle_s},
         "body": [
             {"block_id": "t_meas", "type": measure_type, "params": {}},
         ]},
    ]
    if include_rf_off:
        blocks.append({"block_id": "t_rf_off", "type": "source.rf_off",
                       "params": {}})
    return make_sequence(blocks, capture_mode=capture_mode)


def hw_angle_cut_sequence(start_deg: float = 0.0, stop_deg: float = 20.0,
                          step_deg: float = 5.0, **kwargs) -> dict:
    """Small hardware-trigger azimuth cut (default one 5-point arc:
    0,5,10,15,20).  Shape qualifies for sequence.hw_compatible: the
    angle-loop body is exactly one measure.channel_power block."""
    return angle_cut_sequence(start_deg=start_deg, stop_deg=stop_deg,
                              step_deg=step_deg,
                              capture_mode="hardware_trigger", **kwargs)


def hw_freq_wrapped_sequence(freqs_hz: list[float],
                             start_deg: float = 0.0, stop_deg: float = 10.0,
                             step_deg: float = 5.0) -> dict:
    """flow.freq_loop wrapping one hardware-trigger angle loop (the loop
    retunes between arcs; it never sits inside one — executor_events.md
    § Hardware-trigger capture)."""
    blocks = [
        {"block_id": "t_enable_az", "type": "motion.enable_axis",
         "params": {"axis": "az"}},
        {"block_id": "t_src_cw", "type": "source.configure_cw",
         "params": {"freq_hz": float(freqs_hz[0]), "power_dbm": -10.0}},
        {"block_id": "t_ana_cfg", "type": "analyzer.configure",
         "params": {"center_hz": float(freqs_hz[0]), "span_hz": 10000000.0,
                    "rbw_hz": 100000.0, "ch_bw_hz": 200000.0,
                    "ref_level_dbm": 10.0}},
        {"block_id": "t_rf_on", "type": "source.rf_on", "params": {}},
        {"block_id": "t_freq_loop", "type": "flow.freq_loop",
         "params": {"freqs_hz": [float(f) for f in freqs_hz]},
         "body": [
             {"block_id": "t_loop", "type": "flow.angle_loop",
              "params": {"axis": "az", "start_deg": start_deg,
                         "stop_deg": stop_deg, "step_deg": step_deg,
                         "settle_s": 0.0},
              "body": [
                  {"block_id": "t_meas", "type": "measure.channel_power",
                   "params": {}},
              ]},
         ]},
        {"block_id": "t_rf_off", "type": "source.rf_off", "params": {}},
    ]
    return make_sequence(blocks, capture_mode="hardware_trigger")


def expected_angles(start_deg: float, stop_deg: float, step_deg: float) -> list[float]:
    """Inclusive of stop (matches the 72-point az_cut example: -180..175 by 5)."""
    angles = []
    a = start_deg
    n = 0
    while a <= stop_deg + 1e-9:
        angles.append(round(a, 9))
        n += 1
        a = start_deg + n * step_deg
    return angles


def mock_profile() -> dict:
    """chamber_a example profile with every instrument forced to mock mode."""
    profile = load_example("bench_profile.chamber_a.json")
    for role_cfg in profile["instruments"].values():
        role_cfg["mock"] = True
    return profile


# ---------------------------------------------------------------------------
# Executor helpers (only usable when the executor agent has delivered)
# ---------------------------------------------------------------------------


def get_run_engine():
    from executor.engine import RunEngine

    return RunEngine


def make_engine(instruments: dict, sequence: dict, run_dir,
                profile: dict | None = None, **engine_kwargs):
    """Construct a RunEngine on the PINNED v1.1 surface only (C-11,
    executor_events.md § Construction):

        RunEngine(instruments, sequence, bench_profile, *, runs_dir, ...)

    ``run_dir`` is the PARENT runs directory; the engine creates
    runs_dir/<run_id>/ itself and exposes it as ``engine.run_dir``.
    Extra keyword arguments (operator_note, queue_item_id,
    preflight_overrides, parent) pass through verbatim.
    """
    RunEngine = get_run_engine()
    if profile is None:
        profile = mock_profile()
    try:
        return RunEngine(instruments, sequence, profile, runs_dir=run_dir,
                         **engine_kwargs)
    except TypeError as exc:
        raise TypeError(
            "RunEngine no longer matches the pinned v1.1 construction "
            "surface (executor_events.md § Construction, C-11): "
            f"{exc}") from exc


def run_to_terminal(instruments: dict, sequence: dict, run_dir,
                    profile: dict | None = None, **engine_kwargs):
    """start() + wait() — for runs expected to reach a terminal state."""
    engine = make_engine(instruments, sequence, run_dir, profile,
                         **engine_kwargs)
    engine.start()
    engine.wait()
    return engine


def on_event(engine, predicate, action, *, once: bool = True) -> None:
    """Deterministic mid-run hook: run ``action(event)`` the first time an
    emitted event satisfies ``predicate``.  The engine's event mirror is
    synchronous in the worker thread (headless Signal stand-in), so this
    replaces sleep-based race windows in pause/abort/fault-injection tests.
    """
    fired = []

    def _slot(event: dict) -> None:
        if once and fired:
            return
        if predicate(event):
            fired.append(True)
            action(event)

    engine.event_emitted.connect(_slot)


# ---------------------------------------------------------------------------
# Run-artifact readers
# ---------------------------------------------------------------------------


def resolve_run_dir(base: Path) -> Path:
    """The spec writes run.json directly into run_dir; tolerate an engine
    that nests runs/<run_id>/ underneath instead."""
    base = Path(base)
    if (base / "run.json").exists():
        return base
    hits = sorted(base.glob("*/run.json")) + sorted(base.glob("runs/*/run.json"))
    if hits:
        return hits[0].parent
    raise AssertionError(f"no run.json found under {base}")


def read_run(base: Path) -> dict:
    return json.loads((resolve_run_dir(base) / "run.json").read_text())


def read_events(base: Path) -> list[dict]:
    path = resolve_run_dir(base) / "events.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def read_data_rows(base: Path) -> list[dict]:
    path = resolve_run_dir(base) / "data.csv"
    if not path.exists():
        return []
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


def read_data_header(base: Path) -> list[str]:
    path = resolve_run_dir(base) / "data.csv"
    with open(path, newline="") as fh:
        return next(csv.reader(fh))


def state_transitions(events: list[dict]) -> list[tuple[str, str]]:
    return [
        (e["payload"]["from"], e["payload"]["to"])
        for e in events
        if e["type"] == "state_changed"
    ]


def deep(obj):
    return copy.deepcopy(obj)
