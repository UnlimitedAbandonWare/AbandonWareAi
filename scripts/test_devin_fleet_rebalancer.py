import argparse
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import devin_context_reset_plan as reset_plan  # noqa: E402
import devin_fleet_rebalancer as reb  # noqa: E402


class DevinFleetRebalancerTests(unittest.TestCase):
    def test_known_zero_cache_is_distinct_from_missing_cache(self):
        worker = {"worker": "w1", "run_id": "r1"}
        row = {"run_id": "r1", "state": "RUNNING", "pid": 55}
        common = {"metrics": {}, "total_steps": 26}
        zero = reb.evaluate_worker_health(worker, row, {**common, "normalized_cache_pct": 0.0},
                                          pid_alive_fn=lambda _: True)
        unknown = reb.evaluate_worker_health(worker, row, {**common, "normalized_cache_pct": None},
                                             pid_alive_fn=lambda _: True)
        self.assertIn("cache_drop_0.0pct", zero["signals"])
        self.assertFalse(any(s.startswith("cache_drop") for s in unknown["signals"]))

    def test_unknown_delivery_requests_exact_receipt_without_respawn(self):
        worker = {"worker": "w1", "run_id": "r1"}
        row = {"run_id": "r1", "state": "DELIVERY_UNKNOWN", "reason": "no_json"}
        result = reb.evaluate_worker_health(worker, row, pid_alive_fn=lambda _: False)
        self.assertEqual(result["action"], "RECONCILE_DELIVERY")
        self.assertEqual(result["run_id"], "r1")
        self.assertFalse(result["readyToRespawn"])
        self.assertFalse(result["retrySafe"])

    def test_late_result_preserves_run_before_requesting_verification(self):
        worker = {"worker": "w1", "run_id": "r1"}
        row = {"run_id": "r1", "state": "NEEDS_CONFIRM", "terminal": True,
               "accepted": False, "acceptanceStatus": "UNKNOWN"}
        pending = {**row, "awaitingLatePublication": True, "returned": False}
        result = reb.evaluate_worker_health(worker, pending, pid_alive_fn=lambda _: False)
        self.assertEqual(result["action"], "RECONCILE_DELIVERY")
        self.assertEqual(result["run_id"], "r1")
        self.assertFalse(result["retrySafe"])
        self.assertFalse(result["readyToRespawn"])
        published = reb.evaluate_worker_health(worker, {**row, "returned": True}, pid_alive_fn=lambda _: False)
        self.assertEqual(published["action"], "VERIFY_UNCONFIRMED_DONE")

    def test_terminal_done_is_never_false_stalled(self):
        worker = {"worker": "w02", "run_id": "run-w02"}
        row = {"run_id": "run-w02", "state": "DONE", "accepted": False, "acceptanceStatus": "UNKNOWN"}
        tel = {"idle_seconds": 1500.0, "total_steps": 35, "hot_loop_detected": False, "normalized_cache_pct": 97.3, "metrics": {"prompt_tokens": 100000}}
        h = reb.evaluate_worker_health(worker, row, tel, pid_alive_fn=lambda _: False)
        self.assertEqual(h["action"], "VERIFY_UNCONFIRMED_DONE")

    def test_no_retry_guard_blocks_401_403_429(self):
        for err in ("HTTP 429 rate_limit", "401 unauthorized", "403 forbidden"):
            h = reb.evaluate_worker_health(
                {"worker": "w09", "run_id": "r9"},
                {"run_id": "r9", "state": "FAILED", "reason": err},
                pid_alive_fn=lambda _: False,
            )
            self.assertEqual(h["action"], "STOP_NO_RETRY")
            self.assertFalse(h["retrySafe"])

    def test_live_hot_loop_triggers_replace_recommendation_and_exited_respawns(self):
        tel = {"idle_seconds": 40.0, "total_steps": 60, "hot_loop_detected": True, "normalized_cache_pct": 80.0, "metrics": {"prompt_tokens": 500000}}
        h_live = reb.evaluate_worker_health(
            {"worker": "w05", "run_id": "r5"},
            {"run_id": "r5", "state": "RUNNING", "pid": 99999},
            tel,
            pid_alive_fn=lambda _: True,
        )
        self.assertEqual(h_live["action"], "RECOMMEND_COMPACT_REPLACE")
        self.assertFalse(h_live["readyToRespawn"])

        h_no_pid = reb.evaluate_worker_health(
            {"worker": "w05", "run_id": "r5"},
            {"run_id": "r5", "state": "RUNNING", "started": True},
            tel,
            pid_alive_fn=lambda _: False,
        )
        self.assertEqual(h_no_pid["action"], "RECOMMEND_COMPACT_REPLACE")
        self.assertFalse(h_no_pid["readyToRespawn"])

        h_dead = reb.evaluate_worker_health(
            {"worker": "w05", "run_id": "r5"},
            {"run_id": "r5", "state": "EXITED_UNVERIFIED", "reason": "hot loop"},
            tel,
            pid_alive_fn=lambda _: False,
        )
        self.assertEqual(h_dead["action"], "COMPACT_AND_RESPAWN")
        self.assertTrue(h_dead["readyToRespawn"])

    def test_identical_failure_context_preserves_run_and_alternative(self):
        worker = {"worker": "w05", "run_id": "r5", "goal": "check " * 400}
        row = {"run_id": "r5", "state": "RUNNING", "pid": 99999}
        health = reb.evaluate_worker_health(worker, row, {"identical_error_streak": 8},
                                            pid_alive_fn=lambda _: True)
        self.assertEqual("RECOMMEND_COMPACT_REPLACE", health["action"])
        self.assertIn("different cause", health["alternative"])
        spec = reb.build_replacement_spec(worker, row, health)
        self.assertTrue(spec["context"].startswith("replaces=r5\n"))
        self.assertIn(health["alternative"], spec["context"])
        self.assertLessEqual(len(spec["context"]), 1200)
        self.assertFalse(health["readyToRespawn"])

    def test_needs_confirm_unverified_routes_to_verify_not_escalate(self):
        h = reb.evaluate_worker_health(
            {"worker": "c20"},
            {"state": "NEEDS_CONFIRM", "verdict": "DONE_STOP_UNCONFIRMED",
             "accepted": False, "acceptanceStatus": "PASS"},
            pid_alive_fn=lambda _: False,
        )
        self.assertEqual(h["action"], "VERIFY_UNCONFIRMED_DONE")
        self.assertFalse(h["readyToRespawn"])
        for bad in ("FAIL", "ERROR"):
            h_bad = reb.evaluate_worker_health(
                {"worker": "c20"},
                {"state": "NEEDS_CONFIRM", "accepted": False,
                 "acceptanceStatus": bad, "reason": "verifier failed"},
                pid_alive_fn=lambda _: False,
            )
            self.assertNotEqual(h_bad["action"], "VERIFY_UNCONFIRMED_DONE")

    def test_locate_atif_export_uses_devin_sub_ledger_hash(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            sub_runs = base / "sub-runs"
            rec_dir = sub_runs / "run-ledger-e02"
            rec_dir.mkdir(parents=True)
            run_dir = base / "runs" / "_archive" / "codexsub" / \
                "20261126-222222_PASTE_DEVIN_codexsub-run-ledger-e02_ab12cd34"
            run_dir.mkdir(parents=True)
            exp = run_dir / "conversation.export"
            exp.write_text("{}", encoding="utf-8")
            digest = "a" * 64
            (rec_dir / "sub-run.json").write_text(json.dumps({
                "id": "run-ledger-e02", "runDir": "",
                "dispatchReceipt": {"hash": digest},
            }), encoding="utf-8")
            state_f = base / "state.json"
            state_f.write_text(json.dumps(
                {"runs": {digest: {"runDir": str(run_dir)}}}), encoding="utf-8")
            empty_runs = base / "empty-runs"
            empty_runs.mkdir()
            got = reb.locate_atif_export(
                {"run_id": "run-ledger-e02"}, runs_dir=empty_runs,
                sub_runs_dir=sub_runs, dispatch_state=state_f)
            self.assertEqual(got, exp)

    def test_exact_ledger_lookup_rejects_opaque_or_mismatched_records(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            run_id = "20260101-000000-rollup-abcdef"
            rec_dir = root / run_id
            rec_dir.mkdir()
            record, state = rec_dir / "sub-run.json", root / "state.json"
            export = root / "conversation.export"
            export.write_text("{}", encoding="utf-8")
            for invalid in ([], {"id": "another-run", "runDir": str(root)}):
                with self.subTest(record=invalid):
                    record.write_text(json.dumps(invalid), encoding="utf-8")
                    self.assertIsNone(reb._locate_via_devin_sub_ledger(run_id, root, state))
            record.write_text(json.dumps({"id": run_id, "runDir": str(root),
                                          "dispatchReceipt": {"hash": "a" * 64}}), encoding="utf-8")
            for malformed_state in ([], {"runs": [1]}):
                state.write_text(json.dumps(malformed_state), encoding="utf-8")
                self.assertEqual(reb._locate_via_devin_sub_ledger(run_id, root, state), export)

    def test_locate_atif_export_finds_archived_run_beyond_40_dirs(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            for i in range(45):
                d = base / f"2026112{i % 9}-0000{i:02d}_filler_{i:02d}_aaaa{i:04x}"
                d.mkdir()
                ts = 1_700_000_000 + i
                os.utime(d, (ts, ts))
            arch = base / "_archive" / "codexsub" / \
                "20261101-000000_PASTE_DEVIN_codexsub-run-arch-e02_deadbeef"
            arch.mkdir(parents=True)
            exp = arch / "conversation.export"
            exp.write_text("{}", encoding="utf-8")
            os.utime(arch, (1_600_000_000, 1_600_000_000))
            got = reb.locate_atif_export(
                {"run_id": "run-arch-e02"}, runs_dir=base,
                sub_runs_dir=base / "no-ledger", dispatch_state=base / "no-state.json")
            self.assertEqual(got, exp)

    def test_handoff_claim_keeps_prior_claim_on_foreign_conflict(self):
        with tempfile.TemporaryDirectory() as td:
            store_dir = Path(td) / "coord"
            store = reb.coord.Store(store_dir)
            _, rc = reb.coord.cmd_claim_edit(
                store, argparse.Namespace(
                    worker="w-owner", path=["scripts/owned_a.py"], pid=None, ttl_sec=60))
            self.assertEqual(rc, 0)
            _, rc = reb.coord.cmd_claim_edit(
                store, argparse.Namespace(
                    worker="w-foreign", path=["scripts/owned_b.py"], pid=None, ttl_sec=60))
            self.assertEqual(rc, 0)
            claim = reb._handoff_claim("w-owner", "w-owner", store_dir, ["scripts/owned_b.py"])
            self.assertIsNone(claim)
            doc = store.load()
            own = [c for c in doc["claims"] if c["worker"] == "w-owner"]
            self.assertEqual(len(own), 1)
            self.assertEqual(own[0]["paths"], ["scripts/owned_a.py"])
            claim2 = reb._handoff_claim("w-owner", "w-owner", store_dir, ["scripts/owned_c.py"])
            self.assertIsNotNone(claim2)
            doc2 = store.load()
            own2 = [c for c in doc2["claims"] if c["worker"] == "w-owner"]
            self.assertEqual(own2[0]["paths"], ["scripts/owned_c.py"])

    def test_pending_free_capacity_wait_is_never_duplicated(self):
        h = reb.evaluate_worker_health(
            {"worker": "w07", "run_id": "r7"},
            {"run_id": "r7", "state": "PENDING", "reason": "free_capacity_wait"},
            pid_alive_fn=lambda _: False,
        )
        self.assertEqual(h["action"], "WAIT_IN_FLIGHT")
        self.assertFalse(h["readyToRespawn"])

    def test_apply_never_replaces_an_unobserved_run(self):
        def unexpected(*args, **kwargs):
            self.fail("unobserved run must not trigger apply")

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "manifest.json"
            path.write_text(json.dumps({"workers": [
                {"worker": "w1", "run_id": "r1", "state": "FAILED",
                 "allowed_paths": ["scripts/example.py"]},
            ]}), encoding="utf-8")
            before = path.read_bytes()
            for rows in ([], [{"run_id": "r1", "state": "UNKNOWN"}]):
                with self.subTest(rows=rows):
                    out = reb.rebalance_fleet(
                        path, apply=True, batch_status_fn=lambda _: {"ok": False, "runs": rows},
                        batch_verify_fn=unexpected, handoff_claim_fn=unexpected,
                        delegate_fn=unexpected, runs_dir=Path(td),
                    )
                    self.assertFalse(out["ok"])
                    self.assertEqual(out["actionCounts"], {"HOLD_STATUS_UNOBSERVED": 1})
                    self.assertEqual(out["respawns"], [])
                    self.assertEqual(path.read_bytes(), before)

    def test_build_replacement_spec_handles_sol_packet_dict_entries(self):
        packet = {
            "packetVersion": "awx.sol-packet.v1",
            "changedFiles": [{"path": "scripts/x.py", "sha256": "abcdef1234567890"}],
        }
        spec = reb.build_replacement_spec(
            {"worker": "w-x", "run_id": "r-old", "allowed_paths": []},
            None,
            {"run_id": "r-old", "signals": ["hot_loop_detected"], "reason": "hot_loop"},
            packet=packet,
        )
        self.assertIn("prior_changed=scripts/x.py", spec["context"])
        self.assertIn("sha256:abcdef123456", spec["context"])

    def test_rebalance_compacts_context_and_records_lineage(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            plan_p = td_p / "plan.json"
            target_rel = "scripts/devin_orch_router.py"
            plan_p.write_text(json.dumps({
                "tasks": [
                    {"worker": "w01-done", "goal": "Done task", "acceptance": ["ok"], "allowed_paths": ["scripts/a.py"]},
                    {"worker": "w02-verify", "goal": "Unverified done", "acceptance": ["verify"], "allowed_paths": []},
                    {"worker": "w03-polluted", "goal": "Fix router issue cleanly", "acceptance": ["python -B -m unittest scripts/test_devin_orch_router.py -> exit 0"], "allowed_paths": [target_rel], "model": "swe-2-max", "priority": 0, "difficulty": "high"},
                    {"worker": "w04-ratelimit", "goal": "Blocked task", "acceptance": ["ok"], "allowed_paths": ["scripts/b.py"]},
                ]
            }), encoding="utf-8")
            manifest_p = td_p / "manifest.json"
            store_p = td_p / "coord-store"
            manifest_p.write_text(json.dumps({
                "schema": "devin-fleet-orchestrate/v1",
                "fleetId": "test-fleet",
                "plan": str(plan_p),
                "store": str(store_p),
                "workers": [
                    {"worker": "w01-done", "run_id": "run-1", "state": "DONE", "accepted": True},
                    {"worker": "w02-verify", "run_id": "run-2", "state": "DONE", "accepted": False},
                    {"worker": "w03-polluted", "run_id": "run-3", "state": "EXITED_UNVERIFIED", "allowed_paths": [target_rel], "model": "swe-2-max", "claim": {"id": "ce-w03-polluted", "worker": "w03-polluted", "paths": [target_rel]}},
                    {"worker": "w04-ratelimit", "run_id": "run-4", "state": "FAILED", "reason": "HTTP 429 rate_limit"},
                ],
            }), encoding="utf-8")

            run_dir_3 = td_p / "run-3"
            (run_dir_3 / "runner-output").mkdir(parents=True)
            (run_dir_3 / "meta.json").write_text(json.dumps({"runDir": str(run_dir_3)}), encoding="utf-8")
            (run_dir_3 / "runner-output" / "run.json").write_text(json.dumps({
                "status": "failed", "runId": "rec-run-3", "scope": "devin-dispatch", "pid": 99,
                "cwd": str(reb.ROOT), "ownerRun": {"runId": "rec-run-3", "tool": "run_verified_command"},
                "processExit": {"pid": 99, "confirmed": True, "scope": "launched_process"},
            }), encoding="utf-8")
            statuses = {
                "run-1": {"run_id": "run-1", "state": "DONE", "accepted": True, "acceptanceStatus": "PASS"},
                "run-2": {"run_id": "run-2", "state": "DONE", "accepted": False, "acceptanceStatus": "UNKNOWN"},
                "run-3": {"run_id": "run-3", "state": "EXITED_UNVERIFIED", "terminal": True, "started": True,
                          "devin_run_dir": str(run_dir_3), "dispatchRunId": "rec-run-3", "reason": "context overflow"},
                "run-4": {"run_id": "run-4", "state": "FAILED", "reason": "HTTP 429 rate_limit"},
            }
            delegated_calls = []
            verify_calls = []

            def fake_batch_status(ids):
                return {"results": [statuses[i] for i in ids]}

            def fake_verify(ids):
                verify_calls.append(ids)
                return {"ok": True, "verified": ids}

            def fake_delegate(goal, acceptance, allowed_paths, **kw):
                delegated_calls.append((goal, acceptance, allowed_paths, kw))
                return {"ok": True, "run_id": "run-3-fresh", "state": "PENDING"}

            res = reb.rebalance_fleet(
                manifest_p,
                apply=True,
                batch_status_fn=fake_batch_status,
                batch_verify_fn=fake_verify,
                delegate_fn=fake_delegate,
                pid_alive_fn=lambda _: False,
            )
            self.assertEqual(verify_calls, [["run-2"]])
            self.assertEqual(len(delegated_calls), 1)
            goal, _acc, _paths, kw = delegated_calls[0]
            self.assertIn("replaces=run-3", goal)
            self.assertIn("replaces=run-3", kw["context"])
            self.assertLessEqual(len(kw["context"]), reset_plan.COMPRESSED_CONTEXT_LIMIT)
            self.assertEqual(len(res["skippedBlocked"]), 1)
            self.assertEqual(res["skippedBlocked"][0]["worker"], "w04-ratelimit")
            updated = json.loads(manifest_p.read_text(encoding="utf-8"))
            w3 = [r for r in updated["workers"] if r["worker"] == "w03-polluted"][0]
            self.assertEqual(w3["run_id"], "run-3-fresh")
            self.assertEqual(w3["replacementHistory"][0]["replacedRunId"], "run-3")
            self.assertEqual(w3["claim"]["id"], "ce-w03-polluted")
            self.assertTrue((store_p / "state.json").is_file())

    def test_recovery_view_reconciles_stale_snapshots_deferred_and_conflicts(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            manifest_p = td_p / "manifest.json"
            manifest_p.write_text(json.dumps({
                "fleetId": "recovery-test",
                "workers": [
                    {"worker": "w-stale", "run_id": "r-stale", "state": "PENDING", "accepted": False},
                    {"worker": "w-def", "run_id": "r-def", "state": "DEFERRED_PRE_REBOOT"},
                    {"worker": "w-conflict", "run_id": "r-conf", "state": "DONE", "accepted": True},
                    {"worker": "w-deliv", "run_id": "r-deliv", "state": "DELIVERY_UNKNOWN"},
                ],
            }), encoding="utf-8")
            (td_p / "r-def").mkdir()
            (td_p / "r-def" / "result.json").write_text(json.dumps({"run_id": "r-def", "state": "DEFERRED_PRE_REBOOT"}), encoding="utf-8")
            statuses = {
                "r-stale": {"run_id": "r-stale", "state": "DONE", "accepted": True, "acceptanceStatus": "PASS", "terminal": True},
                "r-def": {"run_id": "r-def", "state": "DEFERRED_PRE_REBOOT", "accepted": False},
                "r-conf": {"run_id": "r-conf", "state": "FAILED", "accepted": False, "reason": "exit 1"},
                "r-deliv": {"run_id": "r-deliv", "state": "DELIVERY_UNKNOWN", "accepted": False},
            }
            rep = reb.inspect_fleet(manifest_p, batch_status_fn=lambda ids: {"results": [statuses[i] for i in ids]}, runs_dir=td_p, pid_alive_fn=lambda _: False)
            by_w = {it["worker"]: it for it in rep["items"]}
            self.assertEqual(by_w["w-stale"]["action"], "KEEP_ACCEPTED")
            self.assertTrue(by_w["w-stale"].get("snapshotDrift"))
            self.assertEqual(by_w["w-def"]["action"], "WAIT_DEFERRED_RECHECK")
            self.assertEqual(by_w["w-conflict"]["action"], "RECONCILE_CONFLICT")
            self.assertEqual(by_w["w-deliv"]["action"], "RECONCILE_DELIVERY")
            self.assertEqual(rep["recoveryView"]["accepted"], 1)
            self.assertEqual(rep["recoveryView"]["snapshotDrift"], 2)

    def test_inspect_fleet_supports_progress_v1_jobs_and_prior_attempt(self):
        import devin_fleet_rebalancer as rebalancer
        with tempfile.TemporaryDirectory() as td:
            mf = Path(td) / "v1.fleet-progress.json"
            mf.write_text(json.dumps({
                "schema": "devin-fleet-progress/v1",
                "jobs": {
                    "w-replaced": {
                        "worker": "ns-w-replaced", "stage": "ACTIVE", "state": "DONE",
                        "run_id": "20261128-000001-r1-abcdef", "priorAttempt": {"run_id": "20261128-000000-r0-abcdef"},
                    },
                },
            }), encoding="utf-8")
            entries = rebalancer._manifest_entries(json.loads(mf.read_text(encoding="utf-8")))
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["replaceCount"], 1)
            fake_status = {"ok": True, "runs": [{"run_id": "20261128-000001-r1-abcdef", "state": "DONE", "accepted": True, "acceptanceStatus": "PASS", "terminal": True}]}
            rep = rebalancer.inspect_fleet(mf, batch_status_fn=lambda _: fake_status, runs_dir=Path(td))
            self.assertTrue(rep["ok"])
            self.assertEqual(rep["total"], 1)
            self.assertEqual(rep["items"][0]["action"], "KEEP_ACCEPTED")

    def test_merge_respawns_updates_progress_jobs_in_place_and_ready_dep_waits(self):
        import devin_fleet_rebalancer as rebalancer
        with tempfile.TemporaryDirectory() as td:
            mf = Path(td) / "d6.fleet-progress.json"
            mf.write_text(json.dumps({
                "schema": "devin-fleet-progress/v1",
                "jobs": {
                    "w1": {"worker": "ns-w1", "stage": "ACTIVE", "state": "FAILED", "run_id": "r-old"},
                    "w2": {"worker": "ns-w2", "stage": "READY", "after": ["w1"]},
                },
            }), encoding="utf-8")
            updates = {"ns-w1": {"origRunId": "r-old", "worker": {"stage": "ACTIVE", "state": "PENDING", "run_id": "r-new", "replaceCount": 1}}}
            rebalancer._merge_respawns_to_manifest(mf, {}, updates)
            saved = json.loads(mf.read_text(encoding="utf-8"))
            self.assertEqual(saved["jobs"]["w1"]["run_id"], "r-new")
            self.assertEqual(saved["jobs"]["w1"]["replaceCount"], 1)
            rep = rebalancer.inspect_fleet(mf, batch_status_fn=lambda _: {"ok": True, "runs": [{"run_id": "r-new", "state": "RUNNING"}]}, runs_dir=Path(td))
            by_w = {it["worker"]: it for it in rep["items"]}
            self.assertEqual(by_w["ns-w2"]["action"], "WAIT_IN_FLIGHT")
            self.assertEqual(by_w["ns-w2"]["reason"], "awaiting_upstream_dependency")
            dep_only = rebalancer.evaluate_worker_health({"worker": "standalone-ready", "stage": "READY", "depends_on": ["w1"]})
            self.assertEqual((dep_only["action"], dep_only["reason"]), ("WAIT_IN_FLIGHT", "awaiting_upstream_dependency"))


if __name__ == "__main__":
    unittest.main()
