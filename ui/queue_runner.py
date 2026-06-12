"""
queue_runner.py — the QueueRunner (C-08: a layer ABOVE the executor).

Owns ``queue.json`` (contracts/schemas/queue.schema.json) and feeds the
strictly-single-run executor one (sequence, bench_profile) pair at a time.

Responsibilities (per the contract and ui agent spec):
  * Persist ``queue.json`` validating against queue.schema.json
    (atomic temp-file + rename, in the spirit of C-03).
  * Snapshot sequence and profile INTO each item at enqueue time
    (deep copy, never a reference — C-02).
  * Run a mini pre-flight (ping every role + RF-off verify) before each
    item; this is contractually non-configurable
    (policy.preflight_between_runs is ``const: true``).
  * Park the positioner between items if policy says so.
  * Halt or skip on failure per ``policy.on_failure``.

The executor surface is the PINNED v1.1 construction/lifecycle API
(contracts v1.1, ADR-001 / C-11; executor_events.md § Construction):
``RunEngine(instruments, sequence, bench_profile, *, runs_dir, ...)`` plus
``start/wait/isRunning``, ``pause/abort/resume`` and the
``run_id``/``run_dir``/``state`` attributes. ``ExecutorLike`` below mirrors
that contract. (The Phase-1 note flagging the assumed duck-typed ``run()``
API is resolved by ADR-001.) ``executor/`` is still only imported lazily,
so a UI process without it can edit — but not run — the queue.

The QueueRunner passes NO ``preflight_overrides`` in v1.1 (queue items
carry none; overrides are a direct-run / RunConfigDialog facility, C-14).

Instruments are reached ONLY via ``instruments.factory.create_instrument``
and the ABCs — no concrete driver names appear here.
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Protocol, runtime_checkable

from PyQt6.QtCore import QObject, pyqtSignal

from ui.schemas import validation_errors

ITEM_STATUSES = ("queued", "running", "paused", "done", "failed", "skipped")

#: executor states that end a run (executor_events.md)
_TERMINAL_STATES = {"completed", "safe_stopped", "failed"}


@runtime_checkable
class ExecutorLike(Protocol):
    """The pinned executor surface (contracts v1.1, ADR-001 / C-11).

    Mirrors executor_events.md § Construction: the engine is constructed
    with one (instruments, sequence, bench_profile) plus ``runs_dir``; it
    generates ``run_id`` at construction and creates ``runs_dir/<run_id>/``
    itself, exposing it as ``run_dir``. Callers never compose or reassign
    run directories.
    """

    event_emitted: Any            # Qt signal(dict), event.schema.json
    run_id: str                   # generated at construction
    run_dir: Path                 # runs_dir/<run_id>, created by the engine
    state: str                    # executor_events.md state machine
    pause_event: threading.Event
    abort_event: threading.Event
    resume_event: threading.Event

    def start(self) -> None:
        """Begin the worker thread (non-blocking)."""
        ...

    def wait(self, timeout_s: float | None = None) -> bool:
        """Block until the thread ends or a stable safe-hold (paused)."""
        ...

    def isRunning(self) -> bool:  # noqa: N802 (QThread spelling)
        ...

    def pause(self) -> None: ...

    def abort(self) -> None: ...

    def resume(self) -> None: ...


def _utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _default_instrument_factory(role: str, config: dict,
                                abort_event: threading.Event | None = None):
    # Imported lazily so a UI process without the instruments package can
    # still open the queue dock (it just cannot run anything).
    from instruments.factory import create_instrument
    return create_instrument(role, config, abort_event)


class QueueRunnerError(Exception):
    pass


class QueueRunner(QObject):
    """Queue persistence + sequential feeding of the single-run executor."""

    queue_changed = pyqtSignal()                  # any persisted change
    item_started = pyqtSignal(str, str)           # item_id, run_id
    item_finished = pyqtSignal(str, str)          # item_id, final status
    mini_preflight_result = pyqtSignal(str, list)  # item_id, [(check, ok, detail)]
    queue_message = pyqtSignal(str)               # operator-facing log line
    queue_finished = pyqtSignal()                 # no more runnable items
    queue_halted = pyqtSignal(str)                # halted by policy; reason

    def __init__(self,
                 queue: dict | Path | str,
                 executor_factory: Callable[..., ExecutorLike] | None = None,
                 instrument_factory: Callable[..., Any] | None = None,
                 parent: QObject | None = None,
                 *,
                 runs_dir: Path | None = None) -> None:
        """``queue`` is either the path to ``queue.json`` (persisted mode)
        or a queue document dict validating against queue.schema.json
        (document mode: statuses are written back into the caller's dict
        in place; nothing touches disk).

        ``runs_dir`` is the parent of per-run directories — the contract's
        ``runs/`` in the on-disk layout (README). It is handed to the
        engine as-is (C-11): the engine creates ``runs_dir/<run_id>/``
        itself and exposes it as ``engine.run_dir``. Required to run.

        ``executor_factory``, when given, must accept the pinned v1.1
        ``RunEngine`` signature (it defaults to the real
        ``executor.engine.RunEngine``, imported lazily).
        """
        super().__init__(parent)
        self._executor_factory = executor_factory
        self._instrument_factory = (instrument_factory
                                    or _default_instrument_factory)
        self._runs_dir = Path(runs_dir) if runs_dir is not None else None
        self._active = False
        self._current_item_id: str | None = None
        self._current_executor: ExecutorLike | None = None
        self._current_instruments: dict[str, Any] = {}
        if isinstance(queue, dict):
            errors = validation_errors(queue, "queue.schema.json")
            if errors:
                raise QueueRunnerError(
                    "queue document does not validate against "
                    f"queue.schema.json: {errors[0]}")
            self._path = None
            self._data = queue  # shared on purpose — mutated in place
        else:
            self._path = Path(queue)
            self._data = self._empty_queue()
            self.load()

    # ------------------------------------------------------------------
    # Persistence (queue.schema.json; atomic write)
    # ------------------------------------------------------------------

    @staticmethod
    def _empty_queue() -> dict:
        return {
            "schema_version": 1,
            "policy": {
                "on_failure": "halt",
                "park_between_runs": False,
                "park_position_deg": 0.0,
                "preflight_between_runs": True,
            },
            "items": [],
        }

    def load(self) -> None:
        if self._path is None:  # document mode — nothing to reload
            self.queue_changed.emit()
            return
        if self._path.exists():
            data = json.loads(self._path.read_text())
            errors = validation_errors(data, "queue.schema.json")
            if errors:
                raise QueueRunnerError(
                    f"{self._path} does not validate against "
                    f"queue.schema.json: {errors[0]}")
            self._data = data
        else:
            self._data = self._empty_queue()
        self.queue_changed.emit()

    def save(self) -> None:
        errors = validation_errors(self._data, "queue.schema.json")
        if errors:
            raise QueueRunnerError(
                "refusing to persist a queue.json that violates "
                f"queue.schema.json: {errors[0]}")
        if self._path is None:  # document mode — the dict IS the store
            self.queue_changed.emit()
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(self._path.parent),
                                   prefix=".queue-", suffix=".json")
        try:
            with os.fdopen(fd, "w") as fh:
                json.dump(self._data, fh, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self._path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        self.queue_changed.emit()

    # ------------------------------------------------------------------
    # Inspection
    # ------------------------------------------------------------------

    @property
    def path(self) -> Path | None:
        return self._path

    @property
    def policy(self) -> dict:
        return copy.deepcopy(self._data["policy"])

    def items(self) -> list[dict]:
        return copy.deepcopy(self._data["items"])

    def item(self, item_id: str) -> dict:
        return copy.deepcopy(self._find(item_id))

    def is_active(self) -> bool:
        return self._active

    def current_item_id(self) -> str | None:
        return self._current_item_id

    def current_executor(self) -> ExecutorLike | None:
        return self._current_executor

    def _find(self, item_id: str) -> dict:
        for it in self._data["items"]:
            if it["item_id"] == item_id:
                return it
        raise KeyError(f"no queue item {item_id!r}")

    # ------------------------------------------------------------------
    # Editing
    # ------------------------------------------------------------------

    def enqueue(self, label: str, sequence: dict, bench_profile: dict,
                operator_note: str = "") -> str:
        """Append an item. The sequence and profile are SNAPSHOTTED
        (deep-copied) right now — later edits to the source objects or
        files do not affect this item (C-02)."""
        seq_snapshot = copy.deepcopy(sequence)
        prof_snapshot = copy.deepcopy(bench_profile)
        for instance, schema in ((seq_snapshot, "sequence.schema.json"),
                                 (prof_snapshot, "bench_profile.schema.json")):
            errors = validation_errors(instance, schema)
            if errors:
                raise QueueRunnerError(
                    f"cannot enqueue: snapshot violates {schema}: {errors[0]}")
        item = {
            "item_id": f"qi_{uuid.uuid4().hex[:8]}",
            "label": label or seq_snapshot.get("name", "run"),
            "status": "queued",
            "sequence": seq_snapshot,
            "bench_profile": prof_snapshot,
            "run_id": None,
            "enqueued_at": _utcnow(),
        }
        if operator_note:
            item["operator_note"] = operator_note
        self._data["items"].append(item)
        self.save()
        return item["item_id"]

    def remove(self, item_id: str) -> None:
        it = self._find(item_id)
        if it["status"] == "running":
            raise QueueRunnerError("cannot remove a running item")
        self._data["items"].remove(it)
        self.save()

    def move(self, item_id: str, new_index: int) -> None:
        it = self._find(item_id)
        self._data["items"].remove(it)
        self._data["items"].insert(
            max(0, min(new_index, len(self._data["items"]))), it)
        self.save()

    def reorder(self, item_ids: list[str]) -> None:
        """Reorder to match ``item_ids`` (must be a permutation)."""
        if sorted(item_ids) != sorted(i["item_id"]
                                      for i in self._data["items"]):
            raise QueueRunnerError("reorder list is not a permutation")
        by_id = {i["item_id"]: i for i in self._data["items"]}
        self._data["items"] = [by_id[i] for i in item_ids]
        self.save()

    def set_policy(self, on_failure: str | None = None,
                   park_between_runs: bool | None = None,
                   park_position_deg: float | None = None) -> None:
        pol = self._data["policy"]
        if on_failure is not None:
            if on_failure not in ("halt", "skip"):
                raise QueueRunnerError(f"bad on_failure {on_failure!r}")
            pol["on_failure"] = on_failure
        if park_between_runs is not None:
            pol["park_between_runs"] = bool(park_between_runs)
        if park_position_deg is not None:
            pol["park_position_deg"] = float(park_position_deg)
        # preflight_between_runs is const true — never written
        pol["preflight_between_runs"] = True
        self.save()

    def _set_status(self, item_id: str, status: str,
                    run_id: str | None = None) -> None:
        it = self._find(item_id)
        it["status"] = status
        if run_id is not None:
            it["run_id"] = run_id
        self.save()

    # ------------------------------------------------------------------
    # Running
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Begin working the queue (one item at a time)."""
        if self._runs_dir is None:
            raise QueueRunnerError(
                "running the queue requires runs_dir (each run lands in "
                "runs_dir/<run_id>/, created by the engine — C-11)")
        if self._active:
            return
        self._active = True
        self.queue_message.emit("queue started")
        self._advance()

    def stop(self) -> None:
        """Stop AFTER the current item (does not abort the running item)."""
        self._active = False
        self.queue_message.emit(
            "queue will stop after the current item")

    def _next_queued(self) -> dict | None:
        for it in self._data["items"]:
            if it["status"] == "queued":
                return it
        return None

    # ------------------------------------------------------------------
    # Synchronous driving (headless / harness use — no Qt event loop)
    # ------------------------------------------------------------------

    def run_all(self) -> None:
        """Run queued items in order until the queue is empty or
        ``policy.on_failure == "halt"`` stops it. Blocking.

        Each run lands in ``runs_dir/<run_id>/`` (contract on-disk
        layout); the final outcome is read from ``run.json`` at rest —
        the contract-sanctioned executor output (no internals inspected).
        """
        if self._runs_dir is None:
            raise QueueRunnerError("run_all() requires runs_dir")
        while True:
            item = self._next_queued()
            if item is None:
                self.queue_finished.emit()
                return
            if not self._run_item_blocking(item):
                return  # halted by policy

    def _run_item_blocking(self, item: dict) -> bool:
        """Run one item to a terminal state; False means halt the queue."""
        item_id = item["item_id"]
        profile = copy.deepcopy(item["bench_profile"])

        ok, results = self.run_mini_preflight(profile)
        self.mini_preflight_result.emit(item_id, results)
        if not ok:
            detail = "; ".join(d for _c, passed, d in results if not passed)
            return self._apply_failure_policy(
                item_id, f"mini pre-flight failed ({detail})")

        instruments: dict[str, Any] = {}
        try:
            for role, config in profile.get("instruments", {}).items():
                instruments[role] = self._instrument_factory(role, config)
            engine = self._make_engine(
                instruments, copy.deepcopy(item["sequence"]), profile,
                item_id, item.get("operator_note", ""))
            self._set_status(item_id, "running", run_id=engine.run_id)
            self.item_started.emit(item_id, engine.run_id)
            engine.start()
            engine.wait()
            run_record = json.loads(
                (engine.run_dir / "run.json").read_text())
            status = run_record["status"]
        except Exception as exc:  # noqa: BLE001 — surface, then policy
            return self._apply_failure_policy(
                item_id, f"executor error: {type(exc).__name__}: {exc}")
        finally:
            self._disconnect_instruments(instruments)

        if status == "completed":
            self._set_status(item_id, "done")
            self.item_finished.emit(item_id, "done")
            self._park_if_policy(item["bench_profile"])
            return True
        return self._apply_failure_policy(
            item_id, f"run ended in state {status!r}")

    def _make_engine(self, instruments: dict, sequence: dict,
                     profile: dict, item_id: str, note: str) -> ExecutorLike:
        """Build the single-run engine via the pinned v1.1 constructor
        (C-08: the queue feeds it one item at a time; C-11: the engine
        creates ``runs_dir/<run_id>/`` itself and exposes it as
        ``engine.run_dir``). No ``preflight_overrides`` — the QueueRunner
        passes none in v1.1 (C-14)."""
        if self._executor_factory is not None:
            make = self._executor_factory
        else:
            from executor.engine import RunEngine  # lazy — UI opens without it
            make = RunEngine

        return make(instruments, sequence, profile,
                    runs_dir=self._runs_dir,
                    queue_item_id=item_id, operator_note=note)

    def _apply_failure_policy(self, item_id: str, reason: str) -> bool:
        """Mark the item per policy.on_failure; True = queue continues."""
        self.queue_message.emit(f"item {item_id} failed: {reason}")
        if self._data["policy"]["on_failure"] == "skip":
            self._set_status(item_id, "skipped"
                             if "pre-flight" in reason else "failed")
            self.item_finished.emit(item_id, self._find(item_id)["status"])
            return True
        self._set_status(item_id, "failed")
        self.item_finished.emit(item_id, "failed")
        self.queue_halted.emit(reason)
        return False

    def _advance(self) -> None:
        if not self._active:
            return
        item = self._next_queued()
        if item is None:
            self._active = False
            self.queue_message.emit("queue empty — finished")
            self.queue_finished.emit()
            return
        item_id = item["item_id"]
        profile = copy.deepcopy(item["bench_profile"])

        ok, results = self.run_mini_preflight(profile)
        self.mini_preflight_result.emit(item_id, results)
        if not ok:
            detail = "; ".join(f"{c}: {d}" for c, passed, d in results
                               if not passed)
            self._on_item_failed(item_id,
                                 f"mini pre-flight failed ({detail})")
            return

        instruments: dict[str, Any] = {}
        try:
            for role, config in profile.get("instruments", {}).items():
                instruments[role] = self._instrument_factory(role, config)
            executor = self._make_engine(
                instruments, copy.deepcopy(item["sequence"]), profile,
                item_id, item.get("operator_note", ""))
        except Exception as exc:  # noqa: BLE001 — surface, then policy
            self._disconnect_instruments(instruments)
            self._on_item_failed(item_id, f"executor refused run: {exc}")
            return
        self._current_executor = executor
        self._current_instruments = instruments
        self._current_item_id = item_id
        executor.event_emitted.connect(self._on_executor_event)
        self._set_status(item_id, "running", run_id=executor.run_id)
        try:
            executor.start()
        except Exception as exc:  # noqa: BLE001 — surface, then policy
            self._detach_executor()
            self._on_item_failed(item_id, f"executor refused run: {exc}")
            return
        self.item_started.emit(item_id, executor.run_id)

    # ---- executor event watching (sole input: event_emitted dicts) -------

    def _on_executor_event(self, event: dict) -> None:
        if event.get("type") != "state_changed":
            return
        to_state = event.get("payload", {}).get("to")
        item_id = self._current_item_id
        if item_id is None:
            return
        if to_state == "paused":
            self._set_status(item_id, "paused")
            return
        if to_state == "running":
            it = self._find(item_id)
            if it["status"] == "paused":  # resumed
                self._set_status(item_id, "running")
            return
        if to_state not in _TERMINAL_STATES:
            return

        self._detach_executor()
        self._current_item_id = None
        if to_state == "completed":
            self._set_status(item_id, "done")
            self.item_finished.emit(item_id, "done")
            self._park_if_policy(self._find(item_id)["bench_profile"])
            self._advance()
        else:  # safe_stopped or failed
            self._on_item_failed(
                item_id, f"run ended in state {to_state!r}")

    @staticmethod
    def _disconnect_instruments(instruments: dict[str, Any]) -> None:
        for instr in instruments.values():
            try:
                instr.disconnect()  # MUST NOT raise per contract
            except Exception:  # noqa: BLE001
                pass

    def _detach_executor(self) -> None:
        if self._current_executor is not None:
            try:
                self._current_executor.event_emitted.disconnect(
                    self._on_executor_event)
            except (TypeError, RuntimeError):
                pass
        self._current_executor = None
        self._disconnect_instruments(self._current_instruments)
        self._current_instruments = {}

    def _on_item_failed(self, item_id: str, reason: str) -> None:
        policy = self._data["policy"]["on_failure"]
        self._current_item_id = None
        self.queue_message.emit(f"item {item_id} failed: {reason}")
        if policy == "skip":
            self._set_status(item_id, "skipped"
                             if "pre-flight" in reason else "failed")
            self.item_finished.emit(item_id, self._find(item_id)["status"])
            self._advance()
        else:  # halt (default): stop the queue in a safe state
            self._set_status(item_id, "failed")
            self.item_finished.emit(item_id, "failed")
            self._active = False
            self._current_item_id = None
            self.queue_halted.emit(reason)

    # ------------------------------------------------------------------
    # Mini pre-flight: ping every role + RF-off verify (contractual,
    # policy.preflight_between_runs is const true)
    # ------------------------------------------------------------------

    def run_mini_preflight(self, bench_profile: dict
                           ) -> tuple[bool, list[tuple[str, bool, str]]]:
        """Returns (all_ok, [(check_id, passed, detail), ...]).

        Instruments are reached only via the factory + ABCs. The
        signal_source RF-off verify uses ``disable_rf()`` which verifies
        by read-back and raises VerificationError (C-04).
        """
        results: list[tuple[str, bool, str]] = []
        instruments = bench_profile.get("instruments", {})
        for role, config in instruments.items():
            instr = None
            try:
                instr = self._instrument_factory(role, config)
                instr.connect()
                alive = instr.ping()
                results.append((f"ping.{role}", bool(alive),
                                "" if alive else "ping returned False"))
                if role == "signal_source" and alive:
                    try:
                        instr.disable_rf()  # verifies read-back (C-04)
                        rf_on = instr.get_rf_state()
                        results.append(
                            ("rf.off_at_start", not rf_on,
                             "" if not rf_on else
                             "RF read-back reports ON"))
                    except Exception as exc:  # VerificationError et al.
                        results.append(
                            ("rf.off_at_start", False,
                             f"{type(exc).__name__}: {exc} "
                             f"(treat as STILL RADIATING)"))
            except Exception as exc:  # noqa: BLE001
                results.append((f"ping.{role}", False,
                                f"{type(exc).__name__}: {exc}"))
            finally:
                if instr is not None:
                    instr.disconnect()  # MUST NOT raise per contract
        return all(ok for _c, ok, _d in results), results

    # ------------------------------------------------------------------
    # Park between runs
    # ------------------------------------------------------------------

    def _park_if_policy(self, bench_profile: dict) -> None:
        pol = self._data["policy"]
        if not pol.get("park_between_runs"):
            return
        config = bench_profile.get("instruments", {}).get("positioner")
        if not config:
            self.queue_message.emit("park skipped: no positioner in profile")
            return
        park_deg = float(pol.get("park_position_deg", 0.0))
        axis_map = config.get("axis_map") or {}
        # Park the "az" axis when defined, else the first mapped axis.
        logical = "az" if "az" in axis_map else next(iter(axis_map), None)
        if logical is None:
            self.queue_message.emit("park skipped: empty axis_map")
            return
        slot = int(axis_map[logical])
        instr = None
        try:
            instr = self._instrument_factory("positioner", config)
            instr.connect()
            instr.enable_axis(slot)
            # Keep-alive is serviced inside the driver's blocking move
            # (C-06) — nothing for us to manage here.
            instr.move_absolute(slot, park_deg, wait=True)
            self.queue_message.emit(
                f"parked {logical} at {park_deg:g} deg")
        except Exception as exc:  # noqa: BLE001 — park failure never halts
            self.queue_message.emit(
                f"park failed ({type(exc).__name__}: {exc}) — continuing")
        finally:
            if instr is not None:
                instr.disconnect()
