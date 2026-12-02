#!/usr/bin/env python3
"""Unit tests for codex_context_budget.py — synthetic fixture trees only."""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import codex_context_budget as ccb


def make_repo(tmp: Path):
    (tmp / ".agents" / "skills" / "sk-alpha").mkdir(parents=True)
    (tmp / ".agents" / "skills" / "sk-beta").mkdir(parents=True)
    (tmp / ".agents" / "skills" / "sk-nofront").mkdir(parents=True)
    (tmp / "docs" / "agents-rules").mkdir(parents=True)
    (tmp / "scripts").mkdir(parents=True)
    (tmp / ".agents" / "skills" / "sk-alpha" / "SKILL.md").write_text(
        "---\nname: alpha\ndescription: Alpha skill does a thing.\n---\n# alpha\n", encoding="utf-8")
    (tmp / ".agents" / "skills" / "sk-beta" / "SKILL.md").write_text(
        "---\nname: beta\ndescription: " + "B" * 300 + "\n---\n# beta\n", encoding="utf-8")
    (tmp / ".agents" / "skills" / "sk-nofront" / "SKILL.md").write_text(
        "# nofront\nno frontmatter here\n", encoding="utf-8")
    (tmp / "docs" / "agents-rules" / "DEMO1-TEST.md").write_text("# rule\n", encoding="utf-8")
    (tmp / "AGENTS.md").write_text(
        "# demo\n<!-- BEGIN DEMO1-TEST -->\n## t\n- x — 상세: `docs/agents-rules/DEMO1-TEST.md`\n"
        "<!-- END DEMO1-TEST -->\n- ptr: `scripts/missing_tool.py`\n"
        "- bad ptr: `docs/agents-rules/NOPE.md`\n",
        encoding="utf-8")
    return tmp


class BudgetTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = make_repo(Path(self._tmp.name))
        self.home = Path(self._tmp.name) / "fakehome"
        self.home.mkdir(exist_ok=True)

    def analyze(self):
        return ccb.analyze(self.root, home=self.home)

    def tearDown(self):
        self._tmp.cleanup()

    def test_est_tokens_monotonic(self):
        self.assertEqual(ccb.est_tokens(""), 0)
        self.assertLess(ccb.est_tokens("abcd"), ccb.est_tokens("abcd" * 10))
        ko = ccb.est_tokens("한국어 텍스트입니다")
        self.assertGreater(ko, ccb.est_tokens("aaaa"))

    def test_parse_frontmatter(self):
        meta, body = ccb.parse_frontmatter("---\nname: x\ndescription: hi\n---\nbody\n")
        self.assertEqual(meta["name"], "x")
        self.assertEqual(meta["description"], "hi")
        meta2, _ = ccb.parse_frontmatter("# just markdown\n")
        self.assertIsNone(meta2)

    def test_analyze_finds_issues(self):
        rep = self.analyze()
        kinds = {(i["kind"], i["label"]) for i in rep["issues"]}
        self.assertIn(("frontmatter-missing", "r7:sk-nofront"), kinds)
        self.assertIn(("pointer-missing", "docs/agents-rules/NOPE.md"), kinds)
        self.assertIn(("path-missing", "scripts/missing_tool.py"), kinds)
        labels = [i["label"] for i in rep["items"] if i["kind"] == "skill"]
        self.assertIn("r7:sk-alpha", labels)
        self.assertIn("r7:sk-beta", labels)
        self.assertEqual(rep["skills"]["count"], 3)
        self.assertEqual(rep["skills"]["missing_frontmatter"], ["r7:sk-nofront"])

    def test_budget_flag(self):
        rep = self.analyze()
        self.assertIn("over_budget_full", rep["skills"])
        self.assertIn("over_budget_clamped", rep["skills"])
        self.assertGreater(rep["skills"]["est_tokens_full_desc"], 0)

    def test_json_mode(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = ccb.main(["--root", str(self.root), "--home", str(self.home), "--json"])
        rep = json.loads(buf.getvalue())
        self.assertIn("skills", rep)
        self.assertIn("items", rep)
        self.assertEqual(code, 1)  # pointer-missing is an error

    def test_clean_repo_exit_zero(self):
        (self.root / "scripts" / "missing_tool.py").write_text("# ok\n", encoding="utf-8")
        (self.root / "docs" / "agents-rules" / "NOPE.md").write_text("# ok\n", encoding="utf-8")
        (self.root / ".agents" / "skills" / "sk-nofront" / "SKILL.md").write_text(
            "---\nname: nofront\ndescription: ok\n---\n", encoding="utf-8")
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = ccb.main(["--root", str(self.root), "--home", str(self.home), "--json"])
        rep = json.loads(buf.getvalue())
        self.assertEqual(code, 0, rep["issues"])


if __name__ == "__main__":
    unittest.main()
