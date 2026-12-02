"""Offline regression tests for NUL-corrupted selfimprove artifact archival recovery."""
import hashlib
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from selfimprove.collect import collect
from selfimprove.common import inspect_json_artifact

NOW = datetime(2026, 11, 28, 0, 30, tzinfo=timezone.utc)


def _record(text, code=1, ts=NOW):
    return {
        "timestamp": ts.isoformat(),
        "type": "event_msg",
        "payload": {
            "type": "item_completed",
            "item": {
                "type": "CommandExecution",
                "command": ["python", "-B", "scripts/example.py"],
                "exit_code": code,
                "status": "failed" if code else "completed",
                "stdout": text,
                "stderr": "",
                "duration": {"secs": 1},
            },
        },
    }


class CorruptionRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.out = self.root / "var" / "selfimprove"
        self.sessions = self.root / "sessions"
        self.out.mkdir(parents=True)
        self.sessions.mkdir(parents=True)

    def test_nul_corrupt_artifacts_are_archived_byte_for_byte_before_reset(self):
        nul_cursor = b"\x00" * 512
        nul_events = b"\x00" * 256
        bad_obs = b"\xff\xfe\x00corrupt"
        bad_collect = b"{\"broken\":"
        artifacts = {
            "cursor.json": nul_cursor,
            "events.jsonl": nul_events,
            "observations.json": bad_obs,
            "collect.json": bad_collect,
        }
        expected_hashes = {
            name: hashlib.sha256(blob).hexdigest() for name, blob in artifacts.items()
        }
        for name, blob in artifacts.items():
            (self.out / name).write_bytes(blob)

        cur_rep = inspect_json_artifact(self.out / "cursor.json")
        self.assertEqual(cur_rep["status"], "corrupt")
        self.assertEqual(cur_rep["nulBytes"], 512)
        self.assertEqual(cur_rep["errorClass"], "NulByteCorruption")

        (self.sessions / "sample.jsonl").write_text(
            json.dumps(_record("UnicodeEncodeError: cp949")) + "\n", encoding="utf-8"
        )
        res = collect(self.root, self.sessions, self.out, now=NOW)
        self.assertEqual(res["events"], 1)
        self.assertEqual(len(res["recoveredCorrupt"]), 4)

        archive_dir = self.out / "corrupt-archive"
        receipt_lines = [
            json.loads(line)
            for line in (archive_dir / "receipts.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertEqual(len(receipt_lines), 4)
        for receipt in receipt_lines:
            name = receipt["artifact"]
            archived = (archive_dir / receipt["archiveFile"]).read_bytes()
            self.assertEqual(hashlib.sha256(archived).hexdigest(), expected_hashes[name])

        # Second pass should be clean with no further corruptions.
        res2 = collect(self.root, self.sessions, self.out, now=NOW)
        self.assertEqual(res2["events"], 1)
        self.assertNotIn("recoveredCorrupt", res2)


if __name__ == "__main__":
    unittest.main()
