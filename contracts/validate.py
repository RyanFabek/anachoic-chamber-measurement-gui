"""
validate.py — validate every example instance against its frozen schema.

Run from the repo root (or anywhere):  python contracts/validate.py
Exit code 0 = all contracts hold; nonzero = a producer broke a contract.

Any agent that changes a producer (Blockly export, executor persistence,
QueueRunner) must run this before handing work back to the lead session.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

HERE = Path(__file__).parent
SCHEMA_DIR = HERE / "schemas"
EXAMPLE_DIR = HERE / "examples"

PAIRS = [
    ("sequence.schema.json", ["sequence.az_cut.json", "sequence.az_cut_hw.json"]),
    ("bench_profile.schema.json", ["bench_profile.chamber_a.json"]),
    ("run_record.schema.json", ["run_record.paused.json"]),
    ("queue.schema.json", ["queue.json"]),
]

JSONL_PAIRS = [
    ("event.schema.json", ["events.sample.jsonl"]),
]


def build_registry() -> Registry:
    registry = Registry()
    for path in SCHEMA_DIR.glob("*.schema.json"):
        schema = json.loads(path.read_text())
        resource = Resource.from_contents(schema)
        registry = registry.with_resource(uri=schema["$id"], resource=resource)
    return registry


def main() -> int:
    registry = build_registry()
    failures = 0

    for schema_name, examples in PAIRS:
        schema = json.loads((SCHEMA_DIR / schema_name).read_text())
        validator = Draft202012Validator(schema, registry=registry)
        for example_name in examples:
            instance = json.loads((EXAMPLE_DIR / example_name).read_text())
            errors = sorted(validator.iter_errors(instance), key=lambda e: e.json_path)
            if errors:
                failures += len(errors)
                print(f"FAIL  {example_name} vs {schema_name}")
                for err in errors:
                    print(f"      {err.json_path}: {err.message}")
            else:
                print(f"ok    {example_name} vs {schema_name}")

    for schema_name, examples in JSONL_PAIRS:
        schema = json.loads((SCHEMA_DIR / schema_name).read_text())
        validator = Draft202012Validator(schema, registry=registry)
        for example_name in examples:
            lines = (EXAMPLE_DIR / example_name).read_text().strip().splitlines()
            bad = 0
            for i, line in enumerate(lines):
                instance = json.loads(line)
                errors = list(validator.iter_errors(instance))
                if errors:
                    bad += 1
                    print(f"FAIL  {example_name}:{i + 1} vs {schema_name}")
                    for err in errors:
                        print(f"      {err.json_path}: {err.message}")
            if bad:
                failures += bad
            else:
                print(f"ok    {example_name} ({len(lines)} lines) vs {schema_name}")

    print("\nALL CONTRACTS HOLD" if failures == 0 else f"\n{failures} CONTRACT VIOLATION(S)")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
