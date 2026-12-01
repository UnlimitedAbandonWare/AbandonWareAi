#!/usr/bin/env python3
"""test_vibe_notepad_engine.py - offline unit tests for vibe_notepad_engine.

Run from the Project Root:
    python -B scripts/test_vibe_notepad_engine.py
Exit 0 = all tests passed. No DB / java / network needed - the DB fetcher is
injected as a stub so the suite stays hermetic.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vibe_notepad_engine as vne  # noqa: E402


LENS_PAYLOAD = {
    "cmd": "preset", "preset": "lens-settings", "via": "live-http",
    "rowCount": 1,
    "profiles": [{
        "channel": "LENS_SETTINGS", "owner12": "abc123def456",
        "settingsVersion": 3,
        "lensSettings": {"displayTtlMs": 20000, "pageIntervalSec": 5,
                         "triggerQuietMs": 2500, "cooldownMs": 10000,
                         "forceAfterMs": 180000}}]}

NOVA_PAYLOAD = {
    "cmd": "preset", "preset": "nova-focus", "via": "live-http",
    "rowCount": 2,
    "profiles": [
        {"channel": "meta-display", "owner12": "aaabbbcccddd",
         "settingsVersion": 1, "enabled": True,
         "answerSelection": {"mode": "pinned", "modelId": "chatgpt-oauth:luna",
                             "executionTarget": "api",
                             "fallbackAllowed": False}},
        {"channel": "LENS_SETTINGS", "owner12": "abc123def456",
         "settingsVersion": 3, "enabled": None,
         "answerSelection": {"mode": None, "modelId": None,
                             "executionTarget": None,
                             "fallbackAllowed": None}}]}

COUNTS_PAYLOAD = {
    "cmd": "preset", "preset": "counts", "via": "live-http",
    "tableCount": 2,
    "tables": [{"schema": "PUBLIC", "name": "nova_focus_profile",
                "type": "BASE TABLE", "rowCount": 2},
               {"schema": "PUBLIC", "name": "administrators",
                "type": "BASE TABLE", "rowCount": 1}]}

FIXTURES = {"lens-settings": LENS_PAYLOAD,
            "nova-focus": NOVA_PAYLOAD,
            "counts": COUNTS_PAYLOAD}


def fake_fetcher(preset: str):
    return FIXTURES.get(preset)


def null_fetcher(preset: str):
    return None


class ExportTests(unittest.TestCase):
    def test_export_creates_notepad_files(self):
        with tempfile.TemporaryDirectory() as td:
            res = vne.export(store_dir=td, fetcher=fake_fetcher)
            self.assertEqual(res["exitCode"], 0)
            for name in ("LENS_SETTINGS.md", "NOVA_FOCUS.md",
                         "CHAT_CONFIG.txt"):
                p = Path(td) / name
                self.assertTrue(p.is_file(), name)
                self.assertGreater(p.stat().st_size, 50, name)
            lens = (Path(td) / "LENS_SETTINGS.md").read_text(
                encoding="utf-8")
            self.assertIn("```json", lens)
            self.assertIn("displayTtlMs", lens)
            chat = (Path(td) / "CHAT_CONFIG.txt").read_text(
                encoding="utf-8")
            self.assertIn(" = ", chat)
            self.assertTrue((Path(td) / vne.MANIFEST_NAME).is_file())

    def test_export_degrades_when_db_unavailable(self):
        with tempfile.TemporaryDirectory() as td:
            res = vne.export(store_dir=td, fetcher=null_fetcher)
            self.assertEqual(res["exitCode"], 0)
            self.assertTrue(res.get("degraded"))
            for name in ("LENS_SETTINGS.md", "NOVA_FOCUS.md",
                         "CHAT_CONFIG.txt"):
                p = Path(td) / name
                self.assertTrue(p.is_file(), name)
                self.assertIn("source-unavailable",
                              p.read_text(encoding="utf-8"))


class FormatTests(unittest.TestCase):
    def test_profiles_md_roundtrip(self):
        text = vne.render_profiles_md(
            "NOVA_FOCUS", "nova-focus", "live-http",
            NOVA_PAYLOAD["profiles"], "2026-11-09T17:00:00")
        parsed = vne.parse_profiles_md(text)
        self.assertEqual(len(parsed), 2)
        by_ch = {p["channel"]: p for p in parsed}
        self.assertEqual(
            by_ch["meta-display"]["settings"]["answerSelection"]["modelId"],
            "chatgpt-oauth:luna")
        self.assertEqual(by_ch["meta-display"]["settingsVersion"], 1)

    def test_kv_txt_roundtrip(self):
        text = vne.render_kv_txt(
            "CHAT_CONFIG", [("db.mode", "live-http"),
                            ("table.administrators.rows", 1),
                            ("profile.meta-display.enabled", True)],
            "2026-11-09T17:00:00")
        parsed = vne.parse_kv_txt(text)
        self.assertEqual(parsed["db.mode"], "live-http")
        self.assertEqual(parsed["table.administrators.rows"], "1")


class DiffApplyTests(unittest.TestCase):
    def test_diff_detects_manual_edit(self):
        with tempfile.TemporaryDirectory() as td:
            vne.export(store_dir=td, fetcher=fake_fetcher)
            target = Path(td) / "LENS_SETTINGS.md"
            target.write_text(
                target.read_text(encoding="utf-8") + "\n# manual edit\n",
                encoding="utf-8")
            res = vne.diff(store_dir=td, fetcher=fake_fetcher)
            self.assertEqual(res["exitCode"], 0)
            states = {f["file"]: f for f in res["files"]}
            self.assertNotEqual(states["LENS_SETTINGS.md"]["state"],
                                "unchanged")
            self.assertEqual(states["NOVA_FOCUS.md"]["state"], "unchanged")

    def test_apply_generates_sql_dry_run(self):
        with tempfile.TemporaryDirectory() as td:
            vne.export(store_dir=td, fetcher=fake_fetcher)
            res = vne.apply(store_dir=td, i_mean_it=False)
            self.assertEqual(res["exitCode"], 0)
            self.assertTrue(res.get("dryRun"))
            sql_path = Path(res["sqlFile"])
            self.assertTrue(sql_path.is_file())
            sql = sql_path.read_text(encoding="utf-8")
            self.assertIn("UPDATE", sql.upper())
            self.assertIn("nova_focus_profile", sql)
            self.assertIn("LENS_SETTINGS", sql)

    def test_apply_sql_escapes_quotes(self):
        sql = vne.settings_update_sql("ch'x", {"a": "b"})
        self.assertIn("ch''x", sql)
        self.assertNotIn("ch'x'", sql.replace("ch''x", ""))

    def test_status_lists_files(self):
        with tempfile.TemporaryDirectory() as td:
            vne.export(store_dir=td, fetcher=fake_fetcher)
            res = vne.status(store_dir=td)
            self.assertEqual(res["exitCode"], 0)
            self.assertEqual(len(res["files"]), 3)
            for f in res["files"]:
                self.assertTrue(f["present"])
                self.assertTrue(f["sha256"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
