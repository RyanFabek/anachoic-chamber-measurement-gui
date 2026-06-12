"""
instruments.mocks — pure-Python mocks for every instrument ABC.

First-class deliverables: configurable latency (`latency_s`), fault
injection (`faults={"method": ExceptionInstance}`), abort-event support,
and inspectable state so the executor and tests agents can exercise
pause/abort/failure paths without hardware. No pyvisa/pandas/pyserial
required.
"""

from .mock_continuous_recorder import MockContinuousRecorder
from .mock_point_analyzer import MockPointAnalyzer
from .mock_positioner import MockPositioner
from .mock_safety_logger import MockSafetyLogger
from .mock_signal_source import MockSignalSource

__all__ = [
    "MockContinuousRecorder",
    "MockPointAnalyzer",
    "MockPositioner",
    "MockSafetyLogger",
    "MockSignalSource",
]
