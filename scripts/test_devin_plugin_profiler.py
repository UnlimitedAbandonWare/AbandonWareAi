#!/usr/bin/env python3
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import devin_plugin_profiler as prof  # noqa: E402


class DevinPluginProfilerTests(unittest.TestCase):
    def test_real_repo_skills_and_tools_pass_verify(self):
        res = prof.profile_purpose("benchmark and refactor source")
        self.assertEqual(res["selected_profile"], "MODE_A")
        self.assertEqual(res["base_preset_count"], 18)
        problems = prof.verify_matrix(res)
        self.assertEqual(problems, [], problems)
        for mode_info in prof.SPECIALIZED_MODES.values():
            for tool in mode_info["recommended_plugins"]:
                self.assertIn(tool, prof.KNOWN_REAL_TOOLS)

    def test_verify_matrix_rejects_unknown_tool_id_and_missing_skill(self):
        res = prof.profile_purpose("concurrency lease verify")
        self.assertEqual(res["selected_profile"], "MODE_B")
        bad_tools = prof.verify_matrix(res, known_tools=set())
        self.assertTrue(any("unknown tool id" in p for p in bad_tools), bad_tools)

        with mock.patch.object(prof, "_installed_skill_names", return_value=set()):
            bad_skills = prof.verify_matrix(res)
        self.assertTrue(any("missing skill dir" in p for p in bad_skills), bad_skills)

    def test_legacy_uninstalled_tags_reported_honestly(self):
        res = prof.profile_purpose("architecture design doc")
        self.assertEqual(res["selected_profile"], "MODE_C")
        self.assertIn("@objective-executor", res["legacy_uninstalled_tags"])
        self.assertIn("@SKILL.md", res["legacy_uninstalled_tags"])
        self.assertIn("tool_capabilities", res)


if __name__ == "__main__":
    unittest.main()
