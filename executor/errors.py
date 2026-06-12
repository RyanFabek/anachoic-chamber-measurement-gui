"""Executor-layer exceptions and internal control-flow signals."""

from __future__ import annotations


class ExecutorError(Exception):
    """An error originating in the executor itself (not an instrument).

    ``fatal=True`` means the run cannot continue (e.g. an unknown block
    type, a missing instrument role).  Reported in ``error`` events as
    ``error_class: ExecutorError``.
    """

    def __init__(self, message: str, *, block_id: str | None = None,
                 fatal: bool = False) -> None:
        super().__init__(message)
        self.block_id = block_id
        self.fatal = fatal


# ---------------------------------------------------------------------------
# Internal control-flow exceptions (never escape RunEngine.run()).
# ---------------------------------------------------------------------------

class PauseControl(Exception):
    """Raised at a cooperative checkpoint when the pause event is set.

    Carries a snapshot of where execution stood so the engine can build
    the resume cursor:

    path         list of ("loop", block_id, iteration) entries, outermost
                 first, optionally ending with ("block", block_id) for the
                 innermost non-loop block in flight.
    step_target  {"axis": <logical>, "position_deg": float} for the
                 innermost angle loop, or None.
    """

    def __init__(self, path: list, step_target: dict | None) -> None:
        super().__init__("pause requested")
        self.path = path
        self.step_target = step_target
        self.innermost = path[-1][1] if path else ""


class AbortControl(Exception):
    """Raised at a cooperative checkpoint when the abort event is set."""

    def __init__(self, reason: str = "operator", detail: str = "") -> None:
        super().__init__(f"abort requested ({reason})")
        self.reason = reason
        self.detail = detail
