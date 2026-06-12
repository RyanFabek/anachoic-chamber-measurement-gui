"""Qt compatibility layer for the executor.

The contract (contracts/executor_events.md) specifies that the executor
runs in a QThread and reports through a single Qt signal,
``event_emitted(dict)``.  When a Qt binding is installed we use it
directly.  When none is available (headless CI / test rigs) we fall back
to a minimal threading-based stand-in exposing the same surface the
executor and its consumers rely on:

    ThreadBase   -- start() / run() / isRunning() / wait(...)
    Signal(...)  -- class-level declaration; instances get a bound
                    object with connect() / disconnect() / emit()

Only this module knows which world we are in; everything else imports
``ThreadBase`` and ``Signal`` from here.
"""

from __future__ import annotations

QT_BINDING = None

try:  # pragma: no cover - exercised only when PySide6 is installed
    from PySide6.QtCore import QThread as ThreadBase  # type: ignore
    from PySide6.QtCore import Signal  # type: ignore

    QT_BINDING = "PySide6"
except ImportError:
    try:  # pragma: no cover - exercised only when PyQt5 is installed
        from PyQt5.QtCore import QThread as ThreadBase  # type: ignore
        from PyQt5.QtCore import pyqtSignal as Signal  # type: ignore

        QT_BINDING = "PyQt5"
    except ImportError:
        import threading

        class _BoundSignal:
            """Per-instance signal: connect()/disconnect()/emit()."""

            def __init__(self) -> None:
                self._slots: list = []

            def connect(self, slot) -> None:
                self._slots.append(slot)

            def disconnect(self, slot) -> None:
                self._slots.remove(slot)

            def emit(self, *args) -> None:
                for slot in list(self._slots):
                    slot(*args)

        class Signal:  # type: ignore[no-redef]
            """Descriptor mimicking the class-level Qt Signal declaration."""

            def __init__(self, *_types) -> None:
                self._attr = None

            def __set_name__(self, owner, name) -> None:
                self._attr = "_signal_" + name

            def __get__(self, obj, objtype=None):
                if obj is None:
                    return self
                bound = obj.__dict__.get(self._attr)
                if bound is None:
                    bound = _BoundSignal()
                    obj.__dict__[self._attr] = bound
                return bound

        class ThreadBase:  # type: ignore[no-redef]
            """threading.Thread-backed stand-in for QThread."""

            def __init__(self, parent=None) -> None:
                self._thread: threading.Thread | None = None

            def start(self) -> None:
                self._thread = threading.Thread(target=self.run, daemon=True)
                self._thread.start()

            def run(self) -> None:  # overridden by subclasses
                pass

            def isRunning(self) -> bool:
                return self._thread is not None and self._thread.is_alive()

            def wait(self, timeout: float | None = None) -> bool:
                if self._thread is None:
                    return True
                self._thread.join(timeout)
                return not self._thread.is_alive()
