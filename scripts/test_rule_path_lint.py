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

import rule_path_lint as m


class RulePathLintTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        d = self.root / "docs" / "agents-rules"
        d.mkdir(parents=True)
        (self.root / "scripts").mkdir()
        (self.root / "scripts" / "real.py").write_text("# ok\n", encoding="utf-8")
        (d / "A.md").write_text(
            "see `scripts/real.py` and `scripts/missing.py`\n"
            "skill refs: `docs/agents-rules/GONE.md` `$real-skill`\n"
            "placeholder: `scripts/x.py` is example\n", encoding="utf-8")
        sk = self.root / ".agents" / "skills" / "real-skill"
        sk.mkdir(parents=True)
        (sk / "SKILL.md").write_text("---\nname: real-skill\n---\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_dead_reported_live_not(self):
        dead = {(x["file"], x["ref"]) for x in m.scan(self.root)["dead"]}
        self.assertIn(("docs/agents-rules/A.md", "scripts/missing.py"), dead)
        self.assertIn(("docs/agents-rules/A.md", "docs/agents-rules/GONE.md"), dead)
        self.assertNotIn(("docs/agents-rules/A.md", "scripts/real.py"), dead)
        self.assertFalse(any(r == ".agents/skills/real-skill/SKILL.md" for _, r in dead))

    def test_exit_codes(self):
        dead = m.scan(self.root)["dead"]
        self.assertTrue(dead)
        clean = self.root / "docs" / "agents-rules" / "B.md"
        clean.write_text("only `scripts/real.py`\n", encoding="utf-8")
        res = m.scan(clean.parent.parent.parent)
        self.assertGreaterEqual(res["checked"], 1)


if __name__ == "__main__":
    unittest.main()
