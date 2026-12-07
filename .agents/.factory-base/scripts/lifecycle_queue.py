#!/usr/bin/env python3
"""Report supplied portable handoffs; never fetch, claim, mutate, or select work."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

try:
    from jsonschema import Draft202012Validator
except ImportError:
    sys.exit("lifecycle_queue.py requires jsonschema (python3 -m pip install jsonschema)")

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schemas/lifecycle-handoff.v1.schema.json"
SCHEMA = json.loads(SCHEMA_PATH.read_text())
HANDOFF_VALIDATOR = Draft202012Validator(SCHEMA)
CURRENT_VALIDATOR = Draft202012Validator({
    "$defs": SCHEMA["$defs"],
    "$ref": "#/$defs/currentObservation",
})
STAGES = ("review", "repair", "terminal")


class EvidenceError(ValueError):
    pass


def read_records(path: Path) -> list:
    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise EvidenceError(f"{path}: duplicate JSON key {key!r}")
            result[key] = value
        return result

    try:
        records = json.loads(path.read_text(), object_pairs_hook=unique_pairs)
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise EvidenceError(f"{path}: {error}") from error
    if not isinstance(records, list):
        raise EvidenceError(f"{path}: expected a JSON array")
    return records


def validate(record: object, validator: Draft202012Validator, where: str) -> None:
    error = next(validator.iter_errors(record), None)
    if error is not None:
        # Avoid reflecting supplied content, including arbitrarily large strings,
        # into logs or validation output.
        path = ".".join(str(part) for part in error.absolute_path)
        raise EvidenceError(f"{where}{'.' + path if path else ''}: violates {error.validator}")


def item_key(record: dict) -> tuple[str, str]:
    return record["repository"], record["item"]


def index_handoffs(records: list) -> dict[str, dict]:
    indexed = {}
    for index, record in enumerate(records):
        where = f"handoffs[{index}]"
        validate(record, HANDOFF_VALIDATOR, where)
        record_id = record["id"]
        if record["base"] == record["candidate"]:
            raise EvidenceError(f"{where}: base and candidate must differ")
        for field, key in (("gate_matrix", "stage"), ("findings", "id")):
            keys = [entry[key] for entry in record[field]]
            if len(set(keys)) != len(keys):
                raise EvidenceError(f"{where}: duplicate {field} {key}")
        # A portable ref is a locator, not evidence that it exists. Reject
        # non-ref components without invoking Git or resolving supplied names.
        locator = record["recovery_ref"]
        if locator is not None:
            remote, ref = locator.split(":", 1)
            if (not remote or ".." in locator or "//" in locator
                    or any(part.startswith(".") or part.endswith(".lock")
                           or part.endswith(".") or not part
                           for part in (remote + "/" + ref).split("/"))):
                raise EvidenceError(f"{where}: invalid recovery_ref")
        if record_id in indexed and indexed[record_id] != record:
            raise EvidenceError(f"{where}: conflicting duplicate handoff id")
        indexed[record_id] = record
    return indexed


def index_current(records: list) -> dict[tuple[str, str], dict]:
    indexed = {}
    for index, record in enumerate(records):
        where = f"current[{index}]"
        validate(record, CURRENT_VALIDATOR, where)
        key = item_key(record)
        if key in indexed and indexed[key] != record:
            raise EvidenceError(f"{where}: conflicting current observation")
        indexed[key] = record
    return indexed


def lineage_heads(records: dict[str, dict]) -> tuple[set[str], set[str]]:
    """Return all unsuperseded ids and ids whose ancestors are missing.

    A structurally impossible lineage is rejected; a partially exported
    history remains visible but cannot establish currentness.
    """
    parents = set()
    for record_id, record in records.items():
        predecessor = record["predecessor"]
        if predecessor in records:
            if item_key(records[predecessor]) != item_key(record):
                raise EvidenceError("handoff lineage crosses item boundaries")
            if (record["stage"] == "terminal"
                    and any(record[field] != records[predecessor][field]
                            for field in ("base", "candidate"))):
                raise EvidenceError("terminal handoff must name its predecessor's exact revision")
            parents.add(predecessor)

    incomplete = set()
    complete = set()
    for record_id in records:
        path = set()
        cursor = record_id
        while cursor is not None and cursor not in complete:
            if cursor not in records or cursor in incomplete:
                incomplete.update(path)
                break
            if cursor in path:
                raise EvidenceError("cyclic handoff lineage")
            path.add(cursor)
            cursor = records[cursor]["predecessor"]
        else:
            complete.update(path)
    return set(records) - parents, incomplete


def head_report(record: dict, observation: dict | None, issues: list[str],
                same_revision_heads: int) -> dict:
    currentness = "unknown"
    claim_observation = "unknown"
    source = None
    if observation is not None:
        source = observation["source"]
        currentness = ("matches_observation"
                       if all(record[field] == observation[field] for field in ("base", "candidate"))
                       and observation.get("handoff_id", record["id"]) == record["id"]
                       else "stale")
        if currentness == "matches_observation":
            if same_revision_heads > 1 and "handoff_id" not in observation:
                issues.append("claim_observation_ambiguous")
                if observation["claim_observation"] == "conflict":
                    issues.append("claim_conflict")
            else:
                claim_observation = observation["claim_observation"]
    if currentness != "matches_observation":
        issues.append(f"currentness_{currentness}")
    if claim_observation == "conflict":
        issues.append("claim_conflict")
    elif claim_observation == "unknown":
        issues.append("claim_observation_unknown")
    if record["recovery_ref"] is None:
        issues.append("local_only")

    return {
        **record,
        "currentness": currentness,
        "currentness_source": source,
        "claim_observation": claim_observation,
        "concerns": issues,
        # The snapshot, even if matching, never grants or transfers ownership.
        "pickup": ("no_candidate_pickup" if record["stage"] == "terminal"
                   else "reconcile_current_candidate_and_claims"),
    }


def report(handoffs: list, current: list, stage: str | None = None) -> dict:
    indexed = index_handoffs(handoffs)
    observations = index_current(current)
    heads, incomplete = lineage_heads(indexed)
    active = [indexed[head] for head in heads if indexed[head]["stage"] != "terminal"]
    competing = Counter(item_key(record) for record in active)
    revisions = Counter((*item_key(record), record["base"], record["candidate"])
                        for record in active)
    rows = []
    for head in sorted(heads):
        record = indexed[head]
        if stage is not None and record["stage"] != stage:
            continue
        key = item_key(record)
        concerns = []
        if record["stage"] != "terminal" and competing[key] > 1:
            concerns.append("competing_heads")
        if head in incomplete:
            concerns.append("incomplete_lineage")
        revision = (*key, record["base"], record["candidate"])
        rows.append(head_report(record, observations.get(key), concerns, revisions[revision]))

    return {
        "advisory": True,
        "coverage": "supplied_records_only",
        "observed_handoffs": len(indexed),
        "observed_heads": len(heads),
        "stage_counts": {
            name: sum(indexed[head]["stage"] == name for head in heads)
            for name in STAGES
        },
        "reported_heads": rows,
        "concern_counts": dict(sorted(Counter(
            concern for row in rows for concern in row["concerns"]
        ).items())),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("records", type=Path, help="JSON array of immutable handoff records")
    parser.add_argument("--current", type=Path, help="optional JSON array of caller-supplied current observations")
    parser.add_argument("--stage", choices=STAGES, help="filter heads; stage counts always cover all supplied records")
    args = parser.parse_args(argv)
    try:
        handoffs = read_records(args.records)
        current = read_records(args.current) if args.current else []
        print(json.dumps(report(handoffs, current, args.stage), indent=2, sort_keys=True))
        return 0
    except EvidenceError as error:
        print(f"lifecycle_queue.py: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
