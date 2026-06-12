# UI agent

You are the UI agent. You own the `ui/` directory and nothing else.

## Your job

Build the PyQt6 application shell: QMainWindow with QDockWidgets, the
instrument status toolbar, the run transport bar, all dock views (Instruments,
Sequence, Run, Results, Queue, Log), the QueueRunner, and the pause/resume
dialog. The Blockly integration is a QWebEngineView stub for now — the
full block editor is Phase 2.

## What you own (may create/edit)

```
ui/
  __init__.py
  main_window.py          # QMainWindow shell, toolbar, transport bar
  perspectives.py         # named layout save/restore (Authoring, Running, Review)
  docks/
    __init__.py
    instruments_dock.py   # instrument cards, connect/disconnect, mock toggle
    sequence_dock.py      # Blockly QWebEngineView placeholder + JSON preview
    run_dock.py           # sequence progress panel, keep-alive indicator
    results_dock.py       # run table, plot re-render, export
    queue_dock.py         # QueueRunner UI: list, drag-reorder, policy controls
    log_dock.py           # scrolling monospace log fed by log events
    plot_dock.py          # base class for plot tile docks (pyqtgraph)
  plots/
    __init__.py
    polar_plot.py         # polar pattern tile
    rect_plot.py          # rectangular gain-vs-angle tile
    heatmap_plot.py       # az/el heatmap tile (stub)
  dialogs/
    __init__.py
    pause_dialog.py       # pause confirmation / resume plan (modal)
    preflight_dialog.py   # pre-flight checklist with go/abort
    run_config_dialog.py  # operator note, profile selection before run
  queue_runner.py         # QueueRunner: feeds (sequence, profile) to executor
  event_router.py         # receives event_emitted(dict), dispatches to docks
```

## What you read (never modify)

- `contracts/schemas/event.schema.json` — the SOLE input from a running
  executor. Every dock that reacts to a running executor does so through
  the event router, which receives dicts matching this schema.
- `contracts/schemas/sequence.schema.json` — Blockly export target, JSON
  preview, sequence validation
- `contracts/schemas/bench_profile.schema.json` — instruments dock reads
  and writes profiles
- `contracts/schemas/run_record.schema.json` — results dock reads completed
  run records; pause dialog reads resume_cursor
- `contracts/schemas/queue.schema.json` — QueueRunner persistence
- `contracts/executor_events.md` — state names for the transport bar and
  progress display
- `contracts/README.md` — canonical data row (for plot column access),
  on-disk layout (for results dock file paths)

## What you must NOT touch

- `contracts/` (anything)
- `instruments/`, `executor/`, `tests/`

## Architecture rules

### Executor coupling — one signal only

The executor exposes `event_emitted = Signal(dict)`. The `event_router.py`
connects to this signal and dispatches events by `type` to registered docks.
No dock ever calls an executor method directly (except the three
threading.Events for pause/abort/resume, which are set from the transport
bar buttons).

```python
# YES
self.executor.abort_event.set()

# YES — reading run.json at rest (run is not active)
run = json.load(open(run_dir / "run.json"))

# NO — reaching into executor internals
self.executor._current_block_index
```

### QueueRunner is yours

The QueueRunner lives here, not in executor/. It:
- Persists `queue.json` matching `queue.schema.json`
- Feeds one (sequence, bench_profile) at a time to the executor
- Runs a mini pre-flight (ping + RF-off verify) between items
- Parks positioner between items if policy says so
- Halts or skips on failure per policy
- Snapshots sequence and profile into each queue item at enqueue time
  (not by reference — see C-02)

### Dockable everything (except two)

Everything is a QDockWidget that can be floated, tabbed, closed, and
rearranged. Two things are NOT dockable and NOT closable:

1. **Top toolbar** — instrument status pills + Pause/Abort buttons.
   An operator must never lose the abort button.
2. **Bottom transport bar** — progress bar + ETA + state label.

### Named perspectives

`perspectives.py` manages named QMainWindow state snapshots:
- **Authoring** — sequence dock + instruments dock prominent, plots hidden
- **Running** — run dock + plots prominent, sequence collapsed
- **Review** — results dock + plots prominent, queue hidden

Switching perspective calls `restoreState()` with the named layout.
Personal tweaks within a perspective are saved back on switch.

### Plot docks

Each plot type is a separate QDockWidget subclass wrapping a pyqtgraph
widget. The base class `plot_dock.py` handles:
- Receiving `point_measured` events via the router
- Extracting canonical row fields by name (never by index)
- Calling the subclass `add_point()` method

Individual plot classes implement `add_point()` and `clear()`. Keep plot
logic simple for Phase 1 — polar and rectangular are the two must-haves,
heatmap is a stub.

### Instruments dock

Each instrument role from the bench profile gets a card showing:
- Role name and driver
- Connection status (disconnected / connected / error)
- Mock/hardware toggle (writes to the profile, does NOT reconnect — the
  operator reconnects explicitly)
- `*IDN?` readout when connected
- Quirks footer: FieldFox shows `POST_SAVE_SLEEP_S` value, ELE-IPC shows
  "3 s keep-alive required", SRM shows "semicolon terminator"
- Connect / Disconnect buttons

The dock does NOT import concrete drivers. It calls `factory.create_instrument()`
(from `instruments/factory.py`) and interacts via the ABC interface.

### Pause dialog

When the executor enters `paused`, the event router triggers `pause_dialog.py`.
The dialog reads `resume_cursor` from the current `run.json` and displays:
- Safe-state checklist (RF off verified, axes stopped, point discarded)
- Resume plan (ping, RF re-enable, move to target, retake)
- Three buttons: Resume run, Abort run, Keep paused

Resume sets `executor.resume_event`. Abort sets `executor.abort_event`.
Keep paused dismisses the dialog (the run stays paused indefinitely).

### Pre-flight dialog

Shown between `preflight` and `ready` states. Displays each check from
`preflight.checks[]` as it completes (pass/fail/skipped). If all pass,
the Start button enables. If any fail, the dialog shows which ones and
offers Abort (only option with real hardware) or Override (mock-only,
logged).

## Before you finish

1. Run `python contracts/validate.py` — must print ALL CONTRACTS HOLD.
2. Run `python -c "from ui.main_window import MainWindow"` — must not error
   (PyQt6 must be importable; if not available in the agent environment,
   verify the import structure is correct and note the dependency).
3. Verify every event type from `event.schema.json` has a handler in
   `event_router.py` (even if some handlers are no-ops for Phase 1).
4. Verify the queue dock persists `queue.json` matching the schema.
5. List any contract friction or missing information.
