#!/usr/bin/env python3
"""Evidence report scenarios and emitter boundary tests."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

from execution_evidence import (
    EvidenceError, SCHEMA, SCHEMA_ID, classify_route, load_records, reconcile, summarize, validate_event,
)

SCRIPT = Path(__file__).with_name("execution_evidence.py")
WHEN = "2026-11-30T00:00:00Z"


def intent(attempt="a1", **changes):
    return {
        "schema": SCHEMA_ID,
        "event": "intent",
        "attempt_id": attempt,
        "task_id": "t1",
        "item": "owner/repo#7",
        "stage": "review",
        "harness": "test-harness",
        "requested_lane": "strong",
        "resolved_model": "model-one",
        "model_identity": "concrete",
        "resolution": "explicit",
        "timestamp": WHEN,
        **changes,
    }


def terminal(attempt="a1", **changes):
    return {
        "schema": SCHEMA_ID,
        "event": "terminal",
        "attempt_id": attempt,
        "timestamp": WHEN,
        "outcome": "completed",
        "model": {
            "source": "native",
            "id": "model-one",
            "identity": "concrete",
            "provenance": "native-event:test-1",
        },
        **changes,
    }


def absent_model():
    return {"source": "not_observed", "id": None, "identity": "unknown", "provenance": None}


def metrics(**counters):
    return {
        "source": "native",
        "provenance": "native-event:metrics-1",
        "definition": "native-counters-v1",
        "scope": "exclusive_attempt",
        "counters": counters,
    }


class EvidenceTests(unittest.TestCase):
    def test_schema(self):
        Draft202012Validator.check_schema(SCHEMA)
        validate_event(intent())
        validate_event(terminal())
        validate_event(terminal(model=absent_model()))
        invalid = [
            intent(stage="wrong"),
            intent(model_identity="unknown"),
            intent(resolution="unavailable"),
            intent(timestamp="2026-11-30"),
            intent(prompt="not telemetry"),
            terminal(model={**absent_model(), "id": "guessed"}),
            terminal(model={**terminal()["model"], "provenance": None}),
            terminal(metrics={**metrics(input_tokens=2), "scope": "cumulative_session"}),
            terminal(metrics=metrics(output_tokens=-2)),
            terminal(metrics=metrics(output_tokens=True)),
            terminal(metrics=metrics()),
            intent(attempt_id="a1\n"),
            intent(resolved_model="model-one\n"),
            terminal(metrics={**metrics(input_tokens=2), "provenance": "codex-rollout:thread=thread1:turn=turn1:token_usage_record\n"}),
        ]
        for event in invalid:
            with self.subTest(event=event):
                with self.assertRaises(EvidenceError):
                    validate_event(event)

    def test_route_evidence_distinguishes_mismatch_fallback_and_unknown(self):
        i = intent()
        self.assertEqual(classify_route(i, terminal()), "matched")
        different = {**terminal()["model"], "id": "model-two"}
        self.assertEqual(classify_route(i, terminal(model=different)), "mismatch")
        self.assertEqual(classify_route(i, terminal(model={**different, "source": "reported"})), "reported")
        self.assertEqual(classify_route(i, terminal(model={**different, "identity": "alias"})), "not_comparable")
        self.assertEqual(classify_route(intent(model_identity="alias"), terminal()), "not_comparable")
        self.assertEqual(classify_route(intent(resolution="unavailable", model_identity="unknown", resolved_model=None), terminal()), "not_comparable")
        self.assertEqual(classify_route(i, terminal(model=absent_model())), "not_observed")
        self.assertEqual(classify_route(i, None), "outstanding")
        report = summarize([intent(resolution="inherited"), terminal()])
        cohort = report["cohorts"][0]
        self.assertEqual(cohort["resolutions"], {"inherited": 1})
        self.assertEqual(cohort["route_comparisons"], {"matched": 1})

    def test_attempt_denominator_and_missing_terminal_vs_missing_model(self):
        report = summarize([
            terminal("orphan"), terminal("failed", outcome="scheduling_failed", model=absent_model()),
            intent("outstanding"), intent("failed"),
            terminal("unknown", model=absent_model()), intent("unknown"),
            intent("resumed", resumes_attempt="prior-export"),
        ])
        coverage = report["coverage"]
        self.assertEqual(coverage["intent_attempts"], 4)
        self.assertEqual(coverage["terminal_attempts_with_intent"], 2)
        self.assertEqual(coverage["outstanding_attempts"], ["outstanding", "resumed"])
        self.assertEqual(coverage["terminals_without_intent"], ["orphan"])
        self.assertEqual(coverage["resumes_without_prior_intent"], ["resumed"])
        self.assertEqual(report["cohorts"][0]["outcomes"], {
            "outstanding": 2, "scheduling_failed": 1, "completed": 1,
        })
        self.assertEqual(report["cohorts"][0]["route_comparisons"], {
            "outstanding": 2, "not_observed": 2,
        })

    def test_deduplicates_identical_records_rejects_conflicting_data(self):
        i, t = intent(), terminal()
        report = summarize([i, t, copy.deepcopy(i), copy.deepcopy(t)])
        self.assertEqual(report["coverage"]["duplicate_records"], 2)
        self.assertEqual(report["coverage"]["intent_attempts"], 1)
        with self.assertRaisesRegex(EvidenceError, "conflicting intent"):
            reconcile([i, {**i, "resolution": "inherited"}])
        with self.assertRaisesRegex(EvidenceError, "conflicting terminal"):
            reconcile([t, {**t, "outcome": "failed"}])

    def test_canonical_native_turn_has_only_one_attempt_owner(self):
        provenance = "codex-rollout:thread=thread1:turn=turn1:token_usage_record"
        first = terminal("a1", model={**terminal()["model"], "provenance": provenance},
                         metrics={**metrics(input_tokens=12), "provenance": provenance})
        second = {**first, "attempt_id": "a2"}
        with self.assertRaisesRegex(EvidenceError, "conflicting native observation attribution"):
            summarize([intent("a1"), first, intent("a2"), second])
        # Cross-cohort, orphan and model-vs-metrics observations still share the
        # one native turn; grouping is not the attribution boundary.
        with self.assertRaisesRegex(EvidenceError, "conflicting native observation attribution"):
            summarize([intent("a1"), first, intent("a2", stage="repair"), second])
        with self.assertRaisesRegex(EvidenceError, "conflicting native observation attribution"):
            reconcile([first, terminal("a2", model=absent_model(),
                                       metrics={**metrics(input_tokens=12), "provenance": provenance})])
        report = summarize([intent("a1"), first, copy.deepcopy(first)])
        self.assertEqual(report["coverage"]["duplicate_records"], 1)
        self.assertEqual(report["cohorts"][0]["metrics"][0]["counters"]["input_tokens"]["sum"], 12)
        other = "codex-rollout:thread=thread1:turn=turn2:token_usage_record"
        distinct = terminal("a2", model={**terminal()["model"], "provenance": other},
                            metrics={**metrics(input_tokens=2), "provenance": other})
        report = summarize([intent("a1"), first, intent("a2"), distinct])
        self.assertEqual(report["cohorts"][0]["metrics"][0]["counters"]["input_tokens"]["sum"], 14)

    def test_resume_lineage(self):
        self.assertEqual(
            summarize([intent("a2", resumes_attempt="a1"), intent("a1")])["coverage"]["intent_attempts"], 2
        )
        with self.assertRaisesRegex(EvidenceError, "cannot resume itself"):
            validate_event(intent(resumes_attempt="a1"))
        with self.assertRaisesRegex(EvidenceError, "changes task"):
            reconcile([intent("a1"), intent("a2", resumes_attempt="a1", task_id="t2")])
        with self.assertRaisesRegex(EvidenceError, "cycle"):
            reconcile([intent("a1", resumes_attempt="a2"), intent("a2", resumes_attempt="a1")])

    def test_metrics_stay_partitioned_and_missing_is_not_zero(self):
        report = summarize([
            intent("a1"), terminal("a1", metrics=metrics(input_tokens=20, elapsed_ms=30)),
            intent("a2"), terminal("a2", metrics=metrics(input_tokens=0, output_tokens=2, elapsed_ms=10)),
            intent("a3"), terminal("a3"),
            intent("a4"), terminal("a4", model=absent_model(), metrics=metrics(input_tokens=100)),
            intent("a5"), terminal("a5", model=absent_model(), metrics=metrics(input_tokens=50)),
            intent("b1", harness="other"), terminal("b1", metrics=metrics(input_tokens=200)),
            intent("c1"), terminal("c1", metrics={**metrics(input_tokens=5), "source": "reported"}),
        ])
        other, cohort = report["cohorts"]
        self.assertEqual(other["metrics"][0]["counters"]["input_tokens"]["sum"], 200)
        self.assertEqual(cohort["intent_attempts"], 6)
        self.assertEqual(cohort["metrics_attempts"], 5)
        native = next(row for row in cohort["metrics"] if
                      row["model_source"] == "native" and row["metrics_source"] == "native")
        self.assertEqual(native["counters"]["input_tokens"], {"observed_attempts": 2, "sum": 20})
        self.assertEqual(native["counters"]["output_tokens"], {"observed_attempts": 1, "sum": 2})
        self.assertEqual(native["counters"]["elapsed_ms"]["sum"], 40)
        self.assertEqual(
            {row["isolated_attempt"] for row in cohort["metrics"] if row["model_source"] == "not_observed"},
            {"a4", "a5"},
        )

    def test_attempt_metrics_and_provenance_remain_attributable(self):
        rows = [
            intent("a1", round_id="round1", perspectives=["shape"], claim_id="claim-1",
                   agent_role="strong", reasoning_effort="high", inherited_history=False),
            terminal("a1", metrics=metrics(input_tokens=10)),
            intent("a2", round_id="round2", perspectives=["shape"]),
            terminal("a2", metrics=metrics(input_tokens=20)),
        ]
        report = summarize(rows)
        first = report["attempts"][0]
        self.assertEqual(first["round_id"], "round1")
        self.assertEqual(first["metrics"]["counters"]["input_tokens"], 10)
        self.assertEqual(first["metrics"]["provenance"], "native-event:metrics-1")
        self.assertEqual(first["model_observation"], terminal()["model"])
        self.assertEqual(first["intent_timestamp"], WHEN)
        self.assertEqual(first["terminal_timestamp"], WHEN)
        self.assertEqual(first["claim_id"], "claim-1")
        self.assertEqual(first["agent_role"], "strong")
        self.assertFalse(first["inherited_history"])
        swapped = copy.deepcopy(rows)
        swapped[1]["metrics"], swapped[3]["metrics"] = swapped[3]["metrics"], swapped[1]["metrics"]
        self.assertEqual(report["cohorts"], summarize(swapped)["cohorts"])
        self.assertNotEqual(report, summarize(swapped))

    def test_scheduling_failure_cannot_claim_worker_observations(self):
        with self.assertRaises(EvidenceError):
            validate_event(terminal(outcome="scheduling_failed"))
        with self.assertRaises(EvidenceError):
            validate_event(terminal(outcome="scheduling_failed", model=absent_model(),
                                    metrics=metrics(input_tokens=100)))
        with self.assertRaises(EvidenceError):
            validate_event(terminal(outcome="scheduling_failed", model=absent_model(),
                                    metrics=metrics(model_invocations=1)))
        validate_event(terminal(outcome="scheduling_failed", model=absent_model(),
                                metrics=metrics(elapsed_ms=100, input_tokens=0)))

    def test_timestamp_disagreement_warns_but_does_not_select_or_reject(self):
        earlier = "2026-11-29T23:59:00Z"
        rows = [
            intent("a1"), terminal("a1", timestamp=earlier),
            intent("a2", timestamp=earlier, resumes_attempt="a1"),
            intent("a3", timestamp=earlier, resumes_attempt="a2"), terminal("a2"),
        ]
        report = summarize(rows)
        self.assertEqual(report, summarize(list(reversed(rows))))
        self.assertEqual(report["coverage"]["timestamp_warnings"], [
            {"attempt_id": "a1", "kind": "terminal_before_intent"},
            {"attempt_id": "a2", "kind": "resume_before_previous_intent", "previous_attempt": "a1"},
            {"attempt_id": "a3", "kind": "resume_before_previous_terminal", "previous_attempt": "a2"},
        ])

    def test_counter_definitions_are_not_combined(self):
        report = summarize([
            intent("a1"), terminal("a1", metrics=metrics(input_tokens=10)),
            intent("a2"), terminal("a2", metrics={**metrics(input_tokens=20), "definition": "other-counters-v1"}),
        ])
        cohorts = report["cohorts"][0]["metrics"]
        self.assertEqual(len(cohorts), 2)
        self.assertEqual(
            {row["metrics_definition"]: row["counters"]["input_tokens"]["sum"] for row in cohorts},
            {"native-counters-v1": 10, "other-counters-v1": 20},
        )

    def test_finding_observations_are_deduplicated_without_inferring_authority(self):
        def verifier(attempt, finding, **changes):
            return intent(
                attempt, stage="finding_verification", candidate="a" * 40,
                finding_id=finding, round_id="r1", perspectives=["correctness"], **changes,
            )
        report = summarize([
            verifier("a1", "finding1"), terminal("a1", finding_disposition="confirmed_product"),
            verifier("a2", "finding1"), terminal("a2", finding_disposition="confirmed_product"),
            verifier("a3", "finding2"), terminal("a3", finding_disposition="disproved"),
            verifier("a4", "finding2"), terminal("a4", finding_disposition="plausible"),
            verifier("a5", "finding3"),
            verifier("a6", "finding4"), terminal("a6"),
        ])
        observed = report["finding_observations"]
        self.assertEqual(observed["unique_finding_observations"], 2)
        self.assertEqual(observed["counts"], {"confirmed_product": 1})
        self.assertEqual(observed["verification_attempts_without_disposition"], ["a5", "a6"])
        self.assertEqual(observed["conflicting_observations"][0]["finding_id"], "finding2")
        self.assertEqual(report["attempts"][0]["round_id"], "r1")
        with self.assertRaisesRegex(EvidenceError, "needs a completed verifier"):
            reconcile([intent(), terminal(finding_disposition="disproved")])

    def test_local_journals_and_export(self):
        def run(*args):
            return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True)
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            path = run("journal-path", "--session", "session-1", "--repo", str(repo))
            self.assertEqual(path.returncode, 0, path.stderr)
            journal = Path(path.stdout.strip())
            self.assertEqual(journal, repo.resolve() / ".git" / "software-factory" / "execution-evidence-v1" / "session-1.jsonl")
            self.assertFalse(journal.parent.exists())
            self.assertEqual(run("journal-path", "--session", "../bad", "--repo", str(repo)).returncode, 1)
            journal.parent.mkdir(parents=True)
            journal.write_text(json.dumps(intent()) + "\n" + json.dumps(terminal()) + "\n")
            other = journal.with_name("session-2.jsonl")
            other.write_text(json.dumps(intent("a2")) + "\n")
            report = run("report", "--local", "--repo", str(repo))
            self.assertEqual(report.returncode, 0, report.stderr)
            self.assertEqual(json.loads(report.stdout)["coverage"]["intent_attempts"], 2)
            export = run("export", "--local", "--repo", str(repo), str(journal))
            self.assertEqual(export.returncode, 0, export.stderr)
            self.assertEqual(len(json.loads(export.stdout)), 3)

    def test_input_formats_and_no_silent_bad_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "records"
            for content in [
                json.dumps([intent(), terminal()], indent=2),
                json.dumps(intent()) + "\n" + json.dumps(terminal()) + "\n",
            ]:
                path.write_text(content)
                self.assertEqual(summarize(load_records(path))["coverage"]["intent_attempts"], 1)
            path.write_text('{"event": "intent", "event": "terminal"}')
            with self.assertRaisesRegex(EvidenceError, "duplicate JSON"):
                load_records(path)
            path.write_text(json.dumps(intent()) + "\n{malformed}\n")
            with self.assertRaisesRegex(EvidenceError, "invalid JSON"):
                load_records(path)

    def test_cli_emits_and_reports_journal(self):
        def run(*args):
            return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True)

        i = run(
            "intent", "--attempt-id", "a1", "--task-id", "t1", "--harness", "codex",
            "--item", "repo/name#1", "--stage", "implementation", "--requested-lane", "default",
            "--resolution", "unavailable", "--no-inherited-history",
        )
        self.assertEqual(i.returncode, 0, i.stderr)
        self.assertFalse(json.loads(i.stdout)["inherited_history"])
        t = run("terminal", "--attempt-id", "a1", "--outcome", "scheduling_failed")
        self.assertEqual(t.returncode, 0, t.stderr)
        self.assertEqual(json.loads(t.stdout)["model"], absent_model())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "journal.jsonl"
            path.write_text(i.stdout + t.stdout)
            validated = run("validate", str(path))
            self.assertEqual(validated.returncode, 0, validated.stderr)
            report = run("report", str(path))
            self.assertEqual(report.returncode, 0, report.stderr)
            self.assertEqual(json.loads(report.stdout)["cohorts"][0]["outcomes"], {"scheduling_failed": 1})
            path.write_text(i.stdout + t.stdout + json.dumps(terminal(outcome="failed")) + "\n")
            bad = run("validate", str(path))
            self.assertEqual(bad.returncode, 1)
            self.assertIn("conflicting terminal", bad.stderr)


if __name__ == "__main__":
    unittest.main()
