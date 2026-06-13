"""
polar_plot.py — polar antenna-pattern tile.

pyqtgraph has no native polar axes, so this draws circular grid rings +
spokes on a locked-aspect PlotWidget and maps each canonical row to
(angle = az_deg, radius = value above the floor). Display-layer only:
values arrive in dBm/degrees per the contract and stay that way; only
pixel mapping happens here.
"""

from __future__ import annotations

import math

import pyqtgraph as pg
from PyQt6.QtWidgets import QGraphicsEllipseItem, QWidget

from ui import theme
from ui.docks.plot_dock import PlotDock
from ui.units import format_dbm

_FLOOR_DBM = -80.0   # radius 0 (anything at/below clamps to the center)
_RING_STEP_DB = 20.0


class PolarPlotDock(PlotDock):
    OBJECT_NAME = "polar_plot_dock"
    TITLE = "Polar pattern"

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._angles: list[float] = []
        self._values: list[float] = []

        self._plot = pg.PlotWidget(background=theme.BG_PANEL)
        self._plot.setAspectLocked(True)
        self._plot.hideAxis("left")
        self._plot.hideAxis("bottom")
        self._draw_grid()
        self._curve = self._plot.plot([], [],
                                      pen=pg.mkPen(theme.ACCENT, width=2),
                                      symbol="o", symbolSize=4,
                                      symbolBrush=theme.ACCENT)
        self.setWidget(self._plot)

    # ------------------------------------------------------------------

    def _radius(self, value_dbm: float) -> float:
        return max(0.0, float(value_dbm) - _FLOOR_DBM)

    def _draw_grid(self) -> None:
        max_r = self._radius(0.0)  # rings up to 0 dBm
        pen = pg.mkPen(theme.BORDER)
        level = _FLOOR_DBM
        while level <= 0.0:
            r = self._radius(level)
            if r > 0:
                circle = QGraphicsEllipseItem(-r, -r, 2 * r, 2 * r)
                circle.setPen(pen)
                self._plot.addItem(circle)
                label = pg.TextItem(format_dbm(level),
                                    color=theme.TEXT_MUTED)
                label.setPos(0, r)
                self._plot.addItem(label)
            level += _RING_STEP_DB
        for deg in range(0, 360, 30):
            rad = math.radians(deg)
            self._plot.plot([0, max_r * math.cos(rad)],
                            [0, max_r * math.sin(rad)], pen=pen)

    # ------------------------------------------------------------------
    # PlotDock API
    # ------------------------------------------------------------------

    def add_point(self, row: dict) -> None:
        az = row.get("az_deg")
        value = row.get("value")
        if az is None or value is None or row.get("unit") != "dBm":
            return  # polar tile plots analyzer dBm points with an azimuth
        self._angles.append(float(az))
        self._values.append(float(value))
        xs, ys = [], []
        for a, v in zip(self._angles, self._values):
            r = self._radius(v)
            # 0 deg points up; angles increase clockwise (compass style)
            rad = math.radians(90.0 - a)
            xs.append(r * math.cos(rad))
            ys.append(r * math.sin(rad))
        self._curve.setData(xs, ys)

    def clear(self) -> None:
        self._angles.clear()
        self._values.clear()
        self._curve.setData([], [])
