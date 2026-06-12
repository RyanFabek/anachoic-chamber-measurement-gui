"""
FieldFoxAdapter — ContinuousRecorder adapter over the legacy
fieldfox_data_collection.py driver.

C-10: the FieldFox has no *OPC on :MMEMory:STORe:DLOG. The fixed post-save
settle delay lives INSIDE this driver layer and is configured via the bench
profile `options` (key: "post_save_sleep_s"). It must never be re-created
anywhere else. The legacy driver reads the delay from the module-level
POST_SAVE_SLEEP_S constant; this adapter pins that constant to the
profile-configured value immediately before every stop/save call (the
delay is consumed inside the legacy blocking methods).

Also owns exception translation and abort-flag checks. Note that the
stop/save paths deliberately do NOT poll the abort flag mid-delay: once
:MMEMory:STORe:DLOG has been issued, interrupting the settle window risks
a truncated file on the instrument; abort responsiveness for the recorder
is bounded by run-level design, not by this driver.
"""

from __future__ import annotations

import logging
import threading

from contracts.interfaces import ContinuousRecorder, InstrumentError

from .. import fieldfox_data_collection as _ff
from ..fieldfox_data_collection import FieldFoxChannelScanner
from ._common import check_abort, translate_io_errors

log = logging.getLogger(__name__)

_MAX_ERROR_DRAIN = 50


class FieldFoxAdapter(ContinuousRecorder):
    """Keysight FieldFox channel scanner behind the ContinuousRecorder ABC."""

    name = "FieldFox"

    def __init__(self, ip: str, timeout_s: float = 10.0,
                 abort_event: threading.Event | None = None,
                 options: dict | None = None):
        opts = dict(options or {})
        self.abort_event = abort_event
        self.options = opts
        self._connected = False

        # C-10: post-save settle delay, bench-profile-configurable.
        self.post_save_sleep_s = float(
            opts.get("post_save_sleep_s", _ff.POST_SAVE_SLEEP_S))

        driver_kwargs: dict = {}
        device_dir = opts.get("device_dir")
        if device_dir:
            dd = str(device_dir).strip()
            if not dd.startswith('"'):
                dd = f'"{dd}"'
            driver_kwargs["device_dir"] = dd
        if "target_file" in opts:
            tf = str(opts["target_file"]).strip()
            if not tf.startswith('"'):
                tf = f'"{tf}"'
            driver_kwargs["target_file"] = tf

        self._driver = FieldFoxChannelScanner(
            ip_addr=ip, timeout_ms=int(timeout_s * 1000), **driver_kwargs)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _pin_post_save_delay(self) -> None:
        """Apply the profile-configured settle delay to the legacy driver.

        The legacy stop/save methods sleep on the module-level constant;
        pinning it here keeps the delay inside the driver layer (C-10)
        while making it bench-profile-configurable.
        """
        _ff.POST_SAVE_SLEEP_S = self.post_save_sleep_s

    # ------------------------------------------------------------------
    # Instrument lifecycle
    # ------------------------------------------------------------------

    def connect(self) -> None:
        if self._connected:
            return
        with translate_io_errors(self.name, "connect"):
            self._driver.connect()
        self._connected = True

    def disconnect(self) -> None:
        try:
            self._driver.disconnect()
        except Exception:  # noqa: BLE001 — disconnect MUST NOT raise
            log.warning("[%s] disconnect raised; swallowed per contract",
                        self.name, exc_info=True)
        finally:
            self._connected = False

    def is_connected(self) -> bool:
        return self._connected

    def ping(self) -> bool:
        if not self._connected or self._driver._inst is None:
            return False
        try:
            return bool(self._driver._inst.query("*IDN?").strip())
        except Exception:  # noqa: BLE001 — ping returns False, never raises
            return False

    def get_errors(self) -> list[str]:
        errors: list[str] = []
        with translate_io_errors(self.name, "get_errors"):
            for _ in range(_MAX_ERROR_DRAIN):
                resp = self._driver._inst.query(":SYST:ERR?").strip()
                if resp.startswith(("0", "+0")):  # "0,No error"
                    break
                errors.append(resp)
        return errors

    # ------------------------------------------------------------------
    # ContinuousRecorder
    # ------------------------------------------------------------------

    def start_recording(self) -> None:
        check_abort(self.abort_event, self.name)
        try:
            self._driver.start_continuous_recording()
        except RuntimeError as exc:
            # "recording is already in progress" — a state error, not a
            # connection failure.
            raise InstrumentError(f"[{self.name}] {exc}") from exc
        except InstrumentError:
            raise
        except Exception as exc:  # noqa: BLE001
            with translate_io_errors(self.name, "start_recording"):
                raise exc

    def stop_and_fetch(self) -> str:
        self._pin_post_save_delay()
        try:
            return self._driver.stop_recording_and_fetch()
        except RuntimeError as exc:
            # No prior start, or the save produced no file — state errors.
            raise InstrumentError(f"[{self.name}] {exc}") from exc
        except InstrumentError:
            raise
        except Exception as exc:  # noqa: BLE001
            with translate_io_errors(self.name, "stop_and_fetch"):
                raise exc

    def stop_and_save(self, filename: str) -> str:
        self._pin_post_save_delay()
        try:
            return self._driver.stop_recording_to_device(filename)
        except (RuntimeError, ValueError) as exc:
            # No prior start / bad filename — state/usage errors.
            raise InstrumentError(f"[{self.name}] {exc}") from exc
        except InstrumentError:
            raise
        except Exception as exc:  # noqa: BLE001
            with translate_io_errors(self.name, "stop_and_save"):
                raise exc

    def is_recording(self) -> bool:
        return bool(self._driver._recording)
