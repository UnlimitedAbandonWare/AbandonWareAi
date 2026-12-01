"""Failure injection for unknown lease evidence and model-match evidence."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import session_close_gate as gate


class CloseGateFailureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.task = "fixture"
        self.task_dir = self.root / "data/agent-handoff/codex-autonomy" / self.task
        self.task_dir.mkdir(parents=True)
        self.report = self.task_dir / "REPORT.md"
        self.report.write_text("## Acceptance\n- A1: PASS\n", encoding="utf-8")
        (self.task_dir / "test.log").write_text("reference only\n", encoding="utf-8")
        self.locks = self.root / "__patch_drop__/source-edit-locks"
        self.lease = self.locks / "foreign.lock/lease.json"
        self.lease.parent.mkdir(parents=True)
        self.valid_lease = {"topic": "foreign", "expiresAtUtc": "2999-01-01T00:00:00+00:00",
                            "targetPaths": ["scripts/other.py"], "taskIdHash": gate._sha256_text("other")}
        self.lease.write_text(json.dumps(self.valid_lease), encoding="utf-8")
        self.journal = {"status": "closed", "plannedScope": ["scripts/x.py"], "events": []}
        for name, value in (("LOCKS", self.locks), ("JOURNAL_ROOT", self.task_dir.parent),
                            ("HANDOFF", self.root / "data/agent-handoff")):
            mock.patch.object(gate, name, value).start()
        mock.patch.object(gate.subprocess, "run", side_effect=AssertionError("subprocess forbidden")).start()
        self.addCleanup(mock.patch.stopall)

    def close(self, **kwargs):
        return gate.close_gate(self.task, root=self.root, journal=self.journal,
                               changed=set(), report_override=self.report, **kwargs)

    def assert_unknown_lease_blocks(self):
        verdict, code, detail = self.close()
        self.assertEqual(code, 1, detail)
        self.assertEqual(verdict, "BLOCKED:4_foreign_lease")
        self.assertEqual(detail["closureStatus"], "BLOCKED")
        self.assertEqual(detail["checks"]["4_foreign_lease"]["reason"], "lease-evidence-unavailable")

    def test_lease_read_exception_blocks_closure(self):
        original = Path.read_bytes

        def read(path):
            if path == self.lease:
                raise PermissionError("private fixture detail")
            return original(path)

        with mock.patch.object(Path, "read_bytes", read):
            self.assert_unknown_lease_blocks()

    def test_corrupt_lease_json_blocks_closure(self):
        self.lease.write_text("{", encoding="utf-8")
        self.assert_unknown_lease_blocks()

    def test_nonobject_lease_is_unknown_evidence(self):
        self.lease.write_text("[]", encoding="utf-8")
        self.assert_unknown_lease_blocks()

    def test_empty_or_incomplete_lease_is_unknown_evidence(self):
        for content in ("", "{}", json.dumps(dict(self.valid_lease, targetPaths="scripts/x.py"))):
            with self.subTest(content=content):
                self.lease.write_text(content, encoding="utf-8")
                self.assert_unknown_lease_blocks()

    def test_missing_lease_file_is_unknown_evidence(self):
        self.lease.unlink()
        self.assert_unknown_lease_blocks()

    def test_invalid_expiry_cannot_hide_lease_evidence(self):
        for expiry in ("invalid", "2020-01-01T00:00:00"):
            with self.subTest(expiry=expiry):
                self.lease.write_text(json.dumps(dict(self.valid_lease, expiresAtUtc=expiry)), encoding="utf-8")
                self.assert_unknown_lease_blocks()

    def test_expired_own_lease_still_requires_end(self):
        self.lease.write_text(json.dumps(dict(self.valid_lease,
            expiresAtUtc="2000-01-01T00:00:00+00:00", taskIdHash=gate._sha256_text(self.task))), encoding="utf-8")
        _, code, detail = self.close()
        self.assertEqual(code, 1, detail)
        self.assertEqual(detail["checks"]["5_journal_lease"]["status"], "FAIL")
        self.assertEqual(detail["closureStatus"], "BLOCKED")

    def test_unknown_lease_also_blocks_start(self):
        self.lease.write_text("{", encoding="utf-8")
        manifest = self.root / "targets.json"
        manifest.write_text('{"targets":[{"path":"scripts/x.py"}]}', encoding="utf-8")
        with mock.patch.object(gate, "_load_hot_paths", return_value=[]):
            verdict, code, detail = gate.check_start(manifest, None)
        self.assertEqual(code, 1, detail)
        self.assertIn("lease-evidence-unavailable", verdict)

    def test_empty_or_malformed_targets_cannot_start(self):
        manifest = self.root / "targets.json"
        for content in ("", "{}", '{"targets":[', '{"targets":[]}', '{"targets":[{}]}'):
            with self.subTest(content=content), mock.patch.object(gate, "_load_hot_paths", return_value=[]):
                manifest.write_text(content, encoding="utf-8")
                verdict, code, detail = gate.check_start(manifest, None)
                self.assertEqual(code, 1, detail)
                self.assertTrue(verdict.startswith("HOLD:"))

    def test_plain_path_manifest_remains_supported(self):
        manifest = self.root / "targets.txt"
        manifest.write_text("scripts/x.py\n", encoding="utf-8")
        with mock.patch.object(gate, "_load_hot_paths", return_value=[]):
            verdict, code, _ = gate.check_start(manifest, None)
        self.assertEqual((verdict, code), ("GO", 0))

    def test_missing_or_null_model_match_is_not_golden_pass(self):
        with mock.patch.object(gate, "_server_up", return_value=True):
            for value in (None, "absent"):
                with self.subTest(value=value):
                    row = {"id": "C1", "verdict": "PASS"}
                    if value != "absent":
                        row["modelMatched"] = value
                    runner = lambda cmd: {"rc": 0, "stdout": json.dumps({"results": [row]}), "stderr": ""}
                    _, code, detail = self.close(golden=["C1"], runner=runner)
                    self.assertEqual(code, 1, detail)
                    self.assertEqual(detail["checks"]["3_golden"]["status"], "FAIL")

    def test_legacy_reference_pass_still_does_not_prove_goal(self):
        _, code, detail = self.close(leases=[])
        self.assertEqual(code, 0, detail)
        self.assertEqual(detail["evidenceStatus"], "REFERENCE_ONLY")
        self.assertEqual(detail["goalCompletion"], "NOT_PROVEN")


if __name__ == "__main__":
    unittest.main()
