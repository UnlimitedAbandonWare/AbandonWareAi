import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts import agent_session_conflict_resolver as resolver


class CodexLeaseReapTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.base = self.root / "data/agent-handoff/codex-autonomy"
        self.claim = self.base / "fixture-01/scope-claim-work.json"
        self.claim.parent.mkdir(parents=True)
        self.record = {
            "schemaVersion": "awx.agent-scope-claim.v1",
            "taskId": "fixture-01", "agent": "codex", "topic": "work", "leaseName": "work.lock",
            "fingerprint": "a" * 64, "released": False, "ttlMinutes": 1,
            "claimedAtUtc": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
        }
        self.claim.write_text(json.dumps(self.record), encoding="utf-8")

    def run_reap(self, owner_state, recovered_count=0, dry_run=False, sibling=False):
        status_rows = [{"topic": "work", "taskIdHash": hashlib.sha256(b"fixture-01").hexdigest(),
                        "ownerState": owner_state, "leaseId": "b" * 32}]
        if sibling:
            status_rows.append(dict(status_rows[0], ownerState="dead", leaseId="c" * 32))
        responses = [
            SimpleNamespace(returncode=0, stdout=json.dumps({"sourceLeases": status_rows})),
            SimpleNamespace(returncode=0, stdout=json.dumps({
                "recoveredCount": recovered_count,
                "recoveries": [{"leaseId": "b" * 32, "state": "quarantined"}] if recovered_count else [],
            })),
        ]
        with patch.object(resolver, "REPO_ROOT", self.root), patch.object(resolver, "CODEX_AUTONOMY_DIR", self.base), \
                patch("scripts.agent_scope_lease.run_ps", side_effect=responses) as native:
            result = resolver.release_expired_codex_leases(dry_run=dry_run)
        return result, native.call_args_list

    def test_expired_claim_with_unknown_owner_stays_unreleased(self):
        result, calls = self.run_reap("unknown")
        self.assertEqual(result["releasedCount"], 0)
        self.assertEqual(len(calls), 1)
        self.assertFalse(json.loads(self.claim.read_text())["released"])

    def test_native_recovery_failure_preserves_claim(self):
        result, calls = self.run_reap("dead")
        self.assertEqual(result["releasedCount"], 0)
        self.assertEqual(calls[1].kwargs["recovery_lock"], "work.lock")
        self.assertEqual(calls[1].kwargs["fingerprint"], self.record["fingerprint"])
        self.assertFalse(json.loads(self.claim.read_text())["released"])

    def test_successful_native_recovery_closes_claim_metadata(self):
        result, _ = self.run_reap("dead", recovered_count=1)
        self.assertEqual(result["releasedCount"], 1)
        record = json.loads(self.claim.read_text())
        self.assertTrue(record["released"])
        self.assertEqual(record["releaseReason"], "native-dead-owner-recovered")

    def test_dry_run_leaves_proven_dead_owner_unmodified(self):
        result, calls = self.run_reap("dead", dry_run=True)
        self.assertEqual(result["releasedCount"], 0)
        self.assertEqual(len(calls), 1)
        self.assertFalse(json.loads(self.claim.read_text())["released"])

    def test_legacy_claim_tracks_exact_recovery_with_a_same_topic_sibling(self):
        result, calls = self.run_reap("dead", recovered_count=1, sibling=True)
        self.assertEqual(result["releasedCount"], 1)
        self.assertEqual(calls[1].kwargs["fingerprint"], self.record["fingerprint"])
        self.assertTrue(json.loads(self.claim.read_text())["released"])

    def test_exact_claim_does_not_attempt_recovery_for_a_dead_sibling(self):
        self.record["leaseId"] = "b" * 32
        self.claim.write_text(json.dumps(self.record), encoding="utf-8")
        result, calls = self.run_reap("alive", sibling=True)
        self.assertEqual(result["releasedCount"], 0)
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
