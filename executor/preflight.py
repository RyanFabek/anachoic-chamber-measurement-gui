"""Pre-flight check registry (contracts/executor_events.md, v1.1).

Every check returns a dict matching run_record.schema.json
``preflight.checks[]``: {"check_id", "result", "detail"?}.  All checks
run to completion (no short-circuit) so the operator sees the full
go/no-go picture; the run proceeds only if every result is pass,
skipped or overridden.

No RF is enabled here.  The only instrument I/O is connect/ping, RF
state read-back, the safety logger ambient read, and — for
hardware_trigger sequences — the trigger.count test arc, which is the
one pre-flight check that moves (executor_events.md § Pre-flight).

v1.1 (ADR-001):

- C-13: axis limits, max slew and the ambient threshold are first-class
  bench-profile fields (``axis_limits_deg``, ``max_slew_deg_per_s``,
  ``ambient_limit_v_per_m``); the deprecated ``options.*`` spellings are
  honored for one phase, then the executor defaults apply.
- C-12: ``sequence.hw_compatible`` enforces the triggered-capture shape;
  ``trigger.count`` runs a real <=3-increment test arc and emits a
  ``trigger_capture`` event with context "preflight".
- C-14: constructor-supplied overrides, permitted only on an all-mock
  bench; overridden checks still run and record "overridden" with the
  real outcome in detail. Unknown override check_ids fail pre-flight.
"""

from __future__ import annotations

from contracts.interfaces import TriggerCountMismatch

from .block_runner import (
    angle_list,
    hw_expected_points,
    hw_loop_qualifies,
    iter_blocks,
    roles_used,
)

#: Executor defaults when the bench profile carries no explicit limits
#: (contracts/README.md C-13).
DEFAULT_AXIS_LIMITS_DEG = (-200.0, 200.0)
DEFAULT_MAX_SLEW_DEG_PER_S = 50.0
DEFAULT_AMBIENT_LIMIT_V_PER_M = 10.0

#: Maximum number of step increments in the trigger.count test arc.
TRIGGER_TEST_MAX_INCREMENTS = 3

#: Registry of role-independent check ids (executor_events.md table).
_STATIC_CHECK_IDS = {
    "rf.off_at_start", "rf.ambient", "positioner.limits",
    "positioner.velocity", "sequence.rf_paired", "sequence.hw_compatible",
    "trigger.count",
}

#: Instrument roles defined by bench_profile.schema.json.
_KNOWN_ROLES = {
    "signal_source", "point_analyzer", "continuous_recorder",
    "positioner", "safety_logger",
}


def _known_check_id(check_id: str) -> bool:
    """True if check_id matches a pre-flight registry entry."""
    if check_id in _STATIC_CHECK_IDS:
        return True
    if check_id.startswith("ping."):
        return check_id[len("ping."):] in _KNOWN_ROLES
    return False


# ---------------------------------------------------------------------------
# C-13: first-class limit fields with deprecated options.* fallback
# ---------------------------------------------------------------------------

def _limits_for_axis(pos_cfg: dict, axis: str) -> tuple[float, float]:
    """(min, max) travel limits for a logical axis."""
    entry = (pos_cfg.get("axis_limits_deg") or {}).get(axis)
    if entry is None:  # deprecated spelling, honored one phase (C-13)
        entry = ((pos_cfg.get("options") or {}).get("axis_limits_deg")
                 or {}).get(axis)
    if entry is None:
        return DEFAULT_AXIS_LIMITS_DEG
    if isinstance(entry, dict):
        return float(entry["min"]), float(entry["max"])
    lo, hi = entry  # legacy [min, max] pair
    return float(lo), float(hi)


def _max_slew_for_axis(pos_cfg: dict, axis: str) -> float:
    """Maximum slew velocity (deg/s) for a logical axis."""
    for entry in (pos_cfg.get("max_slew_deg_per_s"),
                  (pos_cfg.get("options") or {}).get("max_slew_deg_per_s")):
        if isinstance(entry, dict):
            if axis in entry:
                return float(entry[axis])
        elif entry is not None:  # legacy scalar applies to every axis
            return float(entry)
    return DEFAULT_MAX_SLEW_DEG_PER_S


def _ambient_limit(logger_cfg: dict) -> float:
    limit = logger_cfg.get("ambient_limit_v_per_m")
    if limit is None:  # deprecated spelling, honored one phase (C-13)
        limit = (logger_cfg.get("options") or {}).get("ambient_limit_v_per_m")
    if limit is None:
        return DEFAULT_AMBIENT_LIMIT_V_PER_M
    return float(limit)


# ---------------------------------------------------------------------------
# Registry runner
# ---------------------------------------------------------------------------

def run_preflight(instruments: dict, sequence: dict, profile: dict,
                  emit, overrides: list[str] | None = None,
                  ) -> tuple[bool, list[dict], list[str]]:
    """Run every applicable check.

    Returns (passed, checks, applied_overrides) where applied_overrides
    lists the check_ids actually recorded as "overridden"
    (run_record.preflight.overrides).
    """
    checks: list[dict] = []
    applied: list[str] = []
    override_set = set(overrides or [])
    profile_instruments = (profile or {}).get("instruments", {})

    def record(check: dict) -> None:
        checks.append(check)
        emit("preflight_check", dict(check))

    # ---- C-14 override policy (loud, never silently ignored) -------------
    policy_problems: list[str] = []
    apply_overrides = bool(override_set)
    if override_set:
        non_mock = sorted(role for role, cfg in profile_instruments.items()
                          if not (cfg or {}).get("mock", False))
        if non_mock:
            policy_problems.append(
                "overrides are permitted only when every instrument in the "
                "profile has mock=true; offending roles: "
                + ", ".join(non_mock))
            apply_overrides = False
        unknown = sorted(c for c in override_set if not _known_check_id(c))
        if unknown:
            policy_problems.append(
                "override check_ids match no pre-flight registry entry: "
                + ", ".join(unknown))
    if policy_problems:
        record({"check_id": "preflight.policy", "result": "fail",
                "detail": "; ".join(policy_problems)})

    def add(check_id: str, ok: bool, detail: str = "") -> None:
        if apply_overrides and check_id in override_set:
            real = "pass" if ok else "fail"
            detail = (f"overridden; real outcome: {real}"
                      + (f" ({detail})" if detail else ""))
            check = {"check_id": check_id, "result": "overridden",
                     "detail": detail}
            applied.append(check_id)
        else:
            check = {"check_id": check_id, "result": "pass" if ok else "fail"}
            if detail:
                check["detail"] = detail
        record(check)

    used = roles_used(sequence)
    hw_mode = sequence.get("capture_mode") == "hardware_trigger"

    # ping.<role> — connect + liveness for every bench role; a role the
    # sequence needs but the bench lacks is an immediate fail.
    for role in sorted(set(instruments) | used):
        inst = instruments.get(role)
        if inst is None:
            add(f"ping.{role}", False,
                "sequence requires this role but it is not on the bench")
            continue
        detail = ""
        try:
            inst.connect()
            ok = bool(inst.ping())
            if not ok:
                detail = "ping returned false"
        except Exception as exc:  # noqa: BLE001 — recorded, not raised
            ok = False
            detail = f"{type(exc).__name__}: {exc}"
        add(f"ping.{role}", ok, detail)

    # rf.off_at_start — the bench must not already be radiating.
    source = instruments.get("signal_source")
    if source is not None:
        try:
            rf_on = bool(source.get_rf_state())
            add("rf.off_at_start", not rf_on,
                "RF output is already ON" if rf_on else "")
        except Exception as exc:  # noqa: BLE001
            add("rf.off_at_start", False, f"{type(exc).__name__}: {exc}")

    # rf.ambient — all safety-logger channels below the configured limit;
    # an overdriven reading is never trusted as "below".
    logger = instruments.get("safety_logger")
    if logger is not None:
        limit = _ambient_limit(profile_instruments.get("safety_logger") or {})
        try:
            readings = logger.read_channels()
            bad = [r for r in readings
                   if r.overdriven or (r.unit == "V/m" and r.value >= limit)]
            add("rf.ambient", not bad,
                "; ".join(f"{r.channel}={r.value}{r.unit}"
                          f"{' overdriven' if r.overdriven else ''}"
                          for r in bad))
        except Exception as exc:  # noqa: BLE001
            add("rf.ambient", False, f"{type(exc).__name__}: {exc}")

    # positioner.limits / positioner.velocity — static sequence audit.
    pos_cfg = profile_instruments.get("positioner") or {}
    if instruments.get("positioner") is not None or "positioner" in used:
        violations = []
        for axis, angle in _commanded_angles(sequence):
            lo, hi = _limits_for_axis(pos_cfg, axis)
            if not (lo <= angle <= hi):
                violations.append(f"{axis}={angle} outside {lo}..{hi}")
        add("positioner.limits", not violations, "; ".join(violations))

        too_fast = [f"{axis}={v} > {_max_slew_for_axis(pos_cfg, axis)}"
                    for axis, v in _commanded_velocities(sequence)
                    if v > _max_slew_for_axis(pos_cfg, axis)]
        add("positioner.velocity", not too_fast, "; ".join(too_fast))

    # sequence.rf_paired — every rf_on has a downstream rf_off.
    flat = [b["type"] for b in iter_blocks(sequence["blocks"])]
    unpaired = any(
        "source.rf_off" not in flat[i + 1:]
        for i, btype in enumerate(flat) if btype == "source.rf_on"
    )
    add("sequence.rf_paired", not unpaired,
        "a source.rf_on has no downstream source.rf_off" if unpaired else "")

    # sequence.hw_compatible + trigger.count — hardware_trigger mode only;
    # neither check runs for software-mode sequences.
    if hw_mode:
        _check_hw_compatible(instruments, sequence, add)
        _check_trigger_count(instruments, sequence, pos_cfg, emit, add)

    passed = all(c["result"] in ("pass", "skipped", "overridden")
                 for c in checks)
    return passed, checks, applied


# ---------------------------------------------------------------------------
# Hardware-trigger checks (v1.1, C-12)
# ---------------------------------------------------------------------------

def _check_hw_compatible(instruments: dict, sequence: dict, add) -> None:
    """Shape rules from executor_events.md § Hardware-trigger capture."""
    problems: list[str] = []
    loops = [b for b in iter_blocks(sequence["blocks"])
             if b["type"] == "flow.angle_loop"]
    if not loops:
        problems.append("sequence contains no flow.angle_loop")
    for loop in loops:
        if not hw_loop_qualifies(loop):
            problems.append(
                f"{loop['block_id']}: angle-loop body must be exactly one "
                "measure.channel_power block")
            continue
        params = loop.get("params") or {}
        try:
            if hw_expected_points(float(params["start_deg"]),
                                  float(params["stop_deg"]),
                                  float(params["step_deg"])) < 1:
                problems.append(f"{loop['block_id']}: arc spans no points")
        except Exception as exc:  # noqa: BLE001 — bad params, not a crash
            problems.append(f"{loop['block_id']}: {exc}")
    for role in ("point_analyzer", "positioner"):
        if instruments.get(role) is None:
            problems.append(f"required role '{role}' not on the bench")
    add("sequence.hw_compatible", not problems, "; ".join(problems))


def _check_trigger_count(instruments: dict, sequence: dict, pos_cfg: dict,
                         emit, add) -> None:
    """Real test arc: <=3 increments of the first hardware angle loop,
    within axis limits, triggers enabled, analyzer armed, counts compared,
    axis returned to the arc start.  The one pre-flight check that moves.
    """
    positioner = instruments.get("positioner")
    analyzer = instruments.get("point_analyzer")
    loop = next((b for b in iter_blocks(sequence["blocks"])
                 if b["type"] == "flow.angle_loop"), None)
    if loop is None:
        add("trigger.count", False, "sequence contains no flow.angle_loop")
        return
    if positioner is None or analyzer is None:
        add("trigger.count", False,
            "positioner and point_analyzer are required on the bench")
        return
    params = loop["params"]
    axis = params["axis"]
    axis_map = pos_cfg.get("axis_map") or {}
    if axis not in axis_map:
        add("trigger.count", False,
            f"logical axis '{axis}' not in bench profile axis_map")
        return
    slot = int(axis_map[axis])
    start = float(params["start_deg"])
    stop = float(params["stop_deg"])
    step = float(params["step_deg"])
    try:
        full_points = hw_expected_points(start, stop, step)
    except Exception as exc:  # noqa: BLE001
        add("trigger.count", False, str(exc))
        return
    if full_points < 1:
        add("trigger.count", False, "arc spans no points")
        return

    # Test arc: min(3, expected_points) increments, shrunk to stay within
    # the axis travel limits.
    n_inc = min(TRIGGER_TEST_MAX_INCREMENTS, full_points)
    lo, hi = _limits_for_axis(pos_cfg, axis)
    test_stop = start + n_inc * step
    while n_inc > 1 and not (lo <= test_stop <= hi):
        n_inc -= 1
        test_stop = start + n_inc * step
    expected = n_inc + 1

    try:
        positioner.configure_position_triggers(slot, start, test_stop, step)
        analyzer.arm_external_trigger(expected)
        positioner.move_absolute(slot, start, wait=True)
        positioner.enable_triggers()
        try:
            positioner.move_absolute(slot, test_stop, wait=True)
        finally:
            positioner.disable_triggers()  # every exit path
        capture = analyzer.fetch_triggered_capture()
        received = len(capture.values_dbm)
        emit("trigger_capture", {
            "axis": axis, "expected": expected, "received": received,
            "arc_start_deg": start, "arc_stop_deg": test_stop,
            "context": "preflight",
        })
        positioner.move_absolute(slot, start, wait=True)  # back to arc start
        add("trigger.count", received == expected,
            "" if received == expected
            else f"expected {expected} triggers, received {received}")
    except TriggerCountMismatch as exc:
        add("trigger.count", False, str(exc))
    except Exception as exc:  # noqa: BLE001 — recorded, not raised
        add("trigger.count", False, f"{type(exc).__name__}: {exc}")


# ---------------------------------------------------------------------------
# Static sequence walkers
# ---------------------------------------------------------------------------

def _commanded_angles(sequence: dict):
    for block in iter_blocks(sequence["blocks"]):
        params = block.get("params") or {}
        if block["type"] == "flow.angle_loop":
            for angle in angle_list(params):
                yield params["axis"], float(angle)
        elif block["type"] == "motion.move_absolute":
            yield params["axis"], float(params["position_deg"])


def _commanded_velocities(sequence: dict):
    for block in iter_blocks(sequence["blocks"]):
        if block["type"] == "motion.set_slew_velocity":
            params = block["params"]
            yield params["axis"], float(params["deg_per_s"])
