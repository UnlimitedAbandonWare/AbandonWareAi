import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

# [WHY 2026-10-25] `python -B -m unittest <path>` from the repo root imports
# [WHY 2026-10-25] this file as a namespace-package member, so the test's own
# [WHY 2026-10-25] directory never lands on sys.path; insert it and the repo
# [WHY 2026-10-25] root from __file__ so the imports below work under every
# [WHY 2026-10-25] documented invocation (04a006d9 wave5 convention).
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # repo root
sys.path.insert(0, str(Path(__file__).resolve().parent))      # sibling modules

import rule_conflict_lint as m


class RuleConflictLintTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "docs" / "agents-rules").mkdir(parents=True)
        (self.root / "docs" / "agents-rules" / "DEMO1-RULE-SUPERSEDE-LEDGER.md").write_text(
            "# L\n| t | old | new |\n|---|---|---|\n| effort | x | y |\n", encoding="utf-8")
        (self.root / "AGENTS.md").write_text(
            "- 기본 `medium`, `ultra` 금지. **[SUPERSEDED x]**\n"
            "- Codex credits → paid API → free\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_marked_passes_unmarked_warns(self):
        res = m.scan(self.root)
        statuses = {(x["line"], x["status"]) for x in res}
        self.assertIn((1, "PASS"), statuses)
        self.assertIn((2, "WARN"), statuses)

    def test_ledger_excluded_and_topics_parsed(self):
        res = m.scan(self.root)
        self.assertFalse(any(x["file"].endswith("LEDGER.md") for x in res))
        self.assertEqual(m.ledger_topics(self.root), ["effort"])

    def test_clean_tree_exit(self):
        for x in list((self.root / "docs" / "agents-rules").glob("*.md")):
            pass
        (self.root / "AGENTS.md").write_text("- nothing conflicting\n", encoding="utf-8")
        res = m.scan(self.root)
        self.assertFalse(any(x["status"] == "WARN" for x in res))

    def test_dispatch_choices_are_not_a_medium_default(self):
        choices = "`-Effort low|medium|high|ultra`"
        (self.root / "AGENTS.md").write_text(
            f"Use {choices} when selecting a tier.\n"
            f"{choices} 기본 `medium`\n"
            f"{choices} ultra 금지\n"
            f"{choices} effort=medium\n"
            "-Effort medium\n", encoding="utf-8")
        self.assertEqual([(row["line"], row["pattern"]) for row in m.scan(self.root)],
                         [(n, "effort-medium-ultra-ban") for n in (2, 3, 4, 5)])

    def test_active_handoff_and_hardcoded_dispatch_cap_are_checked(self):
        pack = self.root / "data/agent-handoff/DOT_MEMORY_PACK.md"
        pack.parent.mkdir(parents=True)
        pack.write_text("- Devin one at a time.\n", encoding="utf-8")
        (self.root / "AGENTS.md").write_text("- The pc_codex_gate.ps1 cap is fixed at 10.\n", encoding="utf-8")
        self.assertEqual({x["pattern"] for x in m.scan(self.root) if x["status"] == "WARN"},
                         {"devin-single-or-sequential", "fixed-live-cap"})

    def test_process_execution_mode_and_security_bypass_are_distinct(self):
        (self.root / "AGENTS.md").write_text(
            "whitelist bypass forbidden\n-ExecutionPolicy Bypass forbidden\n", encoding="utf-8")
        self.assertEqual([(row["line"], row["pattern"]) for row in m.scan(self.root)], [(2, "bypass-forbidden")])
        digest = sha256(b"-ExecutionPolicy Bypass forbidden").hexdigest()
        self.assertEqual(m.scan(self.root, {("AGENTS.md", 2): digest})[0]["status"], "PASS")
        self.assertEqual(m.scan(self.root, {("AGENTS.md", 2): "0" * 64})[0]["status"], "WARN")


if __name__ == "__main__":
    unittest.main()
