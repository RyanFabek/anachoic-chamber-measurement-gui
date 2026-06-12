"""
factory.py — role string + bench_profile instrument dict -> concrete
instance.

This module is the ONLY place concrete driver/adapter/mock class names
appear. The executor imports this factory and the ABCs from
contracts/interfaces.py — never a concrete driver (cross-cutting rule).

Resolution rules (contracts/schemas/bench_profile.schema.json):
  * `mock: true`  -> the role's Mock class; address fields are ignored.
  * `mock: false` -> the adapter matching `driver`; address fields apply.
  * `options`     -> driver-specific extras (e.g. fieldfox
                     post_save_sleep_s / device_dir; mocks accept
                     `latency_s`).
  * First-class limit fields (C-13: `axis_limits_deg`,
    `max_slew_deg_per_s`, `ambient_limit_v_per_m`) are consumed by the
    executor's pre-flight, not by this layer — the factory ignores them
    (and any other unknown profile key) silently.

Adapter modules (and through them pyvisa / pandas / pyserial) are imported
lazily, only when a real driver is requested — mock-only benches need no
hardware libraries installed.

The returned instance is NOT connected; the caller owns the lifecycle.
"""

from __future__ import annotations

import threading

from contracts.interfaces import Instrument

#: every driver key the bench_profile schema allows (its `driver` enum).
#: Anything outside this set is rejected even for mocks — a typo'd driver
#: string must never silently resolve.
_KNOWN_DRIVERS: frozenset[str] = frozenset({
    "smu200a", "e8257d", "fpl1000", "fieldfox", "ele_ipc", "srm3006", "pnax",
})

#: role -> driver keys this layer implements in v1. Schema-valid drivers
#: missing here (e8257d, pnax) fail with a clear pre-flight-able error.
_SUPPORTED_DRIVERS: dict[str, tuple[str, ...]] = {
    "signal_source": ("smu200a",),
    "point_analyzer": ("fpl1000",),
    "continuous_recorder": ("fieldfox",),
    "positioner": ("ele_ipc",),
    "safety_logger": ("srm3006",),
}

# Default ports per driver (match the legacy driver defaults).
_DEFAULT_PORTS = {"smu200a": 5025, "fpl1000": 5025, "ele_ipc": 850}
_DEFAULT_TIMEOUTS_S = {"smu200a": 10.0, "fpl1000": 10.0, "fieldfox": 10.0,
                       "ele_ipc": 5.0, "srm3006": 3.0}


def _require(config: dict, key: str, role: str) -> object:
    value = config.get(key)
    if value in (None, ""):
        raise ValueError(
            f"bench profile entry for role {role!r} is missing "
            f"required field {key!r}")
    return value


def _create_mock(role: str, options: dict,
                 abort_event: threading.Event | None) -> Instrument:
    from instruments import mocks

    classes = {
        "signal_source": mocks.MockSignalSource,
        "point_analyzer": mocks.MockPointAnalyzer,
        "continuous_recorder": mocks.MockContinuousRecorder,
        "positioner": mocks.MockPositioner,
        "safety_logger": mocks.MockSafetyLogger,
    }
    return classes[role](latency_s=float(options.get("latency_s", 0.0)),
                         abort_event=abort_event)


def _create_real(role: str, driver: str, config: dict,
                 abort_event: threading.Event | None) -> Instrument:
    options = dict(config.get("options") or {})
    timeout_s = float(config.get("timeout_s", _DEFAULT_TIMEOUTS_S[driver]))

    if driver == "smu200a":
        from instruments.adapters.smu200a_adapter import SMU200AAdapter
        return SMU200AAdapter(ip=str(_require(config, "ip", role)),
                              port=int(config.get("port",
                                                  _DEFAULT_PORTS[driver])),
                              timeout_s=timeout_s,
                              abort_event=abort_event,
                              options=options)

    if driver == "fpl1000":
        from instruments.adapters.fpl1000_adapter import FPL1000Adapter
        return FPL1000Adapter(ip=str(_require(config, "ip", role)),
                              port=int(config.get("port",
                                                  _DEFAULT_PORTS[driver])),
                              timeout_s=timeout_s,
                              abort_event=abort_event,
                              options=options)

    if driver == "fieldfox":
        from instruments.adapters.fieldfox_adapter import FieldFoxAdapter
        return FieldFoxAdapter(ip=str(_require(config, "ip", role)),
                               timeout_s=timeout_s,
                               abort_event=abort_event,
                               options=options)

    if driver == "ele_ipc":
        from instruments.adapters.ele_ipc_adapter import ELEIPCAdapter
        return ELEIPCAdapter(ip=str(_require(config, "ip", role)),
                             port=int(config.get("port",
                                                 _DEFAULT_PORTS[driver])),
                             timeout_s=timeout_s,
                             abort_event=abort_event,
                             options=options)

    if driver == "srm3006":
        from instruments.adapters.srm3006_adapter import SRM3006Adapter
        return SRM3006Adapter(
            serial_port=str(_require(config, "serial_port", role)),
            timeout_s=timeout_s,
            abort_event=abort_event,
            options=options)

    raise AssertionError(f"unhandled driver {driver!r}")  # pragma: no cover


def create_instrument(role: str, config: dict,
                      abort_event: threading.Event | None = None
                      ) -> Instrument:
    """
    role: "signal_source", "point_analyzer", "continuous_recorder",
          "positioner", or "safety_logger".
    config: the instrument dict from bench_profile (driver, mock, ip, ...).
    abort_event: optional executor abort flag, handed to the instance at
          construction; blocking methods poll it and raise AbortRequested.
    Returns a concrete adapter or mock instance, NOT connected.
    """
    if role not in _SUPPORTED_DRIVERS:
        raise ValueError(
            f"unknown instrument role {role!r}; expected one of "
            f"{sorted(_SUPPORTED_DRIVERS)}")

    driver = config.get("driver")
    if driver is not None and driver not in _KNOWN_DRIVERS:
        raise ValueError(
            f"unknown driver {driver!r} for role {role!r}; expected one of "
            f"{sorted(_KNOWN_DRIVERS)}")

    if config.get("mock", False):
        return _create_mock(role, dict(config.get("options") or {}),
                            abort_event)

    if driver not in _SUPPORTED_DRIVERS[role]:
        raise ValueError(
            f"driver {driver!r} is not implemented for role {role!r} in v1 "
            f"(supported: {list(_SUPPORTED_DRIVERS[role])}; "
            f"set \"mock\": true to use the mock instead)")

    return _create_real(role, driver, config, abort_event)
