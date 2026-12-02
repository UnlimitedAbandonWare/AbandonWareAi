#!/usr/bin/env python3
"""scripts/test_uaw_specialized_open_skill.py — Unit tests for UAW Specialized Open Skill Quantifier."""

import math
import shutil
import tempfile
import unittest
from pathlib import Path

import uaw_specialized_open_skill as uos


class TestUawSpecializedOpenSkill(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="test_uaw_open_"))
        self.skills_dir = self.tmp_dir / ".agents" / "skills"
        self.skills_dir.mkdir(parents=True)

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_temperature_annealing(self):
        tau_1 = uos.compute_temperature([10.0, 90.0])
        tau_10 = uos.compute_temperature([10.0, 90.0] * 10)
        self.assertGreater(tau_1, tau_10)
        self.assertGreaterEqual(tau_10, uos.DEFAULT_TAU_MIN)

    def test_boltzmann_weights(self):
        scores = [10.0, 50.0, 90.0]
        weights = uos.compute_boltzmann_weights(scores, tau=0.5)
        self.assertEqual(len(weights), 3)
        self.assertAlmostEqual(sum(weights), 1.0, places=4)
        self.assertGreater(weights[2], weights[1])
        self.assertGreater(weights[1], weights[0])

    def test_analyze_skill_openness(self):
        # Create a sample skill
        sample_skill = self.skills_dir / "demo1-sample-vibe-open"
        sample_skill.mkdir()
        skill_md = sample_skill / "SKILL.md"
        skill_md.write_text(
            """---
name: demo1-sample-vibe-open
description: "Use when testing vibe open and auto approve · 샘플 스킬"
---

# Sample Vibe Open
This skill implements vibe-open and uaw boltzmann circuit-breaker logic.
No-question auto continue approved.
""",
            encoding="utf-8",
        )
        (sample_skill / "scripts").mkdir()
        (sample_skill / "scripts" / "run.py").write_text("# dummy", encoding="utf-8")

        res = uos.analyze_skill_openness(sample_skill)
        self.assertTrue(res["exists"])
        self.assertTrue(res["has_use_when"])
        self.assertTrue(res["has_scripts"])
        self.assertGreaterEqual(res["open_score"], 80.0)
        self.assertEqual(res["status"], "OPTIMIZED")

    def test_quantify_skills_runner(self):
        # Create two skills
        s1 = self.skills_dir / "skill-a"
        s1.mkdir()
        (s1 / "SKILL.md").write_text("---\nname: skill-a\ndescription: Use when testing\n---\nBody", encoding="utf-8")

        res = uos.quantify_skills(self.tmp_dir)
        self.assertTrue(res["ok"])
        self.assertEqual(res["summary"]["total_analyzed"], 1)


if __name__ == "__main__":
    unittest.main()
