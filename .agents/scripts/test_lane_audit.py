#!/usr/bin/env python3
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import lane_audit


class LaneAuditTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"
        self.home = self.root / "home"
        self.repo.mkdir()
        self.home.mkdir()

    def write(self, root, path, content):
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)

    def row(self, harness, lane="strong", env=None):
        report = lane_audit.audit(harness, self.repo, self.home, env or {})
        row = next(row for row in report["lanes"] if row["lane"] == lane)
        self.assertIsNone(row["observed_model"])
        self.assertEqual(row["observation"], "not_observed")
        return row

    def test_codex_named_definition_and_default_fallback(self):
        self.write(self.repo, ".codex/agents/cheap.toml",
                   'name = "cheap"\ndescription = "Fixture"\ndeveloper_instructions = "Fixture"\nmodel = "fixture-cheap"\n')
        self.write(self.home, ".codex/config.toml",
                   '[agents]\ndefault_subagent_model = "fixture-default"\n')
        self.assertEqual(self.row("codex", "cheap")["configured_model"], "fixture-cheap")
        fallback = self.row("codex")
        self.assertEqual(fallback["status"], "fallback_configured")
        self.assertEqual(fallback["configured_model"], "fixture-default")
        self.assertEqual(fallback["definitions"], {})

    def test_missing_definitions_are_visible(self):
        self.assertEqual(self.row("codex")["status"], "inherit")
        self.assertEqual(self.row("codex")["definitions"], {})

    def test_codex_conflict_and_invalid_definition_are_unknown(self):
        for root in (self.home, self.repo):
            self.write(root, ".codex/agents/strong.toml",
                       'name = "strong"\ndescription = "Fixture"\ndeveloper_instructions = "Fixture"\nmodel = "fixture-model"\n')
        self.assertEqual(self.row("codex")["status"], "unknown")
        self.write(self.repo, ".codex/agents/strong.toml", 'name = "other"\n')
        self.assertEqual(self.row("codex")["status"], "unknown")

    def test_claude_project_precedes_user_and_force_is_uncertain(self):
        for root, model in ((self.home, "fixture-user"), (self.repo, "fixture-project")):
            self.write(root, ".claude/agents/strong.md", f"---\nname: strong\ndescription: Fixture\nmodel: '{model}'\n---\nsecret instructions")
        self.assertEqual(self.row("claude-code")["configured_model"], "fixture-project")
        self.assertEqual(self.row("claude-code", env={"CLAUDE_CODE_SUBAGENT_MODEL_FORCE": "1"})["status"], "unknown")

    def test_claude_inherit_and_env_fallback(self):
        self.write(self.repo, ".claude/agents/strong.md", "---\nname: strong\ndescription: Fixture\nmodel: inherit\n---\n")
        self.assertEqual(self.row("claude-code", env={"CLAUDE_CODE_SUBAGENT_MODEL": "fixture-default"})["status"], "inherit")
        self.assertEqual(self.row("claude-code", "cheap", {"CLAUDE_CODE_SUBAGENT_MODEL": "fixture-default"})["status"], "fallback_configured")

    def test_claude_complex_and_invalid_frontmatter_is_unknown(self):
        for text in ("---\nname: strong\ndescription: Fixture\nmodel: *alias\n---\n",
                     "---\nname: strong\ndescription: Fixture\nmodel: first\nmodel: second\n---\n",
                     "not frontmatter"):
            self.write(self.repo, ".claude/agents/strong.md", text)
            self.assertEqual(self.row("claude-code")["status"], "unknown")

    def test_markdown_rejects_nonstring_models_and_malformed_grammar(self):
        prefix = "---\nname: strong\ndescription: Fixture\n"
        for harness, directory in (("claude-code", ".claude"), ("grok-build", ".grok")):
            for tail in (
                "model: null", "model: true", "model: false", "model: yes",
                "model: 123", "model: 1e3", "model:fixture",
                "model: fixture-model\nnot valid YAML",
                "model: fixture-model\nother:missing-separator",
                "model: fixture-model\nother: nested: invalid",
                "model: fixture-model\nother: [unsupported",
                "model: fixture-model\nother:    ",
                "model: fixture-model\nother: >\n  folded",
                "model: fixture-model\n  nested: unsupported",
                "model: fixture-model\nother: first\nother: duplicate",
            ):
                with self.subTest(harness=harness, tail=tail):
                    self.write(self.repo, f"{directory}/agents/strong.md", prefix + tail + "\n---\n")
                    row = self.row(harness)
                    self.assertEqual(row["status"], "unknown")
                    self.assertIsNone(row["configured_model"])

    def test_markdown_preserves_quoted_string_models(self):
        for harness, directory in (("claude-code", ".claude"), ("grok-build", ".grok")):
            for value, expected in (("'null'", "null"), ('"123"', "123"), ('"fixture-model"', "fixture-model")):
                with self.subTest(harness=harness, value=value):
                    self.write(self.repo, f"{directory}/agents/strong.md",
                               f"---\nname: strong\ndescription: 'Fixture: audit'\n# comment\nmodel: {value}\nbackground: false\n---\n")
                    self.assertEqual(self.row(harness)["configured_model"], expected)

    def test_grok_user_pin_but_not_project_pin(self):
        self.write(self.repo, ".grok/agents/strong.md", "---\nname: strong\ndescription: Fixture\n---\n")
        self.write(self.home, ".grok/config.toml", '[subagents.models]\nstrong = "fixture-strong"\n')
        self.assertEqual(self.row("grok-build")["configured_model"], "fixture-strong")
        self.write(self.repo, ".grok/config.toml", '[subagents.models]\nstrong = "ignored-project"\n')
        self.assertEqual(self.row("grok-build")["status"], "unknown")

    def test_antigravity_is_not_invented(self):
        self.assertEqual(self.row("antigravity")["status"], "unknown")

    def test_cli_json_does_not_echo_raw_config_or_auth(self):
        self.write(self.repo, ".codex/config.toml", '[agents]\ndefault_subagent_model = "fixture-default"\n[auth]\nsecret = "never-print-me"\n')
        self.write(self.home, ".codex/auth.json", "more-secret")
        completed = subprocess.run([str(Path(lane_audit.__file__)), "--harness", "codex",
                                    "--repo-root", str(self.repo), "--home", str(self.home)],
                                   text=True, capture_output=True, check=True)
        self.assertNotIn("never-print-me", completed.stdout + completed.stderr)
        self.assertNotIn("more-secret", completed.stdout + completed.stderr)
        self.assertEqual(len(json.loads(completed.stdout)["lanes"]), 3)


if __name__ == "__main__":
    unittest.main()
