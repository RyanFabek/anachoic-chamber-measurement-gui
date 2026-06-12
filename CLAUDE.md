# CLAUDE.md addendum — contracts and agent ownership (paste into root CLAUDE.md)

## Contracts are law

`contracts/` (v1, frozen 2026-06-11) defines every inter-agent boundary:
instrument ABCs (`contracts/interfaces.py`), serialized formats
(`contracts/schemas/*.schema.json`), and the executor state machine and
event contract (`contracts/executor_events.md`).

- Subagents READ contracts; they NEVER modify anything under `contracts/`.
- If a contract blocks you, STOP and report to the lead session with the
  specific method/field and why. Do not work around it, do not add
  undocumented fields, do not change a signature "just locally".
- Any agent that changes a contract *producer* must run
  `python contracts/validate.py` and include its output in the handoff.
- Units everywhere: Hz, dBm, degrees, deg/s, seconds (contracts README C-01).
  If you find yourself writing `* 1e6`, you are in a display layer or a
  driver adapter — nowhere else.

## Phase ownership (isolation: worktree per agent)

| Agent | Owns (writes) | Builds against (reads) |
|---|---|---|
| instruments | `instruments/` drivers, adapters, `instruments/mocks/` | `contracts/interfaces.py`, `bench_profile.schema.json` |
| executor | `executor/` state machine, persistence, QueueRunner-facing API | `contracts/interfaces.py` (ABCs only — never a concrete driver), `executor_events.md`, `sequence/run_record/event` schemas |
| ui | `ui/` shell, docks, Blockly view, QueueRunner, Instruments/Run/Results views | `event.schema.json` (sole input from executor), `sequence/queue/bench_profile/run_record` schemas |
| tests | `tests/` | everything (read-only), `contracts/validate.py` |

Cross-cutting rules:

- The executor imports ABCs from `contracts/interfaces.py` only. A concrete
  driver name appearing in `executor/` is a contract violation.
- The UI's only input from a running executor is the `event_emitted(dict)`
  signal validating against `event.schema.json`, plus reading `run.json`
  at rest. No other coupling.
- The QueueRunner lives in the UI agent's territory (C-08). The executor
  stays single-run.
- Mocks are first-class deliverables: every ABC gets a mock with
  configurable latency and fault injection (raise `VerificationError`,
  `MotionTimeout`, `TriggerCountMismatch` on demand) so the executor and
  tests agents can exercise pause/abort/failure paths without hardware.

## Instrument landmines (do not rediscover these the hard way)

- ELE-IPC halts motion without a command every ≤3 s; the keep-alive is
  serviced INSIDE the positioner driver's blocking calls (C-06). Mixed-case
  SCPI per Rev J; motion types are integer codes; MOTI:ENAB takes no
  argument.
- FieldFox has no *OPC on `:MMEMory:STORe:DLOG`; its fixed post-save delay
  lives inside the FieldFox driver, configured via bench profile `options`
  (C-10). Never re-create that sleep anywhere else.
- SMU200A: `reset()` must be `*RST` + `*OPC?` (C-05); RF on/off must verify
  by read-back and raise `VerificationError` (C-04). These encode known
  bug fixes — regressing them is a contract violation.
- SRM-3006: semicolon terminator, error-code-last responses, overdriven
  flag must propagate (never silently drop a flagged reading).
- Pause is a recoverable abort (C-09): RF off verified + axes stopped +
  `resume_cursor` persisted before `paused` is reported. The in-flight
  point is discarded and retaken; it never reaches `data.csv`.
- Abort budget: ≤2 s from request to safe; record `time_to_safe_s`.# CLAUDE.md addendum — contracts and agent ownership (paste into root CLAUDE.md)

## Contracts are law

`contracts/` (v1, frozen 2026-06-11) defines every inter-agent boundary:
instrument ABCs (`contracts/interfaces.py`), serialized formats
(`contracts/schemas/*.schema.json`), and the executor state machine and
event contract (`contracts/executor_events.md`).

- Subagents READ contracts; they NEVER modify anything under `contracts/`.
- If a contract blocks you, STOP and report to the lead session with the
  specific method/field and why. Do not work around it, do not add
  undocumented fields, do not change a signature "just locally".
- Any agent that changes a contract *producer* must run
  `python contracts/validate.py` and include its output in the handoff.
- Units everywhere: Hz, dBm, degrees, deg/s, seconds (contracts README C-01).
  If you find yourself writing `* 1e6`, you are in a display layer or a
  driver adapter — nowhere else.

## Phase ownership (isolation: worktree per agent)

| Agent | Owns (writes) | Builds against (reads) |
|---|---|---|
| instruments | `instruments/` drivers, adapters, `instruments/mocks/` | `contracts/interfaces.py`, `bench_profile.schema.json` |
| executor | `executor/` state machine, persistence, QueueRunner-facing API | `contracts/interfaces.py` (ABCs only — never a concrete driver), `executor_events.md`, `sequence/run_record/event` schemas |
| ui | `ui/` shell, docks, Blockly view, QueueRunner, Instruments/Run/Results views | `event.schema.json` (sole input from executor), `sequence/queue/bench_profile/run_record` schemas |
| tests | `tests/` | everything (read-only), `contracts/validate.py` |

Cross-cutting rules:

- The executor imports ABCs from `contracts/interfaces.py` only. A concrete
  driver name appearing in `executor/` is a contract violation.
- The UI's only input from a running executor is the `event_emitted(dict)`
  signal validating against `event.schema.json`, plus reading `run.json`
  at rest. No other coupling.
- The QueueRunner lives in the UI agent's territory (C-08). The executor
  stays single-run.
- Mocks are first-class deliverables: every ABC gets a mock with
  configurable latency and fault injection (raise `VerificationError`,
  `MotionTimeout`, `TriggerCountMismatch` on demand) so the executor and
  tests agents can exercise pause/abort/failure paths without hardware.

## Instrument landmines (do not rediscover these the hard way)

- ELE-IPC halts motion without a command every ≤3 s; the keep-alive is
  serviced INSIDE the positioner driver's blocking calls (C-06). Mixed-case
  SCPI per Rev J; motion types are integer codes; MOTI:ENAB takes no
  argument.
- FieldFox has no *OPC on `:MMEMory:STORe:DLOG`; its fixed post-save delay
  lives inside the FieldFox driver, configured via bench profile `options`
  (C-10). Never re-create that sleep anywhere else.
- SMU200A: `reset()` must be `*RST` + `*OPC?` (C-05); RF on/off must verify
  by read-back and raise `VerificationError` (C-04). These encode known
  bug fixes — regressing them is a contract violation.
- SRM-3006: semicolon terminator, error-code-last responses, overdriven
  flag must propagate (never silently drop a flagged reading).
- Pause is a recoverable abort (C-09): RF off verified + axes stopped +
  `resume_cursor` persisted before `paused` is reported. The in-flight
  point is discarded and retaken; it never reaches `data.csv`.
- Abort budget: ≤2 s from request to safe; record `time_to_safe_s`.
