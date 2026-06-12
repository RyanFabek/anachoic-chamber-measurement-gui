"""
Shared helpers for the adapter layer.

Exception translation (adapter rule 3): legacy drivers raise generic
exceptions (ConnectionError, OSError, pyvisa errors, RuntimeError, ...).
Adapters re-raise them as contract exceptions from contracts/interfaces.py.
Contract exceptions already in flight pass through untouched.

Abort flag (adapter rule 5): blocking adapter methods call check_abort()
between I/O operations and raise AbortRequested promptly when the
executor's abort event is set.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager

from contracts.interfaces import (
    AbortRequested,
    InstrumentConnectionError,
    InstrumentError,
)


@contextmanager
def translate_io_errors(name: str, action: str):
    """Re-raise non-contract exceptions as InstrumentConnectionError.

    Contract exceptions (InstrumentError and subclasses, incl.
    VerificationError / MotionTimeout / AbortRequested) propagate unchanged.
    """
    try:
        yield
    except InstrumentError:
        raise
    except Exception as exc:  # noqa: BLE001 — deliberate translation boundary
        raise InstrumentConnectionError(
            f"[{name}] {action} failed: {exc}"
        ) from exc


def check_abort(abort_event: threading.Event | None, name: str) -> None:
    """Raise AbortRequested if the executor's abort flag is set."""
    if abort_event is not None and abort_event.is_set():
        raise AbortRequested(f"[{name}] abort requested")
