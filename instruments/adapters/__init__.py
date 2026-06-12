"""
instruments.adapters — contract adapters over the legacy hardware drivers.

Each module wraps one legacy driver behind its ABC from
contracts/interfaces.py:

    smu200a_adapter.SMU200AAdapter     SignalSource        <- smu200a.py
    fpl1000_adapter.FPL1000Adapter     PointAnalyzer       <- fpl1000.py
    fieldfox_adapter.FieldFoxAdapter   ContinuousRecorder  <- fieldfox_data_collection.py
    ele_ipc_adapter.ELEIPCAdapter      Positioner          <- ele_ipc_controller.py
    srm3006_adapter.SRM3006Adapter     SafetyLogger        <- srm_safety_logger.py

This package intentionally does NOT import the adapter modules eagerly:
the legacy drivers require pyvisa / pandas / pyserial at import time, and
mock-only deployments must not need those. Import the specific module you
need (the factory does this lazily).
"""
