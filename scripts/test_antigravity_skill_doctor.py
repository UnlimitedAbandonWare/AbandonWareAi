#!/usr/bin/env python3
"""Unit tests for antigravity_skill_doctor.py roots, precedence collisions, and --strict."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import antigravity_skill_doctor as doctor  # noqa: E402


def _make_skill(root: Path, dirname: str, name_field: str | None = None, desc: str = "desc"):
    sdir = root / dirname
    sdir.mkdir(parents=True, exist_ok=True)
    nm = dirname if name_field is None else name_field
    (sdir / "SKILL.md").write_text(
        f"---\nname: {nm}\ndescription: {desc}\n---\n\n# {dirname}\n",
        encoding="utf-8",
    )


class AntigravitySkillDoctorTest(unittest.TestCase):
    def test_roots_include_official_personal_paths(self):
        roots = doctor.get_roots()
        self.assertIn("workspace", roots)
        self.assertIn("global_config", roots)
        self.assertIn("global_agents", roots)
        self.assertIn("global_antigravity", roots)
        self.assertIn("global_cli", roots)
        self.assertTrue(roots["global_config"].replace("\\", "/").endswith(".gemini/config/skills"))
        self.assertTrue(roots["global_agents"].replace("\\", "/").endswith(".agents/skills"))

    def test_precedence_collisions_follow_official_order(self):
        summary = {
            "workspace": {"skills": [{"name": "shared-skill", "declared_name": "shared-skill", "path": "w/shared", "status": "PASS"}]},
            "global_config": {"skills": [{"name": "shared-skill", "declared_name": "shared-skill", "path": "gc/shared", "status": "PASS"}]},
            "global_agents": {"skills": [{"name": "shared-skill", "declared_name": "shared-skill", "path": "ga/shared", "status": "PASS"}]},
            "global_cli": {"skills": [{"name": "cli-only", "declared_name": "cli-only", "path": "cli/only", "status": "PASS"}]},
        }
        cols = doctor.compute_precedence_collisions(summary)
        self.assertEqual(len(cols), 1)
        self.assertEqual(cols[0]["name"], "shared-skill")
        self.assertEqual(cols[0]["winner"], "workspace")
        self.assertEqual([s["scope"] for s in cols[0]["shadowed"]], ["global_config", "global_agents"])

    def test_json_default_exit_zero_and_strict_exit_one_on_failure(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / "home"
            ws = Path(td) / "ws"
            _make_skill(ws / ".agents" / "skills", "good-skill")
            _make_skill(home / ".gemini" / "config" / "skills", "bad-skill", name_field="Bad Skill Name")
            with patch("os.getcwd", return_value=str(ws)), \
                 patch("os.path.expanduser", return_value=str(home)):
                import io
                from contextlib import redirect_stdout

                buf = io.StringIO()
                with patch.object(sys, "argv", ["doctor", "--json"]), redirect_stdout(buf):
                    rc_default = doctor.main()
                data = json.loads(buf.getvalue())
                self.assertEqual(rc_default, 0)
                self.assertFalse(data["ok"])
                self.assertEqual(data["total_failed"], 1)
                self.assertEqual(data["failures"][0]["scope"], "global_config")

                buf2 = io.StringIO()
                with patch.object(sys, "argv", ["doctor", "--json", "--strict"]), redirect_stdout(buf2):
                    rc_strict = doctor.main()
                self.assertEqual(rc_strict, 1)

    def test_workspace_plugin_skills_discovered(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "ws"
            _make_skill(ws / ".agents" / "plugins" / "demo-plugin" / "skills", "plug-skill")
            res = doctor.scan_workspace_plugin_skills(str(ws))
            self.assertEqual(len(res), 1)
            self.assertEqual(res[0]["name"], "plug-skill")
            self.assertEqual(res[0]["plugin"], "demo-plugin")
            self.assertEqual(res[0]["effectiveName"], "demo-plugin:plug-skill")
            self.assertEqual(res[0]["status"], "PASS")

    def test_official_cli_roots_plugin_namespace_and_redact_home(self):
        roots = doctor.get_roots()
        self.assertIn("global_config_plugins", roots)
        self.assertIn("global_cli_shared", roots)
        self.assertTrue(roots["global_cli_shared"].replace("\\", "/").endswith(".gemini/skills"))
        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / "home"
            ws = Path(td) / "ws"
            _make_skill(ws / ".agents" / "skills", "same-name", desc="ws")
            _make_skill(ws / ".agents" / "plugins" / "my-plug" / "skills", "same-name", desc="plug")
            _make_skill(home / ".gemini" / "skills", "same-name", desc="cli")
            with patch("os.getcwd", return_value=str(ws)), \
                 patch("os.path.expanduser", return_value=str(home)):
                import io
                from contextlib import redirect_stdout
                buf = io.StringIO()
                with patch.object(sys, "argv", ["doctor", "--json", "--strict", "--redact-home"]), redirect_stdout(buf):
                    rc = doctor.main()
                raw = buf.getvalue()
                self.assertNotIn(str(home), raw)
                data = json.loads(raw)
                self.assertEqual(rc, 0)
                self.assertTrue(data["ok"])
                cols = data["precedenceCollisions"]
                # Plugin skill is namespaced (my-plug:same-name) so ONLY workspace vs global_cli_shared collides
                self.assertEqual(len(cols), 1)
                self.assertEqual(cols[0]["name"], "same-name")
                self.assertEqual(cols[0]["surfaceWinners"]["cli"], "global_cli_shared")
                self.assertEqual(cols[0]["surfaceWinners"]["app"], "workspace")
                self.assertFalse(cols[0]["contentEqual"])

        # SOL-2 regression: plugin-scope collision populates surfaceWinners cleanly
        plug_cols = doctor.compute_precedence_collisions({
            "workspace_plugins": {"skills": [{"name": "s", "declared_name": "s", "plugin": "p", "effectiveName": "p:s", "path": "w/p/s", "status": "PASS"}]},
            "global_config_plugins": {"skills": [{"name": "s", "declared_name": "s", "plugin": "p", "effectiveName": "p:s", "path": "g/p/s", "status": "PASS"}]},
        })
        self.assertEqual(len(plug_cols), 1)
        self.assertEqual(plug_cols[0]["surfaceWinners"]["app"], "workspace_plugins")
        self.assertEqual(plug_cols[0]["surfaceWinners"]["cli"], "workspace_plugins")
        self.assertEqual(plug_cols[0]["surfaceWinners"]["ide"], "workspace_plugins")


if __name__ == "__main__":
    unittest.main()
