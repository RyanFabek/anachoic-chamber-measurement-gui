"""
instruments — driver layer for the chamber measurement system.

Layout
------
*.py at this level        : legacy hardware drivers (starting material;
                            MHz-flavored APIs, generic exceptions).
adapters/                 : thin adapters wrapping each legacy driver behind
                            the frozen ABCs in contracts/interfaces.py
                            (Hz/dBm/deg/s units per C-01, contract exceptions,
                            C-04/C-05 bug fixes baked in).
mocks/                    : pure-Python mocks for every ABC — configurable
                            latency, fault injection, state tracking. No
                            hardware libraries required.
factory.py                : role string + bench_profile instrument dict ->
                            concrete adapter or mock instance (not connected).
                            The ONLY place concrete class names appear.

Importing this package (or `instruments.factory` / `instruments.mocks`) does
NOT require pyvisa/pandas/pyserial; those are pulled in lazily only when a
real (non-mock) driver is instantiated.
"""
