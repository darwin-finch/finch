#!/usr/bin/env python3
"""Extract a caller-selected, completed Codex turn's narrow execution observation."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
MODEL_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+~-]{0,255}")
COUNTERS = {
    "input_tokens": "input_tokens",
    "cached_input_tokens": "cached_input_tokens",
    "output_tokens": "output_tokens",
    "reasoning_output_tokens": "reasoning_tokens",
}
NATIVE_FIELDS = (*COUNTERS, "cache_write_input_tokens", "total_tokens")


class ObservationError(ValueError):
    """Malformed or contradictory evidence in the selected rollout."""


def object_without_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ObservationError("duplicate JSON key in rollout")
        result[key] = value
    return result


def reject_constant(_value):
    raise ObservationError("non-finite JSON constant in rollout")


def identifier(value, pattern=IDENTIFIER):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ObservationError("invalid observation identifier")
    return value


def usage_counters(value):
    if not isinstance(value, dict):
        raise ObservationError("missing token usage object")
    result = {}
    for key in NATIVE_FIELDS:
        count = value.get(key)
        if type(count) is not int or count < 0:
            raise ObservationError("missing or invalid native token counter")
        result[key] = count
    return result


def unknown():
    return {
        "model": {
            "source": "not_observed", "id": None, "identity": "unknown", "provenance": None,
        },
    }


def selected_observation(path, thread_id, turn_id, *, complete_attempt=False, identity="alias"):
    """Return terminal-event model/metrics fields, never task or prompt content."""
    identifier(thread_id)
    identifier(turn_id)
    if identity not in ("alias", "concrete"):
        raise ObservationError("invalid model identity classification")
    metadata_seen = started = ended = False
    root_turn_id = None
    native_session_id = None
    responses = {}
    totals = dict.fromkeys(NATIVE_FIELDS, 0)
    usage_reconciled = True

    try:
        with path.open(encoding="utf-8") as stream:
            for number, line in enumerate(stream, 1):
                if not line.strip():
                    continue
                try:
                    event = json.loads(line, object_pairs_hook=object_without_duplicates,
                                       parse_constant=reject_constant)
                except json.JSONDecodeError as error:
                    raise ObservationError(f"invalid JSON on rollout line {number}") from error
                if not isinstance(event, dict):
                    raise ObservationError("invalid rollout event")
                payload = event.get("payload")
                kind = event.get("type")
                if kind == "session_meta":
                    if not isinstance(payload, dict) or payload.get("id") != thread_id:
                        raise ObservationError("rollout session metadata does not identify the selected thread")
                    metadata_seen = True
                    continue
                if kind not in ("event_msg", "token_usage_record") or not isinstance(payload, dict):
                    continue
                if payload.get("turn_id") != turn_id:
                    continue
                if kind == "event_msg":
                    kind = payload.get("type")
                    if kind not in ("task_started", "task_complete"):
                        continue
                if kind not in ("task_started", "task_complete", "token_usage_record"):
                    continue
                if kind == "token_usage_record" and payload.get("thread_id") != thread_id:
                    continue
                if not metadata_seen:
                    raise ObservationError("selected turn appears before session metadata")
                event_root = identifier(payload.get("root_turn_id"))
                if root_turn_id is None:
                    root_turn_id = event_root
                elif event_root != root_turn_id:
                    raise ObservationError("contradictory root turn identity")
                if kind == "task_started":
                    if started or ended:
                        raise ObservationError("contradictory selected turn start")
                    started = True
                elif kind == "task_complete":
                    if not started or ended:
                        raise ObservationError("contradictory selected turn completion")
                    ended = True
                else:
                    if not started or ended:
                        raise ObservationError("selected response outside turn boundaries")
                    response_id = identifier(payload.get("response_id"))
                    session_id = identifier(payload.get("session_id"))
                    if native_session_id is None:
                        native_session_id = session_id
                    elif session_id != native_session_id:
                        raise ObservationError("contradictory native session identity")
                    model = identifier(payload.get("model"), MODEL_IDENTIFIER)
                    usage = usage_counters(payload.get("usage"))
                    cumulative = usage_counters(payload.get("turn_token_usage"))
                    thread_cumulative = usage_counters(payload.get("thread_token_usage"))
                    record = (model, usage, cumulative, session_id, thread_cumulative)
                    if response_id in responses:
                        if record != responses[response_id]:
                            raise ObservationError("contradictory native response usage records")
                        continue
                    responses[response_id] = record
                    for key in NATIVE_FIELDS:
                        totals[key] += usage[key]
                    # The cumulative turn counters must reconcile with these
                    # exclusive per-response records. Never count cumulative
                    # thread totals or overlapping inclusive worker usage.
                    if cumulative != totals:
                        usage_reconciled = False
    except (OSError, UnicodeError) as error:
        raise ObservationError("cannot read selected rollout as UTF-8 JSONL") from error

    if not (complete_attempt and metadata_seen and started and ended and responses and usage_reconciled):
        return unknown()
    models = {record[0] for record in responses.values()}
    if len(models) != 1:
        return unknown()

    provenance = f"codex-rollout:thread={thread_id}:turn={turn_id}:token_usage_record"
    return {
        "model": {
            "source": "native", "id": models.pop(), "identity": identity,
            "provenance": provenance,
        },
        "metrics": {
            "source": "native", "provenance": provenance,
            "definition": "codex-exclusive-response-usage-v1", "scope": "exclusive_attempt",
            "counters": {
                **{counter: totals[native] for native, counter in COUNTERS.items()},
                "model_invocations": len(responses),
            },
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rollout", type=Path, help="Exact caller-selected JSONL rollout file")
    parser.add_argument("--thread-id", required=True)
    parser.add_argument("--turn-id", required=True)
    parser.add_argument("--complete-attempt", action="store_true",
                        help="Attest that the selected turn covers this entire invocation")
    parser.add_argument("--model-identity", choices=("concrete", "alias"), default="alias",
                        help="Concrete only when the observed namespace is known to be comparable")
    args = parser.parse_args()
    try:
        observation = selected_observation(args.rollout, args.thread_id, args.turn_id,
                                           complete_attempt=args.complete_attempt,
                                           identity=args.model_identity)
    except ObservationError as error:
        parser.exit(2, f"observation unavailable: {error}\n")
    print(json.dumps(observation, indent=2))


if __name__ == "__main__":
    main()
