"""
Shared machinery for the instrument mocks.

Every mock supports (mock rules 1-3):
  * latency_s     — blocking methods sleep this long (simulated I/O time);
  * faults        — dict {method_name: exception_instance}; if a method's
                    name is present, the method raises that exception
                    instead of executing;
  * abort_event   — optional threading.Event; blocking methods raise
                    AbortRequested when it is set;
  * call_log      — ordered list of method names invoked (test assertions);
  * injected_errors — strings drained by get_errors().
"""

from __future__ import annotations

import threading
import time

from contracts.interfaces import AbortRequested


class MockInstrumentBase:
    """Mixin providing lifecycle + latency/fault/abort plumbing.

    Subclasses list this mixin FIRST so its concrete lifecycle methods
    (connect/disconnect/is_connected/ping/get_errors) override the
    abstract ones from the Instrument ABC.
    """

    name = "MockInstrument"

    def __init__(self, name: str | None = None, latency_s: float = 0.0,
                 faults: dict | None = None,
                 abort_event: threading.Event | None = None,
                 errors: list[str] | None = None):
        if name is not None:
            self.name = name
        self.latency_s = float(latency_s)
        self.faults = dict(faults or {})
        self.abort_event = abort_event
        self.injected_errors: list[str] = list(errors or [])
        self.call_log: list[str] = []
        self._connected = False

    # ------------------------------------------------------------------
    # Plumbing
    # ------------------------------------------------------------------

    def _fault(self, method: str) -> None:
        """Record the call; raise the injected fault for `method`, if any."""
        self.call_log.append(method)
        fault = self.faults.get(method)
        if fault is not None:
            raise fault

    def _check_abort(self, method: str) -> None:
        if self.abort_event is not None and self.abort_event.is_set():
            raise AbortRequested(
                f"[{self.name}] abort requested during {method}")

    def _io(self, method: str) -> None:
        """Fault check, abort check, then simulated I/O latency."""
        self._fault(method)
        self._check_abort(method)
        if self.latency_s > 0:
            time.sleep(self.latency_s)

    # ------------------------------------------------------------------
    # Instrument lifecycle (concrete for every mock)
    # ------------------------------------------------------------------

    def connect(self) -> None:
        self._io("connect")
        self._connected = True  # idempotent

    def disconnect(self) -> None:
        try:
            self._io("disconnect")
        except Exception:  # noqa: BLE001 — disconnect MUST NOT raise
            pass
        self._connected = False

    def is_connected(self) -> bool:
        # Local state only — no fault/latency (contract: no I/O).
        return self._connected

    def ping(self) -> bool:
        try:
            self._io("ping")
        except Exception:  # noqa: BLE001 — ping returns False, never raises
            return False
        return self._connected

    def get_errors(self) -> list[str]:
        self._io("get_errors")
        drained = self.injected_errors[:]
        self.injected_errors.clear()
        return drained
