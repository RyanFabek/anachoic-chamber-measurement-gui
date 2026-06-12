"""
schemas.py — read-only access to the frozen contract schemas.

Loads ``contracts/schemas/*.schema.json`` (never modifies them) and offers
validation helpers used by the event router, the QueueRunner and the
sequence dock. Mirrors the registry construction in
``contracts/validate.py`` so cross-schema ``$ref`` (queue -> sequence /
bench_profile) resolves identically.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

try:  # jsonschema is required for validation but the UI must still import
    from jsonschema import Draft202012Validator
    from referencing import Registry, Resource
    _HAVE_JSONSCHEMA = True
except ImportError:  # pragma: no cover - degraded environment
    _HAVE_JSONSCHEMA = False

#: contracts/ lives at the repo root, one level above ui/
CONTRACTS_DIR = Path(__file__).resolve().parent.parent / "contracts"
SCHEMA_DIR = CONTRACTS_DIR / "schemas"
EXAMPLES_DIR = CONTRACTS_DIR / "examples"


@lru_cache(maxsize=None)
def load_schema(name: str) -> dict:
    """Load a schema by file name, e.g. ``event.schema.json``."""
    return json.loads((SCHEMA_DIR / name).read_text())


@lru_cache(maxsize=1)
def _registry():
    registry = Registry()
    for path in SCHEMA_DIR.glob("*.schema.json"):
        schema = json.loads(path.read_text())
        registry = registry.with_resource(
            uri=schema["$id"], resource=Resource.from_contents(schema))
    return registry


@lru_cache(maxsize=None)
def validator_for(name: str):
    """Return a Draft202012Validator for the named schema (or None when
    jsonschema is unavailable — callers degrade to no validation)."""
    if not _HAVE_JSONSCHEMA:
        return None
    return Draft202012Validator(load_schema(name), registry=_registry())


def validation_errors(instance: object, schema_name: str) -> list[str]:
    """Validate ``instance`` against the named schema; return human-readable
    error strings ([] = valid or validation unavailable)."""
    validator = validator_for(schema_name)
    if validator is None:
        return []
    return [f"{err.json_path}: {err.message}"
            for err in sorted(validator.iter_errors(instance),
                              key=lambda e: e.json_path)]


def event_types() -> list[str]:
    """The frozen event ``type`` enum from event.schema.json."""
    return list(load_schema("event.schema.json")["properties"]["type"]["enum"])


def executor_states() -> list[str]:
    """The frozen executor state enum from event.schema.json."""
    return list(load_schema("event.schema.json")["$defs"]["state"]["enum"])
