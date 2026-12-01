"""Unit tests for scripts/agy_tool_evolution_gate.py."""

from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "agy_tool_evolution_gate.py"


def load_mod():
    spec = importlib.util.spec_from_file_location("agy_tool_evolution_gate", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class AgyToolEvolutionGateTest(unittest.TestCase):
    def setUp(self) -> None:
        self.mod = load_mod()

    def test_scan_and_dry_run_quarantine_fixture(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skills = root / "skills"
            qdir = root / "quarantine"
            (skills / "demo1-sample").mkdir(parents=True)
            (skills / "demo1-sample" / "SKILL.md").write_text("# canonical", encoding="utf-8")
            (skills / "grokbot-demo1-sample").mkdir(parents=True)
            (skills / "grokbot-demo1-sample" / "SKILL.md").write_text("# legacy", encoding="utf-8")
            (skills / "grokbot-demo-1-other").mkdir(parents=True)
            (skills / "demo1-other").mkdir(parents=True)

            cols = self.mod.scan_collisions(skills_dir=skills)
            names = {c["legacy_name"]: c["canonical_name"] for c in cols}
            self.assertEqual(
                names,
                {
                    "grokbot-demo1-sample": "demo1-sample",
                    "grokbot-demo-1-other": "demo1-other",
                },
            )

            dry = self.mod.execute_quarantine(dry_run=True, skills_dir=skills, quarantine_dir=qdir)
            self.assertTrue(dry["dry_run"])
            self.assertEqual(dry["total_candidates"], 2)
            self.assertTrue((skills / "grokbot-demo1-sample").exists())
            self.assertFalse(qdir.exists())

            applied = self.mod.execute_quarantine(dry_run=False, skills_dir=skills, quarantine_dir=qdir)
            self.assertEqual(len(applied["quarantined"]), 2)
            self.assertFalse((skills / "grokbot-demo1-sample").exists())
            self.assertTrue(Path(applied["restore_script"]).is_file())
            manifest = Path(applied["quarantine_dir"]) / "preimage_manifest.json"
            self.assertIn("grokbot-demo1-sample", json.loads(manifest.read_text(encoding="utf-8")))

    def test_protected_root_rejected(self) -> None:
        with self.assertRaises(PermissionError):
            self.mod.assert_boundary_safe(self.mod.FORBIDDEN_PROTECTED_ROOTS[0] / "AGENTS.md")


if __name__ == "__main__":
    unittest.main()
