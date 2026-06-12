"""Executor package: single-run state machine per contracts/executor_events.md.

Public surface:
    RunEngine       executor.engine — the state machine (worker thread)
    ExecutorError   executor.errors — executor-layer error
"""

from .errors import ExecutorError
from .engine import RunEngine

__all__ = ["RunEngine", "ExecutorError"]
