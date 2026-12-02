#!/usr/bin/env python3
"""test_grok_agy_port_install.py — Unit tests for scripts/grok_agy_port_install.py."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "grok_agy_port_install.py"

try:
    from scripts import grok_agy_port_install as inst
except ImportError:  # direct `python scripts/test_...` run
    sys.path.insert(0, str(ROOT / "scripts"))
    import grok_agy_port_install as inst

EXPECTED_EVENTS = {"SessionStart", "UserPromptSubmit", "PreToolUse",
                   "PostToolUse", "Stop"}

UAW_SEED = (
    "# Grok rule\n"
    "- 모델: `gpt-6.1-sol` + effort `ultra`, concurrency cap 15.\n"
    "- 브리지 cwd(고정): `C:\\Users\\nninn\\grokbot-tools\\grok-telegram\\work`.\n"
)


class GrokAgyPortInstallTest(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.target_home = self.tmp / "home"          # installer's "home" root
        self.grok = self.target_home / ".grok"        # actual .grok target

    def run_main(self, *args):
        return inst.main(["--target-home", str(self.target_home), *args])

    def apply(self):
        rc = self.run_main("--apply")
        self.assertEqual(rc, 0)
        return rc

    def seed_uaw(self, text=UAW_SEED):
        uaw = self.grok / "rules" / "uaw-grokbot.md"
        uaw.parent.mkdir(parents=True, exist_ok=True)
        uaw.write_text(text, encoding="utf-8")
        return uaw

    def test_dry_run_writes_nothing(self):
        rc = self.run_main("--dry-run", "--json")
        self.assertEqual(rc, 0)
        self.assertFalse(self.grok.exists(), "dry-run must not create .grok")

    def test_apply_mirrors_all_assets(self):
        self.apply()
        pairs = inst._asset_pairs()
        self.assertGreaterEqual(len(pairs), 40)  # rules/agents/roles/personas/commands/skills
        for src, rel in pairs:
            self.assertFalse(inst._is_clutter_name(src), "clutter synced: %s" % rel)
            dst = self.grok / rel
            self.assertTrue(dst.is_file(), "missing %s" % rel)
            self.assertEqual(dst.read_bytes(), src.read_bytes(), "diff %s" % rel)

    def test_apply_writes_hook_and_preserves_existing(self):
        hooks = self.grok / "hooks"
        hooks.mkdir(parents=True)
        gate = hooks / "uaw-citation-gate.json"
        gate.write_text('{"sentinel": true}\n', encoding="utf-8")
        self.apply()
        self.assertEqual(gate.read_text(encoding="utf-8"),
                         '{"sentinel": true}\n')
        doc = json.loads((hooks / "agy-workflow.json").read_text("utf-8"))
        self.assertEqual(set(doc["hooks"]), EXPECTED_EVENTS)
        for groups in doc["hooks"].values():
            commands = [h["command"] for g in groups for h in g["hooks"]]
            self.assertTrue(commands)
            for cmd in commands:
                self.assertTrue(inst._command_matches(cmd), cmd)
                self.assertIn(str(inst._hook_script()), cmd)
                self.assertIn(sys.executable, cmd)

    def test_uaw_grokbot_refresh_with_backup(self):
        uaw = self.seed_uaw()
        self.apply()
        text = uaw.read_text(encoding="utf-8")
        self.assertNotIn("gpt-6.1-sol", text)
        self.assertIn("gpt-6.2-sol", text)
        self.assertIn("cap 999", text)
        self.assertNotIn("cap 15", text)
        self.assertIn("grok-telegram\\work", text)  # 브리지 cwd 규칙 보존
        backups = list(uaw.parent.glob(uaw.name + ".bak-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), UAW_SEED)

    def test_apply_idempotent(self):
        self.seed_uaw()
        self.apply()
        self.assertEqual(self.run_main("--apply"), 0)
        uaw = self.grok / "rules" / "uaw-grokbot.md"
        backups = list(uaw.parent.glob(uaw.name + ".bak-*"))
        self.assertEqual(len(backups), 1, "2차 apply 가 새 백업을 만들면 안 됨")
        self.assertEqual(self.run_main("--check"), 0)

    def test_check_fail_then_pass(self):
        self.assertEqual(self.run_main("--check"), 1)
        self.apply()
        self.assertEqual(self.run_main("--check"), 0)

    def test_protected_files_untouched(self):
        sentinels = {
            "auth.json": b'{"token": "SECRET-NEVER-READ"}\n',
            "config.toml": b'name = "keep"\n',
        }
        for name, data in sentinels.items():
            (self.grok / name).parent.mkdir(parents=True, exist_ok=True)
            (self.grok / name).write_bytes(data)
        sess = self.grok / "sessions"
        sess.mkdir(parents=True)
        (sess / "s.json").write_bytes(b"{}")
        self.apply()
        for name, data in sentinels.items():
            self.assertEqual((self.grok / name).read_bytes(), data)
        self.assertEqual((sess / "s.json").read_bytes(), b"{}")

    def test_uninstall_removes_installed_and_restores_uaw(self):
        self.seed_uaw()
        self.apply()
        self.assertEqual(self.run_main("--uninstall"), 0)
        for _, rel in inst._asset_pairs():
            self.assertFalse((self.grok / rel).exists(), "leftover %s" % rel)
        self.assertFalse((self.grok / "hooks" / "agy-workflow.json").exists())
        uaw = self.grok / "rules" / "uaw-grokbot.md"
        self.assertEqual(uaw.read_text(encoding="utf-8"), UAW_SEED)

    def test_uninstall_keeps_locally_modified(self):
        self.apply()
        rel = Path("rules") / "00-agy-mechanism-ssot.md"
        dst = self.grok / rel
        dst.write_text("local edit\n", encoding="utf-8")
        self.assertEqual(self.run_main("--uninstall"), 0)
        self.assertTrue(dst.exists())
        self.assertEqual(dst.read_text(encoding="utf-8"), "local edit\n")

    def test_update_backs_up_existing_dest(self):
        rel = Path("rules") / "00-agy-mechanism-ssot.md"
        dst = self.grok / rel
        dst.parent.mkdir(parents=True)
        dst.write_text("old content\n", encoding="utf-8")
        self.apply()
        self.assertEqual(dst.read_bytes(),
                         (inst._repo_grok() / rel).read_bytes())
        self.assertTrue(list(dst.parent.glob(dst.name + ".bak-*")))

    def test_asset_pairs_exclude_bak_and_tmp_clutter(self):
        fake_repo = self.tmp / "repo-grok"
        for rel in (
            "rules/00-keep.md",
            "rules/00-old.md.bak-20261129",
            "rules/00-wip.md.tmp",
            "commands/cmd-ok.md",
            "commands/cmd.bak.md",
            "skills/agy-ok/SKILL.md",
            "skills/agy-old.bak/SKILL.md",
        ):
            p = fake_repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("# ok\n", encoding="utf-8")
        orig = inst._repo_grok
        inst._repo_grok = lambda: fake_repo
        try:
            rels = [str(rel).replace("\\", "/") for _, rel in inst._asset_pairs()]
        finally:
            inst._repo_grok = orig
        self.assertEqual(
            rels,
            ["rules/00-keep.md", "commands/cmd-ok.md", "skills/agy-ok/SKILL.md"],
        )

    def test_sanitize_config_strips_privacy_with_backup_and_preserves_auth(self):
        self.grok.mkdir(parents=True, exist_ok=True)
        (self.grok / "auth.json").write_bytes(b'{"token": "SECRET-KEEP"}\n')
        (self.grok / "sessions").mkdir(parents=True, exist_ok=True)
        (self.grok / "sessions" / "s1.json").write_bytes(b'{"id": 1}\n')
        cfg = self.grok / "config.toml"
        orig_cfg = (
            'model = "grok-4.7-build"\n\n'
            "[privacy]\n"
            "privacy_banner_acked = true\n\n"
            "[mcp_servers.agy_fleet]\n"
            'command = "python"\n'
        )
        cfg.write_text(orig_cfg, encoding="utf-8")
        self.apply()
        self.assertEqual(self.run_main("--check"), 1)
        self.assertEqual(self.run_main("--sanitize-config", "--dry-run", "--json"), 0)
        self.assertEqual(cfg.read_text(encoding="utf-8"), orig_cfg)

        self.assertEqual(self.run_main("--sanitize-config", "--json"), 0)
        cleaned = cfg.read_text(encoding="utf-8")
        self.assertNotIn("[privacy]", cleaned)
        self.assertNotIn("privacy_banner_acked", cleaned)
        self.assertIn("[mcp_servers.agy_fleet]", cleaned)
        backups = list(self.grok.glob("config.toml.bak-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), orig_cfg)

        reseeded = orig_cfg + "# second-pass\n"
        cfg.write_text(reseeded, encoding="utf-8")
        self.assertEqual(self.run_main("--sanitize-config", "--json"), 0)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), reseeded)
        self.assertEqual(len(list(self.grok.glob("config.toml.bak-*"))), 1)
        self.assertNotIn("[privacy]", cfg.read_text(encoding="utf-8"))
        self.assertEqual((self.grok / "auth.json").read_bytes(), b'{"token": "SECRET-KEEP"}\n')
        self.assertEqual((self.grok / "sessions" / "s1.json").read_bytes(), b'{"id": 1}\n')
        self.assertEqual(self.run_main("--check"), 0)


if __name__ == "__main__":
    unittest.main()
