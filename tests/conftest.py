"""
Shared fixtures for the chamber measurement test suite.

Fixture names and shapes are pinned by the tests agent definition
(.claude/agents/tests.md): mock_instruments, sample_sequence, sample_profile.

Discipline (tests.md):
  - no hardware, no network, no serial — mocks only
  - deterministic; no random data
  - no sleeps except in the explicitly time-budgeted pause/abort tests
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# Make the repo root importable regardless of pytest invocation directory.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests import support  # noqa: E402


@pytest.fixture
def mock_instruments():
    """Dict of {role: mock_instance} matching a typical bench profile."""
    if not support.MOCKS_AVAILABLE:
        pytest.skip("awaiting instruments agent")
    return {
        "signal_source": support.load_mock_class("MockSignalSource")(),
        "point_analyzer": support.load_mock_class("MockPointAnalyzer")(),
        "positioner": support.load_mock_class("MockPositioner")(
            axis_map={"az": 1, "el": 2}
        ),
        "safety_logger": support.load_mock_class("MockSafetyLogger")(),
    }


@pytest.fixture
def sample_sequence():
    """The az_cut example sequence from contracts/examples/ (72 points)."""
    return support.load_example("sequence.az_cut.json")


@pytest.fixture
def sample_profile():
    """The chamber_a example profile from contracts/examples/, all mocks."""
    profile = support.load_example("bench_profile.chamber_a.json")
    # Force all instruments to mock mode for tests
    for role_cfg in profile["instruments"].values():
        role_cfg["mock"] = True
    return profile


@pytest.fixture
def short_sequence():
    """5-point azimuth cut (0..20 by 5, zero settle) — the fast default
    sequence per the test discipline rules."""
    return support.angle_cut_sequence()


@pytest.fixture
def event_validator():
    return support.validator_for("event.schema.json")


@pytest.fixture
def run_record_validator():
    return support.validator_for("run_record.schema.json")
