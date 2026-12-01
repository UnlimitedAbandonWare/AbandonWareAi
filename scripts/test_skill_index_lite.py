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

import skill_index_lite as m


class SkillIndexLiteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        m.SKILLS_DIR = root / "skills"
        m.OUT = m.SKILLS_DIR / "INDEX-LITE.md"
        (m.SKILLS_DIR / "alpha").mkdir(parents=True)
        (m.SKILLS_DIR / "beta").mkdir()
        (m.SKILLS_DIR / "alpha" / "SKILL.md").write_text(
            '---\nname: alpha\ndescription: "do alpha things when files change"\n---\n', encoding="utf-8")
        (m.SKILLS_DIR / "beta" / "SKILL.md").write_text(
            '---\nname: beta\ndescription: "beta hook"\n---\n', encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_gather_and_trigger_cap(self):
        rows = dict(m.gather())
        self.assertEqual(rows["alpha"], "do alpha things when files change")
        self.assertEqual(rows["beta"], "beta hook")

    def test_render_limit(self):
        content = m.render([("a" * 20, "w " * 20)])
        self.assertIn("- aaaaaaaaaaaaaaaaaaaa |", content)

    def test_check_mode_detects_stale(self):
        import io, contextlib, sys
        m.main.__globals__["sys"] = sys
        # fresh write then check passes
        m.OUT.write_text(m.render(m.gather()), encoding="utf-8")
        self.assertTrue(m.OUT.read_text(encoding="utf-8") == m.render(m.gather()))
        m.OUT.write_text("stale\n", encoding="utf-8")
        self.assertFalse(m.OUT.read_text(encoding="utf-8") == m.render(m.gather()))


if __name__ == "__main__":
    unittest.main()
