"""Exercise journal recovery on isolated, byte-for-byte fixtures."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

from scripts import memsync


SCRIPT = Path(__file__).resolve().with_name("memsync.py")


class JournalRecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.directory = root / "repo" / "data" / "agent-handoff" / "shared-memory"
        self.directory.mkdir(parents=True)
        self.journal = self.directory / "journal.jsonl"
        self.state = self.directory / "state.json"
        self.env = dict(
            os.environ, MEMSYNC_REPO=str(root / "repo"), MEMSYNC_HOME=str(root / "home"),
            MEMSYNC_TEMP=str(root / "temp"), MEMSYNC_CHANNEL=str(root / "channel.md"),
            MEMSYNC_NO_CHANNEL="1", MEMSYNC_ACTIVITY_SIGNAL="0",
        )
        self.prefix = self.record() + self.record(2, "second")
        self.journal.write_bytes(self.prefix)
        self.write_state([2, "second"])
        (self.directory / "heartbeat.json").write_text(
            json.dumps({"epoch": int(time.time())}), encoding="utf-8",
        )

    def record(self, revision=1, event="first", **changes):
        row = dict(
            id=event, ts="2026-12-04 06:30 KST", agent="dot", kind="PROGRESS",
            src="progress", text="fixture", event=event, task="fixture-task",
            session="fixture-session", revision=revision, payloadHash="a" * 64,
        )
        row.update(changes)
        return json.dumps(row).encode("utf-8") + b"\r\n"

    def write_state(self, projection):
        self.state.write_bytes(json.dumps({
            "projection": projection, "promoProjection": [2, "second"],
            "offsets": {"fixture": 42}, "acked": {"dot": ["first"]},
        }).encode("utf-8") + b"\r\n")

    def cli(self, *args, code=0):
        run = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), *args], env=self.env,
            capture_output=True, encoding="utf-8", timeout=20,
        )
        self.assertNotIn("Traceback", run.stderr)
        self.assertEqual(run.returncode, code, (run.stdout, run.stderr))
        return json.loads(run.stdout)

    def assert_backup(self, receipt, journal, state):
        with zipfile.ZipFile(receipt["backupPath"]) as backup:
            self.assertEqual(backup.namelist(), ["journal.jsonl", "state.json"])
            self.assertEqual(backup.read("journal.jsonl"), journal)
            self.assertEqual(backup.read("state.json"), state)

    def test_status_diagnoses_stamp_drift_and_can_rebuild_it(self):
        self.write_state([2, "wrong"])
        preimage = self.state.read_bytes()
        error = self.cli("status", code=5)
        self.assertEqual(error["reason"], "projection_stamp_mismatch")
        self.assertEqual((error["index"], error["key"]), (2, "projection"))
        self.assertEqual(self.state.read_bytes(), preimage)
        repair = self.cli("status", "--auto-repair-corrupt")["repair"]
        self.assertEqual(repair["status"], "repaired")
        self.assertTrue(repair["stampRebuilt"])
        self.assertEqual(repair["quarantinedCount"], 0)
        self.assert_backup(repair, self.prefix, preimage)
        self.assertEqual(self.journal.read_bytes(), self.prefix)
        state = json.loads(self.state.read_bytes())
        self.assertEqual(state["projection"], [2, "second"])
        self.assertEqual(state["offsets"], {"fixture": 42})
        self.assertEqual(state["acked"], {"dot": ["first"]})

    def test_malformed_tail_quarantine_preserves_exact_prefix_and_tick_recovers(self):
        tail = b'{"bad":\r\n\xff'
        original = self.prefix + tail
        self.journal.write_bytes(original)
        state = self.state.read_bytes()
        error = self.cli("tick", "--quiet", code=5)
        self.assertEqual((error["reason"], error["index"]), ("malformed_json_tail", 3))
        self.assertEqual(self.journal.read_bytes(), original)
        repair = self.cli("repair-journal")
        self.assertEqual(repair["status"], "repaired")
        self.assertEqual(repair["quarantinedCount"], 2)
        self.assertFalse(repair["stampRebuilt"])
        self.assert_backup(repair, original, state)
        self.assertEqual(Path(repair["quarantinePath"]).read_bytes(), tail)
        self.assertEqual(self.journal.read_bytes(), self.prefix)
        self.assertEqual(self.cli("tick")["entries"], 2)
        self.assertEqual(self.cli("repair-journal")["status"], "clean")

    def test_duplicate_event_and_repeated_revision_are_quarantined_at_tail(self):
        for row, reason in (
            (self.record(2, "second", id="replayed-row"), "duplicate_event"),
            (self.record(2, "retry"), "non_sequential_revision"),
        ):
            with self.subTest(reason=reason):
                self.journal.write_bytes(self.prefix + row)
                error = self.cli("status", code=5)
                self.assertEqual((error["reason"], error["index"]), (reason, 3))
                self.assertEqual(error["key"], ["fixture-task", "dot", "fixture-session"])
                result = self.cli("tick", "--auto-repair-corrupt")
                self.assertEqual(result["entries"], 2)
                self.assertEqual(result["repair"]["quarantinedCount"], 1)
                self.assertEqual(Path(result["repair"]["quarantinePath"]).read_bytes(), row)
                self.assertEqual(self.journal.read_bytes(), self.prefix)

    def test_ambiguous_corruption_stays_intact(self):
        for suffix, reason in (
            (self.record(4, "gap"), "non_sequential_revision"),
            (self.record(3, "bad-hash", payloadHash="invalid"), "invalid_payload_hash"),
            (b'{not-json}\n' + self.record(3, "third"), "malformed_json"),
            (self.record(2, "second") + self.record(3, "third"), "duplicate_event"),
            (self.record(3, "second"), "duplicate_event"),
            (self.record(2, "second", payloadHash="b" * 64), "duplicate_event"),
            (self.record(True, "first"), "duplicate_event"),
            (b'{}\n', "invalid_entry"),
        ):
            with self.subTest(reason=reason, suffix=suffix[:20]):
                original = self.prefix + suffix
                self.journal.write_bytes(original)
                state = self.state.read_bytes()
                error = self.cli("repair-journal", code=5)
                self.assertEqual((error["status"], error["reason"]), ("blocked", reason))
                self.assertIsNone(error["backupPath"])
                self.assertEqual(self.journal.read_bytes(), original)
                self.assertEqual(self.state.read_bytes(), state)
        self.assertEqual(list(self.directory.glob("*quarantine*")), [])

    def test_materialized_count_prevents_repair_of_potential_truncation(self):
        self.journal.write_bytes(self.record())
        preimage = self.state.read_bytes()
        result = self.cli("status", "--auto-repair-corrupt", code=5)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "projection_stamp_mismatch")
        self.assertEqual(self.journal.read_bytes(), self.record())
        self.assertEqual(self.state.read_bytes(), preimage)

    def test_storage_failure_before_rewrite_preserves_both_originals(self):
        tail = b'{"unfinished":'
        original = self.prefix + tail
        self.journal.write_bytes(original)
        state = self.state.read_bytes()
        atomic_write = memsync.wr_atomic
        for suffix in (".zip", ".quarantine.jsonl"):
            with self.subTest(failed_write=suffix):
                def fail_write(path, data):
                    if path.endswith(suffix):
                        raise OSError("fixture storage failure")
                    atomic_write(path, data)

                with patch.dict(os.environ, self.env), patch.object(memsync, "wr_atomic", fail_write):
                    rc, receipt = memsync._repair_command(memsync.P())
                self.assertEqual((rc, receipt["status"], receipt["quarantinedCount"]), (5, "error", 0))
                self.assertEqual(self.journal.read_bytes(), original)
                self.assertEqual(self.state.read_bytes(), state)
                if suffix == ".zip":
                    self.assertIsNone(receipt["backupPath"])
                else:
                    self.assert_backup(receipt, original, state)


if __name__ == "__main__":
    unittest.main()
