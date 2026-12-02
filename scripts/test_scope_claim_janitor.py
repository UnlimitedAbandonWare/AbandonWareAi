"""Tmp-fixture tests for scripts/scope_claim_janitor.py (stdlib unittest)."""
import hashlib
import importlib.util
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path


SCRIPT = Path(__file__).with_name("scope_claim_janitor.py")
SPEC = importlib.util.spec_from_file_location("scope_claim_janitor", SCRIPT)
JAN = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(JAN)

NOW = datetime(2026, 10, 31, 12, 0, 0, tzinfo=timezone.utc)


def _claim(**over):
    base = {
        "schemaVersion": "awx.agent-scope-claim.v1",
        "taskId": "task-fixture-0001",
        "agent": "codex-fixture",
        "ownerId": "codex-fixture-task-fixture-0001",
        "leaseName": "task-fixture-0001.lock",
        "ttlMinutes": 180,
        "claimedAtUtc": (NOW - timedelta(days=4)).isoformat(),
        "released": False,
    }
    base.update(over)
    return base


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "codex-autonomy"
        self.root.mkdir(parents=True)

    def write_claim(self, task_dir, name, payload, raw=None):
        d = self.root / task_dir
        d.mkdir(parents=True, exist_ok=True)
        p = d / name
        if raw is not None:
            p.write_text(raw, encoding="utf-8")
        else:
            p.write_text(json.dumps(payload), encoding="utf-8")
        return p

    def classify(self, live_blob="", live_tokens=(), recursive=False):
        return JAN.classify_claims(
            self.root,
            age_days=3.0,
            live_blob=live_blob,
            live_tokens=live_tokens,
            now=NOW,
            recursive=recursive,
        )


class TestClassification(Fixture):
    def test_held_stale_dead_owner_is_candidate(self):
        self.write_claim("t1", "scope-claim-t1.json", _claim())
        buckets = self.classify()
        self.assertEqual(len(buckets["candidate"]), 1)
        self.assertEqual(buckets["candidate"][0]["taskId"], "task-fixture-0001")

    def test_released_claim_skipped(self):
        self.write_claim(
            "t1",
            "scope-claim-t1.json",
            _claim(
                released=True,
                releasedAtUtc=(NOW - timedelta(days=3, hours=12)).isoformat(),
                releaseReason="done",
            ),
        )
        buckets = self.classify()
        self.assertEqual(len(buckets["released"]), 1)
        self.assertEqual(len(buckets["candidate"]), 0)

    def test_fresh_held_skipped(self):
        self.write_claim(
            "t1",
            "scope-claim-t1.json",
            _claim(claimedAtUtc=(NOW - timedelta(days=1)).isoformat()),
        )
        buckets = self.classify()
        self.assertEqual(len(buckets["fresh"]), 1)
        self.assertEqual(len(buckets["candidate"]), 0)

    def test_status_waiting_and_in_progress_count_as_held(self):
        self.write_claim(
            "t1",
            "scope-claim-t1.json",
            _claim(status="WAITING"),
        )
        self.write_claim(
            "t2",
            "scope-claim-t2.json",
            _claim(taskId="task-fixture-0002", status="in_progress"),
        )
        buckets = self.classify()
        self.assertEqual(len(buckets["candidate"]), 2)

    def test_live_token_keeps_claim_alive(self):
        self.write_claim("t1", "scope-claim-t1.json", _claim())
        buckets = self.classify(live_tokens=["task-fixture-0001"])
        self.assertEqual(len(buckets["owner_alive"]), 1)
        self.assertEqual(len(buckets["candidate"]), 0)

    def test_live_blob_keeps_claim_alive(self):
        self.write_claim("t1", "scope-claim-t1.json", _claim())
        blob = "codex.exe --owner codex-fixture-task-fixture-0001"
        buckets = self.classify(live_blob=blob)
        self.assertEqual(len(buckets["owner_alive"]), 1)
        self.assertIn(
            buckets["owner_alive"][0]["liveToken"],
            {"task-fixture-0001", "codex-fixture-task-fixture-0001"},
        )

    def test_closed_marker_skips(self):
        p = self.write_claim("t1", "scope-claim-t1.json", _claim())
        JAN.closed_marker_path(p).write_text("{}", encoding="utf-8")
        buckets = self.classify()
        self.assertEqual(len(buckets["already_closed"]), 1)
        self.assertEqual(len(buckets["candidate"]), 0)

    def test_unparseable_json(self):
        self.write_claim("t1", "scope-claim-t1.json", None, raw="{not json")
        buckets = self.classify()
        self.assertEqual(len(buckets["unparseable"]), 1)
        self.assertEqual(len(buckets["candidate"]), 0)

    def test_mtime_fallback_when_claimedAtUtc_missing(self):
        payload = _claim()
        del payload["claimedAtUtc"]
        p = self.write_claim("t1", "scope-claim-t1.json", payload)
        old = (NOW - timedelta(days=5)).timestamp()
        os.utime(p, (old, old))
        buckets = self.classify()
        self.assertEqual(len(buckets["candidate"]), 1)
        self.assertEqual(buckets["candidate"][0]["ageSource"], "mtime-fallback")

    def test_recursive_flag_reaches_nested_claims(self):
        deep = self.root / "t1" / "harness" / "evidence"
        deep.mkdir(parents=True)
        (deep / "scope-claim-deep.json").write_text(
            json.dumps(_claim()), encoding="utf-8"
        )
        shallow = self.classify()
        self.assertEqual(len(shallow["candidate"]), 0)
        deep_scan = self.classify(recursive=True)
        self.assertEqual(len(deep_scan["candidate"]), 1)


class TestAuditContextFilter(Fixture):
    """Regression: 25MB codex session blob (rollout-...-01a12ded) held the
    janitor's own dry-run report; its sample/JSON taskId tokens produced 7
    false owner_alive hits. Audit/meta-report lines are not owner liveness."""

    AUDIT_BLOB = "\n".join(
        [
            '{"type":"function_call_output","output":"mode=dry-run '
            'root=data/agent-handoff/codex-autonomy ageDays>=3.0',
            "released: 1667",
            "already_closed: 9",
            "fresh: 3",
            "owner_alive: 7",
            "unparseable: 0",
            "candidate: 0",
            "sample: data/agent-handoff/codex-autonomy/t1/scope-claim-t1.json "
            "taskId=task-fixture-0001 ageDays=29.09 src=claimedAtUtc",
            '{"mode": "dry-run", "root": "data/agent-handoff/codex-autonomy", '
            '"counts": {"owner_alive": 7}, "closedMarkersWritten": 0, '
            '"samples": [{"taskId": "task-fixture-0001", "ageDays": 29.09}]}',
            '{"closedBy": "scope_claim_janitor.py", '
            '"reason": "stale-held-no-live-owner", '
            '"taskId": "task-fixture-0001"}',
        ]
    )

    def test_janitor_report_blob_is_not_owner_evidence(self):
        self.write_claim("t1", "scope-claim-t1.json", _claim())
        buckets = self.classify(live_blob=self.AUDIT_BLOB)
        self.assertEqual(len(buckets["owner_alive"]), 0)
        self.assertEqual(len(buckets["candidate"]), 1)

    def test_genuine_session_line_still_counts(self):
        self.write_claim("t1", "scope-claim-t1.json", _claim())
        blob = (
            self.AUDIT_BLOB
            + '\n{"type":"user_message","text":"still on task-fixture-0001"}'
        )
        buckets = self.classify(live_blob=blob)
        self.assertEqual(len(buckets["owner_alive"]), 1)
        self.assertEqual(len(buckets["candidate"]), 0)


class TestMain(Fixture):
    ARGS = ["--no-process-scan", "--no-session-scan"]

    def test_dry_run_writes_nothing(self):
        self.write_claim("t1", "scope-claim-t1.json", _claim())
        rc = JAN.main(self.ARGS + ["--root", str(self.root)])
        self.assertEqual(rc, 0)
        self.assertFalse(any(self.root.rglob("*.closed")))

    def test_apply_writes_marker_and_preserves_original(self):
        p = self.write_claim("t1", "scope-claim-t1.json", _claim())
        before = hashlib.sha256(p.read_bytes()).hexdigest()
        rc = JAN.main(self.ARGS + ["--root", str(self.root), "--apply"])
        self.assertEqual(rc, 0)
        marker = JAN.closed_marker_path(p)
        self.assertTrue(marker.exists())
        self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(), before)
        data = json.loads(marker.read_text(encoding="utf-8"))
        self.assertEqual(data["reason"], "stale-held-no-live-owner")
        self.assertEqual(data["taskId"], "task-fixture-0001")

    def test_apply_is_idempotent(self):
        p = self.write_claim("t1", "scope-claim-t1.json", _claim())
        JAN.main(self.ARGS + ["--root", str(self.root), "--apply"])
        marker = JAN.closed_marker_path(p)
        first = marker.read_bytes()
        JAN.main(self.ARGS + ["--root", str(self.root), "--apply"])
        self.assertEqual(marker.read_bytes(), first)

    def test_live_tokens_file(self):
        self.write_claim("t1", "scope-claim-t1.json", _claim())
        tokens = Path(self.tmp.name) / "live.json"
        tokens.write_text(json.dumps(["task-fixture-0001"]), encoding="utf-8")
        rc = JAN.main(
            self.ARGS
            + ["--root", str(self.root), "--live-tokens-file", str(tokens)]
        )
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
