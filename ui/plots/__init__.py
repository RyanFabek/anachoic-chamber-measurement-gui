"""Plot tile docks (pyqtgraph). Polar and rectangular are the Phase 1
must-haves; the az/el heatmap is a stub."""

from .heatmap_plot import HeatmapPlotDock
from .polar_plot import PolarPlotDock
from .rect_plot import RectPlotDock

__all__ = ["HeatmapPlotDock", "PolarPlotDock", "RectPlotDock"]
