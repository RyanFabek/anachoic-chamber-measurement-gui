"""Block interpreter: executes each block type from a sequence.

Owned by the executor agent.  Talks to instruments through the ABCs in
contracts/interfaces.py only — concrete drivers are invisible here.
Units are the contract units (Hz, dBm, degrees, deg/s, seconds); no
conversion ever happens in this layer (C-01).
"""

from __future__ import annotations

import math

from contracts.interfaces import AbortRequested, TriggerCountMismatch

from .errors import AbortControl, ExecutorError, PauseControl
from .persistence import utc_now_iso

#: Block types that carry a body (sequence.schema.json).
LOOP_TYPES = {"flow.angle_loop", "flow.freq_loop", "flow.repeat"}

DEFAULT_SETTLE_S = 0.5


# ---------------------------------------------------------------------------
# Sequence-walk helpers (shared with pre-flight)
# ---------------------------------------------------------------------------

def iter_blocks(blocks: list[dict]):
    """Yield every block in document order, descending into loop bodies."""
    for block in blocks:
        yield block
        for child in iter_blocks(block.get("body") or []):
            yield child


def inclusive_range(start: float, stop: float, step: float) -> list[float]:
    """start..stop inclusive of stop, computed as start + n*step (no drift)."""
    if step == 0:
        raise ExecutorError("loop step must be nonzero", fatal=True)
    values: list[float] = []
    n = 0
    value = float(start)
    while (step > 0 and value <= stop + 1e-9) or (step < 0 and value >= stop - 1e-9):
        values.append(round(value, 9))
        n += 1
        value = start + n * step
    return values


def angle_list(params: dict) -> list[float]:
    return inclusive_range(params["start_deg"], params["stop_deg"],
                           params["step_deg"])


def freq_list(params: dict) -> list[float]:
    if "freqs_hz" in params:
        return [float(f) for f in params["freqs_hz"]]
    return inclusive_range(params["start_hz"], params["stop_hz"],
                           params["step_hz"])


def hw_expected_points(start_deg: float, stop_deg: float,
                       step_deg: float) -> int:
    """floor((stop-start)/step) + 1 — the hardware-trigger point count
    (executor_events.md § Hardware-trigger capture)."""
    if step_deg == 0:
        raise ExecutorError("loop step must be nonzero", fatal=True)
    return math.floor((stop_deg - start_deg) / step_deg + 1e-9) + 1


def hw_loop_qualifies(block: dict) -> bool:
    """True if an angle loop has the triggered-capture shape: a body of
    exactly one measure.channel_power block (no nested loops, no motion
    blocks, no other measures)."""
    body = block.get("body") or []
    return len(body) == 1 and body[0]["type"] == "measure.channel_power"


def count_points(blocks: list[dict]) -> int:
    """Static count of measurement executions (srm_read counts as one)."""
    total = 0
    for block in blocks:
        btype = block["type"]
        body = block.get("body") or []
        params = block.get("params") or {}
        if btype.startswith("measure."):
            total += 1
        elif btype == "flow.angle_loop":
            total += len(angle_list(params)) * count_points(body)
        elif btype == "flow.freq_loop":
            total += len(freq_list(params)) * count_points(body)
        elif btype == "flow.repeat":
            total += int(params["count"]) * count_points(body)
    return total


def roles_used(sequence: dict) -> set[str]:
    """Instrument roles a sequence touches (for pre-flight ping coverage)."""
    roles: set[str] = set()
    for block in iter_blocks(sequence["blocks"]):
        btype = block["type"]
        if btype.startswith("source."):
            roles.add("signal_source")
        elif btype.startswith("analyzer.") or btype in (
                "measure.channel_power", "measure.marker_peak"):
            roles.add("point_analyzer")
        elif btype.startswith("motion.") or btype == "flow.angle_loop":
            roles.add("positioner")
        elif btype == "measure.srm_read":
            roles.add("safety_logger")
        elif btype == "measure.continuous_record":
            roles.add("continuous_recorder")
    return roles


# ---------------------------------------------------------------------------
# Interpreter
# ---------------------------------------------------------------------------

class BlockRunner:
    """Interprets a sequence's blocks against the engine's instruments.

    The engine provides cooperative checkpoints (`_checkpoint`), the
    interruptible sleep, the event log, the data writer and the loop
    frame stack used to build resume cursors.
    """

    def __init__(self, engine) -> None:
        self.eng = engine
        self.events = engine.events
        # Measurement context (stamped onto canonical rows)
        self.positions: dict[str, float] = {}   # logical axis -> degrees
        self.current_freq_hz: float = 0.0
        self.source_power_dbm: float | None = None
        self.tags: dict[str, str] = {}
        self.rf_on_roles: set[str] = set()
        self.recorder_segments: list[dict] = []

    # -- plumbing -----------------------------------------------------------

    def role(self, name: str):
        inst = self.eng.instruments.get(name)
        if inst is None:
            raise ExecutorError(
                f"sequence requires instrument role '{name}' which is not "
                f"present on the bench", fatal=True)
        return inst

    def _instrument_name(self, inst, fallback: str) -> str:
        name = getattr(inst, "name", "") or fallback
        return str(name)

    # -- execution ----------------------------------------------------------

    def exec_blocks(self, blocks: list[dict], path: list | None = None) -> None:
        """Execute blocks in order.

        ``path`` is a resume path (see errors.PauseControl): execution
        starts at the block named by its head entry; blocks before it are
        skipped (their effects persist on the instruments).
        """
        start = 0
        if path:
            target = path[0][1]
            for i, block in enumerate(blocks):
                if block["block_id"] == target:
                    start = i
                    break
            else:
                path = None  # defensive: cursor not at this level
        for offset, block in enumerate(blocks[start:]):
            self.exec_block(block, path if (path and offset == 0) else None)

    def exec_block(self, block: dict, path: list | None = None) -> None:
        eng = self.eng
        block_id = block["block_id"]
        btype = block["type"]
        eng._current_block_id = block_id
        eng._checkpoint()
        if path and path[0][0] == "block":
            path = None  # reached the in-flight block: execute it (retake)
        handler = self._HANDLERS.get(btype)
        if handler is None:
            raise ExecutorError(f"unknown block type: {btype}",
                                block_id=block_id, fatal=True)
        self.events.emit("block_started", {"block_id": block_id, "type": btype})
        if btype in LOOP_TYPES:
            handler(self, block, path)
        else:
            handler(self, block)
        self.events.emit("block_finished", {"block_id": block_id, "type": btype})

    # -- motion helper ------------------------------------------------------

    def move(self, axis: str, slot: int, target_deg: float,
             direction: str = "A") -> None:
        positioner = self.role("positioner")
        self.events.emit("motion", {
            "axis": axis, "event": "move_started",
            "target_deg": target_deg,
            "position_deg": self.positions.get(axis),
        })
        positioner.move_absolute(slot, target_deg, direction=direction,
                                 wait=True)
        self.positions[axis] = float(target_deg)
        self.events.emit("motion", {
            "axis": axis, "event": "move_complete",
            "target_deg": target_deg, "position_deg": float(target_deg),
        })

    # -- canonical rows -----------------------------------------------------

    def _row(self, *, value: float, unit: str, instrument: str,
             block_id: str, freq_hz: float | None = None,
             channel: str | None = None, noise_flag: str | None = None,
             overdriven: bool | None = None) -> dict:
        return {
            "timestamp": utc_now_iso(),
            "az_deg": self.positions.get("az"),
            "el_deg": self.positions.get("el"),
            "freq_hz": float(self.current_freq_hz if freq_hz is None
                             else freq_hz),
            "source_power_dbm": self.source_power_dbm,
            "channel": channel,
            "value": float(value),
            "unit": unit,
            "noise_flag": noise_flag,
            "overdriven": overdriven,
            "instrument": instrument,
            "block_id": block_id,
            "step_index": self.eng.points_done,
        }

    def _commit_row(self, row: dict) -> None:
        """Order matters: the row reaches data.csv and the event log
        together; discarded points never get here."""
        self.eng.csv.append(row)
        self.events.emit("point_measured", {"row": row})
        self.eng.points_done += 1
        self.events.emit("progress", {
            "points_done": self.eng.points_done,
            "points_total": self.eng.points_total,
            "eta_s": None,
        })

    # -- source blocks ------------------------------------------------------

    def _source_configure_cw(self, block: dict) -> None:
        p = block["params"]
        self.role("signal_source").configure_cw(p["freq_hz"], p["power_dbm"])
        self.current_freq_hz = float(p["freq_hz"])
        self.source_power_dbm = float(p["power_dbm"])

    def _source_configure_am(self, block: dict) -> None:
        p = block["params"]
        self.role("signal_source").configure_am(
            p["freq_hz"], p["power_dbm"], p["depth_pct"], p["mod_freq_hz"])
        self.current_freq_hz = float(p["freq_hz"])
        self.source_power_dbm = float(p["power_dbm"])

    def _source_rf_on(self, block: dict) -> None:
        self.role("signal_source").enable_rf()  # verifies by read-back (C-04)
        self.rf_on_roles.add("signal_source")
        self.events.emit("rf_state", {"role": "signal_source", "state": "on",
                                      "verified": True})

    def _source_rf_off(self, block: dict) -> None:
        self.role("signal_source").disable_rf()  # verifies by read-back (C-04)
        self.rf_on_roles.discard("signal_source")
        self.events.emit("rf_state", {"role": "signal_source", "state": "off",
                                      "verified": True})

    # -- analyzer blocks ----------------------------------------------------

    def _analyzer_configure(self, block: dict) -> None:
        p = block["params"]
        self.role("point_analyzer").configure(
            p["center_hz"], p["span_hz"], p["rbw_hz"], p["ch_bw_hz"],
            p["ref_level_dbm"], vbw_hz=p.get("vbw_hz", 0.0),
            sweep_time_s=p.get("sweep_time_s", 0.0))
        self.current_freq_hz = float(p["center_hz"])

    def _analyzer_set_center(self, block: dict) -> None:
        p = block.get("params") or {}
        if p.get("from_loop"):
            center = self.current_freq_hz
        else:
            center = float(p["center_hz"])
        self.role("point_analyzer").set_center_freq(center)
        self.current_freq_hz = center

    # -- motion blocks ------------------------------------------------------

    def _motion_enable_axis(self, block: dict) -> None:
        axis = block["params"]["axis"]
        self.role("positioner").enable_axis(self.eng.axis_slot(axis))
        self.eng._enabled_axes.add(axis)

    def _motion_move_absolute(self, block: dict) -> None:
        p = block["params"]
        axis = p["axis"]
        self.move(axis, self.eng.axis_slot(axis), float(p["position_deg"]),
                  direction=p.get("direction", "A"))

    def _motion_set_slew_velocity(self, block: dict) -> None:
        p = block["params"]
        self.role("positioner").set_slew_velocity(
            self.eng.axis_slot(p["axis"]), float(p["deg_per_s"]))

    # -- flow blocks --------------------------------------------------------

    def _flow_angle_loop(self, block: dict, path: list | None) -> None:
        if self.eng.sequence.get("capture_mode") == "hardware_trigger":
            # C-12: qualifying angle loops run as one continuous arc.
            # The arc is atomic — resume re-runs the whole arc, so the
            # resume path is intentionally ignored here.
            self._hw_angle_arc(block)
            return
        eng = self.eng
        p = block["params"]
        axis = p["axis"]
        settle_s = float(p.get("settle_s", DEFAULT_SETTLE_S))
        angles = angle_list(p)
        slot = eng.axis_slot(axis)
        start_idx, tail = 0, None
        if path:
            start_idx = path[0][2]
            tail = path[1:] or None
        frame = {"block_id": block["block_id"], "index": start_idx,
                 "axis": axis, "target_deg": None}
        eng._frames.append(frame)
        try:
            for i in range(start_idx, len(angles)):
                angle = angles[i]
                frame["index"] = i
                frame["target_deg"] = angle
                eng._current_block_id = block["block_id"]
                eng._checkpoint()
                self.events.emit("step_started", {
                    "block_id": block["block_id"], "axis": axis,
                    "index": i, "target_deg": angle,
                })
                self.move(axis, slot, angle)
                eng._sleep(settle_s)
                self.exec_blocks(block["body"], tail)
                tail = None
        finally:
            eng._frames.pop()

    def _hw_angle_arc(self, block: dict) -> None:
        """Execute one angle loop as ONE CONTINUOUS hardware-triggered arc
        (executor_events.md § Hardware-trigger capture, C-12).

        configure triggers -> arm analyzer -> move to start -> enable ->
        single move across the arc -> disable (every exit path) -> fetch ->
        one trigger_capture event, then one point_measured row per angle.

        The arc is atomic: pause/abort mid-arc stops the axis, disables
        triggers and discards the partial capture entirely (one
        point_discarded event with the discarded-sample count); the
        resume cursor's step_target is the ARC START and resume re-runs
        the whole arc.  A count mismatch is fatal (instrument_error).
        """
        eng = self.eng
        block_id = block["block_id"]
        if not hw_loop_qualifies(block):
            raise ExecutorError(
                "angle loop is not hardware-trigger compatible (body must "
                "be exactly one measure.channel_power block)",
                block_id=block_id, fatal=True)
        p = block["params"]
        axis = p["axis"]
        slot = eng.axis_slot(axis)
        start = float(p["start_deg"])
        stop = float(p["stop_deg"])
        step = float(p["step_deg"])
        expected = hw_expected_points(start, stop, step)
        if expected < 1:
            raise ExecutorError("hardware-trigger arc spans no points",
                                block_id=block_id, fatal=True)
        positioner = self.role("positioner")
        analyzer = self.role("point_analyzer")
        measure_block_id = block["body"][0]["block_id"]

        # Cursor frame: a hardware loop's loop_indices counts ARCS, not
        # points, and step_target is pinned to the arc start (C-12).
        frame = {"block_id": block_id, "index": 0,
                 "axis": axis, "target_deg": start}
        eng._frames.append(frame)
        capture_pending = False
        try:
            eng._checkpoint()
            positioner.configure_position_triggers(slot, start, stop, step)
            analyzer.arm_external_trigger(expected)
            capture_pending = True
            self.move(axis, slot, start)  # to the arc start (keep-alive
            eng._checkpoint()             # serviced inside the driver, C-06)
            self.events.emit("step_started", {
                "block_id": block_id, "axis": axis, "index": 0,
                "target_deg": stop,
            })
            positioner.enable_triggers()
            try:
                self.move(axis, slot, stop)  # ONE move across the arc
                eng._checkpoint()  # a pause/abort during the arc lands here
            finally:
                positioner.disable_triggers()  # EVERY exit path
            capture = analyzer.fetch_triggered_capture()
            capture_pending = False
            received = len(capture.values_dbm)
            self.events.emit("trigger_capture", {
                "axis": axis, "expected": expected, "received": received,
                "arc_start_deg": start, "arc_stop_deg": stop,
                "context": "run",
            })
            if received != expected:
                # Fatal: running -> aborting -> failed, reason
                # instrument_error; no automatic retry in v1.1.
                raise TriggerCountMismatch(expected, received)
            final_position = self.positions.get(axis)
            for i in range(expected):
                angle = round(start + i * step, 9)
                self.positions[axis] = angle  # row stamped with its angle
                self._commit_row(self._row(
                    value=float(capture.values_dbm[i]), unit="dBm",
                    instrument=self._instrument_name(analyzer,
                                                     "point_analyzer"),
                    block_id=measure_block_id))
            self.positions[axis] = final_position
        except (PauseControl, AbortControl, AbortRequested):
            # Arc atomicity: make the axis safe, keep triggers disabled,
            # and discard the partial capture entirely — it never reaches
            # data.csv; resume retakes the whole arc.
            try:
                positioner.stop_axis(slot)
            except Exception:  # noqa: BLE001 — best effort on the way out
                pass
            try:
                positioner.disable_triggers()
            except Exception:  # noqa: BLE001
                pass
            if capture_pending:
                discarded = 0
                try:
                    discarded = len(analyzer.fetch_triggered_capture()
                                    .values_dbm)
                except Exception:  # noqa: BLE001
                    pass
                self.events.emit("point_discarded", {
                    "block_id": block_id,
                    "step_index": eng.points_done,
                    "discarded_samples": discarded,
                })
                eng._hw_discard_emitted = True
            raise
        finally:
            eng._frames.pop()

    def _flow_freq_loop(self, block: dict, path: list | None) -> None:
        eng = self.eng
        freqs = freq_list(block["params"])
        start_idx, tail = 0, None
        if path:
            start_idx = path[0][2]
            tail = path[1:] or None
        frame = {"block_id": block["block_id"], "index": start_idx,
                 "axis": None, "target_deg": None}
        eng._frames.append(frame)
        try:
            for i in range(start_idx, len(freqs)):
                freq = freqs[i]
                frame["index"] = i
                eng._current_block_id = block["block_id"]
                eng._checkpoint()
                self.events.emit("step_started", {
                    "block_id": block["block_id"], "index": i,
                    "freq_hz": freq,
                })
                self.current_freq_hz = float(freq)
                analyzer = self.eng.instruments.get("point_analyzer")
                if analyzer is not None:
                    analyzer.set_center_freq(float(freq))
                self.exec_blocks(block["body"], tail)
                tail = None
        finally:
            eng._frames.pop()

    def _flow_repeat(self, block: dict, path: list | None) -> None:
        eng = self.eng
        count = int(block["params"]["count"])
        start_idx, tail = 0, None
        if path:
            start_idx = path[0][2]
            tail = path[1:] or None
        frame = {"block_id": block["block_id"], "index": start_idx,
                 "axis": None, "target_deg": None}
        eng._frames.append(frame)
        try:
            for i in range(start_idx, count):
                frame["index"] = i
                eng._current_block_id = block["block_id"]
                eng._checkpoint()
                self.events.emit("step_started", {
                    "block_id": block["block_id"], "index": i,
                })
                self.exec_blocks(block["body"], tail)
                tail = None
        finally:
            eng._frames.pop()

    def _flow_wait(self, block: dict) -> None:
        self.eng._sleep(float(block["params"]["duration_s"]))

    # -- measure blocks -----------------------------------------------------

    def _measure_channel_power(self, block: dict) -> None:
        analyzer = self.role("point_analyzer")
        value = analyzer.measure_channel_power()
        self._commit_row(self._row(
            value=value, unit="dBm",
            instrument=self._instrument_name(analyzer, "point_analyzer"),
            block_id=block["block_id"]))

    def _measure_marker_peak(self, block: dict) -> None:
        analyzer = self.role("point_analyzer")
        freq_hz, level_dbm = analyzer.measure_marker_peak()
        self._commit_row(self._row(
            value=level_dbm, unit="dBm", freq_hz=freq_hz,
            instrument=self._instrument_name(analyzer, "point_analyzer"),
            block_id=block["block_id"]))

    def _measure_srm_read(self, block: dict) -> None:
        logger = self.role("safety_logger")
        readings = logger.read_channels()
        name = self._instrument_name(logger, "safety_logger")
        for reading in readings:
            # Overdriven flag propagates verbatim — never silently dropped.
            self._commit_row(self._row(
                value=reading.value, unit=reading.unit,
                channel=reading.channel,
                noise_flag=reading.noise_flag or None,
                overdriven=reading.overdriven,
                freq_hz=(reading.freq_min_hz + reading.freq_max_hz) / 2.0,
                instrument=name, block_id=block["block_id"]))

    def _measure_continuous_record(self, block: dict) -> None:
        recorder = self.role("continuous_recorder")
        recorder.start_recording()
        csv_text = recorder.stop_and_fetch()
        segment = len(self.recorder_segments) + 1
        rel_path = f"recorder/seg_{segment}.csv"
        out = self.eng.run_dir / rel_path
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(csv_text, encoding="utf-8")
        self.recorder_segments.append({
            "segment": segment, "file": rel_path,
            "angle_deg": self.positions.get("az"),
            "reason": "per_angle",
        })

    # -- data blocks --------------------------------------------------------

    def _data_tag(self, block: dict) -> None:
        p = block["params"]
        self.tags[str(p["key"])] = str(p["value"])
        self.events.emit("log", {
            "message": f"tag {p['key']}={p['value']}",
            "tags": dict(self.tags),
        })

    def _data_note(self, block: dict) -> None:
        self.events.emit("log", {"message": str(block["params"]["text"])})

    # -- dispatch table ------------------------------------------------------

    _HANDLERS = {
        "source.configure_cw": _source_configure_cw,
        "source.configure_am": _source_configure_am,
        "source.rf_on": _source_rf_on,
        "source.rf_off": _source_rf_off,
        "analyzer.configure": _analyzer_configure,
        "analyzer.set_center": _analyzer_set_center,
        "motion.enable_axis": _motion_enable_axis,
        "motion.move_absolute": _motion_move_absolute,
        "motion.set_slew_velocity": _motion_set_slew_velocity,
        "flow.angle_loop": _flow_angle_loop,
        "flow.freq_loop": _flow_freq_loop,
        "flow.repeat": _flow_repeat,
        "flow.wait": _flow_wait,
        "measure.channel_power": _measure_channel_power,
        "measure.marker_peak": _measure_marker_peak,
        "measure.srm_read": _measure_srm_read,
        "measure.continuous_record": _measure_continuous_record,
        "data.tag": _data_tag,
        "data.note": _data_note,
    }
