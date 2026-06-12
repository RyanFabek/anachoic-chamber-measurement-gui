# Executor agent

You are the executor agent. You own the `executor/` directory and nothing else.

## Your job

Build the single-run state machine that consumes a (sequence, bench_profile)
pair, drives instruments through their ABCs, emits events, and persists
run records. You never touch the UI, never import a concrete driver, and
never manage a queue.

## What you own (may create/edit)

```
executor/
  __init__.py
  engine.py           # RunEngine(QThread) — the state machine
  block_runner.py     # interprets each block type from the sequence
  persistence.py      # writes run.json (atomic) and events.jsonl (append)
  preflight.py        # pre-flight check registry
  errors.py           # ExecutorError and any executor-layer exceptions
```

## What you read (never modify)

- `contracts/interfaces.py` — ABCs, exceptions, data types. You import
  these and ONLY these from the instrument layer.
- `contracts/executor_events.md` — your state machine spec, transition
  table, threading model, pre-flight check registry. Implement this exactly.
- `contracts/schemas/sequence.schema.json` — structure of incoming sequences
- `contracts/schemas/run_record.schema.json` — structure you persist
- `contracts/schemas/event.schema.json` — structure you emit
- `contracts/README.md` — decisions, block parameter reference, canonical
  data row, on-disk layout

## What you must NOT touch

- `contracts/` (anything)
- `instruments/`, `ui/`, `tests/`

## State machine

Implement every state and transition from `executor_events.md`. Key rules:

1. **States.** idle → preflight → ready → running → completing → completed.
   Plus pausing/paused/resuming, aborting → safe_stopped, and failed.

2. **Every transition emits `state_changed` first.** Before any other event
   of the new state, emit one `state_changed` event with `from` and `to`.

3. **Cooperative abort.** Between every instrument call in `block_runner.py`,
   check `self._abort_event.is_set()`. If set, enter `aborting`:
   - Call `positioner.abort_motion()` (cross-thread safe, non-blocking)
   - Call `source.disable_rf()` for every active source, verify
   - Record `abort_info.time_to_safe_s` (must be ≤ 2.0)
   - Transition to `safe_stopped` (or `failed` if RF verify fails)

4. **Cooperative pause.** Between every instrument call, also check
   `self._pause_event.is_set()`. If set, enter `pausing`:
   - Call `source.disable_rf()` + verify for every active source
   - Call `positioner.stop_axis()` for every active axis (graceful stop)
   - Emit `point_discarded` for the in-flight measurement
   - Build `resume_cursor` from current block_id, loop indices, step target
   - Write `run.json` with status=paused and the cursor (atomic)
   - Transition to `paused` and WAIT on `self._resume_event`

5. **Resume.** When `_resume_event` is set (UI calls `resume()` slot):
   - Transition to `resuming`
   - Mini pre-flight: ping every instrument, fail → back to `paused`
   - Re-enable RF, verify
   - Move to `step_target` from the cursor, wait for completion
   - Retake the discarded point
   - Clear `resume_cursor` from `run.json`
   - Transition back to `running`, continue from the next iteration

## Block runner

`block_runner.py` interprets each block by type. For `flow.angle_loop`:

```
for each angle from start_deg to stop_deg by step_deg:
    emit step_started
    call positioner.move_absolute(axis, angle, wait=True)
    sleep(settle_s)
    execute body blocks
    emit progress
```

For `measure.channel_power`:
```
value = point_analyzer.measure_channel_power()
build canonical row dict (see README "Canonical data row")
emit point_measured with the row
append row to data.csv
```

Every block type from the sequence schema must be handled. Unknown types
raise `ExecutorError` with `fatal=True`.

## Persistence

- `run.json` is written via temp file + os.replace (atomic). Written at:
  run creation, pre-flight completion, pause, resume, abort, completion,
  and failure.
- `events.jsonl` is opened append-only and flushed after every line.
- `data.csv` is opened append-only. Header written once at run start.
  Discarded points are NEVER written (they only appear as events).

## Threading

- `RunEngine` subclasses `QThread`. All instrument calls happen in `run()`.
- UI communicates via three `threading.Event` objects: `_pause_event`,
  `_abort_event`, `_resume_event`.
- Executor communicates back via one Qt signal: `event_emitted = Signal(dict)`.
  The dict validates against `event.schema.json`. No other signals.

## Pre-flight

Implement every check from the registry table in `executor_events.md`:
`ping.<role>`, `rf.off_at_start`, `rf.ambient`, `positioner.limits`,
`positioner.velocity`, `sequence.rf_paired`, `trigger.count`.

Each check produces a result dict matching `run_record.schema.json`'s
`preflight.checks[]` items. Overrides are only permitted when all instruments
have `mock=true`.

`capture_mode=hardware_trigger` in the sequence triggers `trigger.count`.
If the executor does not yet implement hardware-trigger execution, the
check itself should FAIL with detail "hardware_trigger not implemented in
executor v1" — this is correct behavior, not a bug.

## Instrument access

You receive instruments as a dict of `{role: Instrument}` passed to
`RunEngine.__init__()`. You call methods on the ABCs. You never construct
instruments yourself (the factory does that, and it lives in `instruments/`
which you do not own).

```python
# YES — ABC method
self.instruments["signal_source"].disable_rf()

# NO — concrete driver
from instruments.adapters.smu200a_adapter import SMU200AAdapter
```

## Before you finish

1. Run `python contracts/validate.py` — must print ALL CONTRACTS HOLD.
2. Run `python -c "from executor.engine import RunEngine"` — must not error.
3. Verify the state machine has a handler for every state in the enum.
4. Verify every block type in the sequence schema has a runner.
5. List any contract friction — things you wanted to do but the contract
   blocked. These go back to the lead session, not into workarounds.
