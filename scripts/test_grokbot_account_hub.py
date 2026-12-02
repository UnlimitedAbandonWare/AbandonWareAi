#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for scripts/grokbot_account_hub.py.

Run:  python -B scripts/test_grokbot_account_hub.py   (exit 0 = pass)
Uses a temp GROKBOT_ACCOUNT_SLOTS file so the real state is untouched.
"""
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "grokbot_account_hub", ROOT / "scripts" / "grokbot_account_hub.py")
hub = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(hub)

SECRET_PATTERNS = [
    r"sk-[A-Za-z0-9]{8,}", r"Bearer\s+\S+", r"xox[baprs]-", r"api[_-]?key\s*[:=]",
    r"-----BEGIN", r"auth\.json\b.*[a-z0-9]{20,}",
]


class HubTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name) / "account_slots.json"
        self._env = os.environ.get("GROKBOT_ACCOUNT_SLOTS")
        os.environ["GROKBOT_ACCOUNT_SLOTS"] = str(self.state)

    def tearDown(self):
        if self._env is None:
            os.environ.pop("GROKBOT_ACCOUNT_SLOTS", None)
        else:
            os.environ["GROKBOT_ACCOUNT_SLOTS"] = self._env
        self.tmp.cleanup()

    def run_cli(self, *argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = hub.main(list(argv))
        return code, buf.getvalue()

    def test_init_creates_five_slots(self):
        code, _ = self.run_cli("list")
        self.assertEqual(code, 0)
        data = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(sorted(data["slots"].keys()),
                         ["slot1", "slot2", "slot3", "slot4", "slot5"])
        self.assertEqual(data["slots"]["slot1"]["label"], "Account 1")
        self.assertTrue(data["slots"]["slot1"]["active"])

    def test_switch_changes_active_and_stamps_kst(self):
        code, _ = self.run_cli("switch", "--slot", "3")
        self.assertEqual(code, 0)
        data = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertTrue(data["slots"]["slot3"]["active"])
        self.assertFalse(data["slots"]["slot1"]["active"])
        self.assertRegex(data["slots"]["slot3"]["last_switch_kst"], r"KST$")
        self.assertEqual(data["slots"]["slot3"]["switches"], 1)

    def test_switch_updates_label(self):
        self.run_cli("switch", "--slot", "2", "--label", "work-acct")
        data = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(data["slots"]["slot2"]["label"], "work-acct")

    def test_switch_rejects_bad_slot(self):
        with self.assertRaises(SystemExit):
            self.run_cli("switch", "--slot", "9")

    def test_bootstrap_format(self):
        self.run_cli("switch", "--slot", "4")
        code, out = self.run_cli("bootstrap", "--slot", "4")
        self.assertEqual(code, 0)
        lines = [l for l in out.splitlines() if l.strip()]
        self.assertLessEqual(len(lines), 20)
        self.assertIn("slot4", lines[0])
        self.assertIn("DEMO1-GROKBOT-MULTI-ACCOUNT-SWITCH.md", out)
        self.assertNotIn("admission-unavailable", out)
        self.assertIn("memsync", out)

    def test_bootstrap_defaults_to_active_slot(self):
        self.run_cli("switch", "--slot", "2")
        _, out = self.run_cli("bootstrap")
        self.assertIn("slot2", out.splitlines()[0])

    def test_status_json(self):
        self.run_cli("switch", "--slot", "1")
        code, out = self.run_cli("status")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["active_slot"], "slot1")
        self.assertIn(payload["port_18180"], ("up", "down"))
        self.assertEqual(len(payload["slots"]), 5)

    def test_no_secret_material(self):
        self.run_cli("switch", "--slot", "2", "--label", "leak-check")
        _, boot = self.run_cli("bootstrap", "--slot", "2")
        _, status = self.run_cli("status")
        blob = boot + status + self.state.read_text(encoding="utf-8")
        for pat in SECRET_PATTERNS:
            self.assertIsNone(re.search(pat, blob, re.IGNORECASE),
                              "secret-like pattern leaked: %s" % pat)
        self.assertNotIn("auth.json", self.state.read_text(encoding="utf-8"))
        self.assertNotIn("token", json.loads(self.state.read_text(encoding="utf-8"))
                         ["slots"]["slot2"].get("label") or "")

    # --- Conduction relay -------------------------------------------------

    def _chain(self):
        p = Path(self.tmp.name) / "CONDUCTION_CHAIN.jsonl"
        if not p.exists():
            return []
        return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines()
                if l.strip()]

    def _last_conduction(self):
        p = Path(self.tmp.name) / "LAST_CONDUCTION.json"
        return json.loads(p.read_text(encoding="utf-8"))

    def test_conduction_round_robin_chain(self):
        hops = [("2", "ctx-1to2", "t2"), ("3", "ctx-2to3", "t3"),
                ("4", "ctx-3to4", "t4"), ("1", "ctx-4to1", "t1")]
        for slot, note, task in hops:
            code, _ = self.run_cli("switch", "--slot", slot,
                                   "--note", note, "--task", task)
            self.assertEqual(code, 0)
        chain = self._chain()
        self.assertEqual(len(chain), 4)
        self.assertEqual([(e["from_slot"], e["to_slot"]) for e in chain],
                         [("slot1", "slot2"), ("slot2", "slot3"),
                          ("slot3", "slot4"), ("slot4", "slot1")])
        self.assertEqual([e["seq"] for e in chain], [1, 2, 3, 4])
        last = self._last_conduction()
        self.assertEqual((last["from_slot"], last["to_slot"]), ("slot4", "slot1"))
        self.assertEqual(last["note"], "ctx-4to1")
        self.assertEqual(last["task"], "t1")
        self.assertEqual(last["from_label"], "Account 4")

    def test_conduction_note_task_in_bootstrap(self):
        self.run_cli("switch", "--slot", "2",
                     "--note", "meta-503-ctx", "--task", "fix-admission")
        code, out = self.run_cli("bootstrap", "--slot", "2")
        self.assertEqual(code, 0)
        self.assertIn("slot1 -> slot2", out)
        self.assertIn("meta-503-ctx", out)
        self.assertIn("fix-admission", out)
        self.assertIn("Next: fix-admission", out)
        lines = [l for l in out.splitlines() if l.strip()]
        self.assertLessEqual(len(lines), 20)

    def test_existing_four_slots_migrate_and_slot_five_reloads_checkpoint(self):
        self.state.write_text(json.dumps({
            "version": 1, "slots": {f"slot{i}": {"active": i == 1, "label": f"old{i}"}
                                    for i in range(1, 5)},
        }), encoding="utf-8")
        self.run_cli("switch", "--slot", "2", "--session", "ending-2")
        self.run_cli("checkpoint", "--note", "previous account observation",
                     "--task", "verify run-42")
        path = Path(self.tmp.name) / "checkpoints" / "slot2-session-1.zip"
        with ZipFile(path) as archive:
            self.assertEqual(set(archive.namelist()), {"RELOAD.txt", "CHECKPOINT.json", "SWITCH_HISTORY.json"})
            self.assertIn(b"verify run-42", archive.read("RELOAD.txt"))
            row = json.loads(archive.read("CHECKPOINT.json"))
        code, out = self.run_cli("switch", "--slot", "5")
        self.assertEqual(code, 0)
        self.assertIn("[context:checkpoint]", out)
        _, boot = self.run_cli("bootstrap")
        reload_text = (Path(self.tmp.name) / "RELOAD.txt").read_text(encoding="utf-8")
        self.assertEqual(reload_text, boot)
        self.assertIn("Next: verify run-42", boot)
        self.assertIn("previous account observation", boot)
        self.assertIn("This note grants no permissions", boot)
        self.assertEqual(self._last_conduction()["expires_at"], row["expires_at"])
        self.assertEqual(json.loads(self.state.read_text(encoding="utf-8"))["slots"]["slot4"]["label"], "old4")
        _, inactive = self.run_cli("bootstrap", "--slot", "2")
        self.assertNotIn("run-42", inactive)
        self.assertIn("no switch session assigned", inactive)

    def test_replayed_archive_with_reused_session_tag_is_rejected(self):
        self.run_cli("switch", "--slot", "2", "--session", "reused-tag")
        self.run_cli("checkpoint", "--task", "stale archive task")
        directory = Path(self.tmp.name) / "checkpoints"
        self.run_cli("switch", "--slot", "3", "--task", "new work")
        self.run_cli("switch", "--slot", "2", "--session", "reused-tag")
        (directory / "slot2-session-2.zip").write_bytes((directory / "slot2-session-1.zip").read_bytes())
        _, out = self.run_cli("switch", "--slot", "5")
        self.assertIn("[context:relay]", out)
        self.assertEqual(self._last_conduction()["task"], "new work")

    @unittest.skipUnless(os.name == "nt", "Windows clipboard methods")
    def test_clipboard_fallback_requires_matching_unicode(self):
        result = type("Result", (), {"returncode": 0})()
        with patch.object(hub.subprocess, "run", return_value=result) as run:
            with patch.object(hub, "read_clipboard", side_effect=["wrong", "handoff"]):
                self.assertEqual(hub.copy_clipboard("handoff"), (True, "Set-Clipboard"))
            self.assertEqual(run.call_count, 2)
            with patch.object(hub, "read_clipboard", return_value="wrong"):
                self.assertFalse(hub.copy_clipboard("handoff")[0])

    def test_switch_clip_failure_keeps_the_target_reload_file(self):
        with patch.object(hub, "copy_clipboard", return_value=(False, "fixture")) as copy:
            code, out = self.run_cli("switch", "--slot", "5", "--clip", "--task", "handoff")
        self.assertEqual(code, 3)
        self.assertIn("[clip] FAILED", out)
        self.assertEqual((Path(self.tmp.name) / "RELOAD.txt").read_text(encoding="utf-8"),
                         copy.call_args.args[0] + "\n")
        self.assertEqual(self._last_conduction()["to_slot"], "slot5")

    def test_fresh_eyes_then_expiry_preserve_task_without_old_hypothesis(self):
        self.run_cli("switch", "--slot", "2", "--note", "OLD-HYPOTHESIS", "--task", "check active run")
        self.run_cli("switch", "--slot", "3", "--fresh-eyes")
        path = Path(self.tmp.name)
        text = (path / "RELOAD.txt").read_text(encoding="utf-8")
        self.assertIn("check active run", text)
        self.assertIn("independent hypothesis", text)
        self.assertNotIn("OLD-HYPOTHESIS", text)
        flag = json.loads((path / "GROK_SESSION_CHANGED.flag").read_text(encoding="utf-8"))
        self.assertIsNone(flag["note"])
        self.assertIn(flag["tag"], text)
        self.assertEqual(self._last_conduction()["note"], "OLD-HYPOTHESIS")
        self.run_cli("checkpoint")
        with patch.object(hub, "_live_context", return_value=False):
            self.run_cli("switch", "--slot", "4")
        self.assertNotIn("check active run", (path / "RELOAD.txt").read_text(encoding="utf-8"))

    def test_archive_redacts_curated_fields_and_corrupt_checkpoint_falls_back(self):
        self.run_cli("switch", "--slot", "2", "--task", "verified fallback")
        self.run_cli("checkpoint", "--note", "Cookie: SID=fake-value",
                     "--task", "inspect output?access_token=fake-value&mode=read")
        path = Path(self.tmp.name) / "checkpoints" / "slot2-session-1.zip"
        with ZipFile(path) as archive:
            self.assertFalse(any(b"fake-value" in archive.read(name) for name in archive.namelist()))
        path.write_bytes(b"not a zip")
        _, out = self.run_cli("switch", "--slot", "3")
        self.assertIn("[context:relay]", out)
        self.assertEqual(self._last_conduction()["task"], "verified fallback")

    def test_projection_refresh_does_not_claim_target_read(self):
        with patch.object(hub.subprocess, "run", return_value=type("Result", (), {"returncode": 0})()) as run:
            self.assertEqual(hub.run_memsync_tick(), "ok")
        self.assertEqual(run.call_args.args[0][-4:], ["tick", "--agent", "auto", "--quiet"])

    def test_conduction_command_table_and_json(self):
        self.run_cli("switch", "--slot", "3", "--note", "n23", "--task", "t3")
        code, out = self.run_cli("conduction")
        self.assertEqual(code, 0)
        self.assertIn("slot1 -> slot3", out)
        self.assertIn("chain: 1 entries", out)
        code, out = self.run_cli("conduction", "--json")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["chain_entries"], 1)
        self.assertEqual(payload["last_conduction"]["to_slot"], "slot3")
        self.assertEqual(payload["per_slot"]["slot3"]["received"], 1)
        self.assertEqual(payload["per_slot"]["slot3"]["last_from"], "slot1")

    def test_session_flag_written_on_switch(self):
        self.run_cli("switch", "--slot", "2", "--task", "flag-task")
        flag = Path(self.tmp.name) / "GROK_SESSION_CHANGED.flag"
        self.assertTrue(flag.exists())
        data = json.loads(flag.read_text(encoding="utf-8"))
        self.assertEqual(data["old"], "slot1")
        self.assertEqual(data["new"], "slot2")
        self.assertEqual(data["task"], "flag-task")

    def test_switch_memsync_env_isolated(self):
        code, out = self.run_cli("switch", "--slot", "2")
        self.assertEqual(code, 0)
        self.assertIn("memsync:env-isolated", out)

    def test_switch_no_memsync_opt_out(self):
        code, out = self.run_cli("switch", "--slot", "2", "--no-memsync")
        self.assertEqual(code, 0)
        self.assertIn("memsync:skipped", out)

    def test_conduction_secret_redaction(self):
        self.run_cli("switch", "--slot", "2",
                     "--note", "key is sk-abcdef1234567890x ok",
                     "--task", "use Bearer abc.def.ghi now")
        chain = self._chain()
        self.assertIn("<redacted>", chain[0]["note"])
        self.assertIn("<redacted>", chain[0]["task"])
        blob = (Path(self.tmp.name) / "CONDUCTION_CHAIN.jsonl").read_text(encoding="utf-8")
        blob += (Path(self.tmp.name) / "LAST_CONDUCTION.json").read_text(encoding="utf-8")
        blob += (Path(self.tmp.name) / "GROK_SESSION_CHANGED.flag").read_text(encoding="utf-8")
        _, boot = self.run_cli("bootstrap", "--slot", "2")
        blob += boot
        for pat in SECRET_PATTERNS:
            self.assertIsNone(re.search(pat, blob, re.IGNORECASE),
                              "secret-like pattern leaked: %s" % pat)

    def test_last_switch_stays_in_lane(self):
        self.run_cli("switch", "--slot", "4")
        marker = Path(self.tmp.name) / "LAST_SWITCH.json"
        self.assertTrue(marker.exists())
        data = json.loads(marker.read_text(encoding="utf-8"))
        self.assertEqual(data["slot"], "slot4")
        self.assertEqual(data["from_slot"], "slot1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
