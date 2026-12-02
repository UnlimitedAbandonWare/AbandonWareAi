"""Friction regression fixtures for checkpoint_doctor scan/run paths; offline, no user sessions."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
import checkpoint_doctor as doctor


class CheckpointDoctorFrictionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def make_run(self, name="lane/cycle-1", status="verified", **fields):
        run = self.root / "data" / "agent-handoff" / name
        run.mkdir(parents=True)
        body = {"status": status, "nextAction": "verify delivery",
                "manifest": {"targets": ["a.py"], "lease": None}}
        body.update(fields)
        (run / "checkpoint.json").write_text(json.dumps(body), encoding="utf-8")
        return run

    def cli(self, *args):
        result = subprocess.run([sys.executable, "-B", str(SCRIPTS / "checkpoint_doctor.py"),
                                 "--root", str(self.root), *args],
                                capture_output=True, text=True, encoding="utf-8")
        return result.returncode, json.loads(result.stdout or "{}")

    def test_latest_returns_newest_run_without_internal_error(self):
        import os
        old = self.make_run("lane/old")
        newest = self.make_run("lane/new", status="sealed")
        os.utime(old / "checkpoint.json", (1000000000, 1000000000))
        code, out = self.cli("--latest")
        self.assertEqual(0, code, out)
        self.assertEqual(str(newest), out["run"])
        self.assertEqual("sealed", out["status"])

    def test_latest_skips_unstatable_candidate(self):
        self.make_run("lane/good")
        ghost = self.root / "data" / "agent-handoff" / "lane" / "ghost"
        ghost.mkdir(parents=True)
        (ghost / "checkpoint.json").write_text("{}", encoding="utf-8")
        real_stat = Path.stat

        def flaky(self, **kwargs):
            if self.name == "checkpoint.json" and self.parent.name == "ghost":
                raise FileNotFoundError("gone mid-scan")
            return real_stat(self, **kwargs)

        with patch.object(Path, "stat", flaky):
            run, skipped = doctor.latest_checkpoint_run(self.root)
        self.assertEqual("good", run.name)
        self.assertGreaterEqual(skipped, 1)

    def test_latest_scan_oserror_never_raises(self):
        with patch.object(doctor.os, "walk", side_effect=OSError("denied")):
            run, skipped = doctor.latest_checkpoint_run(self.root)
        self.assertIsNone(run)
        self.assertGreaterEqual(skipped, 1)

    def test_latest_empty_tree_reports_missing_with_next_action(self):
        code, out = self.cli("--latest")
        self.assertEqual(2, code, out)
        self.assertIn("checkpoint-json-missing", out["errors"])
        self.assertIn("--latest", out["nextAction"])

    def test_run_relative_path_falls_back_to_root(self):
        self.make_run("lane/cycle-rel", status="prepared")
        code, out = self.cli("--run", str(Path("data/agent-handoff/lane/cycle-rel")))
        self.assertEqual(0, code, out)
        self.assertEqual("prepared", out["status"])

    def test_run_non_object_checkpoint_json_is_rejected_not_crash(self):
        run = self.root / "data" / "agent-handoff" / "lane" / "cycle-list"
        run.mkdir(parents=True)
        (run / "checkpoint.json").write_text("[1, 2, 3]", encoding="utf-8")
        code, out = self.cli("--run", str(run))
        self.assertEqual(2, code, out)
        self.assertIn("checkpoint-json-invalid", out["errors"])
        self.assertTrue(out["nextAction"])

    def test_run_bad_utf8_checkpoint_json_reports_unreadable(self):
        run = self.root / "data" / "agent-handoff" / "lane" / "cycle-bad"
        run.mkdir(parents=True)
        (run / "checkpoint.json").write_bytes(b"\xff\xfe\x00bad")
        code, out = self.cli("--run", str(run))
        self.assertEqual(2, code, out)
        self.assertIn("checkpoint-json-unreadable", out["errors"])

    def test_run_garbage_lease_and_manifest_never_crashes(self):
        self.make_run("lane/cycle-lease", status="sealed",
                      manifest={"targets": "notalist", "lease": {"path": 12345}})
        code, out = self.cli("--run", str(self.root / "data" / "agent-handoff" / "lane" / "cycle-lease"))
        self.assertEqual(0, code, out)
        self.assertEqual(0, out["targetCount"])
        self.assertTrue(out["hint"])

    def test_load_lease_survives_everything(self):
        self.assertIsNone(doctor.load_lease(self.root, None))
        self.assertIsNone(doctor.load_lease(self.root, "nope"))
        self.assertFalse(doctor.load_lease(self.root, {"path": 1})["present"])
        self.assertFalse(doctor.load_lease(self.root, {})["present"])
        self.assertFalse(doctor.load_lease(self.root, {"path": "missing.json"})["present"])
        junk = self.root / "junk.json"
        junk.write_text("5", encoding="utf-8")
        self.assertTrue(doctor.load_lease(self.root, {"path": "junk.json"})["unreadable"])
        junk.write_bytes(b"\xff\xfe")
        self.assertTrue(doctor.load_lease(self.root, {"path": "junk.json"})["unreadable"])

    def test_write_contract_surfaces_real_refusal_code(self):
        task = "fixture-task"
        state = self.root / "data/agent-handoff/codex-autonomy" / task / "state.md"
        state.parent.mkdir(parents=True)
        contract = {"schemaVersion": doctor.CONTINUITY_SCHEMA, "taskId": task,
                    "revision": 1, "instructionRef": "user:fixture", "observedAt": "2026-10-08T11:00:00Z",
                    "goal": "g", "nonGoals": [], "taskStatus": "active", "supersedes": None,
                    "deliverables": [], "remaining": [], "blockers": [], "nextAction": "n",
                    "accessFailures": [], "preferenceEvents": []}
        state.write_text("continuity: " + json.dumps(contract) + "\n", encoding="utf-8")
        doc = dict(contract, revision=3, observedAt="2026-10-08T12:00:00Z")
        update = self.root / "update.json"
        update.write_text(json.dumps(doc), encoding="utf-8")
        code, out = self.cli("--state", str(state), "--write-contract", str(update),
                             "--expected-revision", "1")
        self.assertEqual(5, code, out)
        self.assertIn("state-revision-conflict", out["errors"])
        self.assertIn("state-revision-conflict", out["remedies"])
        self.assertIn("--state", out["remedies"]["state-revision-conflict"])

    def test_bare_invocation_emits_json_not_traceback(self):
        code, out = self.cli()
        self.assertEqual(2, code)
        self.assertIn("checkpoint-json-missing", out["errors"])
        self.assertTrue(out["nextAction"])


if __name__ == "__main__":
    unittest.main()
