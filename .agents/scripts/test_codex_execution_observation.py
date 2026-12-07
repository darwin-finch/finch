#!/usr/bin/env python3
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from codex_execution_observation import (
    ObservationError, selected_observation,
)


def event(kind, **payload):
    return {"type": "token_usage_record" if kind == "token_usage_record" else "event_msg", "payload": {"type": kind, "turn_id": "turn", "root_turn_id": "root", **payload}}


def counters(input_count=10, output_count=4):
    return {
        "input_tokens": input_count,
        "cached_input_tokens": input_count // 2,
        "cache_write_input_tokens": 0,
        "output_tokens": output_count,
        "reasoning_output_tokens": output_count // 2,
        "total_tokens": input_count + output_count,
    }


def response(number, **overrides):
    return event(
        "token_usage_record",
        session_id="session", thread_id="thread", response_id=f"response-{number}",
        model="fixture-model", usage=counters(),
        turn_token_usage=counters(10 * number, 4 * number),
        # Cumulative thread totals include older turns; must never be summed.
        thread_token_usage=counters(100 + 10 * number, 40 + 4 * number),
        **overrides,
    )


def fixture(events):
    return [
        {"type": "session_meta", "payload": {"id": "thread", "unrelated": "private"} },
        event("task_started"),
        *events,
        event("task_complete", last_agent_message="never print this"),
    ]


class CodexExecutionObservationTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "rollout.jsonl"

    def write(self, events):
        self.path.write_text("".join(json.dumps(record) + "\n" for record in events))

    def observe(self, *, complete=True, identity="concrete"):
        return selected_observation(self.path, "thread", "turn", complete_attempt=complete, identity=identity)

    def assert_unknown(self, observation):
        self.assertEqual(observation["model"]["source"], "not_observed")
        self.assertIsNone(observation["model"]["id"])
        self.assertNotIn("metrics", observation)

    def test_completed_selected_turn_counts_only_exclusive_responses(self):
        other_thread = response(4)
        other_thread["payload"]["thread_id"] = "unrelated"
        other_thread["payload"]["root_turn_id"] = "different-root"
        other_turn = response(5)
        other_turn["payload"]["turn_id"] = "unrelated"
        self.write(fixture([response(1), response(1), other_thread, response(2), other_turn]))
        result = self.observe()
        self.assertEqual(result["model"]["source"], "native")
        self.assertEqual(result["model"]["id"], "fixture-model")
        self.assertEqual(result["metrics"]["counters"], {
            "input_tokens": 20, "cached_input_tokens": 10, "output_tokens": 8,
            "reasoning_tokens": 4, "model_invocations": 2,
        })
        self.assertEqual(result["metrics"]["scope"], "exclusive_attempt")
        self.assertNotIn("response-1", json.dumps(result))
        self.assertNotIn("private", json.dumps(result))
        self.assertNotIn("never print this", json.dumps(result))

    def test_alias_is_default_without_concrete_assertion(self):
        self.write(fixture([response(1)]))
        result = selected_observation(self.path, "thread", "turn", complete_attempt=True)
        self.assertEqual(result["model"]["identity"], "alias")

    def test_completion_and_attempt_attestation_required(self):
        records = fixture([response(1)])
        self.write(records)
        self.assert_unknown(self.observe(complete=False))
        self.write(records[:-1])
        self.assert_unknown(self.observe())

    def test_incomplete_cumulative_counters_are_unknown(self):
        self.write(fixture([response(2)]))  # response 1 missing
        self.assert_unknown(self.observe())

    def test_mixed_models_are_not_one_observation(self):
        changed = response(2)
        changed["payload"]["model"] = "different-model"
        self.write(fixture([response(1), changed]))
        self.assert_unknown(self.observe())

    def test_conflicting_duplicate_response_rejected(self):
        changed = response(1)
        changed["payload"]["model"] = "different-model"
        self.write(fixture([response(1), changed]))
        with self.assertRaisesRegex(ObservationError, "contradictory"):
            self.observe()

    def test_wrong_session_meta_rejected(self):
        self.write(fixture([response(1)]))
        with self.assertRaisesRegex(ObservationError, "session metadata"):
            selected_observation(self.path, "different-thread", "turn", complete_attempt=True)

    def test_malformed_selected_counters_rejected(self):
        record = response(1)
        record["payload"]["usage"]["input_tokens"] = True
        self.write(fixture([record]))
        with self.assertRaisesRegex(ObservationError, "counter"):
            self.observe()

    def test_late_response_and_duplicate_boundary_rejected(self):
        self.write(fixture([]) + [response(1)])
        with self.assertRaisesRegex(ObservationError, "outside"):
            self.observe()
        self.write(fixture([event("task_started"), response(1)]))
        with self.assertRaisesRegex(ObservationError, "start"):
            self.observe()

    def test_no_selected_usage_is_unknown(self):
        self.write(fixture([event("token_count", unrelated="private")]))
        self.assert_unknown(self.observe())

    def test_same_session_meta_repeat_is_allowed(self):
        records = fixture([response(1)])
        self.write([records[0], *records])
        self.assertEqual(self.observe()["model"]["source"], "native")

    def test_terminal_schema_compatibility(self):
        schema_path = Path(__file__).resolve().parent.parent / "schemas" / "execution-evidence.v1.schema.json"
        if not schema_path.exists():
            self.skipTest("requires integrated execution evidence schema")
        from jsonschema import Draft202012Validator, FormatChecker
        self.write(fixture([response(1)]))
        event = {
            "schema": "software-factory/execution-evidence/v1",
            "event": "terminal",
            "attempt_id": "fixture-attempt",
            "timestamp": "2026-12-06T12:00:00Z",
            "outcome": "completed",
            **self.observe(),
        }
        Draft202012Validator(json.loads(schema_path.read_text()), format_checker=FormatChecker()).validate(event)

    def test_malformed_json_does_not_echo_input(self):
        self.path.write_text('{"private prompt data"')
        command = [str(Path(__file__).with_name("codex_execution_observation.py")), str(self.path),
                   "--thread-id", "thread", "--turn-id", "turn", "--complete-attempt"]
        result = subprocess.run(command, text=True, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("private prompt data", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
