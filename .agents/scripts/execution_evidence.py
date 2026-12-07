#!/usr/bin/env python3
"""Emit and summarize delegation intent and terminal observations, never authority."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

try:
    from jsonschema import Draft202012Validator, FormatChecker
except ImportError:
    sys.exit("execution_evidence.py requires jsonschema; install it in your Python environment")

SCHEMA_ID = "software-factory/execution-evidence/v1"
SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schemas" / "execution-evidence.v1.schema.json"
SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
VALIDATOR = Draft202012Validator(SCHEMA, format_checker=FormatChecker())


class EvidenceError(ValueError):
    """Invalid or contradictory supplied evidence."""


def no_duplicate_keys(pairs: list[tuple]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise EvidenceError("duplicate JSON object key")
        result[key] = value
    return result


def reject_constant(_: str) -> None:
    raise EvidenceError("non-finite JSON number")


def parse_json(text: str) -> object:
    return json.loads(text, object_pairs_hook=no_duplicate_keys, parse_constant=reject_constant)


def event_time(event: dict) -> datetime:
    return datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00"))


def validate_event(event: object) -> dict:
    # Validate the event branch directly for useful field paths without echoing
    # supplied values or potentially private source material into command output.
    if not isinstance(event, dict) or event.get("event") not in ("intent", "terminal"):
        raise EvidenceError("expected an intent or terminal event")
    branch = VALIDATOR.evolve(schema=SCHEMA["$defs"][event["event"]])
    errors = list(branch.iter_errors(event))
    if errors:
        fields = sorted({"/".join(map(str, e.absolute_path)) or "(root)" for e in errors})
        raise EvidenceError(f"invalid {event['event']} event at {', '.join(fields)}")
    # date-time validation is optional in jsonschema's dependency set. Require
    # an explicit offset even when the optional format checker is not installed.
    try:
        timestamp = event_time(event)
        if timestamp.utcoffset() is None or "T" not in event["timestamp"]:
            raise ValueError
    except ValueError as error:
        raise EvidenceError("timestamp must be a timezone-qualified date-time") from error
    if event.get("resumes_attempt") == event["attempt_id"]:
        raise EvidenceError("attempt cannot resume itself")
    return event


def load_records(path: Path) -> list:
    try:
        data = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        raise EvidenceError(f"cannot read records file {path}") from error
    if not data.strip():
        return []
    try:
        payload = parse_json(data)
    except json.JSONDecodeError:
        payload = []
        for number, line in enumerate(data.splitlines(), 1):
            if line.strip():
                try:
                    payload.append(parse_json(line))
                except (json.JSONDecodeError, EvidenceError) as error:
                    raise EvidenceError(f"{path}:{number}: invalid JSON event") from error
    return payload if isinstance(payload, list) else [payload]


# A canonical Codex collector locator identifies one exclusive native turn,
# unlike generic provenance strings that may name a multi-attempt source.
CODEX_TURN_PROVENANCE = re.compile(
    r"codex-rollout:thread=[A-Za-z0-9][A-Za-z0-9._:-]{0,127}"
    r":turn=[A-Za-z0-9][A-Za-z0-9._:-]{0,127}:token_usage_record"
)


def validate_native_attribution(terminals: dict) -> None:
    owners = {}
    for attempt, terminal in sorted(terminals.items()):
        for observation in (terminal["model"], terminal.get("metrics", {})):
            provenance = observation.get("provenance")
            if not provenance or not CODEX_TURN_PROVENANCE.fullmatch(provenance):
                continue
            if owners.setdefault(provenance, attempt) != attempt:
                raise EvidenceError(
                    f"conflicting native observation attribution for attempts "
                    f"{owners[provenance]} and {attempt}"
                )


def reconcile(records: list) -> tuple[dict, dict, int]:
    """Group immutable records by attempt and event type, not input order."""
    events: dict[str, dict] = {"intent": {}, "terminal": {}}
    duplicate_count = 0
    for raw in records:
        record = validate_event(raw)
        group = events[record["event"]]
        attempt = record["attempt_id"]
        if attempt in group:
            if group[attempt] != record:
                raise EvidenceError(f"conflicting {record['event']} records for {attempt}")
            duplicate_count += 1
        else:
            group[attempt] = record
    intents, terminals = events["intent"], events["terminal"]
    validate_native_attribution(terminals)
    for attempt, intent in intents.items():
        previous = intent.get("resumes_attempt")
        if previous in intents and (
            intents[previous]["task_id"] != intent["task_id"]
            or intents[previous]["item"] != intent["item"]
        ):
            raise EvidenceError(f"resumed attempt {attempt} changes task or item identity")
    for attempt, terminal in terminals.items():
        if "finding_disposition" in terminal and attempt in intents:
            intent = intents[attempt]
            if (intent["stage"] != "finding_verification" or terminal["outcome"] != "completed"
                or not all(key in intent for key in ("candidate", "finding_id"))):
                raise EvidenceError(f"finding disposition for {attempt} needs a completed verifier with candidate and finding ID")
    # Detect cycles even if records were exported in reverse order. Missing
    # predecessors are allowed (partial export) and explicitly reported.
    visited = set()
    for attempt in intents:
        chain = set()
        while attempt in intents and attempt not in visited:
            if attempt in chain:
                raise EvidenceError(f"resume lineage contains a cycle at {attempt}")
            chain.add(attempt)
            attempt = intents[attempt].get("resumes_attempt")
        visited.update(chain)
    return intents, terminals, duplicate_count


def classify_route(intent: dict, terminal: dict | None) -> str:
    """Only comparable concrete IDs from supplied native observations match."""
    if terminal is None:
        return "outstanding"
    observation = terminal["model"]
    if observation["source"] != "native":
        return "reported" if observation["source"] == "reported" else "not_observed"
    if (
        intent["model_identity"] != "concrete"
        or observation["identity"] != "concrete"
    ):
        return "not_comparable"
    return "matched" if intent["resolved_model"] == observation["id"] else "mismatch"


def metric_groups(rows: list[tuple[dict, dict | None]]) -> list[dict]:
    """Aggregate independent attempt deltas only; keep metric provenance separate."""
    groups: dict[tuple, dict] = defaultdict(dict)
    for _, terminal in rows:
        if terminal is None or "metrics" not in terminal:
            continue
        metrics = terminal["metrics"]
        model = terminal["model"]
        # Unknown or alias models may mix token units, so never pool them.
        isolated_attempt = (
            None if model["source"] == "native" and model["identity"] == "concrete"
            else terminal["attempt_id"]
        )
        key = (metrics["source"], metrics["definition"], model["source"], model["id"], isolated_attempt)
        for name, value in metrics["counters"].items():
            counter = groups[key].setdefault(name, {"observed_attempts": 0, "sum": 0})
            counter["observed_attempts"] += 1
            counter["sum"] += value
    return [
        {
            "metrics_source": key[0],
            "metrics_definition": key[1],
            "model_source": key[2],
            "model_id": key[3],
            "isolated_attempt": key[4],
            "counters": counters,
        }
        for key, counters in sorted(groups.items(), key=lambda item: tuple(value or "" for value in item[0]))
    ]


def finding_observations(intents: dict, terminals: dict) -> dict:
    """Deduplicate reported disposition observations, not authority decisions."""
    findings: dict[tuple, set] = defaultdict(set)
    missing = []
    for attempt, intent in intents.items():
        if intent["stage"] != "finding_verification":
            continue
        disposition = terminals.get(attempt, {}).get("finding_disposition")
        if disposition is None:
            missing.append(attempt)
            continue
        findings[(intent["item"], intent["candidate"], intent["finding_id"])].add(disposition)
    counts = Counter(next(iter(values)) for values in findings.values() if len(values) == 1)
    return {
        "coverage": "supplied completed verifier observations only; findings without observations are unknown",
        "verification_attempts_without_disposition": sorted(missing),
        "unique_finding_observations": len(findings),
        "counts": dict(counts),
        "conflicting_observations": [
            {"item": item, "candidate": candidate, "finding_id": finding, "dispositions": sorted(values)}
            for (item, candidate, finding), values in sorted(findings.items()) if len(values) > 1
        ],
    }


def timestamp_warnings(intents: dict, terminals: dict) -> list[dict]:
    """Clock disagreement is diagnostic only; identity, not time, reconciles events."""
    warnings = []
    for attempt, intent in sorted(intents.items()):
        terminal = terminals.get(attempt)
        if terminal and event_time(terminal) < event_time(intent):
            warnings.append({"attempt_id": attempt, "kind": "terminal_before_intent"})
        predecessor = intent.get("resumes_attempt")
        if predecessor in intents and event_time(intent) < event_time(intents[predecessor]):
            warnings.append({"attempt_id": attempt, "kind": "resume_before_previous_intent", "previous_attempt": predecessor})
        if predecessor in terminals and event_time(intent) < event_time(terminals[predecessor]):
            warnings.append({"attempt_id": attempt, "kind": "resume_before_previous_terminal", "previous_attempt": predecessor})
    return warnings


def summarize(records: list) -> dict:
    intents, terminals, duplicates = reconcile(records)
    groups: dict[tuple, list] = defaultdict(list)
    attempts = []
    for attempt, intent in sorted(intents.items()):
        terminal = terminals.get(attempt)
        groups[(intent["harness"], intent["stage"], intent["requested_lane"])].append((intent, terminal))
        attempts.append({
            "attempt_id": attempt,
            "task_id": intent["task_id"],
            "item": intent["item"],
            "harness": intent["harness"],
            "stage": intent["stage"],
            "requested_lane": intent["requested_lane"],
            "resolved_model": intent["resolved_model"],
            "resolution": intent["resolution"],
            "outcome": terminal["outcome"] if terminal else "outstanding",
            "observed_model": terminal["model"]["id"] if terminal else None,
            "model_source": terminal["model"]["source"] if terminal else "not_observed",
            "route_comparison": classify_route(intent, terminal),
            "intent_timestamp": intent["timestamp"],
            "terminal_timestamp": terminal["timestamp"] if terminal else None,
            "model_observation": terminal["model"] if terminal else None,
            **{key: intent[key] for key in (
                "claim_id", "risk_tier", "model_identity", "resumes_attempt",
                "inherited_history", "reasoning_effort", "agent_role",
                "candidate", "contract_revision", "round_id", "perspectives", "finding_id",
            ) if key in intent},
            **{key: terminal[key] for key in ("metrics", "finding_disposition")
               if terminal and key in terminal},
        })
    cohorts = []
    for (harness, stage, lane), rows in sorted(groups.items()):
        outcomes = Counter(terminal["outcome"] if terminal else "outstanding" for _, terminal in rows)
        comparisons = Counter(classify_route(intent, terminal) for intent, terminal in rows)
        resolutions = Counter(intent["resolution"] for intent, _ in rows)
        model_sources = Counter(
            terminal["model"]["source"] if terminal else "not_observed"
            for _, terminal in rows
        )
        cohorts.append({
            "harness": harness,
            "stage": stage,
            "requested_lane": lane,
            "intent_attempts": len(rows),
            "terminal_attempts": sum(terminal is not None for _, terminal in rows),
            "outcomes": dict(outcomes),
            "resolutions": dict(resolutions),
            "route_comparisons": dict(comparisons),
            "model_sources": dict(model_sources),
            "metrics_attempts": sum(terminal is not None and "metrics" in terminal for _, terminal in rows),
            "metrics": metric_groups(rows),
        })
    return {
        "coverage": {
            "denominator": "supplied intent records only; unrecorded dispatches are unknown",
            "intent_attempts": len(intents),
            "terminal_attempts_with_intent": len(intents.keys() & terminals.keys()),
            "outstanding_attempts": sorted(intents.keys() - terminals.keys()),
            "terminals_without_intent": sorted(terminals.keys() - intents.keys()),
            "resumes_without_prior_intent": sorted(
                attempt for attempt, intent in intents.items()
                if "resumes_attempt" in intent and intent["resumes_attempt"] not in intents
            ),
            "duplicate_records": duplicates,
            "timestamp_warnings": timestamp_warnings(intents, terminals),
        },
        "cohorts": cohorts,
        "finding_observations": finding_observations(intents, terminals),
        "attempts": attempts,
        "notes": [
            "Native provenance is supplied evidence, not independently authenticated by this report.",
            "Inherited/unavailable resolution is a fallback even if a native comparison matches.",
            "Metrics are exclusive attempt deltas. Counter coverage is reported separately; missing is not zero.",
            "Elapsed sums are attempt-milliseconds, not wall-clock throughput. Do not add token counters or compare token units across models/harnesses.",
            "Evidence and reporting are advisory; they grant no work or integration authority.",
        ],
    }


def emit_intent(args: argparse.Namespace) -> dict:
    event = {
        "schema": SCHEMA_ID,
        "event": "intent",
        "attempt_id": args.attempt_id,
        "task_id": args.task_id,
        "item": args.item,
        "stage": args.stage,
        "harness": args.harness,
        "requested_lane": args.requested_lane,
        "resolved_model": args.resolved_model,
        "model_identity": args.model_identity,
        "resolution": args.resolution,
        "timestamp": args.timestamp,
    }
    for field in (
        "claim_id", "risk_tier", "resumes_attempt", "inherited_history", "reasoning_effort", "agent_role",
        "candidate", "contract_revision", "round_id", "perspectives", "finding_id",
    ):
        value = getattr(args, field)
        if value is not None:
            event[field] = value
    return validate_event(event)


def emit_terminal(args: argparse.Namespace) -> dict:
    event = {
        "schema": SCHEMA_ID,
        "event": "terminal",
        "attempt_id": args.attempt_id,
        "timestamp": args.timestamp,
        "outcome": args.outcome,
        "model": {
            "source": args.model_source,
            "id": args.model_id,
            "identity": args.model_identity,
            "provenance": args.model_provenance,
        },
    }
    if args.finding_disposition is not None:
        event["finding_disposition"] = args.finding_disposition
    if args.metrics_json is not None:
        event["metrics"] = parse_json(args.metrics_json)
    return validate_event(event)


def journal_directory(repo: Path) -> Path:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            check=True, capture_output=True, text=True,
        )
    except (OSError, subprocess.CalledProcessError) as error:
        raise EvidenceError("cannot resolve Git common directory") from error
    return Path(result.stdout.strip()) / "software-factory" / "execution-evidence-v1"


def local_journal_path(repo: Path, session: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", session):
        raise EvidenceError("invalid session identifier")
    return journal_directory(repo) / f"{session}.jsonl"


def collect_input_records(args: argparse.Namespace) -> list:
    paths = list(args.records)
    if args.local:
        paths.extend(sorted(journal_directory(args.repo).glob("*.jsonl")))
    elif not paths:
        raise EvidenceError("supply records or --local")
    return [record for path in paths for record in load_records(path)]


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=__doc__)
    commands = root.add_subparsers(dest="command", required=True)
    for name in ("validate", "report", "export"):
        command = commands.add_parser(name, help=f"{name} supplied JSON objects, arrays or JSONL evidence")
        command.add_argument("records", type=Path, nargs="*")
        command.add_argument("--local", action="store_true", help="include this clone's private journals")
        command.add_argument("--repo", type=Path, default=Path("."))
    journal = commands.add_parser("journal-path", help="print the private journal path without creating it")
    journal.add_argument("--repo", type=Path, default=Path("."))
    journal.add_argument("--session", required=True)
    intent = commands.add_parser("intent", help="emit one intent event before native dispatch")
    terminal = commands.add_parser("terminal", help="emit one supplied terminal observation")
    for command in (intent, terminal):
        command.add_argument("--attempt-id", required=True)
        command.add_argument("--timestamp", default=None, help="UTC/offset time; default now")
        command.add_argument("--model-identity", choices=("concrete", "alias", "unknown"), default="unknown")
    intent.add_argument("--task-id", required=True)
    intent.add_argument("--item", required=True)
    intent.add_argument("--stage", required=True)
    intent.add_argument("--harness", required=True)
    intent.add_argument("--requested-lane", required=True)
    intent.add_argument("--resolved-model")
    intent.add_argument("--resolution", choices=("explicit", "inherited", "unavailable"), required=True)
    intent.add_argument("--claim-id")
    intent.add_argument("--risk-tier", type=int)
    intent.add_argument("--resumes-attempt")
    intent.add_argument("--inherited-history", action=argparse.BooleanOptionalAction, default=None)
    intent.add_argument("--reasoning-effort")
    intent.add_argument("--agent-role")
    intent.add_argument("--candidate")
    intent.add_argument("--contract-revision")
    intent.add_argument("--round-id")
    intent.add_argument("--perspective", dest="perspectives", action="append")
    intent.add_argument("--finding-id")
    terminal.add_argument("--outcome", required=True)
    terminal.add_argument("--model-source", choices=("native", "reported", "not_observed"), default="not_observed")
    terminal.add_argument("--model-id")
    terminal.add_argument("--model-provenance")
    terminal.add_argument("--finding-disposition")
    terminal.add_argument("--metrics-json", help="optional exclusive-attempt metrics JSON object")
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "journal-path":
            print(local_journal_path(args.repo, args.session))
            return 0
        if args.command in ("validate", "report", "export"):
            records = collect_input_records(args)
            if args.command == "export":
                intents, terminals, _ = reconcile(records)
                result = [*intents.values(), *terminals.values()]
            else:
                report = summarize(records)
                result = report["coverage"] if args.command == "validate" else report
        else:
            args.timestamp = args.timestamp or datetime.now(timezone.utc).isoformat()
            result = emit_intent(args) if args.command == "intent" else emit_terminal(args)
        # Single-line JSON for events is suitable for a JSONL journal; reports
        # remain readable without needing another model to parse them.
        print(json.dumps(result, sort_keys=True, indent=None if args.command in ("intent", "terminal") else 2))
        return 0
    except (EvidenceError, json.JSONDecodeError) as error:
        print(f"execution evidence: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
