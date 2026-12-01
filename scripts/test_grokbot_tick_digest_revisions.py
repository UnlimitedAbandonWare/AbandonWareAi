"""Direct digest revision regressions using isolated, existing stdlib fixtures.

Run: python -B -m unittest scripts.test_grokbot_tick_digest_revisions
No worker launches, network access, or production state writes.
"""
import json
import unittest
from datetime import timedelta
from unittest.mock import patch

from scripts.test_grokbot_tick_digest import (
    NOW, OWNER, STATE_DIR, gtd, make_root, read_state, write_journal,
)


class RevisionTests(unittest.TestCase):
    """Mutable entities must retain identity while publishing real revisions."""

    def setUp(self):
        self.tmp, self.root = make_root()
        self.addCleanup(self.tmp.cleanup)

    def tick(self):
        return gtd.run_tick(str(self.root), owner=OWNER, now=NOW)

    def test_same_task_result_change_is_published_once(self):
        write_journal(self.root, "task-change", result="partial")
        self.tick()
        write_journal(self.root, "task-change", result="verified")
        changed = self.tick()["state"]
        self.assertEqual([i["id"] for i in changed["evidence"]],
                         ["journal:task-change"])
        self.assertIn("verified", changed["evidence"][0]["detail"])
        self.assertEqual(changed["lastProcessedIds"].count("journal:task-change"), 1)
        self.assertEqual(self.tick()["state"]["evidence"], [])

    def test_timestamp_owner_prose_and_run_id_are_not_revisions(self):
        write_journal(self.root, "task-noise")
        self.tick()
        path = self.root / gtd.JOURNAL_BASE / "task-noise/journal.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data.update(agent="another-worker", runId="another-run",
                    updatedAtUtc=(NOW + timedelta(minutes=1)).isoformat(),
                    events=[{"kind": "note", "text": "same result reworded",
                             "refs": ["same-evidence.log"]}])
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(self.tick()["state"]["evidence"], [])

    def test_checkpoint_result_change_is_published_once(self):
        path = self.root / gtd.JOURNAL_BASE / "task-cycle/round/checkpoint.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"status": "sealed", "verificationExitCode": 1}),
                        encoding="utf-8")
        self.tick()
        path.write_text(json.dumps({"status": "verified", "verificationExitCode": 0}),
                        encoding="utf-8")
        self.assertEqual([i["id"] for i in self.tick()["state"]["evidence"]],
                         ["cycle:task-cycle/round"])
        self.assertEqual(self.tick()["state"]["evidence"], [])

    def test_baseline_change_is_labelled_for_revalidation(self):
        path = self.root / gtd.JOURNAL_BASE / "task-baseline/round/checkpoint.json"
        path.parent.mkdir(parents=True)
        data = {"status": "verified", "verificationExitCode": 0,
                "manifestSha256": "a" * 64}
        path.write_text(json.dumps(data), encoding="utf-8")
        self.tick()
        data["manifestSha256"] = "b" * 64
        path.write_text(json.dumps(data), encoding="utf-8")
        changed = self.tick()
        evidence = changed["state"]["evidence"]
        self.assertEqual(len(evidence), 1)
        self.assertEqual(evidence[0].get("changeKind"), "baseline-change")
        self.assertIn("revalidation-required", changed["reportText"])
        self.assertIn("revalidation-required", changed["statusText"])
        self.assertEqual(self.tick()["state"]["evidence"], [])

    def test_legacy_ids_are_primed_without_replaying_old_items(self):
        write_journal(self.root, "task-legacy", result="partial")
        self.tick()
        path = self.root / STATE_DIR / "state.json"
        old = read_state(self.root)
        old.pop("lastProcessedRevisions", None)
        path.write_text(json.dumps(old), encoding="utf-8")
        self.assertEqual(self.tick()["state"]["evidence"], [])
        write_journal(self.root, "task-legacy", result="verified")
        self.assertEqual(len(self.tick()["state"]["evidence"]), 1)

    def test_malformed_observation_preserves_last_valid_revision(self):
        write_journal(self.root, "task-parse", result="partial")
        self.tick()
        path = self.root / gtd.JOURNAL_BASE / "task-parse/journal.json"
        path.write_text("{broken", encoding="utf-8")
        self.assertEqual(self.tick()["outcome"], "PARTIAL")
        write_journal(self.root, "task-parse", result="verified")
        self.assertEqual(len(self.tick()["state"]["evidence"]), 1)

    def test_deserialization_failure_is_cached_until_bytes_change(self):
        write_journal(self.root, "task-broken", result="partial")
        self.tick()
        path = self.root / gtd.JOURNAL_BASE / "task-broken/journal.json"
        key = gtd.JOURNAL_BASE + "/task-broken/journal.json"
        path.write_text("{broken-json", encoding="utf-8")
        first = self.tick()
        self.assertEqual(first["outcome"], "PARTIAL")
        self.assertEqual(first["stats"]["parseCacheHits"], 0)
        second = self.tick()
        self.assertEqual(second["outcome"], "PARTIAL")
        self.assertEqual(second["stats"]["parseCacheHits"], 1)
        self.assertIn(key, second["state"]["parseFailCache"])
        path.write_text("{broken-json-different-size", encoding="utf-8")
        self.assertEqual(self.tick()["stats"]["parseCacheHits"], 0)
        write_journal(self.root, "task-broken", result="verified")
        healed = self.tick()
        self.assertEqual(healed["state"]["parseFailCache"], {})
        self.assertEqual(len(healed["state"]["evidence"]), 1)

    def test_revision_memory_is_bounded_and_retains_latest_observed_entity(self):
        with patch.object(gtd, "MAX_PROCESSED_IDS", 3):
            for n in range(4):
                write_journal(self.root, "task-%d" % n)
                self.tick()
        state = read_state(self.root)
        revisions = state.get("lastProcessedRevisions", {})
        self.assertIn("journal:task-3", revisions)
        self.assertEqual(len(revisions), 3)

    def test_invalid_checkpoint_preserves_last_valid_observation(self):
        path = self.root / gtd.JOURNAL_BASE / "task-invalid/round/checkpoint.json"
        path.parent.mkdir(parents=True)
        valid = {"status": "verified", "verificationExitCode": 0}
        for invalid in ({}, {"status": None}, {"status": "verified"},
                        {"status": "verified", "verificationExitCode": True},
                        {"status": "verified", "verificationExitCode": "0"}):
            with self.subTest(invalid=invalid):
                path.write_text(json.dumps(valid), encoding="utf-8")
                before = self.tick()["state"]["lastProcessedRevisions"]
                path.write_text(json.dumps(invalid), encoding="utf-8")
                result = self.tick()
                self.assertEqual(result["outcome"], "PARTIAL")
                self.assertEqual(result["state"]["evidence"], [])
                self.assertEqual(result["state"]["lastProcessedRevisions"], before)

    def test_invalid_journal_preserves_last_valid_observation(self):
        write_journal(self.root, "task-invalid")
        before = self.tick()["state"]["lastProcessedRevisions"]
        path = self.root / gtd.JOURNAL_BASE / "task-invalid/journal.json"
        path.write_text(json.dumps({"schemaVersion": gtd.wj.SCHEMA,
                                    "taskId": "task-invalid"}), encoding="utf-8")
        result = self.tick()
        self.assertEqual(result["outcome"], "PARTIAL")
        self.assertEqual(result["state"]["evidence"], [])
        self.assertEqual(result["state"]["lastProcessedRevisions"], before)


if __name__ == "__main__":
    unittest.main()
