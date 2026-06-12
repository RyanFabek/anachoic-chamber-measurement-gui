"""Pre-flight check registry (contracts/executor_events.md).

Every check returns a dict matching run_record.schema.json
``preflight.checks[]``: {"check_id", "result", "detail"?}.  All checks
run to completion (no short-circuit) so the operator sees the full
go/no-go picture; the run proceeds only if every result is pass,
skipped or overridden.

No RF is enabled and no production motion happens here.  The only
instrument I/O is connect/ping, RF state read-back and the safety
logger ambient read.
"""

from __future__ import annotations

from .block_runner import angle_list, iter_blocks, roles_used

#: Conservative defaults when the bench profile carries no explicit
#: positioner limits/velocity options (matches the contract example
#: detail "az -180..175 within -200..200").
DEFAULT_AXIS_LIMITS_DEG = (-200.0, 200.0)
DEFAULT_MAX_SLEW_DEG_PER_S = 50.0
DEFAULT_AMBIENT_LIMIT_V_PER_M = 10.0


def run_preflight(instruments: dict, sequence: dict, profile: dict,
                  emit) -> tuple[bool, list[dict]]:
    """Run every applicable check. Returns (passed, checks)."""
    checks: list[dict] = []

    def add(check_id: str, ok: bool, detail: str = "") -> None:
        check = {"check_id": check_id, "result": "pass" if ok else "fail"}
        if detail:
            check["detail"] = detail
        checks.append(check)
        emit("preflight_check", dict(check))

    profile_instruments = (profile or {}).get("instruments", {})
    used = roles_used(sequence)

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
        options = (profile_instruments.get("safety_logger") or {}).get(
            "options") or {}
        limit = float(options.get("ambient_limit_v_per_m",
                                  DEFAULT_AMBIENT_LIMIT_V_PER_M))
        try:
            readings = logger.read_channels()
            bad = [r for r in readings
                   if r.overdriven or (r.unit == "V/m" and r.value > limit)]
            add("rf.ambient", not bad,
                "; ".join(f"{r.channel}={r.value}{r.unit}"
                          f"{' overdriven' if r.overdriven else ''}"
                          for r in bad))
        except Exception as exc:  # noqa: BLE001
            add("rf.ambient", False, f"{type(exc).__name__}: {exc}")

    # positioner.limits / positioner.velocity — static sequence audit.
    if instruments.get("positioner") is not None or "positioner" in used:
        pos_cfg = profile_instruments.get("positioner") or {}
        options = pos_cfg.get("options") or {}
        limits_cfg = options.get("axis_limits_deg") or {}
        lo_default, hi_default = DEFAULT_AXIS_LIMITS_DEG
        violations = []
        for axis, angle in _commanded_angles(sequence):
            lo, hi = limits_cfg.get(axis, (lo_default, hi_default))
            if not (lo <= angle <= hi):
                violations.append(f"{axis}={angle} outside {lo}..{hi}")
        add("positioner.limits", not violations, "; ".join(violations))

        max_slew = float(options.get("max_slew_deg_per_s",
                                     DEFAULT_MAX_SLEW_DEG_PER_S))
        too_fast = [f"{axis}={v} > {max_slew}"
                    for axis, v in _commanded_velocities(sequence)
                    if v > max_slew]
        add("positioner.velocity", not too_fast, "; ".join(too_fast))

    # sequence.rf_paired — every rf_on has a downstream rf_off.
    flat = [b["type"] for b in iter_blocks(sequence["blocks"])]
    unpaired = any(
        "source.rf_off" not in flat[i + 1:]
        for i, btype in enumerate(flat) if btype == "source.rf_on"
    )
    add("sequence.rf_paired", not unpaired,
        "a source.rf_on has no downstream source.rf_off" if unpaired else "")

    # trigger.count — hardware_trigger capture is not implemented in v1
    # (C-07): selecting it is a pre-flight failure, never a crash.
    if sequence.get("capture_mode") == "hardware_trigger":
        add("trigger.count", False,
            "hardware_trigger not implemented in executor v1")

    passed = all(c["result"] in ("pass", "skipped", "overridden")
                 for c in checks)
    return passed, checks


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
