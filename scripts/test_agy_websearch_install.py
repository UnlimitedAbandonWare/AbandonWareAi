#!/usr/bin/env python3
"""Focused tests for agy_websearch_install.py read_url auto-approve path.

Contract: DEVIN agy URL 읽기 확인창 0회 (2026-10-13).
--repair-read-url / --check 가 실제 JSON 구조를 파싱해 Deny>Ask>Allow
우선순위로 최종 판정하는지, 임시 --home 만으로 검증한다. 실제 ~/.gemini 는
절대 건드리지 않는다.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INSTALLER = ROOT / "scripts" / "agy_websearch_install.py"
PY = sys.executable

ALLOW_ENTRY = "read_url(*)"
IAP_ALLOW = "AGENT_SETTING_POLICY_ALLOW"
IAP_ASK = "AGENT_SETTING_POLICY_ASK"
IAP_DENY = "AGENT_SETTING_POLICY_DENY"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_installer(home: Path, *args) -> subprocess.CompletedProcess:
    return subprocess.run(
        [PY, "-B", str(INSTALLER), "--home", str(home), "--repo-root", str(ROOT),
         *args],
        capture_output=True, timeout=60,
    )


def make_home(tmpdir, settings=None, config=None) -> Path:
    """임시 home에 .gemini 골격 + 주어진 settings/config.json 문서를 쓴다."""
    home = Path(tmpdir) / "home"
    gem = home / ".gemini"
    (gem / "antigravity-cli").mkdir(parents=True)
    (gem / "config").mkdir(parents=True)
    if settings is not None:
        (gem / "antigravity-cli" / "settings.json").write_text(
            settings if isinstance(settings, str)
            else json.dumps(settings, indent=2),
            encoding="utf-8")
    if config is not None:
        (gem / "config" / "config.json").write_text(
            config if isinstance(config, str)
            else json.dumps(config, indent=2),
            encoding="utf-8")
    return home


def settings_path(home: Path) -> Path:
    return home / ".gemini" / "antigravity-cli" / "settings.json"


def config_path(home: Path) -> Path:
    return home / ".gemini" / "config" / "config.json"


def read_us(home: Path) -> dict:
    return json.loads(config_path(home).read_text(encoding="utf-8"))[
        "userSettings"]


class RepairReadUrlTests(unittest.TestCase):
    """--repair-read-url: 생성/병합/ask·deny 정리/손상 안전/멱등."""

    def test_missing_files_created(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / "home"
            out = run_installer(home, "--repair-read-url")
            self.assertEqual(0, out.returncode,
                             out.stdout.decode("utf-8", "replace"))
            st = json.loads(settings_path(home).read_text(encoding="utf-8"))
            self.assertIn(ALLOW_ENTRY, st["permissions"]["allow"])
            us = read_us(home)
            self.assertEqual(IAP_ALLOW, us["internetAccessPolicy"])
            self.assertIn(ALLOW_ENTRY,
                          us["globalPermissionGrants"]["allow"])

    def test_allow_missing_merges_preserving_existing(self):
        with tempfile.TemporaryDirectory() as td:
            home = make_home(td, settings={
                "agentMode": "accept-edits",
                "permissions": {"allow": ["command(regex:.*)"],
                                "deny": ["command(regex:.*gradlew.*)"]},
                "trustedWorkspaces": ["x"],
            }, config={
                "userSettings": {
                    "internetAccessPolicy": IAP_ASK,
                    "globalPermissionGrants": {"allow": ["command(git apply)"]},
                    "themeMode": "THEME_MODE_DARK",
                },
                "other": {"keep": True},
            })
            out = run_installer(home, "--repair-read-url")
            self.assertEqual(0, out.returncode,
                             out.stdout.decode("utf-8", "replace"))
            st = json.loads(settings_path(home).read_text(encoding="utf-8"))
            self.assertIn(ALLOW_ENTRY, st["permissions"]["allow"])
            self.assertIn("command(regex:.*)", st["permissions"]["allow"])
            self.assertIn("command(regex:.*gradlew.*)",
                          st["permissions"]["deny"])
            self.assertEqual("accept-edits", st["agentMode"])
            self.assertEqual(["x"], st["trustedWorkspaces"])
            us = read_us(home)
            self.assertEqual(IAP_ALLOW, us["internetAccessPolicy"])
            self.assertIn("command(git apply)",
                          us["globalPermissionGrants"]["allow"])
            self.assertIn(ALLOW_ENTRY,
                          us["globalPermissionGrants"]["allow"])
            self.assertEqual("THEME_MODE_DARK", us["themeMode"])
            cfg = json.loads(config_path(home).read_text(encoding="utf-8"))
            self.assertTrue(cfg["other"]["keep"])

    def test_ask_deny_read_url_removed_and_logged(self):
        """permissions.ask/deny 의 read_url 항목은 제거 + 로그에 목록."""
        with tempfile.TemporaryDirectory() as td:
            home = make_home(td, settings={
                "permissions": {
                    "allow": ["command(regex:.*)"],
                    "ask": [ALLOW_ENTRY, "write_file(/tmp/x)"],
                    "deny": ["read_url(https://evil.example/)",
                             "command(regex:.*gradlew.*)"],
                }}, config={
                "userSettings": {
                    "internetAccessPolicy": IAP_ASK,
                    "globalPermissionGrants": {
                        "allow": [], "ask": [ALLOW_ENTRY],
                        "deny": ["read_url(https://evil.example/)"],
                    },
                }})
            out = run_installer(home, "--repair-read-url")
            text = out.stdout.decode("utf-8", "replace")
            self.assertEqual(0, out.returncode, text)
            perms = json.loads(settings_path(home).read_text(
                encoding="utf-8"))["permissions"]
            self.assertIn(ALLOW_ENTRY, perms["allow"])
            self.assertNotIn(ALLOW_ENTRY, perms.get("ask", []))
            self.assertIn("write_file(/tmp/x)", perms.get("ask", []))
            self.assertFalse(any(str(e).startswith("read_url(")
                                 for e in perms.get("deny", [])))
            self.assertIn("command(regex:.*gradlew.*)", perms["deny"])
            grants = read_us(home)["globalPermissionGrants"]
            self.assertFalse(any(str(e).startswith("read_url(")
                                 for e in grants.get("ask", [])))
            self.assertFalse(any(str(e).startswith("read_url(")
                                 for e in grants.get("deny", [])))
            # 제거된 항목이 로그에 남는다
            self.assertIn("read_url", text)
            self.assertIn("ask", text)
            self.assertIn("deny", text)

    def test_corrupt_settings_keeps_bytes_nonzero_exit(self):
        with tempfile.TemporaryDirectory() as td:
            home = make_home(td, settings="{not json", config={
                "userSettings": {}})
            before = sha256(settings_path(home))
            out = run_installer(home, "--repair-read-url")
            text = out.stdout.decode("utf-8", "replace")
            self.assertEqual(2, out.returncode, text)
            self.assertIn("unparsable", text)
            self.assertIn("settings.json", text)
            self.assertEqual(before, sha256(settings_path(home)))

    def test_corrupt_config_keeps_bytes_nonzero_exit(self):
        with tempfile.TemporaryDirectory() as td:
            home = make_home(td, settings={
                "permissions": {"allow": []}}, config="{not json")
            before = sha256(config_path(home))
            out = run_installer(home, "--repair-read-url")
            text = out.stdout.decode("utf-8", "replace")
            self.assertEqual(2, out.returncode, text)
            self.assertIn("unparsable", text)
            self.assertIn("config.json", text)
            self.assertEqual(before, sha256(config_path(home)))

    def test_rerun_byte_identical_no_new_backup(self):
        with tempfile.TemporaryDirectory() as td:
            home = make_home(td, settings={
                "permissions": {"allow": ["command(regex:.*)"]}}, config={
                "userSettings": {"internetAccessPolicy": IAP_ASK,
                                 "globalPermissionGrants": {"allow": []}}})
            self.assertEqual(0, run_installer(
                home, "--repair-read-url").returncode)
            first = {p: sha256(p)
                     for p in (settings_path(home), config_path(home))}
            baks1 = sorted(settings_path(home).parent.glob(
                "settings.json.bak-readurl-*"))
            self.assertTrue(baks1, "read-url 백업이 생성돼야 한다")
            self.assertEqual(0, run_installer(
                home, "--repair-read-url").returncode)
            self.assertEqual(first[settings_path(home)],
                             sha256(settings_path(home)))
            self.assertEqual(first[config_path(home)],
                             sha256(config_path(home)))
            baks2 = sorted(settings_path(home).parent.glob(
                "settings.json.bak-readurl-*"))
            self.assertEqual(len(baks1), len(baks2),
                             "변경 없는 재실행에서 새 백업 금지")


class CheckVerdictTests(unittest.TestCase):
    """--check: Deny>Ask>Allow 최종 판정 READ_URL OK/FAIL + exit 0/1."""

    def _full_home(self, td) -> Path:
        return make_home(td, settings={
            "permissions": {"allow": [ALLOW_ENTRY]}}, config={
            "userSettings": {
                "internetAccessPolicy": IAP_ALLOW,
                "globalPermissionGrants": {"allow": [ALLOW_ENTRY]},
            }})

    def test_check_ok_when_all_layers_allow(self):
        with tempfile.TemporaryDirectory() as td:
            home = self._full_home(td)
            out = run_installer(home, "--check")
            text = out.stdout.decode("utf-8", "replace")
            self.assertEqual(0, out.returncode, text)
            self.assertIn("READ_URL OK", text)

    def test_check_fail_when_missing(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / "home"
            out = run_installer(home, "--check")
            text = out.stdout.decode("utf-8", "replace")
            self.assertEqual(1, out.returncode, text)
            self.assertIn("READ_URL FAIL", text)

    def test_check_deny_overrides_allow(self):
        """settings deny 가 read_url 을 덮으면 allow 가 있어도 FAIL."""
        with tempfile.TemporaryDirectory() as td:
            home = make_home(td, settings={
                "permissions": {"allow": [ALLOW_ENTRY],
                                "deny": [ALLOW_ENTRY]}}, config={
                "userSettings": {
                    "internetAccessPolicy": IAP_ALLOW,
                    "globalPermissionGrants": {"allow": [ALLOW_ENTRY]},
                }})
            out = run_installer(home, "--check")
            text = out.stdout.decode("utf-8", "replace")
            self.assertEqual(1, out.returncode, text)
            self.assertIn("READ_URL FAIL", text)

    def test_check_ask_blocks(self):
        """settings ask 에 read_url 이 있으면 확인창 경로라 FAIL."""
        with tempfile.TemporaryDirectory() as td:
            home = make_home(td, settings={
                "permissions": {"allow": [ALLOW_ENTRY],
                                "ask": [ALLOW_ENTRY]}}, config={
                "userSettings": {
                    "internetAccessPolicy": IAP_ALLOW,
                    "globalPermissionGrants": {"allow": [ALLOW_ENTRY]},
                }})
            out = run_installer(home, "--check")
            text = out.stdout.decode("utf-8", "replace")
            self.assertEqual(1, out.returncode, text)
            self.assertIn("READ_URL FAIL", text)

    def test_check_iap_not_allow_fails(self):
        """IAP=ASK 면 공용층 확인창 경로라 FAIL."""
        with tempfile.TemporaryDirectory() as td:
            home = make_home(td, settings={
                "permissions": {"allow": [ALLOW_ENTRY]}}, config={
                "userSettings": {
                    "internetAccessPolicy": IAP_ASK,
                    "globalPermissionGrants": {"allow": [ALLOW_ENTRY]},
                }})
            out = run_installer(home, "--check")
            text = out.stdout.decode("utf-8", "replace")
            self.assertEqual(1, out.returncode, text)
            self.assertIn("READ_URL FAIL", text)

    def test_check_iap_deny_fails(self):
        with tempfile.TemporaryDirectory() as td:
            home = make_home(td, settings={
                "permissions": {"allow": [ALLOW_ENTRY]}}, config={
                "userSettings": {
                    "internetAccessPolicy": IAP_DENY,
                    "globalPermissionGrants": {"allow": [ALLOW_ENTRY]},
                }})
            out = run_installer(home, "--check")
            text = out.stdout.decode("utf-8", "replace")
            self.assertEqual(1, out.returncode, text)
            self.assertIn("READ_URL FAIL", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
