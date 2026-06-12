"""
paths.py — on-disk layout helpers (contracts/README.md "On-disk layout").

    app_data/
      profiles/<profile_name>.json
      sequences/<sequence_id>.json
      queue.json
      runs/<run_id>/run.json | events.jsonl | data.csv | recorder/ | plots/

The root defaults to ``<cwd>/app_data`` and can be overridden with the
``CHAMBER_APP_DATA`` environment variable.
"""

from __future__ import annotations

import os
from pathlib import Path

_ENV_VAR = "CHAMBER_APP_DATA"


def app_data_dir() -> Path:
    root = os.environ.get(_ENV_VAR)
    return Path(root) if root else Path.cwd() / "app_data"


def profiles_dir() -> Path:
    return app_data_dir() / "profiles"


def sequences_dir() -> Path:
    return app_data_dir() / "sequences"


def runs_dir() -> Path:
    return app_data_dir() / "runs"


def queue_path() -> Path:
    return app_data_dir() / "queue.json"


def ui_state_path() -> Path:
    """UI-private file (perspective layouts). Not a contract surface."""
    return app_data_dir() / "ui_state.json"


def ensure_layout() -> None:
    """Create the app_data skeleton if missing (idempotent)."""
    for d in (profiles_dir(), sequences_dir(), runs_dir()):
        d.mkdir(parents=True, exist_ok=True)
