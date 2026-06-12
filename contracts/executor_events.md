# Executor state machine and event contract (v1)

Status: FROZEN 2026-06-11. Owner: lead session. Change protocol: ADR + version bump.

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
| `trigger.count` | capture_mode = hardware_trigger | test arc pulse count == expected (`TriggerCountMismatch` otherwise) |

Overrides are permitted only when every instrument in the profile has
`mock=true`, and are recorded in `preflight.overrides`.
