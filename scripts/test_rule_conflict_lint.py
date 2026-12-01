import sys
import tempfile
import unittest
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


if __name__ == "__main__":
    unittest.main()
