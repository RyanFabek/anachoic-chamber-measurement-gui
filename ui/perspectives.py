"""
perspectives.py — named QMainWindow layout snapshots.

Three built-in perspectives:

  * Authoring — sequence + instruments docks prominent, plots hidden
  * Running   — run dock + plots prominent, sequence collapsed
  * Review    — results dock + plots prominent, queue hidden

Switching saves the CURRENT perspective's state first (personal tweaks
within a perspective survive the round-trip), then restores the target —
from the operator's saved bytes if any, else from the window's default
layout builder. Persisted to ``app_data/ui_state.json`` (UI-private file,
not a contract surface).
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

from PyQt6.QtCore import QByteArray, QObject, pyqtSignal

PERSPECTIVES = ("Authoring", "Running", "Review")

# Passed to saveState/restoreState. v2: default dock sizing reworked
# (left column was coming up too narrow) — bumping the version makes
# restoreState reject v1 layouts so everyone falls back to the new stock
# defaults once; personal tweaks re-save under v2 from then on.
_STATE_VERSION = 2


class PerspectiveManager(QObject):
    perspective_changed = pyqtSignal(str)

    def __init__(self, window, state_path: Path,
                 parent: QObject | None = None) -> None:
        """``window`` must provide saveState()/restoreState() (QMainWindow)
        and apply_default_perspective(name) building the stock layout."""
        super().__init__(parent)
        self._window = window
        self._path = Path(state_path)
        self._states: dict[str, str] = {}  # name -> base64(saveState)
        self._current: str = PERSPECTIVES[0]
        self._load()

    # ------------------------------------------------------------------

    @property
    def current(self) -> str:
        return self._current

    def names(self) -> tuple[str, ...]:
        return PERSPECTIVES

    def switch_to(self, name: str) -> None:
        if name not in PERSPECTIVES:
            raise ValueError(f"unknown perspective {name!r}")
        if name == self._current:
            self._apply(name)
            return
        self.save_current()
        self._current = name
        self._apply(name)
        self._persist()
        self.perspective_changed.emit(name)

    def save_current(self) -> None:
        """Snapshot the live window layout under the current name."""
        state: QByteArray = self._window.saveState(_STATE_VERSION)
        self._states[self._current] = base64.b64encode(
            bytes(state.data())).decode("ascii")
        self._persist()

    def reset(self, name: str | None = None) -> None:
        """Drop saved tweaks; back to the stock layout."""
        target = name or self._current
        self._states.pop(target, None)
        if target == self._current:
            self._apply(target)
        self._persist()

    def apply_startup(self) -> None:
        """Restore the perspective in effect when the app last closed."""
        self._apply(self._current)

    # ------------------------------------------------------------------

    def _apply(self, name: str) -> None:
        encoded = self._states.get(name)
        restored = False
        if encoded:
            try:
                restored = self._window.restoreState(
                    QByteArray(base64.b64decode(encoded)), _STATE_VERSION)
            except Exception:  # noqa: BLE001 — corrupt state falls back
                restored = False
        if not restored:
            self._window.apply_default_perspective(name)

    def _load(self) -> None:
        if not self._path.exists():
            return
        try:
            data = json.loads(self._path.read_text())
        except (json.JSONDecodeError, OSError):
            return
        states = data.get("perspectives", {})
        self._states = {k: v for k, v in states.items()
                        if k in PERSPECTIVES and isinstance(v, str)}
        if data.get("current") in PERSPECTIVES:
            self._current = data["current"]

    def _persist(self) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps(
                {"current": self._current, "perspectives": self._states},
                indent=2))
        except OSError:
            pass  # layout persistence is best-effort
