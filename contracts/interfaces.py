"""
interfaces.py — FROZEN public instrument interfaces, v1
========================================================
Status:   FROZEN as of 2026-06-11 (pre-Phase-1 agent build)
Owner:    Lead session only. Subagents MUST NOT edit this file.
Change protocol: bump INTERFACE_VERSION, record an ADR in
docs/architecture/decisions.md, re-freeze before the next agent phase.

Every concrete driver (hardware or mock) implements one or more of these
ABCs. The executor is written against these ABCs ONLY — it never imports
a concrete driver. Drivers are selected at runtime from the bench profile
(see schemas/bench_profile.schema.json).

UNITS CONVENTION (non-negotiable, applies to every method below):
    frequency   Hz       (float)
    power       dBm      (float)
    bandwidth   Hz       (float)
    angle       degrees  (float)
    velocity    deg/s    (float)
    time        seconds  (float)
The UI converts to MHz/GHz etc. for display. Existing drivers that take
MHz (e.g. SMU200A.set_freq) get a thin adapter; the adapter, not the
executor, owns the conversion.

BLOCKING SEMANTICS:
    Methods are synchronous and blocking unless documented otherwise.
    They are called from the executor worker thread, never the GUI thread.
    Long-blocking methods (moves, sweeps) MUST poll `abort_event` if one
    was provided at construction, and raise AbortRequested promptly
    (well inside the 2-second abort budget).

ERROR MODEL:
    Failures raise exceptions (below). No method signals failure via a
    bool return — booleans returned here are *state*, never success/fail.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

INTERFACE_VERSION = 1


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class InstrumentError(Exception):
    """Base class for all instrument-layer errors."""


class InstrumentConnectionError(InstrumentError):
    """Could not open, lost, or failed to verify a session (*IDN? mismatch)."""


class VerificationError(InstrumentError):
    """A commanded state could not be confirmed by read-back.

    SAFETY-CRITICAL for RF off: if disable_rf() raises this, the executor
    must treat the source as STILL RADIATING and escalate (alarm + halt).
    """


class MotionTimeout(InstrumentError):
    """Motion did not complete within the given timeout."""


class TriggerCountMismatch(InstrumentError):
    """Hardware-trigger verification: pulses received != pulses expected."""

    def __init__(self, expected: int, received: int):
        super().__init__(f"expected {expected} triggers, received {received}")
        self.expected = expected
        self.received = received


class AbortRequested(InstrumentError):
    """Raised by a blocking call when the executor's abort flag is set."""


# ---------------------------------------------------------------------------
# Shared data types
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ChannelReading:
    """One channel measurement from a safety logger or channel scanner."""
    channel: str            # service/channel name
    value: float            # numeric reading
    unit: str               # "V/m" or "dBm"
    noise_flag: str         # instrument noise flag, "" if n/a
    overdriven: bool        # True => reading unreliable, escalate
    freq_min_hz: float
    freq_max_hz: float
    rbw_hz: float


@dataclass(frozen=True)
class TriggeredCapture:
    """Result set from one hardware-triggered continuous scan."""
    expected_points: int
    values_dbm: list[float] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return len(self.values_dbm) == self.expected_points


# ---------------------------------------------------------------------------
# Base instrument
# ---------------------------------------------------------------------------

class Instrument(ABC):
    """Common lifecycle shared by every instrument."""

    #: Stable role-agnostic name, e.g. "SMU200A", "MockFPL1000".
    name: str = "Instrument"

    @abstractmethod
    def connect(self) -> None:
        """Open the session and verify identity (*IDN? or equivalent).

        Raises InstrumentConnectionError on any failure. Idempotent:
        calling on an already-connected instrument is a no-op.
        """

    @abstractmethod
    def disconnect(self) -> None:
        """Close the session. MUST NOT raise; log and swallow errors."""

    @abstractmethod
    def is_connected(self) -> bool:
        """Local session state only — no I/O. Use ping() for liveness."""

    @abstractmethod
    def ping(self) -> bool:
        """Cheap liveness probe (e.g. *IDN? round-trip) used by pre-flight
        and resume. Returns False instead of raising on failure."""

    @abstractmethod
    def get_errors(self) -> list[str]:
        """Drain and return the instrument error queue ([] if clean)."""


# ---------------------------------------------------------------------------
# Signal source (SMU200A, E8257D, mocks)
# ---------------------------------------------------------------------------

class SignalSource(Instrument):

    @abstractmethod
    def reset(self) -> None:
        """*RST followed by *OPC? — MUST block until the reset completes.

        (Encodes the SMU200A reset() bug fix as contract.)
        """

    @abstractmethod
    def configure_cw(self, freq_hz: float, power_dbm: float) -> None:
        """Configure an unmodulated CW carrier. Disables any modulation.
        Does NOT change RF output state."""

    @abstractmethod
    def configure_am(self, freq_hz: float, power_dbm: float,
                     depth_pct: float, mod_freq_hz: float) -> None:
        """Configure internal-source AM. Does NOT change RF output state."""

    @abstractmethod
    def enable_rf(self) -> None:
        """Turn RF output ON, then verify by read-back.
        Raises VerificationError if read-back is not ON."""

    @abstractmethod
    def disable_rf(self) -> None:
        """Turn RF output OFF, then verify by read-back.
        Raises VerificationError if read-back is not OFF.

        SAFETY-CRITICAL: callers must treat VerificationError as
        'source may still be radiating'. (Encodes the disable_rf_output()
        bug fix as contract.)
        """

    @abstractmethod
    def get_rf_state(self) -> bool:
        """True if RF output is currently ON (fresh read-back, not cached)."""

    @abstractmethod
    def get_power_dbm(self) -> float: ...

    @abstractmethod
    def get_freq_hz(self) -> float: ...


# ---------------------------------------------------------------------------
# Point analyzer (FPL1000 and mocks) — one value per request
# ---------------------------------------------------------------------------

class PointAnalyzer(Instrument):
    """Per-step measurement: configure once, then measure at each point."""

    @abstractmethod
    def configure(self, center_hz: float, span_hz: float, rbw_hz: float,
                  ch_bw_hz: float, ref_level_dbm: float,
                  vbw_hz: float = 0.0, sweep_time_s: float = 0.0) -> None:
        """Full measurement setup. 0.0 for vbw/sweep_time means auto."""

    @abstractmethod
    def set_center_freq(self, center_hz: float) -> None:
        """Retune only; everything else untouched. Used inside freq loops."""

    @abstractmethod
    def measure_channel_power(self) -> float:
        """Arm a single sweep, block until complete, return channel power
        in dBm. Preferred for modulated signals."""

    @abstractmethod
    def measure_marker_peak(self) -> tuple[float, float]:
        """Single sweep + peak marker. Returns (freq_hz, level_dbm).
        Preferred for CW carriers."""

    # ---- hardware-triggered capture (opt-in; v1 executor: software only) --

    @abstractmethod
    def arm_external_trigger(self, expected_points: int) -> None:
        """Arm the analyzer to capture on each external (BNC) trigger edge.
        Raises InstrumentError if the instrument lacks ext-trigger support."""

    @abstractmethod
    def fetch_triggered_capture(self) -> TriggeredCapture:
        """Collect results after a continuous scan. The CALLER compares
        len(values_dbm) to expected_points and raises/handles
        TriggerCountMismatch — the analyzer just reports what it saw."""


# ---------------------------------------------------------------------------
# Continuous recorder (FieldFox and mocks) — record per angle, parse later
# ---------------------------------------------------------------------------

class ContinuousRecorder(Instrument):
    """Start/stop recording API. Deliberately a different protocol from
    PointAnalyzer — the FieldFox's datalog model (and its lack of *OPC on
    save, hidden behind a driver-internal fixed delay) does not fit the
    one-value-per-request shape, and pretending it does breeds bugs.
    """

    @abstractmethod
    def start_recording(self) -> None:
        """Begin a datalog recording. Raises if one is already running."""

    @abstractmethod
    def stop_and_fetch(self) -> str:
        """Stop, save, download, clean up; return raw CSV text.
        Blocking — includes the instrument's post-save settle delay."""

    @abstractmethod
    def stop_and_save(self, filename: str) -> str:
        """Stop and save on-device under `filename` (bare name, no path);
        no download. Returns the full on-device path used."""

    @abstractmethod
    def is_recording(self) -> bool: ...


# ---------------------------------------------------------------------------
# Positioner (ELE-IPC and mocks)
# ---------------------------------------------------------------------------

class Positioner(Instrument):
    """Axis numbers are controller slot numbers (1-12). The bench profile
    maps logical axes ("az", "el") to slots; the executor passes slots.

    LANDMINE (encoded as contract): the ELE-IPC halts motion if it does
    not receive a command at least every 3 seconds. Any blocking method
    here that spans a motion MUST service that keep-alive internally.
    Callers never manage keep-alive themselves.
    """

    @abstractmethod
    def enable_axis(self, axis: int) -> None:
        """Select (if sequential) and enable the axis."""

    @abstractmethod
    def disable_axis(self, axis: int) -> None: ...

    @abstractmethod
    def get_position(self, axis: int) -> float:
        """Current position in degrees (rotary axes assumed for v1)."""

    @abstractmethod
    def get_axis_status(self, axis: int) -> int:
        """Raw 16-bit axis status word (driver exposes bit constants)."""

    @abstractmethod
    def move_absolute(self, axis: int, position_deg: float,
                      direction: str = "A", wait: bool = True,
                      timeout_s: float = 60.0) -> None:
        """Position move. direction in {"P","N","A"} (A = shortest path).

        wait=True blocks until motion complete, servicing the keep-alive
        and polling the abort flag. Raises MotionTimeout or AbortRequested.
        wait=False returns immediately; caller MUST then call
        wait_motion_complete() before any other motion command.
        """

    @abstractmethod
    def wait_motion_complete(self, timeout_s: float = 60.0) -> None:
        """Block until motion completes. Services keep-alive. Raises
        MotionTimeout (never returns a bool — encodes the contract that
        a silent timeout must not be ignorable)."""

    @abstractmethod
    def stop_axis(self, axis: int) -> None:
        """Graceful per-axis stop with servo deceleration. Used by PAUSE."""

    @abstractmethod
    def abort_motion(self) -> None:
        """Hard stop, all axes, immediately (*ABOR). Used by ABORT.
        MUST be callable from any thread and MUST NOT block."""

    @abstractmethod
    def set_slew_velocity(self, axis: int, deg_per_s: float) -> None: ...

    # ---- position-based hardware triggers (opt-in) ------------------------

    @abstractmethod
    def configure_position_triggers(self, axis: int, start_deg: float,
                                    stop_deg: float,
                                    increment_deg: float) -> None:
        """Program the BNC trigger output. Does NOT enable it."""

    @abstractmethod
    def enable_triggers(self) -> None: ...

    @abstractmethod
    def disable_triggers(self) -> None: ...


# ---------------------------------------------------------------------------
# Safety logger (SRM-3006 and mocks)
# ---------------------------------------------------------------------------

class SafetyLogger(Instrument):

    @abstractmethod
    def load_service_table(self, channels: list[tuple[str, float, float, float]],
                           table_name: str) -> None:
        """channels: (name, freq_low_hz, freq_high_hz, rbw_hz)."""

    @abstractmethod
    def start_measurement(self) -> None: ...

    @abstractmethod
    def stop_measurement(self) -> None: ...

    @abstractmethod
    def read_channels(self) -> list[ChannelReading]:
        """Latest reading for every channel in the active service table.
        Overdriven readings come back flagged, not silently dropped."""
