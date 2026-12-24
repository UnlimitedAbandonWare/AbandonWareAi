from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import devin_fleet_orchestrate as fleet
import devin_fleet_parallel_ext as parallel
import devin_fleet_supervisor_helper as sup


class FinalizationReportTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.md = self.root / "review.md"
        self.jp = self.md.with_suffix(".json")
        collect = mock.patch.object(parallel, "evidence_rollup", return_value={"workers": []})
        self.collect = collect.start()
        self.addCleanup(collect.stop)

    def rolling(self, **updates):
        jobs = {
            "edit": {"stage": "PASS", "state": "DONE", "run_id": "run-a",
                     "access": "edit", "released": True, "verifyTicketId": "ticket-a",
                     "toolRoute": {"tool": "devin"}},
            "fixed": {"stage": "FAIL", "state": "FAILED", "repairs": ["edit"]},
            "skip": {"stage": "SKIPPED", "state": "SKIPPED"},
        }
        doc = {"schema": "devin-fleet-progress/v1", "jobs": jobs, "solReview": {"stage": "PASS"}}
        doc.update(updates)
        path = self.root / "demo.fleet-progress.json"
        path.write_text(json.dumps(doc), encoding="utf-8")
        return path

    def finalize(self, path, *extras):
        args = SimpleNamespace(manifest=path, verify_chat="--verify-chat" in extras, verify_target="main",
                               dry_run="--dry-run" in extras, rollup=False, sol_digest=str(self.md),
                               packet_out=None, devin_sub=None, store=None)
        with mock.patch.object(fleet, "REPO_ROOT", self.root), mock.patch.object(fleet, "_dyn_bridges", return_value=None):
            return fleet.cmd_finalize(args)

    def test_legacy_native_pass_lease_hold_drives_all_summaries(self):
        mf = self.root / "legacy.json"
        worker = {"worker": "edit", "run_id": "run-a", "access": "edit",
                  "released": False, "allowed_paths": ["scripts/a.py"]}
        fleet.write_manifest(mf, {"workers": [worker]})
        native = {"state": "DONE", "accepted": True, "acceptanceStatus": "PASS", "terminal": True}
        self.collect.return_value = {"allAccepted": True, "workers": [{"worker": "edit", **native}]}
        with mock.patch.object(fleet, "_status_batch", return_value=({}, {"run-a": native})):
            code, result = self.finalize(mf)
        rollup = result["rollup"]
        digest = json.loads(self.jp.read_text(encoding="utf-8"))
        self.assertEqual((code, result["allAccepted"], rollup["allAccepted"]), (1, False, False))
        self.assertEqual((digest["counts"]["accepted"], digest["counts"]["held"]), (0, 1))
        self.assertNotIn("KEEP_ACCEPTED", digest["reallocation"])
        self.assertEqual(digest["reallocation"], {"RECLAIM_STALE_LEASE_OR_RESCOPE": 1})
        self.assertEqual(digest["byModel"]["default"]["accepted"], 0)
        self.assertFalse(rollup["workers"][0]["accepted"])
        self.assertTrue(rollup["workers"][0]["nativeAcceptance"]["accepted"])
        self.assertTrue(json.loads(mf.read_text(encoding="utf-8"))["workers"][0]["nativeAcceptance"]["accepted"])

    def test_rolling_cli_publishes_bound_pair_under_same_verdict(self):
        code, result = self.finalize(self.rolling())
        meta = result.get("solDigest") or {}
        self.assertEqual((code, meta.get("status")), (0, "written"))
        self.assertEqual(Path(meta["md"]), self.md)
        self.assertEqual(Path(meta["json"]), self.jp)
        for name, path in (("md", self.md), ("json", self.jp)):
            self.assertEqual(meta[name + "Sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        digest = json.loads(self.jp.read_text(encoding="utf-8"))
        self.assertEqual(digest["counts"], result["counts"])
        for view in (result, result["rollup"], digest):
            self.assertFalse(view["allAccepted"])
            self.assertTrue(view["allSatisfied"])
            self.assertEqual((view["counts"]["accepted"], view["counts"]["held"]), (1, 0))
        decisions = {row["worker"]: row for row in digest["decisions"]}
        self.assertEqual([decisions[name]["decision"] for name in ("edit", "fixed", "skip")],
                         ["ACCEPTED", "REPAIRED", "SKIPPED"])
        self.assertEqual(decisions["edit"]["toolRoute"], {"tool": "devin"})
        self.assertEqual(decisions["edit"]["usageStatus"], "unobserved")
        md = self.md.read_text(encoding="utf-8")
        for label in ("ACCEPTED", "REPAIRED", "SKIPPED"):
            self.assertIn(label, md)

    def test_rolling_dry_run_skips_report_and_packet_collection(self):
        mf = self.rolling()
        before = mf.read_bytes()
        code, result = self.finalize(mf, "--dry-run")
        self.assertEqual((code, (result.get("solDigest") or {}).get("status")), (0, "dry-run"))
        self.assertEqual(mf.read_bytes(), before)
        self.collect.assert_not_called()
        self.assertFalse(self.md.exists() or self.jp.exists())

    def test_rolling_busy_or_stale_snapshot_skips_report(self):
        mf = self.rolling()
        lock = sup.coord.Store(mf.with_name(mf.name + ".lock"))
        with lock.mutex():
            self.assertEqual(self.finalize(mf)[1]["reason"], "manifest-finalize-busy")
        summarize = sup.summarize_progress_jobs

        def advance(jobs):
            mf.write_text("{}", encoding="utf-8")
            return summarize(jobs)

        with mock.patch.object(sup, "summarize_progress_jobs", side_effect=advance):
            self.assertEqual(self.finalize(mf)[1]["reason"], "manifest-changed")
        self.collect.assert_not_called()
        self.assertFalse(self.md.exists() or self.jp.exists())

    def test_rolling_duplicate_run_binding_stops_before_report(self):
        jobs = {name: {"stage": "PASS", "state": "DONE", "run_id": "duplicate"} for name in ("a", "b")}
        code, out = self.finalize(self.rolling(jobs=jobs))
        self.assertEqual((code, out.get("reason")), (1, "duplicate_run_binding"))
        self.collect.assert_not_called()
        self.assertFalse(self.md.exists() or self.jp.exists())

    def test_rolling_artifact_cannot_replace_the_manifest(self):
        mf = self.rolling()
        before = mf.read_bytes()
        self.md = mf.with_suffix(".md")
        self.assertEqual(self.finalize(mf)[1]["reason"], "digest-path-conflict")
        self.assertEqual(mf.read_bytes(), before)
        self.collect.assert_not_called()

    def test_published_report_allows_retry_of_failed_runtime_verification(self):
        mf = self.rolling()
        failures = [
            {"status": "queued", "ticketIds": ["ticket-a"]},
            {"status": "ran", "exit": 0, "verifiedTicketIds": ["ticket-a"]},
        ]
        with mock.patch.object(fleet, "run_verify_cycle", side_effect=failures) as verify:
            code, out = self.finalize(mf, "--verify-chat")
            self.assertEqual((code, out["solDigest"]["status"]), (1, "written"))
            code, out = self.finalize(mf, "--verify-chat")
            self.assertEqual((code, out["solDigest"]["status"]), (0, "written"))
            self.assertEqual(verify.call_count, 2)

    def test_rolling_pair_failure_recovery_never_repeats_verification(self):
        mf = self.rolling()
        replace = sup.os.replace

        def fail_json(source, destination):
            if Path(destination) == self.jp:
                raise PermissionError("synthetic JSON write failure")
            return replace(source, destination)

        with mock.patch.object(fleet, "run_verify_cycle", return_value={
            "status": "ran", "exit": 0, "verifiedTicketIds": ["ticket-a"],
        }) as verify:
            with mock.patch.object(sup.os, "replace", side_effect=fail_json):
                code, failed = self.finalize(mf, "--verify-chat")
            self.assertEqual((code, (failed.get("solDigest") or {}).get("status")), (1, "write-failed"))
            self.assertFalse(self.jp.exists())
            code, restored = self.finalize(mf, "--verify-chat")
            self.assertEqual((code, restored["solDigest"]["status"]), (0, "recovered"))
            self.assertEqual(self.finalize(mf, "--verify-chat")[1]["solDigest"]["status"], "unchanged")
            verify.assert_called_once()
            self.collect.assert_called_once()

    def test_rolling_rejects_mid_collection_change(self):
        mf = self.rolling()
        replacement = '{"jobs":{}}'

        def change(*args, **kwargs):
            mf.write_text(replacement, encoding="utf-8")
            return {}

        self.collect.side_effect = change
        code, output = self.finalize(mf)
        self.assertEqual((code, output.get("reason")), (1, "manifest-changed"))
        self.assertFalse(self.md.exists() or self.jp.exists())
        self.assertEqual(mf.read_text(encoding="utf-8"), replacement)

    def test_contradiction_cannot_count_as_direct_or_repair(self):
        for bad in (dict(released=False), dict(accepted=False), dict(acceptanceStatus="FAIL"),
                    dict(terminal=False), dict(verdict="HOLD"), dict(verdict="DONE_STOP_UNCONFIRMED")):
            mf = self.rolling()
            doc = json.loads(mf.read_text())
            doc["jobs"]["edit"].update(bad)
            mf.write_text(json.dumps(doc))
            code, result = self.finalize(mf)
            self.assertEqual(code, 1)
            self.assertEqual(result["counts"]["accepted"], 0)
            self.assertEqual(result["counts"]["repaired"], 0)
            digest = json.loads(self.jp.read_text(encoding="utf-8"))
            self.assertEqual(digest["counts"]["held"], 2)
            self.assertNotIn("KEEP_ACCEPTED", digest["reallocation"])


    def test_digest_reuse_is_bound_to_provider_root_and_returned_file(self):
        self.collect.side_effect = [{"packetBytes": 5}, {"packetBytes": 7}]
        path = self.rolling()
        self.assertEqual(self.finalize(path)[0], 0)
        with mock.patch.object(fleet, "REPO_ROOT", self.root):
            rc, _ = sup.finalize_progress_manifest(path, repo_root=self.root, devin_sub="different.py",
                                                   sol_digest=self.md, orch_mod=fleet)
        self.assertEqual(rc, 0)
        digest = json.loads(self.jp.read_text(encoding="utf-8"))
        self.assertEqual(digest["packetBytes"], 7)
        self.assertEqual(self.collect.call_count, 2)

    def test_changed_bound_result_never_overwrites_published_digest(self):
        result = self.root / "data/agent-handoff/devin-sub/run-a/result.json"
        result.parent.mkdir(parents=True)
        result.write_text("{}")
        mf = self.rolling()
        doc = json.loads(mf.read_text())
        doc["jobs"]["edit"].update(resultDir=str(result.parent), resultSha256=hashlib.sha256(b"{}").hexdigest())
        mf.write_text(json.dumps(doc))
        self.assertEqual(self.finalize(mf)[0], 0)
        before = self.jp.read_bytes()
        result.write_text('{"changed":true}')
        code, row = self.finalize(mf)
        self.assertEqual((code, row.get("reason")), (1, "result-changed"))
        self.assertEqual(before, self.jp.read_bytes())
        self.collect.assert_called_once()


if __name__ == "__main__":
    unittest.main()
