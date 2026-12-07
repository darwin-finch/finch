#!/usr/bin/env python3
"""Exercise the local inventory through CLI calls against real Git worktrees."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import uuid

from test_local_workspace_state import record

SCRIPT = Path(__file__).with_name("workspace_state.py")


class Inventory(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", "commit", "-qm", "fixture", "--allow-empty")
        self.worktree = self.root / "detached workspace"
        self.git("worktree", "add", "-q", "--detach", str(self.worktree))
        self.state = self.repo / ".git/software-factory/workspaces"
        self.payload = self.root / "input.json"
        self.record = record()
        self.record.update(repository=str(self.repo), worktree=str(self.worktree),
                           base=self.git("rev-parse", "HEAD").strip(), machine_id=self.cli("machine-id").stdout.strip())
        self.save()

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args], text=True)

    def command(self, *args, repo=None):
        return [sys.executable, str(SCRIPT), "--repo", str(repo or self.repo), *map(str, args)]

    def cli(self, *args, repo=None, ok=True):
        result = subprocess.run(self.command(*args, repo=repo), capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        return result

    def save(self):
        self.payload.write_text(json.dumps(self.record))

    def write(self, *args, ok=True):
        return self.cli("write", self.payload, "--writer", "codex/fixture", *args, ok=ok)

    def report(self):
        return json.loads(self.cli("report", repo=self.worktree).stdout)

    def test_detached_shared_identity_and_private_permissions(self):
        result = json.loads(self.write().stdout)
        observed = self.report()
        self.assertEqual(observed["records"][0]["digest"], result["digest"])
        self.assertEqual(observed["records"][0]["record"]["branch"], None)
        self.assertEqual(observed["orphan_worktrees"], [])
        self.assertTrue(observed["worktrees"][0]["primary"])
        self.assertTrue(observed["worktrees"][1]["detached"])
        if os.name == "posix":
            for path in (self.state, self.state.parent, Path(result["file"]), self.state.parent / "machine-id"):
                self.assertEqual(path.stat().st_mode & 0o077, 0)
        self.assertEqual(self.cli("machine-id", repo=self.worktree).stdout.strip(), self.record["machine_id"])

    def test_concurrent_replacement_and_conflicts(self):
        initial = json.loads(self.write().stdout)
        path = Path(initial["file"])
        old = path.read_bytes()
        self.write(ok=False)  # no implicit replacement
        self.write("--expected-digest", "0" * 64, ok=False)
        self.assertEqual(path.read_bytes(), old)
        commands = []
        for index in range(2):
            candidate = self.root / f"candidate-{index}.json"
            self.record["resume"]["next_action"] = f"candidate-{index}"
            candidate.write_text(json.dumps(self.record))
            commands.append(self.command("write", candidate, "--writer", f"fixture-{index}", "--expected-digest", initial["digest"]))
        workers = [subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for cmd in commands]
        results = [worker.communicate() for worker in workers]
        self.assertEqual(sum(worker.returncode == 0 for worker in workers), 1, results)
        self.assertIn(json.loads(path.read_text())["resume"]["next_action"], {"candidate-0", "candidate-1"})
        self.assertEqual(self.report()["locks"], [])

    def test_lock_is_visible_and_never_stolen(self):
        initial = json.loads(self.write().stdout)
        lock = Path(initial["file"]).with_suffix(".lock")
        lock.write_text("stale lock fixture")
        self.write("--expected-digest", initial["digest"], ok=False)
        self.assertEqual(lock.read_text(), "stale lock fixture")
        self.assertEqual(self.report()["locks"], [str(lock)])

    def test_missing_duplicate_invalid_orphan_records(self):
        self.assertEqual(self.report()["orphan_worktrees"], [str(self.worktree)])
        first = json.loads(self.write().stdout)
        self.record["workspace_id"] = str(uuid.uuid4())
        self.save()
        self.write()
        bad = self.state / "invalid.json"
        bad.write_text("not JSON")
        bad.chmod(0o600)
        observed = self.report()
        self.assertEqual(len(observed["invalid_records"]), 1)
        self.assertEqual(len(observed["duplicate_records"]), 1)
        self.git("worktree", "remove", str(self.worktree))
        observed = json.loads(self.cli("report").stdout)
        self.assertEqual(len(observed["missing_worktrees"]), 2)
        self.assertEqual(observed["orphan_worktrees"], [])
        # A valid recorded identity can still transition to recovery after loss.
        self.payload.write_bytes(Path(first["file"]).read_bytes())
        self.record = json.loads(self.payload.read_text())
        self.record["state"] = "recovery_needed"
        self.save()
        self.write("--expected-digest", first["digest"])

    def test_reoccupied_missing_workspace_allows_recovery_not_active(self):
        initial = json.loads(self.write().stdout)
        self.git("worktree", "remove", str(self.worktree))
        self.worktree.mkdir()
        self.assertIn(self.record["workspace_id"], self.report_from_primary()["missing_worktrees"])
        self.write("--expected-digest", initial["digest"], ok=False)
        self.record["state"] = "recovery_needed"
        self.save()
        self.write("--expected-digest", initial["digest"])

    def report_from_primary(self):
        return json.loads(self.cli("report").stdout)

    def test_validation_and_clone_identity_are_required(self):
        self.record["base"] = "not a commit"
        self.save()
        self.cli("validate", self.payload, ok=False)
        self.write(ok=False)
        self.record["base"] = self.git("rev-parse", "HEAD").strip()
        self.record["updated_at"] = "2026-02-31T10:00:00Z"
        self.save()
        self.cli("validate", self.payload, ok=False)
        self.record["updated_at"] = self.record["created_at"]
        self.record["repository"] = str(self.root)
        self.save()
        self.cli("validate", self.payload)
        self.write(ok=False)
        self.record["repository"] = str(self.repo)
        self.record["worktree"] = str(self.repo)
        self.save()
        self.write(ok=False)
        self.record["worktree"] = str(self.worktree)
        self.record["machine_id"] = "foreign machine"
        self.save()
        self.write(ok=False)


if __name__ == "__main__":
    unittest.main()
