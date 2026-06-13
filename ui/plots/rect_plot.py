"""
rect_plot.py — rectangular gain-vs-angle tile (level [dBm] over az_deg,
falling back to el_deg for elevation cuts).
"""

from __future__ import annotations

import pyqtgraph as pg
from PyQt6.QtWidgets import QWidget

from ui import theme
from ui.docks.plot_dock import PlotDock


class RectPlotDock(PlotDock):
    OBJECT_NAME = "rect_plot_dock"
    TITLE = "Gain vs angle"

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._angles: list[float] = []
        self._values: list[float] = []

        self._plot = pg.PlotWidget(background=theme.BG_PANEL)
        self._plot.setLabel("bottom", "Angle", units="°")
        self._plot.setLabel("left", "Level", units="dBm")
        self._plot.showGrid(x=True, y=True, alpha=0.3)
        self._curve = self._plot.plot([], [],
                                      pen=pg.mkPen(theme.OK, width=2),
                                      symbol="o", symbolSize=4,
                                      symbolBrush=theme.OK)
        self.setWidget(self._plot)

    # ------------------------------------------------------------------
    # PlotDock API
    # ------------------------------------------------------------------

    def add_point(self, row: dict) -> None:
        angle = row.get("az_deg")
        if angle is None:
            angle = row.get("el_deg")
        value = row.get("value")
        if angle is None or value is None or row.get("unit") != "dBm":
            return
        self._angles.append(float(angle))
        self._values.append(float(value))
        self._curve.setData(self._angles, self._values)

    def clear(self) -> None:
        self._angles.clear()
        self._values.clear()
        self._curve.setData([], [])
