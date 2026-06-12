"""
units.py — DISPLAY-ONLY unit formatting.

Contracts carry Hz, dBm, degrees, deg/s, seconds (C-01). This module is
the only place the UI turns those into MHz/GHz/mm:ss strings. Nothing in
here ever converts *into* contract units — values flowing toward the
executor, schemas or disk stay in base units.
"""

from __future__ import annotations


def format_hz(freq_hz: float | None) -> str:
    """915000000.0 -> '915.000 MHz'."""
    if freq_hz is None:
        return "—"
    f = float(freq_hz)
    if abs(f) >= 1e9:
        return f"{f / 1e9:.6g} GHz"
    if abs(f) >= 1e6:
        return f"{f / 1e6:.6g} MHz"
    if abs(f) >= 1e3:
        return f"{f / 1e3:.6g} kHz"
    return f"{f:.6g} Hz"


def format_dbm(power_dbm: float | None) -> str:
    return "—" if power_dbm is None else f"{float(power_dbm):.2f} dBm"


def format_deg(angle_deg: float | None) -> str:
    return "—" if angle_deg is None else f"{float(angle_deg):.1f}°"


def format_value(value: float | None, unit: str | None) -> str:
    if value is None:
        return "—"
    return f"{float(value):.2f} {unit or ''}".rstrip()


def format_duration_s(seconds: float | None) -> str:
    """690.0 -> '11:30'; None -> '--:--' (used for ETA)."""
    if seconds is None or seconds < 0:
        return "--:--"
    total = int(round(float(seconds)))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:d}:{s:02d}"
