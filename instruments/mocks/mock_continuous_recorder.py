"""MockContinuousRecorder — ContinuousRecorder mock with state tracking.

State: recording flag, count of completed recordings, on-device filenames
saved via stop_and_save(). Deterministic output: stop_and_fetch() returns
`csv_text` (a minimal but parseable FieldFox-style EMFList CSV by default).

No simulated post-save delay beyond `latency_s` — the real fixed delay is a
FieldFox-driver-internal detail (C-10), not part of the ABC.
"""

from __future__ import annotations

import threading

from contracts.interfaces import ContinuousRecorder, InstrumentError

from ._base import MockInstrumentBase

_DEFAULT_CSV = (
    "Data Logger Trace\n"
    "Parameter,Sweep 1,Sweep 2\n"
    "Date,2026-06-11,2026-06-11\n"
    "Time,12:00:00,12:00:01\n"
    "1-Channel Power Live (V/m),1.000,1.100\n"
    "1-Start Frequency (Hz),80000000,80000000\n"
    "1-Stop Frequency (Hz),100000000,100000000\n"
    "1-Resolution BW (Hz),100000,100000\n"
)

_DEFAULT_DEVICE_DIR = "[INTERNAL]:\\RecordPlayback\\CS"


class MockContinuousRecorder(MockInstrumentBase, ContinuousRecorder):

    name = "MockContinuousRecorder"

    def __init__(self, latency_s: float = 0.0, faults: dict | None = None,
                 abort_event: threading.Event | None = None,
                 errors: list[str] | None = None,
                 csv_text: str = _DEFAULT_CSV,
                 device_dir: str = _DEFAULT_DEVICE_DIR):
        super().__init__(latency_s=latency_s, faults=faults,
                         abort_event=abort_event, errors=errors)
        self.csv_text = csv_text
        self.device_dir = device_dir
        self.recording = False
        self.recordings_completed = 0
        self.saved_files: list[str] = []

    # ------------------------------------------------------------------
    # ContinuousRecorder
    # ------------------------------------------------------------------

    def start_recording(self) -> None:
        self._io("start_recording")
        if self.recording:
            raise InstrumentError(
                f"[{self.name}] recording is already in progress")
        self.recording = True

    def stop_and_fetch(self) -> str:
        self._io("stop_and_fetch")
        if not self.recording:
            raise InstrumentError(
                f"[{self.name}] stop_and_fetch called without a prior "
                f"start_recording")
        self.recording = False
        self.recordings_completed += 1
        return self.csv_text

    def stop_and_save(self, filename: str) -> str:
        self._io("stop_and_save")
        if not self.recording:
            raise InstrumentError(
                f"[{self.name}] stop_and_save called without a prior "
                f"start_recording")
        bare = filename.strip().strip('"').strip("'")
        if "\\" in bare or "/" in bare or not bare:
            raise InstrumentError(
                f"[{self.name}] filename must be a bare filename: "
                f"{filename!r}")
        self.recording = False
        self.recordings_completed += 1
        full_path = f'"{self.device_dir}\\{bare}"'
        self.saved_files.append(full_path)
        return full_path

    def is_recording(self) -> bool:
        # Local state only — fault-injectable but no latency.
        self._fault("is_recording")
        return self.recording
