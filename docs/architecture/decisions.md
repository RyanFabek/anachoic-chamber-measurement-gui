# Architecture decision records

## ADR-001 — Contracts v1.1 (Phase 3 re-freeze)

Date: 2026-06-12. Status: accepted (lead session, Phase 3 scoping).

### Context

Phases 1–2 delivered instruments, executor, UI and tests against contracts
v1. Three classes of follow-up accumulated, all flagged by agents through
the prescribed "report friction, don't work around" channel:

1. `capture_mode=hardware_trigger` was schema-valid but unimplemented
   (C-07 placeholder); the ABCs carried the full trigger surface unused.
2. The executor construction API was never pinned, producing duck-type
   drift: the UI's `ExecutorLike.run()` never matched the delivered
   `RunEngine`, and the QueueRunner had to reassign `engine.run_dir`
   post-construction to honor the `runs/<run_id>/` layout.
3. Pre-flight limit thresholds (axis travel, slew, ambient V/m) were
   smuggled through free-form bench-profile `options`, and the overrides
   facility had no defined input channel (always `[]`).

### Decisions

- **C-11** `RunEngine(instruments, sequence, bench_profile, *, runs_dir,
  operator_note, queue_item_id, preflight_overrides, parent)`; the engine
  creates `runs_dir/<run_id>/` itself. `start/wait/isRunning`,
  `pause/abort/resume`, `run_id`/`run_dir`/`state` attributes and the
  Qt-optional threading stand-in are contract surface
  (`executor_events.md` § Construction). Breaking change: executor, ui,
  tests reconcile in Phase 3.
- **C-12** Hardware-trigger angle loops execute as one continuous arc
  (configure triggers → arm analyzer → enable → single move → disable →
  fetch → emit rows). The arc is atomic: pause/abort discards the partial
  capture, resume retakes the whole arc. Count mismatch is fatal
  (`instrument_error` → failed); no automatic retry in v1.1. New
  pre-flight check `sequence.hw_compatible`; `trigger.count` performs a
  real ≤3-increment test arc. Additive event type `trigger_capture`.
- **C-13** `axis_limits_deg`, `max_slew_deg_per_s` (positioner) and
  `ambient_limit_v_per_m` (safety_logger) become first-class optional
  bench-profile fields; `options` spellings deprecated, honored one
  phase. Defaults: ±200 deg, 50 deg/s, 10 V/m.
- **C-14** Overrides are constructor-supplied (`preflight_overrides`),
  mock-only by policy, loud on violation; overridden checks still run and
  record `"overridden"`. Unknown check_ids fail pre-flight. QueueRunner
  passes none in v1.1.

### Consequences

- `interfaces.py` unchanged (`INTERFACE_VERSION` stays 1) — the v1 ABCs
  already carried the trigger surface.
- `sequence`, `run_record`, `queue` schemas unchanged; `bench_profile`
  and `event` schemas gain additive fields (all `schema_version` consts
  stay 1; existing instances remain valid).
- Event consumers must ignore unknown event types (now stated in the
  event schema description).
- Phase 3 agent work: instruments (functional mock trigger paths,
  instance-scoped FieldFox delay), executor (hw-trigger mode, overrides,
  runs_dir nesting, first-class limit fields), ui (overrides in
  RunConfigDialog, runs_dir reconciliation, delete dev_replayer.py),
  tests (suite extensions, support.py reconciliation).
