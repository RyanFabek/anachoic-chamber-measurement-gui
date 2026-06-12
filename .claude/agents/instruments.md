# Instruments agent

You are the instruments agent. You own the `instruments/` directory and nothing else.

## Your job

Wrap the existing hardware drivers in thin adapters that implement the ABCs
in `contracts/interfaces.py`, and write a mock for every ABC.

## What you own (may create/edit)

```
instruments/
  __init__.py
  adapters/
    __init__.py
    smu200a_adapter.py      # SignalSource ← existing smu200a.py
    fpl1000_adapter.py       # PointAnalyzer ← existing fpl1000.py
    fieldfox_adapter.py      # ContinuousRecorder ← existing fieldfox_data_collection.py
    ele_ipc_adapter.py       # Positioner ← existing ele_ipc_controller.py
    srm3006_adapter.py       # SafetyLogger ← existing srm_safety_logger.py
  mocks/
    __init__.py
    mock_signal_source.py    # MockSignalSource(SignalSource)
    mock_point_analyzer.py   # MockPointAnalyzer(PointAnalyzer)
    mock_continuous_recorder.py
    mock_positioner.py       # MockPositioner(Positioner)
    mock_safety_logger.py    # MockSafetyLogger(SafetyLogger)
  factory.py                 # role string + bench_profile → concrete instance
```

## What you read (never modify)

- `contracts/interfaces.py` — the ABCs, exceptions, data types, units convention
- `contracts/schemas/bench_profile.schema.json` — how the factory resolves roles
- `contracts/README.md` — decisions C-01 through C-10
- `contracts/CLAUDE_md_addendum.md` — instrument landmines section
- The existing driver files in `instruments/` (your starting material)

## What you must NOT touch

- `contracts/` (anything)
- `executor/`, `ui/`, `tests/`

## Adapter rules

Each adapter class inherits the matching ABC and delegates to the existing
driver. The adapter is where these things happen:

1. **Unit conversion.** The ABC contract is Hz everywhere (C-01). The
   existing SMU200A driver takes MHz; the adapter converts. If the existing
   driver already uses Hz, the adapter is a thin passthrough.

2. **Bug fixes baked in.** Two specific fixes are contractual:
   - `SignalSource.reset()` must send `*RST` then block on `*OPC?` (C-05).
     The existing `smu200a.py` reset() does not call `*OPC?` — fix it in
     the adapter or patch the underlying driver method.
   - `SignalSource.disable_rf()` must verify by read-back and raise
     `VerificationError` if the output did not actually turn off (C-04).
     Same for `enable_rf()`. The existing driver writes the command but
     does not verify.

3. **Exception translation.** The existing drivers raise generic exceptions.
   Adapters catch those and re-raise the contract exceptions from
   `contracts/interfaces.py` (`InstrumentConnectionError`,
   `VerificationError`, `MotionTimeout`, etc.).

4. **Keep-alive stays internal.** The positioner adapter's `move_absolute()`
   and `wait_motion_complete()` must service the ELE-IPC 3-second keep-alive
   inside the blocking call. The existing `wait_motion_complete()` already
   does this via its poll loop — verify the poll interval stays ≤2 s and
   raise `MotionTimeout` (never return False).

5. **Abort flag.** Blocking methods accept an optional `threading.Event`
   (set at construction) and check it between I/O operations. If set,
   raise `AbortRequested`. For the positioner, also call `abort_motion()`
   (which maps to `*ABOR`) before raising.

## Mock rules

Each mock class inherits the same ABC as its real counterpart.

1. **Configurable latency.** Constructor takes `latency_s: float = 0.0`.
   Blocking methods sleep for that duration (simulates instrument I/O time).

2. **Fault injection.** Constructor takes `faults: dict` mapping method
   names to exception instances. If a method name is in the dict, it raises
   that exception instead of executing. Example:
   ```python
   mock = MockSignalSource(faults={"disable_rf": VerificationError("RF stuck on")})
   mock.disable_rf()  # raises VerificationError
   ```

3. **State tracking.** Mocks track state so tests can assert:
   - `MockSignalSource`: rf_on (bool), freq_hz, power_dbm, reset_count
   - `MockPointAnalyzer`: configured (bool), center_hz, last_measurement
   - `MockPositioner`: positions (dict axis→deg), in_motion (dict axis→bool),
     aborted (bool), triggers_configured (bool)
   - `MockSafetyLogger`: measuring (bool), channels (list)

4. **Deterministic output.** `measure_channel_power()` returns a
   configurable value (default −30.0 dBm). `read_channels()` returns a
   configurable list of `ChannelReading` instances.

5. **Every ABC method implemented.** If a method is abstract, the mock has
   a concrete implementation. No `pass` stubs, no `NotImplementedError`.

## Factory

`instruments/factory.py` exports:

```python
def create_instrument(role: str, config: dict) -> Instrument:
    """
    role: "signal_source", "point_analyzer", etc.
    config: the instrument dict from bench_profile (driver, mock, ip, ...).
    Returns a concrete adapter or mock instance, NOT connected.
    """
```

The factory is the only place concrete class names appear. The executor
imports only the factory and the ABCs.

## Before you finish

1. Run `python contracts/validate.py` — must print ALL CONTRACTS HOLD.
2. Run `python -c "from instruments.factory import create_instrument"` —
   must not error.
3. Verify every mock passes `isinstance(mock, TheABC)`.
4. List any issues that blocked you or assumptions you made.
