#!/usr/bin/env python3
"""Unit and CLI boundary tests for advisory lifecycle handoff reporting."""

import json
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from jsonschema import Draft202012Validator

from lifecycle_queue import EvidenceError, SCHEMA, report

BASE = "a" * 40
TIP = "b" * 40
NEXT_TIP = "c" * 40


def record(record_id="review-1", predecessor=None, stage="review", item="#17", candidate=TIP):
    result = {
        "schema": "software-factory/lifecycle-handoff/v1",
        "id": record_id,
        "predecessor": predecessor,
        "repository": "owner/repo",
        "item": item,
        "stage": stage,
        "base": BASE,
        "candidate": candidate,
        "contract": "tracker:contract-17",
        "gate_matrix": [{"stage": "tests", "result": "pass", "evidence": "tracker:gate-17"}],
        "findings": [],
        "claim": {"id": "claim-1", "locator": "tracker:claim-1"},
        "recovery_ref": "origin:refs/heads/recovery-17",
        "owners": {
            "implementation": "implementer",
            "review": "reviewer",
            "integration": "integrator",
            "cleanup": "coordinator",
        },
        "next_action": "Review exact candidate",
    }
    if stage == "repair":
        result["findings"] = [{"id": "finding-1", "evidence": "tracker:finding-1"}]
    if stage == "terminal":
        result["disposition"] = "landed"
    return result


def observation(candidate=TIP, claims="reconciled"):
    return {
        "repository": "owner/repo",
        "item": "#17",
        "base": BASE,
        "candidate": candidate,
        "source": "tracker:observed-tip",
        "claim_observation": claims,
    }


class LifecycleQueueTests(unittest.TestCase):
    def test_schema_is_valid(self):
        Draft202012Validator.check_schema(SCHEMA)

    def test_single_line_fields_reject_final_newline(self):
        for field in ("id", "candidate", "contract", "recovery_ref"):
            candidate = record()
            candidate[field] += "\n"
            with self.subTest(field=field), self.assertRaises(EvidenceError):
                report([candidate], [])

    def test_matching_observation_is_never_permission(self):
        result = report([record()], [observation()])
        row = result["reported_heads"][0]
        self.assertTrue(result["advisory"])
        self.assertEqual(result["coverage"], "supplied_records_only")
        self.assertEqual(row["currentness"], "matches_observation")
        self.assertEqual(row["claim_observation"], "reconciled")
        self.assertEqual(row["pickup"], "reconcile_current_candidate_and_claims")
        self.assertEqual(row["concerns"], [])

    def test_unknown_currentness_and_claim_are_not_assumed(self):
        row = report([record()], [])["reported_heads"][0]
        self.assertEqual(row["currentness"], "unknown")
        self.assertEqual(row["claim_observation"], "unknown")
        self.assertIn("currentness_unknown", row["concerns"])
        self.assertIn("claim_observation_unknown", row["concerns"])

    def test_stale_observation_does_not_reconcile_claim_for_wrong_tip(self):
        row = report([record()], [observation(NEXT_TIP)])["reported_heads"][0]
        self.assertEqual(row["currentness"], "stale")
        self.assertEqual(row["claim_observation"], "unknown")
        self.assertIn("currentness_stale", row["concerns"])

    def test_same_tip_handoff_identity_detects_superseded_stage(self):
        current = observation()
        current["handoff_id"] = "repair-1"
        row = report([record()], [current])["reported_heads"][0]
        self.assertEqual(row["currentness"], "stale")

    def test_claim_conflict_is_visible(self):
        row = report([record()], [observation(claims="conflict")])["reported_heads"][0]
        self.assertIn("claim_conflict", row["concerns"])
        self.assertEqual(row["pickup"], "reconcile_current_candidate_and_claims")

    def test_local_only_is_not_durable(self):
        local = record()
        local["recovery_ref"] = None
        row = report([local], [observation()])["reported_heads"][0]
        self.assertIn("local_only", row["concerns"])

    def test_lineage_order_and_identical_duplicates_do_not_matter(self):
        initial = record()
        repair = record("repair-1", "review-1", "repair")
        corrected = record("review-2", "repair-1", candidate=NEXT_TIP)
        result = report([corrected, initial, repair, deepcopy(initial)], [observation(NEXT_TIP)])
        self.assertEqual(result["observed_handoffs"], 3)
        self.assertEqual(result["stage_counts"], {"review": 1, "repair": 0, "terminal": 0})
        self.assertEqual([r["id"] for r in result["reported_heads"]], ["review-2"])

    def test_conflicting_duplicate_rejected(self):
        changed = record(candidate=NEXT_TIP)
        with self.assertRaisesRegex(EvidenceError, "conflicting duplicate"):
            report([record(), changed], [])

    def test_conflicting_current_observation_rejected(self):
        with self.assertRaisesRegex(EvidenceError, "conflicting current observation"):
            report([record()], [observation(), observation(NEXT_TIP)])

    def test_competing_heads_visible_even_with_stage_filter(self):
        repair = record("repair-1", "review-1", "repair")
        corrected = record("review-2", "review-1", candidate=NEXT_TIP)
        result = report([record(), repair, corrected], [observation()], "repair")
        self.assertEqual(result["observed_heads"], 2)
        self.assertEqual(result["stage_counts"], {"review": 1, "repair": 1, "terminal": 0})
        self.assertEqual(len(result["reported_heads"]), 1)
        self.assertIn("competing_heads", result["reported_heads"][0]["concerns"])

    def test_terminal_disposition_resolves_competing_active_head(self):
        repair = record("repair-1", "review-1", "repair")
        corrected = record("review-2", "review-1", candidate=NEXT_TIP)
        withdrawn = record("withdrawn-1", "repair-1", "terminal")
        withdrawn["disposition"] = "withdrawn"
        result = report([record(), repair, corrected, withdrawn], [observation(NEXT_TIP)], "review")
        self.assertEqual(result["stage_counts"], {"review": 1, "repair": 0, "terminal": 1})
        self.assertNotIn("competing_heads", result["reported_heads"][0]["concerns"])

    def test_competing_same_tip_needs_handoff_bound_claim_observation(self):
        repair = record("repair-1", "review-1", "repair")
        peer = record("review-2", "review-1")
        peer["claim"] = {"id": "claim-2", "locator": "tracker:claim-2"}
        records = [record(), repair, peer]
        result = report(records, [observation()], "repair")
        row = result["reported_heads"][0]
        self.assertEqual(row["currentness"], "matches_observation")
        self.assertEqual(row["claim_observation"], "unknown")
        self.assertIn("claim_observation_ambiguous", row["concerns"])
        bound = observation()
        bound["handoff_id"] = "repair-1"
        rows = report(records, [bound])["reported_heads"]
        by_id = {r["id"]: r for r in rows}
        self.assertEqual(by_id["repair-1"]["claim_observation"], "reconciled")
        self.assertEqual(by_id["review-2"]["claim_observation"], "unknown")

    def test_terminal_requires_exact_predecessor_revision(self):
        terminal = record("landed-1", "review-1", "terminal", candidate=NEXT_TIP)
        with self.assertRaisesRegex(EvidenceError, "terminal handoff"):
            report([record(), terminal], [])
        terminal["candidate"] = TIP
        terminal["base"] = NEXT_TIP
        with self.assertRaisesRegex(EvidenceError, "terminal handoff"):
            report([record(), terminal], [])
        with self.assertRaises(EvidenceError):
            report([record("terminal-root", None, "terminal")], [])

    def test_missing_predecessor_propagates_to_head(self):
        repair = record("repair-1", "unavailable-ancestor", "repair")
        corrected = record("review-2", "repair-1", candidate=NEXT_TIP)
        result = report([corrected, repair], [observation(NEXT_TIP)])
        self.assertIn("incomplete_lineage", result["reported_heads"][0]["concerns"])

    def test_cycle_and_cross_item_lineage_rejected(self):
        with self.assertRaisesRegex(EvidenceError, "cyclic"):
            report([record("a", "b"), record("b", "a")], [])
        with self.assertRaisesRegex(EvidenceError, "crosses item"):
            report([record(), record("b", "review-1", item="#18")], [])

    def test_terminal_never_queues_candidate(self):
        terminal = record("landed-1", "review-1", "terminal")
        result = report([terminal, record()], [])
        self.assertEqual(result["stage_counts"], {"review": 0, "repair": 0, "terminal": 1})
        self.assertEqual(result["reported_heads"][0]["pickup"], "no_candidate_pickup")

    def test_invalid_records_rejected(self):
        broken = [
            {"candidate": "short"},
            {"base": TIP},
            {"unexpected": "value"},
            {"gate_matrix": []},
            {"recovery_ref": "origin:refs/heads/.."},
            {"disposition": "landed"},
            {"stage": "repair"},
            {"stage": "terminal"},
        ]
        for fields in broken:
            with self.subTest(fields=fields):
                with self.assertRaises(EvidenceError):
                    report([{**record(), **fields}], [])

    def test_cli_json_validation_and_reporting(self):
        script = Path(__file__).with_name("lifecycle_queue.py")
        with tempfile.TemporaryDirectory() as directory:
            records = Path(directory) / "handoffs.json"
            records.write_text(json.dumps([record()]))
            command = [sys.executable, str(script), str(records), "--stage", "review"]
            proc = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["stage_counts"]["review"], 1)
            records.write_text('[{"id":"first","id":"second"}]')
            bad = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(bad.returncode, 2)
            self.assertIn("duplicate JSON key", bad.stderr)


if __name__ == "__main__":
    unittest.main()
