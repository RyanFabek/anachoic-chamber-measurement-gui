"""
plot_dock.py — base class for plot tile docks.

Responsibilities handled HERE so subclasses stay tiny:
  * subscribe to ``point_measured`` via the event router;
  * extract canonical-row fields BY NAME (never by index — the column
    order is frozen for writers, readers select by name);
  * clear on a new run (state_changed ready -> running);
  * hand the row dict to the subclass ``add_point()``.

Subclasses implement ``add_point(row)`` and ``clear()``.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QDockWidget, QWidget

#: canonical row field names (contracts/README.md "Canonical data row")
ROW_FIELDS = ("timestamp", "az_deg", "el_deg", "freq_hz",
              "source_power_dbm", "channel", "value", "unit",
              "noise_flag", "overdriven", "instrument", "block_id",
              "step_index")


class PlotDock(QDockWidget):
    """Base plot tile. Fully dockable/floatable/closable."""

    OBJECT_NAME = "plot_dock"
    TITLE = "Plot"

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(self.TITLE, parent)
        self.setObjectName(self.OBJECT_NAME)
        self.setAllowedAreas(Qt.DockWidgetArea.AllDockWidgetAreas)
        self.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetClosable
            | QDockWidget.DockWidgetFeature.DockWidgetMovable
            | QDockWidget.DockWidgetFeature.DockWidgetFloatable)

    # ------------------------------------------------------------------

    def attach_router(self, router) -> None:
        """Connect to the event router (the only executor input)."""
        router.point_measured.connect(self._on_point_measured)
        router.state_changed.connect(self._on_state_changed)

    def _on_point_measured(self, event: dict) -> None:
        row = event.get("payload", {}).get("row")
        if isinstance(row, dict):
            self.add_point(self.normalize_row(row))

    def _on_state_changed(self, event: dict) -> None:
        payload = event.get("payload", {})
        if payload.get("to") == "running" and payload.get("from") == "ready":
            self.clear()  # fresh run, fresh plot

    @staticmethod
    def normalize_row(row: dict) -> dict:
        """Select canonical fields by name; missing keys become None
        (the contract says unused fields are null, never omitted, but be
        forgiving when replaying CSVs)."""
        return {name: row.get(name) for name in ROW_FIELDS}

    # ------------------------------------------------------------------
    # Subclass API
    # ------------------------------------------------------------------

    def add_point(self, row: dict) -> None:
        raise NotImplementedError

    def clear(self) -> None:
        raise NotImplementedError
