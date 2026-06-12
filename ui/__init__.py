"""
ui — PyQt6 application shell for the chamber measurement system.

Owned by the UI agent. Builds ONLY against the frozen contracts:

* ``contracts/schemas/event.schema.json`` — the sole input from a running
  executor (via the event router), plus ``run.json`` read at rest.
* ``contracts/schemas/{sequence,bench_profile,run_record,queue}.schema.json``
* ``contracts/executor_events.md`` — state names for transport bar.

``executor/`` is imported only lazily, at the moment a run is started,
against the pinned v1.1 construction/lifecycle surface (ADR-001 / C-11;
see ``ui.queue_runner.ExecutorLike``).

Units: every contract surface is Hz / dBm / degrees / seconds. Display
conversion (MHz, GHz, mm:ss) happens ONLY in ``ui.units``.
"""

__all__ = ["main_window", "event_router", "queue_runner", "perspectives"]
