"""Synthetic stdlib tests for scripts/grokbot_tick_digest.py.

All fixtures are temp dirs; no repo files, network, or subprocesses.
Run: python -B -m unittest scripts.test_grokbot_tick_digest
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import grokbot_tick_digest as gtd

KST = gtd.KST
NOW = datetime(2026, 11, 8, 11, 30, tzinfo=timezone.utc)  # 20:30 KST
OWNER = "GrokBot-t333u-digest"
STATE_DIR = "data/agent-handoff/grokbot-hourly"


def make_root():
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    for rel in (gtd.JOURNAL_BASE, "data/agent-relay", "data/agent-handoff/grokbot"):
        (root / rel).mkdir(parents=True, exist_ok=True)
    return tmp, root


def write_journal(root, task_id, agent="devin", result="verified"):
    data = {"schemaVersion": gtd.wj.SCHEMA, "taskId": task_id, "agent": agent,
            "purpose": "synthetic", "plannedScope": ["scripts/x.py"],
            "status": "closed", "result": result,
            "updatedAtUtc": "2026-11-08T10:00:00+00:00", "events": []}
    task = root / gtd.JOURNAL_BASE / task_id
    task.mkdir(parents=True, exist_ok=True)
    (task / "journal.json").write_text(json.dumps(data), encoding="utf-8")


def read_state(root):
    return json.loads((root / STATE_DIR / "state.json").read_text(encoding="utf-8"))


class DedupeTests(unittest.TestCase):
    def test_duplicate_ids_processed_once(self):
        tmp, root = make_root()
        with tmp:
            write_journal(root, "task-alpha-1")
            first = gtd.run_tick(str(root), owner=OWNER, now=NOW)
            self.assertEqual(first["outcome"], "DONE")
            second = gtd.run_tick(str(root), owner=OWNER, now=NOW)
            self.assertGreaterEqual(second["stats"]["dedupedSkipped"], 1)
            ids = second["state"]["lastProcessedIds"]
            self.assertEqual(len(ids), len(set(ids)))
            self.assertEqual(ids.count("journal:task-alpha-1"), 1)


class CursorTests(unittest.TestCase):
    def test_parse_failure_does_not_advance_offset(self):
        tmp, root = make_root()
        with tmp:
            q = root / "data/agent-relay/queue.jsonl"
            good = json.dumps({"id": "m1", "kind": "note"}) + "\n"
            q.write_bytes(good.encode() + b"{broken\n" + good.encode())
            result = gtd.run_tick(str(root), owner=OWNER, now=NOW)
            cur = result["state"]["fileOffsets"]["data/agent-relay/queue.jsonl"]
            self.assertEqual(cur["offset"], len(good.encode()))
            self.assertEqual(cur["parseError"], "bad-json-line")
            self.assertEqual(result["outcome"], "PARTIAL")

    def test_truncation_resets_cursor_with_reason(self):
        tmp, root = make_root()
        with tmp:
            q = root / "data/agent-relay/queue.jsonl"
            q.write_bytes(b"".join((json.dumps({"id": "m%d" % n}) + "\n").encode()
                                   for n in range(5)))
            gtd.run_tick(str(root), owner=OWNER, now=NOW)
            q.write_bytes(b'{"id": "new-after-shrink"}\n')
            result = gtd.run_tick(str(root), owner=OWNER, now=NOW)
            cur = result["state"]["fileOffsets"]["data/agent-relay/queue.jsonl"]
            self.assertEqual(cur["resetReason"], "truncated")
            self.assertEqual(cur["offset"], len(b'{"id": "new-after-shrink"}\n'))

    def test_rotation_signature_resets_cursor(self):
        tmp, root = make_root()
        with tmp:
            q = root / "data/agent-relay/queue.jsonl"
            q.write_bytes(b'{"id": "a1"}\n{"id": "a2"}\n')
            gtd.run_tick(str(root), owner=OWNER, now=NOW)
            # 동일 크기, 다른 헤드 시그니처 → 회전으로 간주
            q.write_bytes(b'{"id": "b1"}\n{"id": "b2"}\n')
            result = gtd.run_tick(str(root), owner=OWNER, now=NOW)
            cur = result["state"]["fileOffsets"]["data/agent-relay/queue.jsonl"]
            self.assertEqual(cur["resetReason"], "rotated-signature")


class OwnerConflictTests(unittest.TestCase):
    def test_foreign_owner_refused_without_overwrite(self):
        tmp, root = make_root()
        with tmp:
            write_journal(root, "task-owner-1")
            gtd.run_tick(str(root), owner=OWNER, now=NOW)
            state_path = root / STATE_DIR / "state.json"
            before = state_path.read_bytes()
            refused = gtd.run_tick(str(root), owner="other-agent", now=NOW)
            self.assertEqual(refused["status"], "refused")
            self.assertEqual(refused["reason"], "owner-conflict")
            self.assertEqual(refused["exit"], gtd.EXIT_CONFLICT)
            self.assertFalse(refused["published"])
            self.assertEqual(state_path.read_bytes(), before)


class DailyHealthTests(unittest.TestCase):
    def test_daily_health_claimed_once_per_kst_day(self):
        tmp, root = make_root()
        with tmp:
            write_journal(root, "task-daily-1")
            first = gtd.run_tick(str(root), owner=OWNER, now=NOW)
            self.assertEqual(first["stats"]["dailyHealthClaimed"], 1)
            later = NOW + timedelta(hours=1)  # 같은 KST 날짜
            second = gtd.run_tick(str(root), owner=OWNER, now=later)
            self.assertEqual(second["stats"]["dailyHealthClaimed"], 0)
            self.assertEqual(second["state"]["lastDailyHealth"]["kstDate"],
                             "2026-11-08")


class HealthClassificationTests(unittest.TestCase):
    def test_pid_alone_is_unknown_not_healthy(self):
        tmp, root = make_root()
        with tmp:
            snap = {"snapshotAtKst": "2026-11-08T20:30:00+09:00",
                    "health": {"pidAlive": True}}
            result = gtd.run_tick(str(root), owner=OWNER, now=NOW, snapshot=snap)
            self.assertEqual(result["state"]["health"]["classification"], "unknown")
            self.assertIn("pid-alone", result["state"]["health"]["basis"])

    def test_disconnect_is_not_dead_or_replaced(self):
        tmp, root = make_root()
        with tmp:
            snap = {"snapshotAtKst": "2026-11-08T20:30:00+09:00",
                    "health": {"transportDisconnected": True}}
            result = gtd.run_tick(str(root), owner=OWNER, now=NOW, snapshot=snap)
            health = result["state"]["health"]
            self.assertEqual(health["classification"], "unknown")
            self.assertFalse(health["dead"])
            self.assertFalse(health["replaced"])
            self.assertIn("disconnect", health["basis"])

    def test_stale_health_over_one_day_proposes_devin(self):
        tmp, root = make_root()
        with tmp:
            snap = {"snapshotAtKst": "2026-11-06T10:00:00+09:00",
                    "health": {"observedActive": True,
                               "taskCompleteAtKst": "2026-11-06T09:00:00+09:00",
                               "asOfKst": "2026-11-06T10:00:00+09:00"}}
            result = gtd.run_tick(str(root), owner=OWNER, now=NOW, snapshot=snap)
            self.assertTrue(result["state"]["health"]["stale"])
            self.assertEqual(result["action"], "propose-devin")


class OutcomeTests(unittest.TestCase):
    def test_collector_exit_zero_without_evidence_is_not_done(self):
        tmp, root = make_root()
        with tmp:
            snap = {"collector": {"exit": 0, "verifiedChecks": 0},
                    "snapshotAtKst": "2026-11-08T20:30:00+09:00"}
            result = gtd.run_tick(str(root), owner=OWNER, now=NOW, snapshot=snap)
            self.assertEqual(result["outcome"], "NOT_RUN")


class BudgetTests(unittest.TestCase):
    def test_api_calls_capped_at_ten(self):
        tmp, root = make_root()
        with tmp:
            snap = {"apiSpend": {"observedCalls": 25, "statuses": [200]}}
            result = gtd.run_tick(str(root), owner=OWNER, now=NOW, snapshot=snap)
            budget = result["state"]["apiBudget"]
            self.assertEqual(budget["cap"], 10)
            self.assertEqual(budget["counted"], 10)
            self.assertTrue(budget["over"])

    def test_auth_statuses_never_retry(self):
        tmp, root = make_root()
        with tmp:
            snap = {"apiSpend": {"observedCalls": 4,
                                 "statuses": [401, 403, 429, 200]}}
            result = gtd.run_tick(str(root), owner=OWNER, now=NOW, snapshot=snap)
            budget = result["state"]["apiBudget"]
            self.assertEqual(budget["retry"], "never")
            self.assertEqual(budget["noRetryStatuses"], [401, 403, 429])


class RedactionTests(unittest.TestCase):
    def test_secret_fields_dropped_and_values_masked(self):
        tmp, root = make_root()
        with tmp:
            snap = {"signals": [{"id": "s1", "kind": "info",
                                 "token": "abc123secretvalue",
                                 "authorization": "Bearer abcdef123456789",
                                 "summary": "saw Bearer abcdef123456789 near "
                                            "https://user:pw@example.com"}]}
            result = gtd.run_tick(str(root), owner=OWNER, now=NOW, snapshot=snap)
            item = [i for i in result["state"]["evidence"]
                    if i["id"] == "sig:s1"][0]
            self.assertNotIn("abcdef123456789", json.dumps(item))
            self.assertNotIn("user:pw@", json.dumps(item))
            self.assertIn("<redacted>", item["detail"])
            self.assertGreaterEqual(result["stats"]["droppedFields"], 2)


class StatusDocTests(unittest.TestCase):
    def test_current_status_within_30_lines(self):
        tmp, root = make_root()
        with tmp:
            for n in range(5):
                write_journal(root, "task-lines-%d" % n)
            result = gtd.run_tick(str(root), owner=OWNER, now=NOW)
            status = (root / STATE_DIR / "current_status.md").read_text(encoding="utf-8")
            self.assertLessEqual(len(status.splitlines()), 30)
            self.assertIn("outcome: DONE", status)


if __name__ == "__main__":
    unittest.main()
