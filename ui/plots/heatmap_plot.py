"""
heatmap_plot.py — az/el heatmap tile. PHASE 1 STUB.

Collects (az, el, value) triples so nothing is lost, but renders only a
placeholder + point counter. Real ImageItem rendering is Phase 2.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QLabel, QVBoxLayout, QWidget

from ui import theme
from ui.docks.plot_dock import PlotDock


class HeatmapPlotDock(PlotDock):
    OBJECT_NAME = "heatmap_plot_dock"
    TITLE = "Az/El heatmap (stub)"

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._points: list[tuple[float, float, float]] = []

        body = QWidget()
        layout = QVBoxLayout(body)
        self._label = QLabel(
            "Az/El heatmap — Phase 2.\nCollecting points: 0")
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._label.setStyleSheet(
            f"color: {theme.TEXT_MUTED}; font-style: italic;")
        layout.addWidget(self._label)
        self.setWidget(body)

    # ------------------------------------------------------------------
    # PlotDock API
    # ------------------------------------------------------------------

    def add_point(self, row: dict) -> None:
        az, el, value = row.get("az_deg"), row.get("el_deg"), row.get("value")
        if az is None or el is None or value is None:
            return  # a heatmap needs both axes
        self._points.append((float(az), float(el), float(value)))
        self._label.setText(
            f"Az/El heatmap — Phase 2.\nCollecting points: {len(self._points)}")

    def clear(self) -> None:
        self._points.clear()
        self._label.setText("Az/El heatmap — Phase 2.\nCollecting points: 0")
