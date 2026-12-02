# test_rules_lint.py — cleanup-20261024 brief D2.
# Fixture phrases are built via concatenation so this file never contains a
# contiguous forbidden literal (keeps the repo-wide lint self-scan clean).
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rules_lint  # noqa: E402


def make_root(tmp: Path, fm_text: str | None):
    skills = tmp / ".agents" / "skills"
    (skills / "demo-skill").mkdir(parents=True)
    if fm_text is not None:
        (skills / "demo-skill" / "SKILL.md").write_text(fm_text, encoding="utf-8")
    (tmp / "docs" / "agents-rules").mkdir(parents=True)
    (tmp / "data" / "agent-queue").mkdir(parents=True)
    (tmp / "data" / "agent-handoff").mkdir(parents=True)
    (tmp / "scripts").mkdir()
    (tmp / "AGENTS.md").write_text("x\n", encoding="utf-8")
    (tmp / "data" / "agent-queue" / "devin.md").write_text("x\n", encoding="utf-8")
    (tmp / "data" / "agent-handoff" / "DOT_MEMORY_PACK.md").write_text("x\n", encoding="utf-8")
    (tmp / "AGENTS.md").write_text("<!-- BEGIN DOT-MEMORY-PACK -->\n", encoding="utf-8")
    return tmp


GOOD_FM = '---\nname: demo-skill\ndescription: "good"\n---\nbody\n'
BAD_FM = (
    '---\nname: demo-skill\ndescription: "good"\n'
    "  stray continuation line\n---\nbody\n"
)


class TestRulesLint(unittest.TestCase):
    def test_good_frontmatter_ok(self):
        with tempfile.TemporaryDirectory() as t:
            root = make_root(Path(t), GOOD_FM)
            ok, total, fails = rules_lint.check_skills(root)
            self.assertEqual((ok, total, fails), (1, 1, {}))

    def test_continuation_frontmatter_fails(self):
        with tempfile.TemporaryDirectory() as t:
            root = make_root(Path(t), BAD_FM)
            ok, total, fails = rules_lint.check_skills(root)
            self.assertEqual(ok, 0)
            self.assertEqual(fails.get("demo-skill"), "yaml")

    def test_stale_phrase_fails_but_superseded_ok(self):
        with tempfile.TemporaryDirectory() as t:
            root = make_root(Path(t), GOOD_FM)
            bad = "no " "18180 " "restart allowed"  # forbidden, unmarked
            good = bad + " [SUPERSEDED 2026-10-24 -> ledger]"  # marked
            (root / "AGENTS.md").write_text(bad + "\n" + good + "\n", encoding="utf-8")
            hits = rules_lint.scan_stale(root)
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0][1], 1)


if __name__ == "__main__":
    unittest.main()
