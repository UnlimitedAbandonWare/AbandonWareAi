#!/usr/bin/env python3
"""test_calibrated_scripts.py — 2026-11-09 교정 대상 레거시 유틸 4종 + dot_tool_pick 회귀.

AC 커버리지:
  AC1 codex_ask_audit.py --help -> exit 0 (cp949 크래시 없음)
  AC2 build_freshness_probe.py --help / --json --warn-only -> 유효 JSON + exit 0
  AC3 antigravity_skill_doctor.py --json -> 유효 JSON + exit 0
  AC4 apply_matrix_fixes.py --help / --dry-run -> exit 0, 파일 수정 0건
  AC5 dot_tool_pick.py --verify -> allOk: true + exit 0
"""
import json
import subprocess
import sys
import time
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
PY = sys.executable


def run_script(name, *args, timeout=120):
    return subprocess.run(
        [PY, "-B", str(SCRIPTS / name), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, cwd=str(ROOT))


class TestCodexAskAudit(unittest.TestCase):
    def test_help_exit0(self):
        r = run_script("codex_ask_audit.py", "--help")
        self.assertEqual(r.returncode, 0, r.stderr[-400:])

    def test_missing_rollout_exit0(self):
        r = run_script("codex_ask_audit.py",
                       "--rollout", "no-such-rollout-xyz.jsonl", "--json")
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        data = json.loads(r.stdout)
        self.assertIn("notice", data)
        self.assertEqual(data["cards"], [])

    def test_empty_sessions_dir_exit0(self):
        r = run_script("codex_ask_audit.py",
                       "--sessions-dir", str(ROOT / "no-such-dir-xyz"), "--json")
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        json.loads(r.stdout)


class TestBuildFreshnessProbe(unittest.TestCase):
    def test_help_exit0(self):
        r = run_script("build_freshness_probe.py", "--help")
        self.assertEqual(r.returncode, 0, r.stderr[-400:])

    def test_json_warn_only_exit0(self):
        r = run_script("build_freshness_probe.py", "--json", "--warn-only")
        self.assertEqual(r.returncode, 0,
                         r.stdout[:200] + r.stderr[-400:])
        data = json.loads(r.stdout)
        for key in ("schemaVersion", "verdict", "reason",
                    "sourceNewest", "artifactNewest", "jvmPid"):
            self.assertIn(key, data)


class TestSkillDoctor(unittest.TestCase):
    def test_help_exit0(self):
        r = run_script("antigravity_skill_doctor.py", "--help")
        self.assertEqual(r.returncode, 0, r.stderr[-400:])

    def test_json_exit0(self):
        r = run_script("antigravity_skill_doctor.py", "--json")
        self.assertEqual(r.returncode, 0,
                         r.stdout[:200] + r.stderr[-400:])
        data = json.loads(r.stdout)
        self.assertIn("total_skills", data)
        self.assertIn("failures", data)


class TestApplyMatrixFixes(unittest.TestCase):
    def test_help_exit0(self):
        r = run_script("apply_matrix_fixes.py", "--help")
        self.assertEqual(r.returncode, 0, r.stderr[-400:])

    def test_dry_run_no_writes(self):
        targets = [ROOT / "build.gradle.kts", ROOT / "settings.gradle.kts",
                   ROOT / "app" / "build.gradle.kts"]
        before = {p: p.stat().st_mtime for p in targets if p.is_file()}
        t0 = time.time()
        r = run_script("apply_matrix_fixes.py", "--dry-run")
        elapsed = time.time() - t0
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        self.assertIn("DRY-RUN", r.stdout)
        after = {p: p.stat().st_mtime for p in before}
        self.assertEqual(before, after, "dry-run이 파일을 수정했다")
        self.assertLess(elapsed, 30.0, "dry-run이 너무 오래 걸림")


class TestDotToolPickVerify(unittest.TestCase):
    def test_verify_all_ok(self):
        r = run_script("dot_tool_pick.py", "--verify")
        self.assertEqual(r.returncode, 0, r.stdout[-400:])
        data = json.loads(r.stdout)
        self.assertTrue(data.get("allOk"), "verify allOk != true")
        ids = {row["trigger"] for row in data["checks"]}
        for trig in ("ask-audit", "build-freshness", "skill-doctor"):
            self.assertIn(trig, ids)


if __name__ == "__main__":
    unittest.main(verbosity=2)
