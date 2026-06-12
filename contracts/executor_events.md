# Executor state machine and event contract (v1.1)

Status: FROZEN 2026-06-11; v1.1 re-frozen 2026-06-12 (ADR-001).
Owner: lead session. Change protocol: ADR + version bump.

v1.1 changes: construction/lifecycle API pinned (§ Construction), hardware
trigger execution specified (§ Hardware-trigger capture), pre-flight
overrides channel specified (§ Pre-flight). The v1 state machine, event
rules and threading model are unchanged.

The executor is a single-run state machine running on a worker thread (QThread).
It consumes one (sequence, bench_profile) pair and emits events conforming to
`schemas/event.schema.json` — simultaneously to `runs/<run_id>/events.jsonl`
(append-only, flushed per line) and to a Qt signal carrying the identical dict.
The UI is a pure consumer of events and `run.json`; it never reaches into
executor internals. The QueueRunner sits above the executor and is invisible
to it.

## States

| State | Meaning | RF allowed | Motion allowed |
|---|---|---|---|
| `idle` | No run loaded / run finished and acknowledged | no | no |
| `preflight` | Running the go/no-go checklist | no (except SRM ambient read) | test moves only (trigger check) |
| `ready` | Pre-flight passed, awaiting start | no | no |
| `running` | Executing blocks | per sequence | per sequence |
| `pausing` | Pause requested; reaching safe hold | being disabled + verified | being stopped (`stop_axis`) |
| `paused` | Safe hold: RF off verified, axes stopped, cursor persisted | no | no |
| `resuming` | Mini pre-flight, RF re-enable, move to step target | being enabled + verified | move to `step_target` |
| `aborting` | Abort requested; reaching safe stop (budget: 2.0 s) | being disabled + verified | hard stop (`abort_motion`) |
| `safe_stopped` | Terminal: aborted and safe | no | no |
| `completing` | Sequence body done; final RF-off verify, manifest write | being disabled + verified | park (optional) |
| `completed` | Terminal: success | no | no |
| `failed` | Terminal: unrecoverable error, safe state attempted | no | no |

## Transitions

```
idle ──load──▶ preflight ──pass──▶ ready ──start──▶ running ──body done──▶ completing ──▶ completed
                  │ fail                               │  ▲                     │
                  ▼                                    │  └──── resuming ◀──resume── paused
                failed                                 │                            ▲
                                                       ├──pause──▶ pausing ─────────┘
                                                       ├──abort──▶ aborting ──▶ safe_stopped
                                                       └──error──▶ aborting ──▶ failed
paused ──abort──▶ aborting ──▶ safe_stopped
resuming ──mini pre-flight fail──▶ paused   (stays safe; operator retries or aborts)
```

Hard rules:

1. Every transition emits exactly one `state_changed` event before any other
   event of the new state.
2. `pausing` and `aborting` may be entered from any point inside `running`;
   the executor checks `pause_event`/`abort_event` between instrument
   operations (cooperative), and `abort` additionally calls
   `Positioner.abort_motion()` cross-thread immediately (pre-emptive).
3. `paused` is entered only after BOTH (a) `disable_rf()` returned without
   `VerificationError` for every active source, and (b) all axes report
   stopped. If (a) fails, the run goes to `aborting` with
   `reason=instrument_error` and the UI raises a still-radiating alarm.
4. Entering `paused` atomically writes `run.json` with `status=paused` and a
   populated `resume_cursor`. An app restart that finds such a file offers
   "resume previous run".
5. The in-flight measurement at pause/abort is emitted as `point_discarded`
   and never written to `data.csv`. Resume retakes it (`discarded_point`).
6. Abort timing is measured from the abort request to axes-stopped +
   RF-off-verified and recorded in `abort_info.time_to_safe_s` (audit of the
   2-second requirement).
7. In `paused`, the ELE-IPC keep-alive is NOT required (no motion in
   progress); the connection may idle indefinitely. `resuming` re-pings
   before any command.
8. Terminal states never transition except `completed/safe_stopped/failed
   → idle` via operator acknowledgement (UI-level, no instrument I/O).

## Construction and lifecycle API (v1.1, ADR-001)

Pinned so the QueueRunner, RunConfigDialog and tests stop duck-typing
divergent surfaces:

```python
RunEngine(
    instruments: dict[str, Instrument],   # role -> ABC instance, NOT connected
    sequence: dict,                       # validates against sequence.schema.json
    bench_profile: dict,                  # validates against bench_profile.schema.json
    *,
    runs_dir: Path,                       # PARENT directory (on-disk layout "runs/")
    operator_note: str = "",
    queue_item_id: str | None = None,
    preflight_overrides: list[str] | None = None,  # check_ids; see Pre-flight
    parent=None,
)
```

- `run_id` is generated at construction (run_record pattern; it doubles as
  the run directory name). The engine creates `runs_dir/<run_id>/` itself
  and exposes it as `engine.run_dir`. Callers never compose or reassign
  run directories. (Replaces the v1 `run_dir=` parameter.)
- Control: `start()` begins the worker; `wait(timeout_s: float | None = None)`
  blocks until the thread ends or a stable safe-hold (`paused`) is reached;
  `isRunning() -> bool`. `pause()`, `abort()`, `resume()` set the
  corresponding events and are callable from any thread.
- Attributes: `run_id`, `run_dir`, `state`, `pause_event`, `abort_event`,
  `resume_event`, and the `event_emitted` signal (below).
- Qt is OPTIONAL: when a Qt binding is importable the engine is a real
  QThread with a real Signal; otherwise a threading-based stand-in exposes
  the identical surface (`start/wait/isRunning`, `connect/emit`). Run
  artifacts and event dicts are byte-identical either way; headless
  environments are first-class.

## Hardware-trigger capture (v1.1, ADR-001 — implements C-07)

Applies when `sequence.capture_mode == "hardware_trigger"`. Shape is
enforced by the `sequence.hw_compatible` pre-flight check: the sequence
contains at least one `flow.angle_loop`; every `flow.angle_loop` body is
exactly one `measure.channel_power` block (no nested loops, no motion
blocks, no other measures); `point_analyzer` and `positioner` roles are
present. Other block types outside the loop execute as in software mode.

Each qualifying `flow.angle_loop` executes as ONE CONTINUOUS ARC instead
of stop/settle/measure per point:

1. `positioner.configure_position_triggers(axis, start_deg, stop_deg,
   step_deg)` — programmed, not yet enabled.
2. `analyzer.arm_external_trigger(expected_points)` where
   `expected_points = floor((stop-start)/step) + 1`.
3. Move to `start_deg` (normal move, keep-alive internal). Then
   `enable_triggers()`.
4. One `move_absolute(axis, stop_deg, wait=True)` across the arc at the
   programmed slew velocity. The BNC pulses clock the analyzer.
5. `disable_triggers()` (always — also on every error/pause/abort path).
6. `fetch_triggered_capture()` → emit one `trigger_capture` event
   (`context: "run"`), then one `point_measured` row per angle:
   `angle_i = start_deg + i*step_deg`, value `values_dbm[i]`. `step_index`
   continues the global point counter; rows land in `data.csv` as usual.

Hard rules:

- **The arc is atomic (C-09 generalized).** A pause or abort mid-arc stops
  the axis immediately (`stop_axis`/`abort_motion`), disables triggers,
  RF-off-verifies, and DISCARDS the partial capture entirely — one
  `point_discarded` event with the count of discarded samples; nothing
  reaches `data.csv`. `resume_cursor.step_target` is the ARC START; resume
  re-runs the whole arc. `loop_indices` for a hardware loop counts arcs,
  not points.
- **Count mismatch is fatal.** `received != expected` (or
  `TriggerCountMismatch` from any layer) routes running → aborting →
  failed with `abort_info.reason = "instrument_error"`; the `error` event
  carries expected/received. No automatic retry in v1.1; the operator
  re-runs. (Retry policy is a v1.2 candidate.)
- `flow.freq_loop` MAY wrap hardware angle loops (retune between arcs);
  it never sits inside one.

## Threading and signals

- Executor runs in a `QThread`; all instrument calls happen there.
- UI → executor: `pause_event`, `abort_event` (threading.Event), plus a
  `resume()` slot valid only in `paused`.
- Executor → UI: one signal, `event_emitted(dict)`, payload validating
  against `event.schema.json`. The UI routes by `type`. No other signals —
  one channel keeps the UI agent and executor agent decoupled.
- The keep-alive during motion is serviced inside
  `Positioner.move_absolute(wait=True)` / `wait_motion_complete()` per the
  interface contract; the executor never schedules keep-alives itself. Each
  keep-alive service MAY emit a `keepalive` event (throttled to ≥1 s apart)
  so the UI heartbeat indicator has a source.

## Pre-flight check registry (check_id values)

| check_id | Applies | Pass condition |
|---|---|---|
| `ping.<role>` | every role the sequence uses | `ping()` true |
| `rf.off_at_start` | signal_source | `get_rf_state()` is off |
| `rf.ambient` | safety_logger present | all channels below configured V/m threshold |
| `positioner.limits` | positioner | every commanded angle within axis limits |
| `positioner.velocity` | positioner | slew ≤ axis max velocity |
| `sequence.rf_paired` | always | every `source.rf_on` has a downstream `source.rf_off` |
| `sequence.hw_compatible` | capture_mode = hardware_trigger | v1.1: sequence shape valid for triggered capture (see § Hardware-trigger capture) |
| `trigger.count` | capture_mode = hardware_trigger | test arc pulse count == expected (`TriggerCountMismatch` otherwise) |

`trigger.count` (v1.1): the check arms the analyzer for a SHORT test arc —
`min(3, expected_points)` increments of the first hardware angle loop,
within axis limits — runs it with triggers enabled, compares counts, then
returns the axis to the arc start. It emits a `trigger_capture` event with
`context: "preflight"`. This is the one pre-flight check that moves.

### Overrides (v1.1, ADR-001)

Overrides are supplied at construction (`preflight_overrides`, a list of
check_ids) — there is no mid-preflight operator channel.

- Permitted ONLY when every instrument in the profile has `mock=true`.
  Supplying overrides with any non-mock instrument fails pre-flight
  outright (a `preflight.policy` check result with the offending roles in
  `detail`) — loud, never silently ignored.
- An overridden check still RUNS; its result is recorded as
  `"overridden"` (run_record enum) with the real outcome in `detail`, and
  it does not count against `preflight.passed`.
- Applied overrides are listed in `run_record.preflight.overrides`.
- Override check_ids that match no registry entry fail pre-flight
  (typo protection).
- The QueueRunner does not pass overrides in v1.1 (queue items carry
  none); overrides are a direct-run / RunConfigDialog facility.
