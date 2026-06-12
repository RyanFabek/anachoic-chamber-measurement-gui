# Chamber measurement system — frozen contracts (v1.1)

Status: FROZEN 2026-06-11, pre-Phase-1 agent build.
v1.1 re-frozen 2026-06-12, pre-Phase-3 agent build (ADR-001: C-11..C-14).
Owner: lead (Opus) session only.

This directory is the single source of truth for every boundary that
parallel agents build against. Subagents may READ anything here and may
not MODIFY anything here. A needed change goes to the lead session, gets
an ADR in `docs/architecture/decisions.md`, bumps the relevant version,
and is re-frozen before the next phase.

## File map

| File | Contract | Producer | Consumers |
|---|---|---|---|
| `interfaces.py` | Instrument ABCs + exceptions + units | drivers/mocks agent implements | executor agent |
| `schemas/sequence.schema.json` | Serialized sequence | UI agent (Blockly export) | executor, tests |
| `schemas/bench_profile.schema.json` | Role → driver/address mapping | UI agent (Instruments view) | executor, drivers factory |
| `schemas/run_record.schema.json` | `run.json` incl. resume cursor + manifest | executor agent | UI, QueueRunner, tests |
| `schemas/event.schema.json` | `events.jsonl` lines == Qt signal payload | executor agent | UI, tests |
| `schemas/queue.schema.json` | `queue.json` | UI agent (QueueRunner) | QueueRunner only |
| `executor_events.md` | State machine, transitions, threading | executor agent implements | UI agent, tests |

## Decision log (contract-level)

- **C-01 Units.** Hz, dBm, degrees, deg/s, seconds in every contract surface.
  Display conversion is UI-only. Existing MHz-flavored driver methods get
  thin adapters owned by the drivers layer.
- **C-02 Snapshots, not references.** Run records and queue items embed the
  full sequence and bench profile. Reproducibility beats deduplication.
- **C-03 Append-only events, atomic run.json.** `events.jsonl` is flushed per
  line; `run.json` is written via temp-file + rename. A crash never leaves a
  half-written run record.
- **C-04 RF verification is contractual.** `enable_rf()`/`disable_rf()` verify
  by read-back and raise `VerificationError`; a failed off-verify is treated
  as still-radiating. (Encodes the `disable_rf_output()` bug fix.)
- **C-05 Blocking reset.** `SignalSource.reset()` is `*RST` + `*OPC?`.
  (Encodes the SMU200A `reset()` bug fix.)
- **C-06 Keep-alive is the positioner driver's job.** Blocking motion calls
  service the ELE-IPC ≤3 s keep-alive internally and raise `MotionTimeout`
  (never return bool). The executor and UI never manage keep-alive.
- **C-07 `capture_mode` exists from day one.** v1 executor implements
  `software` only; `hardware_trigger` is schema-valid now so sequences and
  run records never need a migration when it lands. Selecting it without
  executor support is a pre-flight failure.
- **C-08 Queue is a layer above.** The executor is strictly single-run; the
  QueueRunner (UI/controller side) feeds it and owns `queue.json`.
- **C-09 Pause is a recoverable abort.** Safe hold = RF off verified + axes
  stopped + cursor persisted; resume = mini pre-flight + RF re-enable +
  re-move + retake discarded point. Cursor survives app restart.
- **C-10 Two analyzer protocols.** `PointAnalyzer` (FPL1000 shape) and
  `ContinuousRecorder` (FieldFox shape) are distinct ABCs; forcing the
  FieldFox datalog model into a per-point API is how the save-delay bugs
  happen. The FieldFox post-save delay lives inside its driver, configured
  via the bench profile `options`.
- **C-11 (v1.1) Pinned executor construction.** `RunEngine` takes the
  parent `runs_dir` and creates `runs/<run_id>/` itself (run_id doubles as
  the directory name); the full constructor/lifecycle surface is pinned in
  `executor_events.md` § Construction. Callers never compose run
  directories or duck-type the engine.
- **C-12 (v1.1) Hardware-trigger arcs are atomic.** A hardware-trigger
  angle loop runs as one continuous arc; pause/abort mid-arc discards the
  partial capture entirely and resume retakes the whole arc (C-09
  generalized). A trigger count mismatch is fatal (failed), never
  silently truncated, no automatic retry in v1.1.
- **C-13 (v1.1) Limits are first-class profile fields.**
  `axis_limits_deg`, `max_slew_deg_per_s` (positioner) and
  `ambient_limit_v_per_m` (safety_logger) live in the bench profile
  schema, not in free-form `options`. The `options` spellings are
  deprecated and honored for one phase. Executor defaults when absent:
  ±200 deg, 50 deg/s, 10 V/m.
- **C-14 (v1.1) Overrides are constructor-supplied and loud.** Pre-flight
  overrides arrive via `preflight_overrides` at engine construction,
  mock-only by policy; overridden checks still run and are recorded as
  `overridden`. Overrides with hardware instruments fail pre-flight
  outright.

## Block parameter reference

`params` keys per block type (all numeric values per C-01). Loop blocks are
the only blocks with `body`.

| Block type | Required params |
|---|---|
| `source.configure_cw` | `freq_hz`, `power_dbm` |
| `source.configure_am` | `freq_hz`, `power_dbm`, `depth_pct`, `mod_freq_hz` |
| `source.rf_on` / `source.rf_off` | — |
| `analyzer.configure` | `center_hz`, `span_hz`, `rbw_hz`, `ch_bw_hz`, `ref_level_dbm`; optional `vbw_hz`, `sweep_time_s` |
| `analyzer.set_center` | `center_hz` (or `from_loop: true` inside a freq loop) |
| `motion.enable_axis` | `axis` (logical name, e.g. `"az"`) |
| `motion.move_absolute` | `axis`, `position_deg`; optional `direction` ("P"/"N"/"A", default "A") |
| `motion.set_slew_velocity` | `axis`, `deg_per_s` |
| `flow.angle_loop` | `axis`, `start_deg`, `stop_deg`, `step_deg`; optional `settle_s` (default 0.5) |
| `flow.freq_loop` | `freqs_hz` (explicit list) OR `start_hz`+`stop_hz`+`step_hz` |
| `flow.repeat` | `count` |
| `flow.wait` | `duration_s` |
| `measure.channel_power` | — (uses analyzer config; emits one canonical row) |
| `measure.marker_peak` | — |
| `measure.srm_read` | — (emits one row per channel) |
| `measure.continuous_record` | wraps an angle: `start`/`stop` handled by executor around the loop body when present |
| `data.tag` | `key`, `value` (copied into subsequent rows' note context) |
| `data.note` | `text` (emitted as a `log` event) |

Inside `flow.angle_loop`, the loop drives `motion.move_absolute` implicitly:
the executor moves, settles, then executes the body at each angle. A
`measure.*` block inside the body produces rows stamped with the current
loop angle and frequency.

## Canonical data row

The frozen column set for `data.csv` (writers emit this exact order;
readers select by name). This is also the `point_measured` event payload.

```
timestamp, az_deg, el_deg, freq_hz, source_power_dbm, channel,
value, unit, noise_flag, overdriven, instrument, block_id, step_index
```

- `value` + `unit` replaces per-unit columns (`dBm` from analyzers, `V/m`
  from safety loggers) so one row schema serves every instrument.
- Unused fields are empty in CSV / null in events — never omitted.
- Discarded points (pause/abort) are never written; they appear only as
  `point_discarded` events.

## On-disk layout

```
app_data/
  profiles/<profile_name>.json          # bench_profile.schema.json
  sequences/<sequence_id>.json          # sequence.schema.json
  queue.json                            # queue.schema.json
  runs/<run_id>/
    run.json                            # run_record.schema.json (atomic)
    events.jsonl                        # event.schema.json per line
    data.csv                            # canonical rows
    recorder/seg_<n>.csv                # FieldFox segments, if used
    plots/                              # exported images
```

## Validation

`examples/` contains one valid instance per schema; CI (and any agent
touching a producer) runs:

```
python -m contracts.validate    # validates every example against its schema
```
