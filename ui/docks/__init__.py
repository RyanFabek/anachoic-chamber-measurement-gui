"""Dock widgets. Everything here is floatable/closable/tabbable; only the
main-window toolbar and transport bar are fixed."""

from .instruments_dock import InstrumentsDock
from .log_dock import LogDock
from .plot_dock import PlotDock
from .positioner_dock import PositionerDock
from .queue_dock import QueueDock
from .results_dock import ResultsDock
from .run_dock import RunDock
from .sequence_dock import SequenceDock

__all__ = [
    "InstrumentsDock",
    "LogDock",
    "PlotDock",
    "PositionerDock",
    "QueueDock",
    "ResultsDock",
    "RunDock",
    "SequenceDock",
]
