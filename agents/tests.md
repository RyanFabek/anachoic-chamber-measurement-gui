# Tests agent

You are the tests agent. You own the `tests/` directory and nothing else.

## Your job

Build the pytest suite that validates the instruments layer (adapters +
mocks), the executor state machine, and the contract schemas. Everything
runs against mocks — no hardware, no network, no serial ports. This suite
is the safety net that catches contract violations before they reach the
chamber.

## What you own (may create/edit)

```
tests/
  __init__.py
  conftest.py                       # shared fixtures (mock instruments, sample sequences, etc.)
  unit/
    __init__.py
    test_mock_conformance.py        # every mock isinstance(ABC)
    test_signal_source.py           # MockSignalSource behavior + fault injection
    test_point_analyzer.py          # MockPointAnalyzer behavior + fault injection
    test_continuous_recorder.py     # MockContinuousRecorder behavior
    test_positioner.py              # MockPositioner behavior, keep-alive, abort
    test_safety_logger.py           # MockSafetyLogger behavior
    test_factory.py                 # factory returns correct types for mock=True
    test_executor_states.py         # state machine transitions
    test_executor_pause.py          # pause → safe hold → resume → retake
    test_executor_abort.py          # abort → safe_stopped within 2 s budget
    test_executor_preflight.py      # each pre-flight check pass/fail
    test_executor_blocks.py         # each block type executes correctly
    test_executor_persistence.py    # run.json atomic writes, events.jsonl append
    test_schema_validation.py       # contracts/validate.py passes, example instances valid
  integration/
    __init__.py
    test_full_run.py                # end-to-end: load sequence → preflight → run → complete
    test_pause_resume_cycle.py      # run → pause mid-sweep → resume → complete
    test_abort_mid_run.py           # run → abort → safe_stopped, verify RF off + data integrity
    test_queue_runner.py            # queue of 3 items, second fails, policy=halt
```

## What you read (never modify)

- `contracts/` — all schemas, interfaces.py, executor_events.md, README.md
- `instruments/` — mocks and factory (you instantiate mocks via the factory
  or directly; you never instantiate real drivers)
- `executor/` — RunEngine and supporting modules
- `ui/queue_runner.py` — for integration tests of queue behavior (optional;
  skip if the UI agent hasn't delivered yet)

## What you must NOT touch

- `contracts/` (anything)
- `instruments/` (anything — if a mock is broken, report it; don't fix it)
- `executor/` (anything — if the state machine is broken, report it)
- `ui/` (anything except reading queue_runner.py for integration tests)

## Coverage targets

- **Mocks:** 100% line coverage on every mock class. Every method exercised,
  every fault injection path triggered.
- **Executor:** 80% line coverage on `executor/`. Every state transition
  exercised. Every block type exercised with at least one test.
- **Integration:** every terminal state reachable (completed, safe_stopped,
  failed).

## Fixture design

`conftest.py` provides:

```python
@pytest.fixture
def mock_instruments():
    """Dict of {role: mock_instance} matching a typical bench profile."""
    return {
        "signal_source": MockSignalSource(),
        "point_analyzer": MockPointAnalyzer(),
        "positioner": MockPositioner(axis_map={"az": 1, "el": 2}),
        "safety_logger": MockSafetyLogger(),
    }

@pytest.fixture
def sample_sequence():
    """The az_cut example sequence from contracts/examples/."""
    return json.load(open("contracts/examples/sequence.az_cut.json"))

@pytest.fixture
def sample_profile():
    """The chamber_a example profile from contracts/examples/, all mocks."""
    profile = json.load(open("contracts/examples/bench_profile.chamber_a.json"))
    # Force all instruments to mock mode for tests
    for role_cfg in profile["instruments"].values():
        role_cfg["mock"] = True
    return profile
```

## Key test scenarios

### Mock conformance (test_mock_conformance.py)

For every ABC in `contracts/interfaces.py`, verify that the corresponding
mock:
- Is an `isinstance` of the ABC
- Has no abstract methods remaining (instantiation succeeds)
- Implements `name`, `connect`, `disconnect`, `is_connected`, `ping`, `get_errors`

### RF verification (test_signal_source.py)

```python
def test_disable_rf_raises_on_stuck():
    mock = MockSignalSource(faults={"disable_rf": VerificationError("RF stuck")})
    mock.connect()
    mock.enable_rf()
    with pytest.raises(VerificationError):
        mock.disable_rf()

def test_reset_blocks_until_complete():
    mock = MockSignalSource(latency_s=0.1)
    mock.connect()
    t0 = time.time()
    mock.reset()
    assert time.time() - t0 >= 0.1  # blocked, not fire-and-forget
```

### Pause cycle (test_executor_pause.py)

```python
def test_pause_produces_valid_cursor(mock_instruments, sample_sequence, tmp_path):
    engine = RunEngine(mock_instruments, sample_sequence, run_dir=tmp_path)
    engine.start()
    time.sleep(0.5)  # let it get a few points in
    engine.pause_event.set()
    engine.wait()  # blocks until paused

    run = json.load(open(tmp_path / "run.json"))
    assert run["status"] == "paused"
    assert run["resume_cursor"] is not None
    assert run["resume_cursor"]["discarded_point"] is True

    # RF must be off
    assert run["resume_cursor"]["rf_state_on_pause"]["signal_source"] == "off_verified"

    # data.csv must NOT contain the discarded point
    rows = open(tmp_path / "data.csv").readlines()
    data_count = len(rows) - 1  # minus header
    assert data_count == run["data_manifest"]["row_count"]
```

### Abort timing (test_executor_abort.py)

```python
def test_abort_within_budget(mock_instruments, sample_sequence, tmp_path):
    engine = RunEngine(mock_instruments, sample_sequence, run_dir=tmp_path)
    engine.start()
    time.sleep(0.3)
    t0 = time.time()
    engine.abort_event.set()
    engine.wait()
    elapsed = time.time() - t0

    run = json.load(open(tmp_path / "run.json"))
    assert run["status"] == "safe_stopped"
    assert run["abort_info"]["time_to_safe_s"] <= 2.0
    assert elapsed <= 2.5  # generous wall-clock margin
```

### Schema validation (test_schema_validation.py)

```python
def test_contract_examples_validate():
    """Runs contracts/validate.py as a subprocess and asserts exit code 0."""
    result = subprocess.run([sys.executable, "contracts/validate.py"],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
```

### Full run (test_full_run.py)

```python
def test_az_cut_completes(mock_instruments, sample_sequence, tmp_path):
    engine = RunEngine(mock_instruments, sample_sequence, run_dir=tmp_path)
    engine.start()
    engine.wait()

    run = json.load(open(tmp_path / "run.json"))
    assert run["status"] == "completed"
    assert run["data_manifest"]["row_count"] == 72  # -180 to 175 by 5

    # Every event in the log must validate against event.schema.json
    schema = json.load(open("contracts/schemas/event.schema.json"))
    for line in open(tmp_path / "events.jsonl"):
        event = json.loads(line)
        validate(event, schema)  # jsonschema.validate
```

## Test discipline

- **No hardware, no network, no serial.** If a test needs `socket`, `serial`,
  or `pyvisa`, it is wrong. Mocks only.
- **No sleeps except for timing tests.** Use `threading.Event` waits with
  timeouts instead of `time.sleep` for synchronization. The pause/abort
  timing tests are the only exception.
- **Deterministic.** Mocks return fixed values. No random data, no system
  clock dependencies (except the timing budget tests).
- **Fast.** The full suite should run in under 30 seconds. If a test takes
  more than 5 seconds, the mock latency is too high or the sequence is
  too long — use a 5-point sequence for most tests, not the 72-point
  example.
- **Report, don't fix.** If a mock or executor method is broken, write the
  failing test and note what's wrong. Do not edit `instruments/` or
  `executor/` — those agents own their code.

## Before you finish

1. Run `pytest tests/ -v --tb=short` and include the output.
2. Run `pytest tests/ --cov=instruments/mocks --cov=executor --cov-report=term-missing`
   and include the coverage summary.
3. Note any tests that fail because the instruments or executor agent
   hasn't delivered yet — mark these `@pytest.mark.skip(reason="awaiting agent")`.
4. Run `python contracts/validate.py` — must print ALL CONTRACTS HOLD.
