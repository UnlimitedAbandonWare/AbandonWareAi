import argparse
import json
import os
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import devin_context_reset_plan as reset_plan  # noqa: E402
import devin_fleet_rebalancer as reb  # noqa: E402


class DevinFleetRebalancerTests(unittest.TestCase):

    def test_terminal_respawn_requires_exact_prior_release(self):
        spec = {"worker": "writer", "replaces": "run-old", "model": "swe-2-1-max",
                "context": "", "access": "edit", "allowed_paths": ["owned.txt"]}
        with tempfile.TemporaryDirectory() as tmp:
            store = reb.coord.Store(Path(tmp) / "coord")
            claim, rc = reb.coord.cmd_claim_edit(store, argparse.Namespace(
                worker="writer", path=["owned.txt"], pid=None, ttl_sec=600, run_id="run-old"))
            self.assertEqual(rc, 0)
            worker = {"worker": "writer", "run_id": "run-old", "allowed_paths": ["owned.txt"],
                      "claim": claim["claim"]}
            status = {"run_id": "run-old", "state": "FAILED", "terminal": True}
            for variant in ({"run_id": None}, {"released": True}, {"claim": {"worker": "writer"}}):
                with self.subTest(variant=variant), \
                        unittest.mock.patch("fleet_context_policy.terminal_record", return_value={}):
                    delegate = unittest.mock.Mock()
                    reserve = unittest.mock.Mock(return_value=None)
                    result, updated = reb._respawn_entry(
                        {**worker, **variant}, spec, {}, apply=True, store_dir=store.dir,
                        delegate_fn=delegate, handoff_claim_fn=reserve, s_row=status,
                    )
                    self.assertEqual(result["reason"], "write_lease_release_failed")
                    self.assertIsNone(updated)
                    delegate.assert_not_called()
                    reserve.assert_not_called()
                    self.assertEqual(store.load()["claims"], [claim["claim"]])
            with store.mutex():
                doc = store.load()
                doc["claims"] = []
                store.save(doc)
            self.assertFalse(reb._release_terminal_write_lease(worker, spec, store.dir))

    def test_respawn_holds_missing_binding_or_invalid_run_id(self):
        for rid in ("run-new", "../invalid"):
            with self.subTest(rid=rid), tempfile.TemporaryDirectory() as tmp, \
                    unittest.mock.patch("fleet_context_policy.terminal_record", return_value={}):
                store = reb.coord.Store(Path(tmp) / "coord")
                paths = ["owned.txt"]
                prior, rc = reb.coord.cmd_claim_edit(store, argparse.Namespace(
                    worker="writer", path=paths, pid=None, ttl_sec=600, run_id="run-old"))
                self.assertEqual(rc, 0)
                job = {"worker": "writer", "run_id": "run-old", "allowed_paths": paths, "claim": prior["claim"]}
                spec = {"worker": "writer", "replaces": "run-old", "model": "swe-2-1-max",
                        "context": "", "access": "edit", "allowed_paths": paths,
                        "goal": "fixture", "acceptance": ["test"], "title": "fixture",
                        "priority": 1, "difficulty": "low"}
                delegate = unittest.mock.Mock(return_value={"ok": True, "run_id": rid, "state": "PENDING"})
                options = {"apply": True, "store_dir": store.dir, "delegate_fn": delegate,
                           "s_row": {"run_id": "run-old", "state": "FAILED", "terminal": True}}
                with unittest.mock.patch.object(reb.coord, "bind_delegated_edit_run_outcome", return_value={}) as bind:
                    outcome, updated = reb._respawn_entry(job, spec, {}, handoff_claim_fn=reb._handoff_claim, **options)
                    self.assertEqual(bind.call_count, 1 if rid == "run-new" else 0)
                held = updated["worker"]
                self.assertEqual(held["run_id"], "run-new" if rid == "run-new" else "run-old")
                self.assertEqual(outcome["state"], "DELIVERY_UNKNOWN")
                self.assertTrue(held["bindHold"])
                self.assertEqual(held["registrationAttemptId"], held["claim"]["registrationAttemptId"])
                self.assertFalse(held["accepted"] or held["released"])
                self.assertEqual(store.load()["claims"], [held["claim"]])
                repeat, update = reb._respawn_entry(held, spec, {}, handoff_claim_fn=reb._handoff_claim, **options)
                self.assertEqual(repeat["reason"], "reconcile_devin_registration_before_respawn")
                self.assertIsNone(update)
                delegate.assert_called_once()

    def test_dispatch_keeps_uncorroborated_predecessor_receipt_advisory(self):
        claimed_pass, pending = "compile scoped module", "run integration regression"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "owned.txt").write_text("postimage", encoding="utf-8")
            evidence = root / "var" / "compile-receipt.json"
            evidence.parent.mkdir()
            commit = "d" * 40
            claim = {
                "runId": "run-old", "check": claimed_pass, "result": "PASS",
                "independentSession": True, "baseCommit": commit, "instructionEpoch": 2,
                "postimageSha256": reb._snapshot_allowed_paths(["owned.txt"], root),
            }
            evidence.write_text(json.dumps(claim), encoding="utf-8")
            claim.update(evidence="var/compile-receipt.json", evidenceSha256=reb.pkt.sha256_file(evidence))
            worker = {
                "worker": "w-advisory", "run_id": "run-old", "jobId": "job-220",
                "acceptance": [claimed_pass, pending], "allowed_paths": ["owned.txt"],
                "instructionEpoch": 2, "access": "read-only", "completedChecks": [claim],
            }

            def build(run_id, **fields):
                status = {"run_id": run_id, "state": "EXITED_UNVERIFIED", **fields}
                health = {"run_id": run_id, "reason": "hot_loop"}
                return reb.build_replacement_spec(worker, status, health, {}, repo_root=root)

            def delegate(goal, acceptance, allowed, *, context, **kwargs):
                self.assertIn("[replaces=run-old]", goal)
                self.assertEqual(acceptance, [claimed_pass, pending])
                self.assertIn("Unconfirmed predecessor claims", context)
                self.assertIn("Run every pending check.", context)
                ref = next(line.split("=", 1)[1] for line in context.splitlines()
                           if line.startswith("- fullAcceptanceRef="))
                recovery = json.loads(Path(ref).read_text(encoding="utf-8"))
                self.assertEqual(recovery["replaces"], "run-old")
                self.assertEqual(recovery["advisoryPredecessorChecks"], [claim])
                self.assertEqual(recovery["fullAcceptance"], [claimed_pass, pending])
                self.assertEqual(recovery["completedAcceptance"], [])
                return {"ok": True, "run_id": "run-new", "state": "PENDING"}

            with unittest.mock.patch.object(reb, "_current_head", return_value=commit):
                worker["completedChecks"] = [{**claim, "runId": "run-unrelated"}]
                self.assertIn(claimed_pass, build("run-old")["acceptance"])
                worker["completedChecks"] = [{"check": claimed_pass, "result": "PASS"}]
                self.assertIn(claimed_pass, build("run-old")["acceptance"])
                worker["completedChecks"] = [claim]
                spec = build("run-old")
                entry, result = reb._respawn_entry(
                    worker, spec, {"reason": "hot_loop"}, apply=True, repo_root=root,
                    store_dir=root / "var", delegate_fn=delegate, handoff_claim_fn=lambda *args, **kwargs: None,
                )
                self.assertTrue(entry["ok"])
                self.assertEqual(result["origRunId"], "run-old")
                self.assertEqual(result["worker"]["jobId"], "job-220")
                self.assertEqual(worker["replacementHistory"][0]["newRunId"], "run-new")
                self.assertEqual(build("run-new")["advisoryPredecessorChecks"], [claim])
                worker["instructionEpoch"] = 3
                self.assertIn(claimed_pass, build("run-new", instructionEpoch=2)["acceptance"])
                worker["instructionEpoch"] = 2
                pending_spec = build("run-new")
                evidence.write_text('{"verdict":"FAIL"}', encoding="utf-8")

                def delegate_after_drift(goal, acceptance, allowed, *, context, **kwargs):
                    self.assertIn("[replaces=run-new]", goal)
                    self.assertEqual(acceptance, [claimed_pass, pending])
                    self.assertNotIn("advisoryPredecessorChecks", context)
                    return {"ok": True, "run_id": "run-after-drift", "state": "PENDING"}

                self.assertIn(claimed_pass, build("run-new")["acceptance"])
                self.assertNotIn("advisoryPredecessorChecks", build("run-new"))
                entry, _ = reb._respawn_entry(
                    worker, pending_spec, {"reason": "hot_loop"}, apply=True, repo_root=root,
                    store_dir=root / "var", delegate_fn=delegate_after_drift,
                    handoff_claim_fn=lambda *args, **kwargs: None, max_replacements=2,
                )
                self.assertTrue(entry["ok"])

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
            self.assertEqual(claim2, own2[0])

    def test_handoff_claim_rejects_denied_or_unpersisted_subset_release(self):
        old_paths = ["scripts/owned_a.py", "scripts/owned_b.py"]
        for fake_receipt in (False, True):
            with self.subTest(fake_receipt=fake_receipt), tempfile.TemporaryDirectory() as td:
                store = reb.coord.Store(Path(td) / "coord")
                rid = None if fake_receipt else "run-old"
                _, rc = reb.coord.cmd_claim_edit(store, argparse.Namespace(
                    worker="w-owner", path=old_paths, pid=None, ttl_sec=60, run_id=rid))
                self.assertEqual(rc, 0)
                acknowledge = unittest.mock.Mock(return_value=({
                    "status": "released", "worker": "w-owner", "released": old_paths[:1], "remaining": old_paths[1:],
                }, 0))
                release = acknowledge if fake_receipt else reb.coord.cmd_release_edit
                with unittest.mock.patch.object(reb.coord, "cmd_release_edit", side_effect=release) as release_call:
                    claim = reb._handoff_claim("w-owner", "w-owner", store.dir, old_paths[1:], run_id=rid)
                release_call.assert_called_once()
                if not fake_receipt:
                    self.assertEqual(release_call.call_args.args[1].path, old_paths[:1])
                self.assertIsNone(claim)
                self.assertEqual(store.load()["claims"][0]["paths"], old_paths)

    def test_rebalance_read_only_plan_with_paths_does_not_handoff_a_write_claim(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = reb.coord.Store(root / "coord")
            old_paths = ["scripts/owned_a.py", "scripts/owned_b.py"]
            prior, rc = reb.coord.cmd_claim_edit(store, argparse.Namespace(
                worker="w-owner", path=old_paths, pid=None, ttl_sec=60, run_id="run-old"))
            self.assertEqual(rc, 0)
            plan = root / "plan.json"
            worker = {"worker": "w-owner", "run_id": "run-old", "access": "read-only", "allowed_paths": []}
            plan.write_text(json.dumps({"tasks": [{**worker, "goal": "Inspect the failed fixture.",
                                                   "acceptance": ["fixture inspected"], "allowed_paths": old_paths[1:]}]}),
                            encoding="utf-8")
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps({"plan": str(plan), "store": str(store.dir), "workers": [worker]}),
                                encoding="utf-8")
            row = {"run_id": "run-old", "state": "EXITED_UNVERIFIED", "terminal": True, "started": True,
                   "reason": "context overflow"}
            delegate = unittest.mock.Mock(return_value={"ok": True, "run_id": "run-new", "state": "PENDING"})
            result = reb.rebalance_fleet(manifest, apply=True, repo_root=root, runs_dir=root / "runs",
                                         batch_status_fn=lambda _: {"results": [row]}, pid_alive_fn=lambda _: False,
                                         batch_verify_fn=lambda _: {"ok": True}, delegate_fn=delegate)
            self.assertTrue(result["respawns"][0]["ok"])
            delegate.assert_called_once()
            self.assertEqual(delegate.call_args.kwargs["access"], "read-only")
            self.assertEqual(store.load()["claims"], [prior["claim"]])

    def test_respawn_stops_before_delegation_on_unconfirmed_handoff(self):
        with tempfile.TemporaryDirectory() as td:
            store = reb.coord.Store(Path(td) / "coord")
            wanted, stale, owner = "scripts/owned_a.py", "scripts/owned_b.py", "w-owner"
            prior, rc = reb.coord.cmd_claim_edit(store, argparse.Namespace(
                worker=owner, path=[wanted], pid=None, ttl_sec=60, run_id="run-old"))
            self.assertEqual(rc, 0)
            job = {"worker": owner, "run_id": "run-old", "access": "edit", "allowed_paths": [wanted],
                   "claim": prior["claim"]}
            spec = {"worker": owner, "replaces": "run-old", "model": "swe-2-1-max", "access": "edit",
                    "allowed_paths": [wanted], "context": "", "goal": "fixture", "acceptance": ["fixture"],
                    "title": "fixture", "priority": 1, "difficulty": "low"}

            def reserve(*args, **kwargs):
                _, status = reb.coord.cmd_claim_edit(store, argparse.Namespace(
                    worker=owner, path=[wanted, stale], pid=None, ttl_sec=60))
                self.assertEqual(status, 0)
                rejected = ({"status": "denied", "reason": "claim-acquisition-mismatch"}, 3)
                with unittest.mock.patch.object(reb.coord, "cmd_release_edit", return_value=rejected):
                    return reb._handoff_claim(*args, **kwargs)

            delegate = unittest.mock.Mock(return_value={"ok": False})
            with unittest.mock.patch("fleet_context_policy.terminal_record", return_value={}):
                outcome, updated = reb._respawn_entry(
                    job, spec, {}, apply=True, store_dir=store.dir, delegate_fn=delegate, handoff_claim_fn=reserve,
                    s_row={"run_id": "run-old", "state": "FAILED", "terminal": True},
                )
            self.assertEqual(outcome["reason"], "claim_handoff_conflict")
            self.assertIsNone(updated)
            delegate.assert_not_called()
            self.assertEqual(store.load()["claims"][0]["paths"], [wanted, stale])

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
            claim_result, claim_rc = reb.coord.cmd_claim_edit(reb.coord.Store(store_p), argparse.Namespace(
                worker="w03-polluted", path=[target_rel], pid=None, ttl_sec=600, run_id="run-3",
            ))
            self.assertEqual(claim_rc, 0)
            manifest_p.write_text(json.dumps({
                "schema": "devin-fleet-orchestrate/v1",
                "fleetId": "test-fleet",
                "plan": str(plan_p),
                "store": str(store_p),
                "workers": [
                    {"worker": "w01-done", "run_id": "run-1", "state": "DONE", "accepted": True},
                    {"worker": "w02-verify", "run_id": "run-2", "state": "DONE", "accepted": False},
                    {"worker": "w03-polluted", "run_id": "run-3", "state": "EXITED_UNVERIFIED", "allowed_paths": [target_rel], "model": "swe-2-max", "claim": claim_result["claim"]},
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
            self.assertEqual(w3["claim"]["registrationAttemptId"], w3["registrationAttemptId"])
            self.assertEqual(w3["boundRunId"], "run-3-fresh")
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

    def test_build_replacement_spec_preserves_6_to_8_acceptance_items_and_overflow_lineage(self):
        acc7 = [f"check-{i}: python -B scripts/test_{i}.py -> exit 0" for i in range(1, 8)]
        worker7 = {"worker": "w-acc7", "run_id": "run-acc7-0", "acceptance": acc7, "allowed_paths": []}
        row7 = {"run_id": "run-acc7-0", "state": "EXITED_UNVERIFIED", "reason": "hot loop"}
        tel = {"idle_seconds": 45.0, "total_steps": 102, "hot_loop_detected": True,
               "normalized_cache_pct": 35.0, "metrics": {"prompt_tokens": 420000}}
        health7 = reb.evaluate_worker_health(worker7, row7, tel, pid_alive_fn=lambda _: False)
        spec7 = reb.build_replacement_spec(worker7, row7, health7, tel, plan_ref="data/agent-handoff/devin-fleet/sample.plan.json")
        self.assertEqual(spec7["acceptance"], acc7)
        self.assertEqual(spec7["fullAcceptance"], acc7)
        self.assertEqual(spec7["planRef"], "data/agent-handoff/devin-fleet/sample.plan.json")
        self.assertNotIn("omittedAcceptance", spec7)
        self.assertLessEqual(len(spec7["context"]), reset_plan.COMPRESSED_CONTEXT_LIMIT)
        for item in acc7:
            self.assertIn(item, spec7["context"])
        self.assertNotIn("ACCEPTANCE:\n", spec7["context"])

        acc9 = [f"check-{i}: python -B scripts/test_{i}.py -> exit 0" for i in range(1, 10)]
        worker9 = {"worker": "w-acc9", "run_id": "run-acc9-0", "acceptance": acc9, "allowed_paths": []}
        spec9 = reb.build_replacement_spec(worker9, row7, health7, tel, plan_ref="sample.plan.json")
        self.assertEqual(len(spec9["acceptance"]), 8)
        self.assertEqual(spec9["fullAcceptance"], acc9)
        self.assertEqual(spec9["omittedAcceptance"], [acc9[8]])
        self.assertIn("omittedAcceptance=1", spec9["context"])
        self.assertIn("planRef=sample.plan.json", spec9["context"])

        w_mut = dict(worker9)
        reb._apply_respawn_to_worker(w_mut, spec9, {"run_id": "run-acc9-1", "state": "PENDING"}, None, "hot_loop")
        self.assertEqual(w_mut["fullAcceptance"], acc9)
        self.assertEqual(w_mut["planRef"], "sample.plan.json")
        self.assertEqual(w_mut["replacementHistory"][0]["fullAcceptanceCount"], 9)

        # SOL-5 counterexamples: (1) subset remaining has zero duplicate lines, (2) 2nd recovery preserves 10-item fullAcceptance over 8-item plan_worker.acceptance
        acc8 = [f"check-{i}: python -B scripts/test_{i}.py -> exit 0" for i in range(1, 9)]
        spec_sub = reb.build_replacement_spec(
            {"worker": "w-sub", "run_id": "r-sub-0", "acceptance": acc8, "remaining": acc8[6:], "allowed_paths": []},
            row7, health7, tel,
        )
        for item in acc8:
            self.assertEqual(spec_sub["context"].count(item), 1)
        acc10 = [f"check-{i}: python -B scripts/test_{i}.py -> exit 0" for i in range(1, 11)]
        spec_r2 = reb.build_replacement_spec(
            {"worker": "w-r2", "run_id": "r-1", "acceptance": acc10[:8], "fullAcceptance": acc10, "allowed_paths": []},
            row7, health7, tel, plan_worker={"worker": "w-r2", "acceptance": acc10[:8], "allowed_paths": []},
            plan_ref="ten.plan.json",
        )
        self.assertEqual(spec_r2["fullAcceptance"], acc10)
        self.assertEqual(spec_r2["omittedAcceptance"], acc10[8:])
        self.assertIn("omittedAcceptance=2", spec_r2["context"])

        # SOL-5 Round 2 counterexamples: structured dict remainingAcceptance + 10 canonical checks with 4 unrelated remaining lines
        spec_dict_rem = reb.build_replacement_spec(
            {
                "worker": "w-dict",
                "run_id": "r-dict-0",
                "acceptance": ["verify current A", "verify current B", "verify current C"],
                "remainingAcceptance": [{"check": "verify current B", "result": "PENDING"}],
                "allowed_paths": [],
            },
            row7, health7, tel,
        )
        self.assertEqual(spec_dict_rem["context"].count("verify current B"), 1)
        self.assertIn("verify current A", spec_dict_rem["context"])
        self.assertIn("verify current C", spec_dict_rem["context"])

        spec_unrel = reb.build_replacement_spec(
            {
                "worker": "w-unrel",
                "run_id": "r-unrel-0",
                "acceptance": acc10,
                "remaining": ["extra-1", "extra-2", "extra-3", "extra-4"],
                "allowed_paths": [],
            },
            row7, health7, tel, plan_ref="ten.plan.json",
        )
        self.assertEqual(spec_unrel["fullAcceptance"], [*acc10, "extra-1", "extra-2", "extra-3", "extra-4"])
        self.assertEqual(spec_unrel["omittedAcceptance"], [*acc10[8:], "extra-1", "extra-2", "extra-3", "extra-4"])
        self.assertIn("omittedAcceptance=6", spec_unrel["context"])

        # SOL-5 Round 3 counterexamples: 1 historical PASS dict + 8 PENDING dicts + multiline deduplication
        pass1_pend8 = [{"check": "hist-pass-0", "result": "PASS"}, *[{"check": f"pend-chk-{i}", "result": "PENDING"} for i in range(1, 9)]]
        spec_p1 = reb.build_replacement_spec(
            {"worker": "w-p1", "run_id": "r-p1-0", "acceptance": pass1_pend8, "remaining": pass1_pend8, "allowed_paths": []},
            row7, health7, tel,
        )
        self.assertEqual(spec_p1["acceptance"], [f"pend-chk-{i}" for i in range(1, 9)])
        self.assertNotIn("hist-pass-0", spec_p1["context"])
        self.assertNotIn("omittedAcceptance=", spec_p1["context"])
        for i in range(1, 9):
            self.assertIn(f"pend-chk-{i}", spec_p1["context"])

        spec_ml = reb.build_replacement_spec(
            {"worker": "w-ml", "run_id": "r-ml-0", "remaining": ["same detailed\nverification"],
             "acceptance": ["same detailed verification", "second check"], "allowed_paths": []},
            row7, health7, tel,
        )
        self.assertEqual(spec_ml["context"].count("same detailed verification"), 1)

        # SOL-5 Round 4 counterexamples:
        # (1) All prior checks PASS -> never re-queued into outgoing acceptance/fullAcceptance/context
        spec_all_pass = reb.build_replacement_spec(
            {
                "worker": "w-all-pass",
                "run_id": "r-ap-0",
                "acceptance": [{"check": "hist-A", "result": "PASS"}, {"check": "hist-B", "result": "PASS"}],
                "allowed_paths": [],
            },
            row7, health7, tel,
        )
        self.assertEqual(spec_all_pass["fullAcceptance"], [])
        self.assertEqual(spec_all_pass["completedAcceptance"], ["hist-A", "hist-B"])
        self.assertEqual(spec_all_pass["acceptance"], ["confirm final status and handoff -> exit 0"])
        self.assertNotIn("hist-A", spec_all_pass["context"])
        self.assertNotIn("hist-B", spec_all_pass["context"])

        # (2) 2nd recovery with 10-check plan_worker and no new status packet keeps R1 completed check excluded
        plan_w10 = {"worker": "w-chain", "acceptance": acc10, "allowed_paths": []}
        w_chain = {"worker": "w-chain", "run_id": "r-c0", "acceptance": acc10[:8], "allowed_paths": []}
        row_c1 = {**row7, "acceptance": [{"check": acc10[0], "result": "PASS"}, {"check": acc10[1], "result": "PENDING"}]}
        spec_c1 = reb.build_replacement_spec(w_chain, row_c1, health7, tel, plan_worker=plan_w10, plan_ref="ten.plan.json")
        self.assertEqual(spec_c1["completedAcceptance"], [acc10[0]])
        self.assertEqual(spec_c1["acceptance"], acc10[1:9])
        self.assertEqual(spec_c1["fullAcceptance"], acc10[1:])
        self.assertEqual(spec_c1["omittedAcceptance"], [acc10[9]])
        reb._apply_respawn_to_worker(w_chain, spec_c1, {"run_id": "r-c1", "state": "PENDING"}, None, "hot_loop")

        spec_c2 = reb.build_replacement_spec(w_chain, {"run_id": "r-c1", "state": "EXITED_UNVERIFIED", "reason": "hot loop"},
                                             {**health7, "run_id": "r-c1"}, tel, plan_worker=plan_w10, plan_ref="ten.plan.json")
        self.assertEqual(spec_c2["completedAcceptance"], [acc10[0]])
        self.assertEqual(spec_c2["acceptance"], acc10[1:9])
        self.assertEqual(spec_c2["fullAcceptance"], acc10[1:])
        self.assertEqual(spec_c2["omittedAcceptance"], [acc10[9]])
        self.assertNotIn(acc10[0], spec_c2["acceptance"])
        self.assertNotIn(acc10[0], spec_c2["fullAcceptance"])
        self.assertNotIn(acc10[0], spec_c2["context"])
        self.assertIn("omittedAcceptance=1", spec_c2["context"])

        # (3) Intra-ACCEPTANCE multiline duplicate renders strictly once while keeping open remaining items
        spec_intra = reb.build_replacement_spec(
            {"worker": "w-intra", "run_id": "r-in-0", "remaining": ["only-rem"],
             "acceptance": ["third\ncheck", "third check", "fourth check"], "allowed_paths": []},
            row7, health7, tel,
        )
        self.assertEqual(spec_intra["acceptance"], ["third check", "fourth check", "only-rem"])
        self.assertEqual(spec_intra["context"].count("third check"), 1)

        # (4) Distinct >160-char checks sharing a 165-char prefix both survive in structured spec and remain distinguishable in context
        long_prefix = "verify-" + ("x" * 160)
        long_a = f"{long_prefix}-alpha -> exit 0"
        long_b = f"{long_prefix}-beta -> exit 0"
        spec_long = reb.build_replacement_spec(
            {"worker": "w-long", "run_id": "r-lg-0", "acceptance": [long_a, long_b], "allowed_paths": []},
            row7, health7, tel,
        )
        self.assertEqual(spec_long["acceptance"], [long_a, long_b])
        self.assertEqual(spec_long["fullAcceptance"], [long_a, long_b])
        self.assertIn("-alpha -> exit 0", spec_long["context"])
        self.assertIn("-beta -> exit 0", spec_long["context"])
        long8 = [f"{long_prefix}-case-{i} -> exit 0" for i in range(1, 9)]
        spec_long8 = reb.build_replacement_spec(
            {"worker": "w-long8", "run_id": "r-lg8-0", "acceptance": long8, "allowed_paths": []},
            row7, health7, tel,
        )
        self.assertEqual(spec_long8["acceptance"], long8)
        for i in range(1, 9):
            self.assertIn(f"-case-{i} -> exit 0", spec_long8["context"])

        # (5) Completed nextCheck excluded from rendered REMAINING block + unbounded collision-free fallback when prior fallbacks completed
        spec_next_done = reb.build_replacement_spec(
            {
                "worker": "w-next",
                "run_id": "r-nx-0",
                "acceptance": [{"check": "already complete A", "result": "PASS"}, {"check": "open B", "result": "PENDING"}],
                "nextCheck": "already complete A",
                "allowed_paths": [],
            },
            row7, health7, tel,
        )
        self.assertNotIn("already complete A", spec_next_done["context"])
        self.assertIn("open B", spec_next_done["context"])

        spec_fb_exhaust = reb.build_replacement_spec(
            {
                "worker": "w-fb",
                "run_id": "r-fb-0",
                "completedAcceptance": [
                    "confirm final status and handoff -> exit 0",
                    "confirm clean handoff state -> exit 0",
                    "hist-A",
                ],
                "acceptance": ["hist-A"],
                "allowed_paths": [],
            },
            row7, health7, tel,
        )
        self.assertEqual(spec_fb_exhaust["fullAcceptance"], [])
        self.assertEqual(len(spec_fb_exhaust["acceptance"]), 1)
        fresh_fb = spec_fb_exhaust["acceptance"][0]
        self.assertNotIn(fresh_fb, spec_fb_exhaust["completedAcceptance"])
        self.assertIn(fresh_fb, spec_fb_exhaust["context"])
        self.assertNotIn("hist-A", spec_fb_exhaust["context"])

        # SOL-5 Round 6 counterexamples:
        # (6) Mocked delegate receives 8 direct checks + exact unclipped 102-char planRef + overflow items for checks 9 & 10
        live_plan_ref = r"C:\AbandonWare\demo-1\demo-1\src\data\agent-handoff\devin-fleet\agy-004d3e3e04917948a1c4aaee.plan.json"
        long10 = [f"{long_prefix}-case-{i} -> exit 0" for i in range(1, 11)]
        spec_del10 = reb.build_replacement_spec(
            {"worker": "w-del10", "run_id": "r-d10-0", "acceptance": long10, "allowed_paths": [], "access": "read-only"},
            row7, health7, tel, plan_ref=live_plan_ref,
        )
        captured_calls = []

        def _mock_delegate(goal_arg, acc_arg, paths_arg, **kwargs):
            captured_calls.append({"goal": goal_arg, "acceptance": acc_arg, "paths": paths_arg, **kwargs})
            return {"ok": True, "run_id": "r-d10-1", "state": "PENDING"}

        with tempfile.TemporaryDirectory() as td:
            entry10, _ = reb._respawn_entry(
                {"worker": "w-del10", "run_id": "r-d10-0", "access": "read-only"},
                spec_del10, health7, apply=True, store_dir=Path(td),
                delegate_fn=_mock_delegate, handoff_claim_fn=lambda *a, **k: None,
            )
        self.assertTrue(entry10["ok"])
        self.assertEqual(len(captured_calls), 1)
        self.assertEqual(captured_calls[0]["acceptance"], long10[:8])
        self.assertIn(f"planRef={live_plan_ref}", captured_calls[0]["context"])
        self.assertIn("-case-9 -> exit 0", captured_calls[0]["context"])
        self.assertIn("-case-10 -> exit 0", captured_calls[0]["context"])

        # (7) All canonical checks PASS + explicit open check in remainingAcceptance -> both structured acceptance and context carry open check
        spec_open_rem = reb.build_replacement_spec(
            {
                "worker": "w-open-rem",
                "run_id": "r-or-0",
                "acceptance": [{"check": "done-1", "result": "PASS"}, {"check": "done-2", "result": "PASS"}],
                "remainingAcceptance": [{"check": "open proof C", "result": "PENDING"}],
                "allowed_paths": [],
            },
            row7, health7, tel,
        )
        self.assertEqual(spec_open_rem["acceptance"], ["open proof C"])
        self.assertEqual(spec_open_rem["fullAcceptance"], ["open proof C"])
        self.assertIn("open proof C", spec_open_rem["context"])
        self.assertNotIn("confirm final status and handoff -> exit 0", spec_open_rem["context"])

        # SOL-5 Round 7 counterexamples:
        # (8) Simultaneous open fields across remainingAcceptance + remaining + nextCheck all survive in spec & context
        spec_simul = reb.build_replacement_spec(
            {
                "worker": "w-simul",
                "run_id": "r-sim-0",
                "acceptance": [{"check": "done-0", "result": "PASS"}],
                "remainingAcceptance": ["open A"],
                "remaining": ["open B"],
                "nextCheck": "open C",
                "allowed_paths": [],
            },
            row7, health7, tel,
        )
        self.assertEqual(spec_simul["acceptance"], ["open A", "open B", "open C"])
        self.assertEqual(spec_simul["fullAcceptance"], ["open A", "open B", "open C"])
        for chk in ("open A", "open B", "open C"):
            self.assertEqual(spec_simul["context"].count(chk), 1)

        # (9) Second recovery after canonical checks passed keeps persisted open proof C when plan_worker has 2 completed checks and no new packet arrives
        plan_2done = {"worker": "w-r2-open", "acceptance": ["done-1", "done-2"], "allowed_paths": []}
        w_r2_open = {"worker": "w-r2-open", "run_id": "r-ro-0", "acceptance": ["done-1", "done-2"], "allowed_paths": []}
        row_ro1 = {
            **row7,
            "acceptance": [{"check": "done-1", "result": "PASS"}, {"check": "done-2", "result": "PASS"}],
            "remainingAcceptance": [{"check": "open proof C", "result": "PENDING"}],
        }
        spec_ro1 = reb.build_replacement_spec(w_r2_open, row_ro1, health7, tel, plan_worker=plan_2done)
        self.assertEqual(spec_ro1["acceptance"], ["open proof C"])
        self.assertEqual(spec_ro1["fullAcceptance"], ["open proof C"])
        reb._apply_respawn_to_worker(w_r2_open, spec_ro1, {"run_id": "r-ro-1", "state": "PENDING"}, None, "hot_loop")
        spec_ro2 = reb.build_replacement_spec(
            w_r2_open,
            {"run_id": "r-ro-1", "state": "EXITED_UNVERIFIED", "reason": "hot loop"},
            {**health7, "run_id": "r-ro-1"},
            tel,
            plan_worker=plan_2done,
        )
        self.assertEqual(spec_ro2["acceptance"], ["open proof C"])
        self.assertEqual(spec_ro2["fullAcceptance"], ["open proof C"])
        self.assertIn("open proof C", spec_ro2["context"])
        self.assertNotIn("done-1", spec_ro2["context"])
        self.assertNotIn("confirm final status and handoff -> exit 0", spec_ro2["context"])

        # SOL-5 Round 8 counterexample: PASS inside omittedAcceptance is added to completedAcceptance and excluded everywhere
        ten_chks = [f"check {i:02d} -> exit 0" for i in range(1, 11)]
        spec_omit_pass = reb.build_replacement_spec(
            {
                "worker": "w-op",
                "run_id": "r-op-0",
                "acceptance": ten_chks,
                "omittedAcceptance": [
                    {"check": "check 09 -> exit 0", "result": "PASS"},
                    {"check": "check 10 -> exit 0", "result": "PENDING"},
                ],
                "allowed_paths": [],
            },
            row7, health7, tel,
        )
        self.assertEqual(spec_omit_pass["completedAcceptance"], ["check 09 -> exit 0"])
        self.assertEqual(spec_omit_pass["acceptance"], ten_chks[:8])
        self.assertEqual(spec_omit_pass["fullAcceptance"], [*ten_chks[:8], "check 10 -> exit 0"])
        self.assertEqual(spec_omit_pass["omittedAcceptance"], ["check 10 -> exit 0"])
        self.assertNotIn("check 09 -> exit 0", spec_omit_pass["context"])
        self.assertIn("check 10 -> exit 0", spec_omit_pass["context"])

        # SOL-5 Round 9 counterexample: 17 open checks (16 in plan + 17th dynamic check only in status_row) + 45 open checks via fullAcceptanceRef sidecar
        plan_16 = {"worker": "w-17", "acceptance": [f"chk-{i:02d} -> exit 0" for i in range(1, 17)], "allowed_paths": [], "access": "read-only"}
        row_17 = {**row7, "remainingAcceptance": ["status-only-17 -> exit 0"], "nextCheck": "status-only-17 -> exit 0"}
        spec_17 = reb.build_replacement_spec(
            {"worker": "w-17", "run_id": "r-17-0", "allowed_paths": [], "access": "read-only"},
            row_17, health7, tel, plan_worker=plan_16, plan_ref=live_plan_ref,
        )
        cap_17 = []
        with tempfile.TemporaryDirectory() as td:
            e17, _ = reb._respawn_entry(
                {"worker": "w-17", "run_id": "r-17-0", "access": "read-only"},
                spec_17, health7, apply=True, store_dir=Path(td),
                delegate_fn=lambda g, a, p, **kw: (cap_17.append({"acceptance": a, **kw}) or {"ok": True, "run_id": "r-17-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **k: None,
            )
            self.assertTrue(e17["ok"])
            ctx_d17 = cap_17[0]["context"]
            self.assertLessEqual(len(ctx_d17), reset_plan.COMPRESSED_CONTEXT_LIMIT)
            self.assertIn("status-only-17 -> exit 0", ctx_d17)
            self.assertEqual(ctx_d17.count("status-only-17 -> exit 0"), 1)
            for i in range(9, 17):
                self.assertIn(f"chk-{i:02d} -> exit 0", ctx_d17)
            ref_path = Path(spec_17["fullAcceptanceRef"])
            self.assertTrue(ref_path.is_file())
            self.assertIn(f"fullAcceptanceRef={ref_path}", ctx_d17)
            ref_doc = json.loads(ref_path.read_text(encoding="utf-8"))
            self.assertEqual(len(ref_doc["fullAcceptance"]), 17)
            self.assertEqual(ref_doc["fullAcceptance"][-1], "status-only-17 -> exit 0")

        # SOL-5 Round 10 fault-injection probes:
        # (10a) 45 status-only checks work statelessly even across >64 specs (or with recoveryHandoff stripped)
        chk45 = [f"dyn-status-check-{i:02d} -> exit 0" for i in range(1, 46)]
        specs_bulk = [
            reb.build_replacement_spec(
                {"worker": f"w-45-{k}", "run_id": f"r-45-{k}", "allowed_paths": [], "access": "read-only"},
                {**row7, "remainingAcceptance": chk45}, health7, tel, plan_ref=live_plan_ref,
            )
            for k in range(70)
        ]
        target_spec45 = dict(specs_bulk[0])
        target_spec45.pop("recoveryHandoff", None)
        cap_45 = []
        with tempfile.TemporaryDirectory() as td:
            e45, _ = reb._respawn_entry(
                {"worker": "w-45-0", "run_id": "r-45-0", "access": "read-only"},
                target_spec45, health7, apply=True, store_dir=Path(td),
                delegate_fn=lambda g, a, p, **kw: (cap_45.append({"acceptance": a, **kw}) or {"ok": True, "run_id": "r-45-new", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **k: None,
            )
            self.assertTrue(e45["ok"])
            ref45 = Path(target_spec45["fullAcceptanceRef"])
            self.assertTrue(ref45.is_file())
            self.assertIn(f"fullAcceptanceRef={ref45}", cap_45[0]["context"])
            self.assertEqual(json.loads(ref45.read_text(encoding="utf-8"))["fullAcceptance"], chk45)

            # (10b) PermissionError / unwritable store_dir fails closed without calling delegate_fn
            bad_store = Path(td) / "not-a-dir-blocker"
            bad_store.write_text("file-blocking-mkdir", encoding="utf-8")
            cap_fail = []
            spec_fail = reb.build_replacement_spec(
                {"worker": "w-45-fail", "run_id": "r-45-f0", "allowed_paths": [], "access": "read-only"},
                {**row7, "remainingAcceptance": chk45}, health7, tel, plan_ref=live_plan_ref,
            )
            efail, ufail = reb._respawn_entry(
                {"worker": "w-45-fail", "run_id": "r-45-f0", "access": "read-only"},
                spec_fail, health7, apply=True, store_dir=bad_store,
                delegate_fn=lambda *a, **kw: (cap_fail.append(1) or {"ok": True, "run_id": "r-bad", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **k: None,
            )
            self.assertFalse(efail["ok"])
            self.assertEqual(efail["reason"], "overflow_acceptance_persist_failed")
            self.assertIsNone(ufail)
            self.assertEqual(cap_fail, [])

            # SOL-5 Round 11 probes:
            # (11a) Partial write failure on 2nd attempt for identical spec never corrupts 1st worker's published JSON
            orig_open = Path.open

            def _partial_fail_open(p_self, mode="r", *a, **kw):
                fh = orig_open(p_self, mode, *a, **kw)
                if "w" in str(mode) and ".tmp" in p_self.name:
                    fh.write('{"corrupt_partial": ')
                    fh.close()
                    raise OSError("simulated mid-write crash")
                return fh

            spec_dup2 = reb.build_replacement_spec(
                {"worker": "w-45-0", "run_id": "r-45-0", "allowed_paths": [], "access": "read-only"},
                {**row7, "remainingAcceptance": chk45}, health7, tel, plan_ref=live_plan_ref,
            )
            with unittest.mock.patch.object(Path, "open", _partial_fail_open):
                edup_fail, _ = reb._respawn_entry(
                    {"worker": "w-45-0", "run_id": "r-45-0", "access": "read-only"},
                    spec_dup2, health7, apply=True, store_dir=Path(td),
                    delegate_fn=lambda *a, **kw: {"ok": True, "run_id": "r-never", "state": "PENDING"},
                    handoff_claim_fn=lambda *a, **k: None,
                )
            self.assertFalse(edup_fail["ok"])
            self.assertEqual(edup_fail["reason"], "overflow_acceptance_persist_failed")
            self.assertEqual(json.loads(ref45.read_text(encoding="utf-8"))["fullAcceptance"], chk45)

            # (11b) Edit-path sidecar persistence failure runs BEFORE lease release / replacement claim reservation
            claim_calls = []
            run_dir_ed = Path(td) / "edit-term-run"
            (run_dir_ed / "runner-output").mkdir(parents=True, exist_ok=True)
            (run_dir_ed / "meta.json").write_text(json.dumps({"runDir": str(run_dir_ed)}), encoding="utf-8")
            (run_dir_ed / "runner-output" / "run.json").write_text(json.dumps({
                "status": "failed", "runId": "rec-ed-0", "scope": "devin-dispatch", "pid": 99,
                "cwd": str(reb.ROOT), "ownerRun": {"runId": "rec-ed-0", "tool": "run_verified_command"},
                "processExit": {"pid": 99, "confirmed": True, "scope": "launched_process"},
            }), encoding="utf-8")
            s_row_ed = {
                "run_id": "r-ed-0", "state": "EXITED_UNVERIFIED", "terminal": True, "started": True,
                "devin_run_dir": str(run_dir_ed), "dispatchRunId": "rec-ed-0", "remainingAcceptance": chk45,
            }
            spec_ed_fail = reb.build_replacement_spec(
                {"worker": "w-ed-fail", "run_id": "r-ed-0", "allowed_paths": ["scripts/foo.py"], "access": "edit"},
                s_row_ed, health7, tel, plan_ref=live_plan_ref,
            )
            eed_fail, _ = reb._respawn_entry(
                {"worker": "w-ed-fail", "run_id": "r-ed-0", "allowed_paths": ["scripts/foo.py"], "access": "edit", "released": True},
                spec_ed_fail, health7, apply=True, store_dir=bad_store,
                s_row=s_row_ed,
                delegate_fn=lambda *a, **kw: {"ok": True, "run_id": "r-never", "state": "PENDING"},
                handoff_claim_fn=lambda *a, **kw: (claim_calls.append(1) or {"id": "c-bad"}),
            )
            self.assertFalse(eed_fail["ok"])
            self.assertEqual(eed_fail["reason"], "overflow_acceptance_persist_failed")
            self.assertEqual(claim_calls, [])

            # SOL-5 Round 12 probe: 45 open checks + validated ~576-char isolation attestation + 230-char planRef + nextCheck
            wt_root = Path(td) / ("isolated-wt-" + ("w" * 135))
            wt_root.mkdir(parents=True, exist_ok=True)
            iso_line = (
                f"Worktree isolation: worktreePath={wt_root} "
                f"canonicalRoot={reb.ROOT} writableRoot={wt_root} canonicalWrites=rejected"
            )
            long_plan_230 = str(Path(td) / ("nested-plan-" + ("p" * 165) + ".plan.json"))
            s_row_iso = {
                **s_row_ed,
                "nextCheck": "dyn-status-check-45 -> exit 0",
            }
            w_iso = {
                "worker": "w-iso-45",
                "run_id": "r-ed-0",
                "goal": "Long recovery goal " + ("g" * 140),
                "allowed_paths": ["scripts/foo.py"],
                "access": "edit",
                "released": True,
                "context": iso_line,
            }
            spec_iso = reb.build_replacement_spec(
                w_iso, s_row_iso, health7, tel, plan_ref=long_plan_230,
            )
            cap_iso = []
            store_iso = Path(td) / "iso-store"
            from sol62_fallback_executor import _claim_receipt

            coord_iso = reb.coord.Store(store_iso)
            prior_iso, claim_rc = reb.coord.cmd_claim_edit(coord_iso, argparse.Namespace(
                worker=w_iso["worker"], path=w_iso["allowed_paths"], pid=None,
                ttl_sec=600, run_id=w_iso["run_id"],
            ))
            self.assertEqual(claim_rc, 0)
            w_iso.update(claim=prior_iso["claim"], released=False)
            self.assertTrue(reb._release_terminal_write_lease(w_iso, spec_iso, store_iso))
            w_iso.update(released=True, releaseReceipt=_claim_receipt(w_iso["claim"], w_iso["run_id"]))
            e_iso, _ = reb._respawn_entry(
                dict(w_iso), spec_iso, health7, apply=True, store_dir=store_iso,
                s_row=s_row_iso,
                manifest_isolation={"enabled": True},
                delegate_fn=lambda g, a, p, **kw: (cap_iso.append({"acceptance": a, **kw}) or {"ok": True, "run_id": "r-iso-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: {"id": "c-iso-1", "generation": 1, "runId": kw["run_id"]},
            )
            self.assertTrue(e_iso["ok"], repr(e_iso))
            ctx_iso = cap_iso[0]["context"]
            self.assertLessEqual(len(ctx_iso), reset_plan.COMPRESSED_CONTEXT_LIMIT)
            self.assertIn(f"planRef={long_plan_230}", ctx_iso)
            self.assertIn(f"fullAcceptanceRef={spec_iso['fullAcceptanceRef']}", ctx_iso)
            self.assertIn(iso_line, ctx_iso)
            self.assertIn("dyn-status-check-45 -> exit 0", ctx_iso)

            # SOL-5 Round 13 probes:
            # (13a) 53-char nextCheck= line is NEVER downgraded to 48-char hash-clipped form under tight isolation budget
            next_43 = "verify-exact-next-check-unclipped -> exit 0"  # len("nextCheck=" + next_43) == 53
            s_row_53 = {**s_row_ed, "nextCheck": next_43}
            spec_53 = reb.build_replacement_spec(w_iso, s_row_53, health7, tel, plan_ref=long_plan_230)
            cap_53 = []
            e_53, _ = reb._respawn_entry(
                dict(w_iso), spec_53, health7, apply=True, store_dir=store_iso,
                s_row=s_row_53, manifest_isolation={"enabled": True},
                delegate_fn=lambda g, a, p, **kw: (cap_53.append(kw) or {"ok": True, "run_id": "r-53-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: {"id": "c-53-1", "generation": 1, "runId": kw["run_id"]},
            )
            self.assertTrue(e_53["ok"])
            self.assertIn(f"- nextCheck={next_43}", cap_53[0]["context"])
            self.assertLessEqual(len(cap_53[0]["context"]), reset_plan.COMPRESSED_CONTEXT_LIMIT)

            # (13b) nextCheck matching the 5th direct check (chk45[4]) still renders in context even when direct rows 2..8 are budget-trimmed
            s_row_5th = {**s_row_ed, "nextCheck": chk45[4]}
            spec_5th = reb.build_replacement_spec(w_iso, s_row_5th, health7, tel, plan_ref=long_plan_230)
            cap_5th = []
            e_5th, _ = reb._respawn_entry(
                dict(w_iso), spec_5th, health7, apply=True, store_dir=store_iso,
                s_row=s_row_5th, manifest_isolation={"enabled": True},
                delegate_fn=lambda g, a, p, **kw: (cap_5th.append(kw) or {"ok": True, "run_id": "r-5th-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: {"id": "c-5th-1", "generation": 1, "runId": kw["run_id"]},
            )
            self.assertTrue(e_5th["ok"])
            self.assertIn(f"- nextCheck={chk45[4]}", cap_5th[0]["context"])
            self.assertEqual(cap_5th[0]["context"].count(chk45[4]), 1)
            self.assertLessEqual(len(cap_5th[0]["context"]), reset_plan.COMPRESSED_CONTEXT_LIMIT)

            # SOL-5 Round 14 probes:
            # (14a) 245-char planRef + 576-char isolation attestation still retains designated nextCheck verbatim
            long_plan_245 = str(Path(td) / ("nested-plan-" + ("q" * 180) + ".plan.json"))
            spec_245 = reb.build_replacement_spec(w_iso, s_row_53, health7, tel, plan_ref=long_plan_245)
            cap_245 = []
            e_245, _ = reb._respawn_entry(
                dict(w_iso), spec_245, health7, apply=True, store_dir=store_iso,
                s_row=s_row_53, manifest_isolation={"enabled": True},
                delegate_fn=lambda g, a, p, **kw: (cap_245.append(kw) or {"ok": True, "run_id": "r-245-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: {"id": "c-245-1", "generation": 1, "runId": kw["run_id"]},
            )
            self.assertTrue(e_245["ok"])
            self.assertIn(f"planRef={long_plan_245}", cap_245[0]["context"])
            self.assertIn(f"fullAcceptanceRef={spec_245['fullAcceptanceRef']}", cap_245[0]["context"])
            self.assertIn(f"- nextCheck={next_43}", cap_245[0]["context"])
            self.assertIn(iso_line, cap_245[0]["context"])
            self.assertLessEqual(len(cap_245[0]["context"]), reset_plan.COMPRESSED_CONTEXT_LIMIT)

            # (14b) 9 short designated nextCheck items all 9 render inline within 1,200 chars
            next9 = [f"next-short-{i} -> exit 0" for i in range(1, 10)]
            spec_n9 = reb.build_replacement_spec(
                {"worker": "w-n9", "run_id": "r-n9-0", "allowed_paths": [], "access": "read-only"},
                {**row7, "nextCheck": next9}, health7, tel, plan_ref=live_plan_ref,
            )
            cap_n9 = []
            e_n9, _ = reb._respawn_entry(
                {"worker": "w-n9", "run_id": "r-n9-0", "access": "read-only"},
                spec_n9, health7, apply=True, store_dir=store_iso,
                delegate_fn=lambda g, a, p, **kw: (cap_n9.append(kw) or {"ok": True, "run_id": "r-n9-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: None,
            )
            self.assertTrue(e_n9["ok"])
            for item in next9:
                self.assertIn(f"- nextCheck={item}", cap_n9[0]["context"])
            self.assertLessEqual(len(cap_n9[0]["context"]), reset_plan.COMPRESSED_CONTEXT_LIMIT)

            # SOL-5 Round 15 probe: same 9 short nextCheck items in isolated edit mode (~408-char isolation + ~120-char planRef) all 9 render inline
            wt_408 = Path(td) / ("iso408-" + ("u" * 52))
            wt_408.mkdir(parents=True, exist_ok=True)
            iso_408 = (
                f"Worktree isolation: worktreePath={wt_408} "
                f"canonicalRoot={reb.ROOT} writableRoot={wt_408} canonicalWrites=rejected"
            )
            plan_120 = str(Path(td) / ("plan120-" + ("v" * 48) + ".plan.json"))
            s_row_n9_iso = {**s_row_ed, "remainingAcceptance": [], "nextCheck": next9}
            w_n9_iso = {**w_iso, "context": iso_408}
            spec_n9_iso = reb.build_replacement_spec(w_n9_iso, s_row_n9_iso, health7, tel, plan_ref=plan_120)
            cap_n9_iso = []
            e_n9_iso, _ = reb._respawn_entry(
                dict(w_n9_iso), spec_n9_iso, health7, apply=True, store_dir=store_iso,
                s_row=s_row_n9_iso, manifest_isolation={"enabled": True},
                delegate_fn=lambda g, a, p, **kw: (cap_n9_iso.append(kw) or {"ok": True, "run_id": "r-n9i-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: {"id": "c-n9i-1", "generation": 1, "runId": kw["run_id"]},
            )
            self.assertTrue(e_n9_iso["ok"])
            for item in next9:
                self.assertIn(f"- nextCheck={item}", cap_n9_iso[0]["context"])
            self.assertIn(iso_408, cap_n9_iso[0]["context"])
            self.assertIn(f"planRef={plan_120}", cap_n9_iso[0]["context"])
            self.assertLessEqual(len(cap_n9_iso[0]["context"]), reset_plan.COMPRESSED_CONTEXT_LIMIT)

            # SOL-5 Round 16 probe: 8 short checks + runnable command as 9th check in isolated edit mode preserves runnable command verbatim unclipped
            runnable_9th = "python -B -m unittest scripts/test_devin_fleet_rebalancer.py scripts/test_devin_context_reset_plan.py -> exit 0"
            checks_8_plus_cmd = [*[f"short-chk-{i} -> exit 0" for i in range(1, 9)], runnable_9th]
            s_row_cmd9 = {**s_row_ed, "remainingAcceptance": checks_8_plus_cmd, "nextCheck": None}
            spec_cmd9 = reb.build_replacement_spec(w_n9_iso, s_row_cmd9, health7, tel, plan_ref=plan_120)
            cap_cmd9 = []
            e_cmd9, _ = reb._respawn_entry(
                dict(w_n9_iso), spec_cmd9, health7, apply=True, store_dir=store_iso,
                s_row=s_row_cmd9, manifest_isolation={"enabled": True},
                delegate_fn=lambda g, a, p, **kw: (cap_cmd9.append(kw) or {"ok": True, "run_id": "r-cmd9-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: {"id": "c-cmd9-1", "generation": 1, "runId": kw["run_id"]},
            )
            self.assertTrue(e_cmd9["ok"])
            self.assertIn(runnable_9th, cap_cmd9[0]["context"])
            self.assertIn(iso_408, cap_cmd9[0]["context"])
            self.assertLessEqual(len(cap_cmd9[0]["context"]), reset_plan.COMPRESSED_CONTEXT_LIMIT)

            # SOL-5 Round 17 probe: 17 open checks + 3 designated nextCheck items (3rd is a runnable command) + ~488-char isolation + ~180-char planRef
            wt_488 = Path(td) / ("iso488-" + ("m" * 92))
            wt_488.mkdir(parents=True, exist_ok=True)
            iso_488 = (
                f"Worktree isolation: worktreePath={wt_488} "
                f"canonicalRoot={reb.ROOT} writableRoot={wt_488} canonicalWrites=rejected"
            )
            plan_180 = str(Path(td) / ("plan180-" + ("k" * 108) + ".plan.json"))
            open_17_mix = [*[f"open-item-{i:02d} -> exit 0" for i in range(1, 17)], runnable_9th]
            desig_3 = [open_17_mix[0], open_17_mix[1], runnable_9th]
            s_row_r17 = {**s_row_ed, "remainingAcceptance": open_17_mix, "nextCheck": desig_3}
            w_r17 = {**w_iso, "context": iso_488}
            spec_r17 = reb.build_replacement_spec(w_r17, s_row_r17, health7, tel, plan_ref=plan_180)
            cap_r17 = []
            e_r17, _ = reb._respawn_entry(
                dict(w_r17), spec_r17, health7, apply=True, store_dir=store_iso,
                s_row=s_row_r17, manifest_isolation={"enabled": True},
                delegate_fn=lambda g, a, p, **kw: (cap_r17.append(kw) or {"ok": True, "run_id": "r-r17-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: {"id": "c-r17-1", "generation": 1, "runId": kw["run_id"]},
            )
            self.assertTrue(e_r17["ok"])
            for d_chk in desig_3:
                self.assertIn(f"- nextCheck={d_chk}", cap_r17[0]["context"])
            self.assertIn(iso_488, cap_r17[0]["context"])
            self.assertIn(f"planRef={plan_180}", cap_r17[0]["context"])
            self.assertLessEqual(len(cap_r17[0]["context"]), reset_plan.COMPRESSED_CONTEXT_LIMIT)

            # SOL-5 Round 18 probe: 17 checks + 3 designated checks + ~518-char isolation + ~230-char planRef keeps all 3 designated checks verbatim AND baseCommit
            wt_518 = Path(td) / ("iso518-" + ("z" * 107))
            wt_518.mkdir(parents=True, exist_ok=True)
            iso_518 = (
                f"Worktree isolation: worktreePath={wt_518} "
                f"canonicalRoot={reb.ROOT} writableRoot={wt_518} canonicalWrites=rejected"
            )
            smoke_cmd = "python -B scripts/check_recovery_fixture.py --mode smoke -> exit 0"
            open_17_r18 = [*[f"open-item-{i:02d} -> exit 0" for i in range(1, 17)], smoke_cmd]
            desig_3_r18 = [open_17_r18[0], open_17_r18[1], smoke_cmd]
            s_row_r18 = {**s_row_ed, "remainingAcceptance": open_17_r18, "nextCheck": desig_3_r18}
            w_r18 = {**w_iso, "context": iso_518}
            spec_r18 = reb.build_replacement_spec(w_r18, s_row_r18, health7, tel, plan_ref=long_plan_230)
            cap_r18 = []
            e_r18, _ = reb._respawn_entry(
                dict(w_r18), spec_r18, health7, apply=True, store_dir=store_iso,
                s_row=s_row_r18, manifest_isolation={"enabled": True},
                delegate_fn=lambda g, a, p, **kw: (cap_r18.append(kw) or {"ok": True, "run_id": "r-r18-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: {"id": "c-r18-1", "generation": 1, "runId": kw["run_id"]},
            )
            self.assertTrue(e_r18["ok"])
            for d_chk in desig_3_r18:
                self.assertIn(f"- nextCheck={d_chk}", cap_r18[0]["context"])
            self.assertIn("baseCommit=", cap_r18[0]["context"])
            self.assertIn(iso_518, cap_r18[0]["context"])
            self.assertIn(f"planRef={long_plan_230}", cap_r18[0]["context"])
            self.assertLessEqual(len(cap_r18[0]["context"]), reset_plan.COMPRESSED_CONTEXT_LIMIT)

            # SOL-5 Round 19 probe: 10 open checks + 3 designated nextCheck items (including smoke_cmd) + ~408-char isolation + ~170-char planRef
            plan_170 = str(Path(td) / ("plan170-" + ("r" * 98) + ".plan.json"))
            open_10_r19 = [*[f"open-item-{i:02d} -> exit 0" for i in range(1, 10)], smoke_cmd]
            desig_3_r19 = [open_10_r19[0], open_10_r19[1], smoke_cmd]
            s_row_r19 = {**s_row_ed, "remainingAcceptance": open_10_r19, "nextCheck": desig_3_r19}
            spec_r19 = reb.build_replacement_spec(w_n9_iso, s_row_r19, health7, tel, plan_ref=plan_170)
            cap_r19 = []
            e_r19, _ = reb._respawn_entry(
                dict(w_n9_iso), spec_r19, health7, apply=True, store_dir=store_iso,
                s_row=s_row_r19, manifest_isolation={"enabled": True},
                delegate_fn=lambda g, a, p, **kw: (cap_r19.append(kw) or {"ok": True, "run_id": "r-r19-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: {"id": "c-r19-1", "generation": 1, "runId": kw["run_id"]},
            )
            self.assertTrue(e_r19["ok"])
            for d_chk in desig_3_r19:
                self.assertIn(f"- nextCheck={d_chk}", cap_r19[0]["context"])
            self.assertIn("baseCommit=", cap_r19[0]["context"])
            self.assertIn(iso_408, cap_r19[0]["context"])
            self.assertIn(f"planRef={plan_170}", cap_r19[0]["context"])
            self.assertLessEqual(len(cap_r19[0]["context"]), reset_plan.COMPRESSED_CONTEXT_LIMIT)

            # SOL-5 Round 20 probe: 155-character runnable nextCheck (pushed past 160 chars by "nextCheck=" prefix) renders 100% verbatim unclipped
            cmd_155 = (
                "python -B -m unittest scripts/test_devin_fleet_rebalancer.py "
                "scripts/test_devin_context_reset_plan.py scripts/test_agy_fleet_mcp.py --verbose -> exit 0"
            )
            self.assertGreater(len("nextCheck=" + cmd_155), 160)
            open_10_r20 = [*[f"open-item-{i:02d} -> exit 0" for i in range(1, 10)], cmd_155]
            s_row_r20 = {**s_row_ed, "remainingAcceptance": open_10_r20, "nextCheck": cmd_155}
            spec_r20 = reb.build_replacement_spec(w_n9_iso, s_row_r20, health7, tel, plan_ref=plan_170)
            cap_r20 = []
            e_r20, _ = reb._respawn_entry(
                dict(w_n9_iso), spec_r20, health7, apply=True, store_dir=store_iso,
                s_row=s_row_r20, manifest_isolation={"enabled": True},
                delegate_fn=lambda g, a, p, **kw: (cap_r20.append(kw) or {"ok": True, "run_id": "r-r20-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: {"id": "c-r20-1", "generation": 1, "runId": kw["run_id"]},
            )
            self.assertTrue(e_r20["ok"])
            self.assertIn(f"- nextCheck={cmd_155}", cap_r20[0]["context"])
            self.assertIn("baseCommit=", cap_r20[0]["context"])
            self.assertIn(iso_408, cap_r20[0]["context"])
            self.assertLessEqual(len(cap_r20[0]["context"]), reset_plan.COMPRESSED_CONTEXT_LIMIT)

            # SOL-5 Round 21 probe: 17 open checks + 2 designated commands (91 & 95 chars) + ~518-char isolation + ~274-char planRef
            # Restores the shorter designated command 100% verbatim while keeping the 2nd designated row at compact width
            plan_274 = str(Path(td) / ("plan274-" + ("t" * 202) + ".plan.json"))
            cmd_91 = "python -B -m unittest scripts/test_devin_context_reset_plan.py --failfast -v -> exit 000000"
            cmd_95 = "python -B -m unittest scripts/test_devin_fleet_rebalancer.py --failfast --locals -> exit 000000"
            self.assertEqual(len(cmd_91), 91)
            self.assertEqual(len(cmd_95), 95)
            open_17_r21 = [*[f"open-item-{i:02d} -> exit 0" for i in range(1, 16)], cmd_91, cmd_95]
            s_row_r21 = {**s_row_ed, "remainingAcceptance": open_17_r21, "nextCheck": [cmd_91, cmd_95]}
            spec_r21 = reb.build_replacement_spec(w_r18, s_row_r21, health7, tel, plan_ref=plan_274)
            cap_r21 = []
            e_r21, _ = reb._respawn_entry(
                dict(w_r18), spec_r21, health7, apply=True, store_dir=store_iso,
                s_row=s_row_r21, manifest_isolation={"enabled": True},
                delegate_fn=lambda g, a, p, **kw: (cap_r21.append(kw) or {"ok": True, "run_id": "r-r21-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: {"id": "c-r21-1", "generation": 1, "runId": kw["run_id"]},
            )
            self.assertTrue(e_r21["ok"])
            ctx_r21 = cap_r21[0]["context"]
            self.assertIn(f"- nextCheck={cmd_91}", ctx_r21)
            self.assertEqual(ctx_r21.count("- nextCheck="), 2)
            self.assertIn(iso_518, ctx_r21)
            self.assertIn(f"planRef={plan_274}", ctx_r21)
            self.assertLessEqual(len(ctx_r21), reset_plan.COMPRESSED_CONTEXT_LIMIT)

            # SOL-5 Round 22 probes:
            # (22a) 8 open checks (>60 chars each) + ~480-char isolation + ~230-char planRef renders all 8 inline via width-48 reservation
            chk8_med = [f"python -B scripts/verify_target_suite_{i:02d}.py --strict-mode -> exit 0" for i in range(1, 9)]
            s_row_8m = {**s_row_ed, "remainingAcceptance": chk8_med, "nextCheck": None}
            spec_8m = reb.build_replacement_spec(w_r17, s_row_8m, health7, tel, plan_ref=long_plan_230)
            cap_8m = []
            e_8m, _ = reb._respawn_entry(
                dict(w_r17), spec_8m, health7, apply=True, store_dir=store_iso,
                s_row=s_row_8m, manifest_isolation={"enabled": True},
                delegate_fn=lambda g, a, p, **kw: (cap_8m.append(kw) or {"ok": True, "run_id": "r-8m-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: {"id": "c-8m-1", "generation": 1, "runId": kw["run_id"]},
            )
            self.assertTrue(e_8m["ok"])
            rem_8m = [ln for ln in cap_8m[0]["context"].split("REMAINING:\n", 1)[1].splitlines() if ln.startswith("- python -B ")]
            self.assertEqual(len(rem_8m), 8)
            self.assertEqual(len(set(rem_8m)), 8)
            self.assertLessEqual(len(cap_8m[0]["context"]), reset_plan.COMPRESSED_CONTEXT_LIMIT)

            # (22b) Tight ~1,190-char reference budget retains BOTH planRef and fullAcceptanceRef inline (never dispatches without planRef)
            plan_tight = str(Path(td) / ("plan-tight-" + ("p" * (1200 - len(iso_518) - 275)) + ".plan.json"))
            spec_pt = reb.build_replacement_spec(w_r18, {**s_row_ed, "remainingAcceptance": open_17_r18}, health7, tel, plan_ref=plan_tight)
            cap_pt = []
            e_pt, _ = reb._respawn_entry(
                dict(w_r18), spec_pt, health7, apply=True, store_dir=store_iso,
                s_row={**s_row_ed, "remainingAcceptance": open_17_r18}, manifest_isolation={"enabled": True},
                delegate_fn=lambda g, a, p, **kw: (cap_pt.append(kw) or {"ok": True, "run_id": "r-pt-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: {"id": "c-pt-1", "generation": 1, "runId": kw["run_id"]},
            )
            self.assertTrue(e_pt["ok"], repr(e_pt))
            self.assertIn(f"planRef={plan_tight}", cap_pt[0]["context"])
            self.assertIn(f"fullAcceptanceRef={spec_pt['fullAcceptanceRef']}", cap_pt[0]["context"])
            self.assertLessEqual(len(cap_pt[0]["context"]), reset_plan.COMPRESSED_CONTEXT_LIMIT)

            # SOL-5 Round 23 probes:
            # (23a) 8 long checks + 480-char isolation + 230-char planRef + extra hashes/artifacts yields _TRUNC_MARKER to fit all 8 checks inline
            wt_480 = Path(td) / ("iso480-" + ("h" * 89))
            wt_480.mkdir(parents=True, exist_ok=True)
            iso_480 = (
                f"Worktree isolation: worktreePath={wt_480} "
                f"canonicalRoot={reb.ROOT} writableRoot={wt_480} canonicalWrites=rejected"
            )
            chk8_long = [f"verify-long-check-item-{'x' * 90}-{i:02d} -> exit 0" for i in range(1, 9)]
            w_480 = {**w_iso, "context": iso_480, "allowed_paths": ["scripts/devin_fleet_rebalancer.py"], "released": False}
            claim_480, claim_rc = reb.coord.cmd_claim_edit(coord_iso, argparse.Namespace(
                worker=w_480["worker"], path=w_480["allowed_paths"], pid=None,
                ttl_sec=600, run_id=w_480["run_id"],
            ))
            self.assertEqual(claim_rc, 0)
            w_480["claim"] = claim_480["claim"]
            s_row_480 = {**s_row_ed, "remainingAcceptance": chk8_long, "nextCheck": None}
            spec_480 = reb.build_replacement_spec(w_480, s_row_480, health7, tel, plan_ref=long_plan_230)
            cap_480 = []
            e_480, _ = reb._respawn_entry(
                dict(w_480), spec_480, health7, apply=True, store_dir=store_iso,
                s_row=s_row_480, manifest_isolation={"enabled": True},
                delegate_fn=lambda g, a, p, **kw: (cap_480.append(kw) or {"ok": True, "run_id": "r-480-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: {"id": "c-480-1", "generation": 1, "runId": kw["run_id"]},
            )
            self.assertTrue(e_480["ok"])
            rem_480 = [ln for ln in cap_480[0]["context"].split("REMAINING:\n", 1)[1].splitlines() if ln.startswith("- verify-long-")]
            self.assertEqual(len(rem_480), 8)
            self.assertLessEqual(len(cap_480[0]["context"]), reset_plan.COMPRESSED_CONTEXT_LIMIT)

            # (23b) Text fallback never accepts substring planRef=<expected>.bak; canonicalizes exact full line - planRef=<expected>
            tampered_spec = dict(spec_r19)
            tampered_spec.pop("recoveryHandoff", None)
            tampered_spec["context"] = tampered_spec["context"].replace(f"- planRef={plan_170}", f"- planRef={plan_170}.bak")
            cap_tamp = []
            e_tamp, _ = reb._respawn_entry(
                dict(w_n9_iso), tampered_spec, health7, apply=True, store_dir=store_iso,
                s_row=s_row_r19, manifest_isolation={"enabled": True},
                delegate_fn=lambda g, a, p, **kw: (cap_tamp.append(kw) or {"ok": True, "run_id": "r-tamp-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: {"id": "c-tamp-1", "generation": 1, "runId": kw["run_id"]},
            )
            self.assertTrue(e_tamp["ok"])
            tamp_lines = set(cap_tamp[0]["context"].splitlines())
            self.assertIn(f"- planRef={plan_170}", tamp_lines)
            self.assertNotIn(f"- planRef={plan_170}.bak", tamp_lines)
            self.assertIn(f"- fullAcceptanceRef={tampered_spec['fullAcceptanceRef']}", tamp_lines)

            # SOL-5 Round 24 probes:
            # (24a) Indented "  - planRef=<expected>.bak" with recoveryHandoff removed is stripped completely
            indented_spec = dict(spec_r19)
            indented_spec.pop("recoveryHandoff", None)
            indented_spec.pop("contextSuffix", None)
            indented_spec["context"] = indented_spec["context"].replace(f"- planRef={plan_170}", f"  - planRef={plan_170}.bak")
            cap_ind = []
            e_ind, _ = reb._respawn_entry(
                dict(w_n9_iso), indented_spec, health7, apply=True, store_dir=store_iso,
                s_row=s_row_r19, manifest_isolation={"enabled": True},
                delegate_fn=lambda g, a, p, **kw: (cap_ind.append(kw) or {"ok": True, "run_id": "r-ind-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: {"id": "c-ind-1", "generation": 1, "runId": kw["run_id"]},
            )
            self.assertTrue(e_ind["ok"])
            self.assertNotIn(".bak", cap_ind[0]["context"])
            self.assertEqual([ln for ln in cap_ind[0]["context"].splitlines() if "planRef=" in ln], [f"- planRef={plan_170}"])

            # (24b) Removing recoveryHandoff from 17-check + 2 designated checks + 518-char isolation + 200-char planRef still succeeds <=1,200 chars
            plan_200 = str(Path(td) / ("plan200-" + ("q" * 128) + ".plan.json"))
            spec_no_rh = reb.build_replacement_spec(w_r18, s_row_r21, health7, tel, plan_ref=plan_200)
            spec_no_rh.pop("recoveryHandoff", None)
            spec_no_rh.pop("contextSuffix", None)
            cap_no_rh = []
            e_no_rh, _ = reb._respawn_entry(
                dict(w_r18), spec_no_rh, health7, apply=True, store_dir=store_iso,
                s_row=s_row_r21, manifest_isolation={"enabled": True},
                delegate_fn=lambda g, a, p, **kw: (cap_no_rh.append(kw) or {"ok": True, "run_id": "r-norh-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: {"id": "c-norh-1", "generation": 1, "runId": kw["run_id"]},
            )
            self.assertTrue(e_no_rh["ok"], repr(e_no_rh))
            self.assertEqual(cap_no_rh[0]["context"].count("- nextCheck="), 2)
            self.assertIn(iso_518, cap_no_rh[0]["context"])
            self.assertLessEqual(len(cap_no_rh[0]["context"]), reset_plan.COMPRESSED_CONTEXT_LIMIT)

            # SOL-5 Round 25 probe: two 213-char commands colliding on 6-hex sha256("nextCheck=...")[:6] never substitute fixture_B for fixture_A
            import hashlib as _hl
            seen_h6: dict[str, str] = {}
            coll_a = coll_b = ""
            for n_try in range(20000):
                cand = f"python -B scripts/fixture_{'A' if n_try % 2 == 0 else 'B'}.py --payload={'x' * 145} --seed={n_try:05d} -> exit 0"
                h6 = _hl.sha256(f"nextCheck={cand}".encode("utf-8")).hexdigest()[:6]
                if h6 in seen_h6 and ("fixture_A.py" in seen_h6[h6]) != ("fixture_A.py" in cand):
                    coll_a = seen_h6[h6] if "fixture_A.py" in seen_h6[h6] else cand
                    coll_b = cand if "fixture_B.py" in cand else seen_h6[h6]
                    break
                seen_h6.setdefault(h6, cand)
            self.assertTrue(coll_a and coll_b)
            open_17_coll = [*[f"open-c-{i:02d} -> exit 0" for i in range(1, 16)], coll_a, coll_b]
            s_row_coll = {**s_row_ed, "remainingAcceptance": open_17_coll, "nextCheck": coll_a}
            spec_coll = reb.build_replacement_spec(w_r18, s_row_coll, health7, tel, plan_ref=plan_274)
            spec_coll.pop("recoveryHandoff", None)
            spec_coll.pop("nextCheck", None)
            cap_coll = []
            e_coll, _ = reb._respawn_entry(
                dict(w_r18), spec_coll, health7, apply=True, store_dir=store_iso,
                s_row=s_row_coll, manifest_isolation={"enabled": True},
                delegate_fn=lambda g, a, p, **kw: (cap_coll.append(kw) or {"ok": True, "run_id": "r-coll-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: {"id": "c-coll-1", "generation": 1, "runId": kw["run_id"]},
            )
            self.assertTrue(e_coll["ok"])
            tail_a = coll_a[-18:]
            tail_b = coll_b[-18:]
            self.assertIn(tail_a, cap_coll[0]["context"])
            self.assertNotIn(tail_b, cap_coll[0]["context"])

            # SOL-5 Round 26 probe: multi-replacement chain (mock-replacement-1 -> mock-replacement-2 -> mock-replacement-3)
            # preserves designated nextCheck (16th item fixture_priority.py), failedApproaches, verifiedArtifacts, and sidecar fallback
            prio_cmd = "python -B scripts/fixture_priority.py --verify-multi-hop -> exit 0"
            open_16_hop = [*[f"hop-chk-{i:02d} -> exit 0" for i in range(1, 16)], prio_cmd]
            w_hop = {"worker": "w-hop", "run_id": "r-hop-0", "allowed_paths": ["scripts/devin_orch_router.py"], "access": "edit"}
            claim_hop, claim_rc = reb.coord.cmd_claim_edit(coord_iso, argparse.Namespace(
                worker=w_hop["worker"], path=w_hop["allowed_paths"], pid=None,
                ttl_sec=600, run_id=w_hop["run_id"],
            ))
            self.assertEqual(claim_rc, 0)
            w_hop["claim"] = claim_hop["claim"]
            s_row_hop0 = {
                **s_row_ed,
                "run_id": "r-hop-0",
                "remainingAcceptance": open_16_hop,
                "nextCheck": prio_cmd,
                "failedApproaches": ["avoid global singleton lock"],
                "verifiedArtifacts": [{"path": "docs/hop.md", "sha256": "abcdef0123456789"}],
            }
            spec_hop1 = reb.build_replacement_spec(
                w_hop, s_row_hop0, {**health7, "run_id": "r-hop-0"}, tel,
                plan_worker={"worker": "w-hop", "allowed_paths": ["scripts/devin_orch_router.py"], "access": "edit", "context": iso_518},
                plan_ref=plan_170,
            )
            cap_hop1 = []
            e_hop1, upd_hop1 = reb._respawn_entry(
                w_hop, spec_hop1, {**health7, "run_id": "r-hop-0"}, apply=True, store_dir=store_iso,
                s_row=s_row_hop0, manifest_isolation={"enabled": True}, max_replacements=3,
                delegate_fn=lambda g, a, p, **kw: (cap_hop1.append(kw) or {"ok": True, "run_id": "mock-replacement-1", "state": "PENDING"}),
                handoff_claim_fn=reb._handoff_claim,
            )
            self.assertTrue(e_hop1["ok"])
            self.assertEqual(w_hop.get("nextCheck"), prio_cmd)
            self.assertIn(f"- nextCheck={prio_cmd}", cap_hop1[0]["context"])
            ref_hop1 = Path(spec_hop1["fullAcceptanceRef"])
            self.assertEqual(json.loads(ref_hop1.read_text(encoding="utf-8"))["nextCheck"], prio_cmd)

            # Replacement 2: NO new acceptance report / status packet on mock-replacement-1
            s_row_hop1_bare = {
                "run_id": "mock-replacement-1",
                "state": "EXITED_UNVERIFIED",
                "terminal": True,
                "started": True,
                "devin_run_dir": str(run_dir_ed),
                "dispatchRunId": "rec-ed-0",
                "reason": "hot loop",
            }
            spec_hop2 = reb.build_replacement_spec(
                w_hop, s_row_hop1_bare, {**health7, "run_id": "mock-replacement-1"}, tel,
                plan_worker={"worker": "w-hop", "allowed_paths": ["scripts/devin_orch_router.py"], "access": "edit", "context": iso_518},
                plan_ref=plan_170,
            )
            self.assertEqual(spec_hop2.get("nextCheck"), prio_cmd)
            cap_hop2 = []
            e_hop2, _ = reb._respawn_entry(
                w_hop, spec_hop2, {**health7, "run_id": "mock-replacement-1"}, apply=True, store_dir=store_iso,
                s_row=s_row_hop1_bare, manifest_isolation={"enabled": True}, max_replacements=3,
                delegate_fn=lambda g, a, p, **kw: (cap_hop2.append(kw) or {"ok": True, "run_id": "mock-replacement-2", "state": "PENDING"}),
                handoff_claim_fn=reb._handoff_claim,
            )
            self.assertTrue(e_hop2["ok"])
            self.assertIn(f"- nextCheck={prio_cmd}", cap_hop2[0]["context"])
            self.assertEqual(spec_hop2.get("failedApproaches"), ["avoid global singleton lock"])
            self.assertEqual(spec_hop2.get("verifiedArtifacts"), ["docs/hop.md sha256=abcdef0123456789"])
            ref_hop2 = Path(spec_hop2["fullAcceptanceRef"])
            ref_hop2_doc = json.loads(ref_hop2.read_text(encoding="utf-8"))
            self.assertEqual(ref_hop2_doc["nextCheck"], prio_cmd)
            self.assertEqual(ref_hop2_doc["failedApproaches"], ["avoid global singleton lock"])
            self.assertEqual(ref_hop2_doc["verifiedArtifacts"], ["docs/hop.md sha256=abcdef0123456789"])

            # Sidecar-only worker recovery fallback (when caller passes minimal worker with only fullAcceptanceRef)
            w_sidecar_only = {
                "worker": "w-hop",
                "run_id": "mock-replacement-2",
                "allowed_paths": ["scripts/devin_orch_router.py"],
                "access": "edit",
                "fullAcceptanceRef": str(ref_hop2),
            }
            spec_sidecar = reb.build_replacement_spec(
                w_sidecar_only, {**s_row_hop1_bare, "run_id": "mock-replacement-2"},
                {**health7, "run_id": "mock-replacement-2"}, tel,
            )
            self.assertEqual(spec_sidecar.get("nextCheck"), prio_cmd)
            self.assertEqual(spec_sidecar["fullAcceptance"], open_16_hop)
            self.assertIn(f"- nextCheck={prio_cmd}", spec_sidecar["context"])

            # Replacement 3: prio_cmd + checks 2..15 become PASS -> prio_cmd cleared from nextCheck, omittedAcceptance, and disk manifest
            mf_hop = Path(td) / "hop-manifest.json"
            mf_hop.write_text(json.dumps({"workers": [dict(w_hop)]}), encoding="utf-8")
            s_row_hop2_done = {
                **s_row_hop1_bare,
                "run_id": "mock-replacement-2",
                "completedAcceptance": [prio_cmd, *[f"hop-chk-{i:02d} -> exit 0" for i in range(2, 16)]],
            }
            spec_hop3 = reb.build_replacement_spec(
                w_hop, s_row_hop2_done, {**health7, "run_id": "mock-replacement-2"}, tel,
                plan_worker={"worker": "w-hop", "allowed_paths": ["scripts/devin_orch_router.py"], "access": "edit", "context": iso_518},
                plan_ref=plan_170,
            )
            self.assertNotIn("nextCheck", spec_hop3)
            self.assertNotIn("omittedAcceptance", spec_hop3)
            e_hop3, upd_hop3 = reb._respawn_entry(
                w_hop, spec_hop3, {**health7, "run_id": "mock-replacement-2"}, apply=True, store_dir=store_iso,
                s_row=s_row_hop2_done, manifest_isolation={"enabled": True}, max_replacements=3,
                delegate_fn=lambda g, a, p, **kw: {"ok": True, "run_id": "mock-replacement-3", "state": "PENDING"},
                handoff_claim_fn=reb._handoff_claim,
            )
            self.assertTrue(e_hop3["ok"])
            self.assertNotIn("nextCheck", w_hop)
            self.assertNotIn("omittedAcceptance", w_hop)
            reb._merge_respawns_to_manifest(mf_hop, {}, {"w-hop": upd_hop3})
            disk_w_hop = json.loads(mf_hop.read_text(encoding="utf-8"))["workers"][0]
            self.assertNotIn("nextCheck", disk_w_hop)
            self.assertNotIn("omittedAcceptance", disk_w_hop)
            self.assertNotIn("fullAcceptanceRef", disk_w_hop)

            # SOL-5 Round 27 probes:
            # (27a) Foreign worker sidecar (worker-foreign) attached to worker-current is strictly rejected:
            # never imports foreign completedAcceptance over current PENDING check, foreign checks, or foreign nextCheck
            foreign_checks = [f"foreign check {i}" for i in range(1, 11)]
            spec_foreign = reb.build_replacement_spec(
                {
                    "worker": "worker-foreign",
                    "run_id": "r-for-0",
                    "completedAcceptance": ["shared fixture check"],
                    "remainingAcceptance": foreign_checks,
                    "nextCheck": "foreign check 10",
                    "allowed_paths": [],
                    "access": "read-only",
                },
                {**row7, "run_id": "r-for-0"},
                {**health7, "run_id": "r-for-0"},
                tel,
                plan_ref=plan_170,
            )
            e_for, _ = reb._respawn_entry(
                {"worker": "worker-foreign", "run_id": "r-for-0", "access": "read-only"},
                spec_foreign, {**health7, "run_id": "r-for-0"}, apply=True, store_dir=store_iso,
                delegate_fn=lambda g, a, p, **kw: {"ok": True, "run_id": "r-for-1", "state": "PENDING"},
                handoff_claim_fn=lambda *a, **kw: None,
            )
            self.assertTrue(e_for["ok"])
            foreign_ref = spec_foreign["fullAcceptanceRef"]
            cur_9_checks = [
                {"check": "shared fixture check", "result": "PENDING"},
                *[{"check": f"current check {i}", "result": "PENDING"} for i in range(2, 10)],
            ]
            w_cur = {
                "worker": "worker-current",
                "run_id": "r-cur-0",
                "acceptance": cur_9_checks,
                "fullAcceptanceRef": foreign_ref,
                "allowed_paths": [],
                "access": "read-only",
            }
            spec_cur = reb.build_replacement_spec(
                w_cur, {**row7, "run_id": "r-cur-0"}, {**health7, "run_id": "r-cur-0"}, tel, plan_ref=plan_170,
            )
            self.assertNotIn("completedAcceptance", spec_cur)
            self.assertIn("shared fixture check", spec_cur["acceptance"])
            self.assertNotIn("foreign check 1", spec_cur["fullAcceptance"])
            self.assertNotIn("nextCheck", spec_cur)
            cap_cur = []
            e_cur, _ = reb._respawn_entry(
                w_cur, spec_cur, {**health7, "run_id": "r-cur-0"}, apply=True, store_dir=store_iso,
                delegate_fn=lambda g, a, p, **kw: (cap_cur.append({"acceptance": a, **kw}) or {"ok": True, "run_id": "r-cur-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: None,
            )
            self.assertTrue(e_cur["ok"])
            self.assertIn("shared fixture check", cap_cur[0]["acceptance"])
            self.assertNotIn("foreign check", cap_cur[0]["context"])
            cur_ref_doc = json.loads(Path(spec_cur["fullAcceptanceRef"]).read_text(encoding="utf-8"))
            self.assertEqual(cur_ref_doc["worker"], "worker-current")
            self.assertEqual(cur_ref_doc["completedAcceptance"], [])
            self.assertIsNone(cur_ref_doc["nextCheck"])

            # (27b) Tampered digest12 spoof (editing worker="worker-current" inside a *-<12hex>.json file) & unlinked stale-run sidecar are rejected
            spoof_doc = {**json.loads(Path(foreign_ref).read_text(encoding="utf-8")), "worker": "worker-current"}
            spoof_named = Path(td) / Path(foreign_ref).name
            spoof_named.write_text(json.dumps(spoof_doc), encoding="utf-8")
            spec_spoof = reb.build_replacement_spec(
                {"worker": "worker-current", "run_id": "r-cur-0", "fullAcceptanceRef": str(spoof_named), "allowed_paths": []},
                {**row7, "run_id": "r-cur-0"}, {**health7, "run_id": "r-cur-0"}, tel,
            )
            self.assertNotIn("foreign check 1", spec_spoof["fullAcceptance"])
            self.assertNotIn("completedAcceptance", spec_spoof)

            stale_same_worker = Path(td) / "stale-custom.json"
            stale_same_worker.write_text(json.dumps({**spoof_doc, "replaces": "r-unrelated-old-99"}), encoding="utf-8")
            spec_stale_sw = reb.build_replacement_spec(
                {"worker": "worker-current", "run_id": "r-cur-0", "acceptance": cur_9_checks, "fullAcceptanceRef": str(stale_same_worker), "allowed_paths": []},
                {**row7, "run_id": "r-cur-0"}, {**health7, "run_id": "r-cur-0"}, tel,
            )
            self.assertNotIn("completedAcceptance", spec_stale_sw)
            self.assertIn("shared fixture check", spec_stale_sw["acceptance"])
            self.assertNotIn("foreign check 1", spec_stale_sw["fullAcceptance"])

            # SOL-5 Round 28 probes:
            # (28a) Legitimate same-worker replacement where worker.completedAcceptance + sidecar had check-01 PASS,
            # and live status explicitly reopens check-01 as PENDING or FAIL -> restored to direct list, fullAcceptance,
            # rendered context, and removed from new sidecar's completedAcceptance
            for reopen_state in ("PENDING", "FAIL"):
                ten_ro = [f"ro-chk-{i:02d} -> exit 0" for i in range(1, 11)]
                w_ro = {"worker": f"w-ro-{reopen_state.lower()}", "run_id": "r-ro-a0", "acceptance": ten_ro, "allowed_paths": [], "access": "read-only"}
                s_ro_a0 = {**row7, "run_id": "r-ro-a0", "acceptance": [{"check": ten_ro[0], "result": "PASS"}]}
                spec_ro_a1 = reb.build_replacement_spec(w_ro, s_ro_a0, {**health7, "run_id": "r-ro-a0"}, tel, plan_ref=plan_170)
                e_ro_a1, _ = reb._respawn_entry(
                    w_ro, spec_ro_a1, {**health7, "run_id": "r-ro-a0"}, apply=True, store_dir=store_iso, max_replacements=3,
                    delegate_fn=lambda g, a, p, **kw: {"ok": True, "run_id": "r-ro-a1", "state": "PENDING"},
                    handoff_claim_fn=lambda *a, **kw: None,
                )
                self.assertTrue(e_ro_a1["ok"])
                self.assertEqual(w_ro.get("completedAcceptance"), [ten_ro[0]])

                s_ro_a1_reopen = {**row7, "run_id": "r-ro-a1", "acceptance": [{"check": ten_ro[0], "result": reopen_state}]}
                spec_ro_a2 = reb.build_replacement_spec(w_ro, s_ro_a1_reopen, {**health7, "run_id": "r-ro-a1"}, tel, plan_ref=plan_170)
                self.assertNotIn("completedAcceptance", spec_ro_a2)
                self.assertEqual(spec_ro_a2["acceptance"][0], ten_ro[0])
                self.assertEqual(spec_ro_a2["fullAcceptance"], ten_ro)
                cap_ro_a2 = []
                e_ro_a2, _ = reb._respawn_entry(
                    w_ro, spec_ro_a2, {**health7, "run_id": "r-ro-a1"}, apply=True, store_dir=store_iso, max_replacements=3,
                    delegate_fn=lambda g, a, p, **kw: (cap_ro_a2.append({"acceptance": a, **kw}) or {"ok": True, "run_id": "r-ro-a2", "state": "PENDING"}),
                    handoff_claim_fn=lambda *a, **kw: None,
                )
                self.assertTrue(e_ro_a2["ok"])
                self.assertIn(ten_ro[0], cap_ro_a2[0]["acceptance"])
                self.assertIn(ten_ro[0], cap_ro_a2[0]["context"])
                self.assertNotIn("completedAcceptance", w_ro)
                ro_sidecar2 = json.loads(Path(spec_ro_a2["fullAcceptanceRef"]).read_text(encoding="utf-8"))
                self.assertEqual(ro_sidecar2["completedAcceptance"], [])
                self.assertEqual(ro_sidecar2["fullAcceptance"], ten_ro)

                # (28b) Sidecar-only control where older PASS is a structured item in sidecar fullAcceptance, reopened by live status
                sc_struct_path = Path(td) / f"sc-struct-{reopen_state.lower()}.json"
                sc_struct_path.write_text(json.dumps({
                    "worker": "w-sc-struct",
                    "replaces": "r-sc-0",
                    "planRef": plan_170,
                    "fullAcceptance": [
                        {"check": ten_ro[0], "result": "PASS"},
                        *[{"check": c, "result": "PENDING"} for c in ten_ro[1:]],
                    ],
                    "completedAcceptance": [],
                }), encoding="utf-8")
                spec_sc_ro = reb.build_replacement_spec(
                    {"worker": "w-sc-struct", "run_id": "r-sc-1", "fullAcceptanceRef": str(sc_struct_path), "allowed_paths": [], "access": "read-only"},
                    {**row7, "run_id": "r-sc-1", "acceptance": [{"check": ten_ro[0], "result": reopen_state}]},
                    {**health7, "run_id": "r-sc-1"},
                    tel,
                    plan_ref=plan_170,
                )
                self.assertNotIn("completedAcceptance", spec_sc_ro)
                self.assertEqual(spec_sc_ro["acceptance"][0], ten_ro[0])
                self.assertEqual(spec_sc_ro["fullAcceptance"], ten_ro)
                self.assertIn(ten_ro[0], spec_sc_ro["context"])

            # SOL-5 Round 29 probe: prior completion in plan_worker.completedAcceptance + ONLY live copy is
            # {"check": "...", "passed": False} in worker.completedAcceptance -> restored to delegate acceptance,
            # fullAcceptance, and context across both Replacement 1 and bare-status Replacement 2 (and cleared on PASS)
            reopen_only_cmd = "python -B scripts/reopened_from_plan_comp.py --check -> exit 0"
            pw_comp = {"worker": "w-comp-ro", "completedAcceptance": [reopen_only_cmd], "allowed_paths": [], "access": "read-only"}
            w_comp_ro = {
                "worker": "w-comp-ro",
                "run_id": "r-comp-0",
                "completedAcceptance": [{"check": reopen_only_cmd, "passed": False}],
                "allowed_paths": [],
                "access": "read-only",
            }
            spec_comp1 = reb.build_replacement_spec(
                w_comp_ro, {**row7, "run_id": "r-comp-0"}, {**health7, "run_id": "r-comp-0"},
                tel, plan_worker=pw_comp, plan_ref=plan_170,
            )
            self.assertEqual(spec_comp1["acceptance"], [reopen_only_cmd])
            self.assertEqual(spec_comp1["fullAcceptance"], [reopen_only_cmd])
            self.assertIn(reopen_only_cmd, spec_comp1["context"])
            self.assertNotIn("verify changed targets -> exit 0", spec_comp1["context"])
            cap_comp1 = []
            e_comp1, _ = reb._respawn_entry(
                w_comp_ro, spec_comp1, {**health7, "run_id": "r-comp-0"}, apply=True, store_dir=store_iso, max_replacements=3,
                delegate_fn=lambda g, a, p, **kw: (cap_comp1.append({"acceptance": a, **kw}) or {"ok": True, "run_id": "r-comp-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: None,
            )
            self.assertTrue(e_comp1["ok"])
            self.assertEqual(cap_comp1[0]["acceptance"], [reopen_only_cmd])
            self.assertIn(reopen_only_cmd, cap_comp1[0]["context"])

            # Replacement 2 with bare status and pw_comp still carrying completedAcceptance=[reopen_only_cmd]
            spec_comp2 = reb.build_replacement_spec(
                w_comp_ro, {**row7, "run_id": "r-comp-1"}, {**health7, "run_id": "r-comp-1"},
                tel, plan_worker=pw_comp, plan_ref=plan_170,
            )
            self.assertEqual(spec_comp2["acceptance"], [reopen_only_cmd])
            self.assertEqual(spec_comp2["fullAcceptance"], [reopen_only_cmd])
            self.assertIn(reopen_only_cmd, spec_comp2["context"])

            # Replacement 3 where live status marks reopen_only_cmd PASS again -> completedAcceptance restored & reopenedAcceptance cleared
            spec_comp3 = reb.build_replacement_spec(
                w_comp_ro,
                {**row7, "run_id": "r-comp-1", "acceptance": [{"check": reopen_only_cmd, "passed": True}]},
                {**health7, "run_id": "r-comp-1"},
                tel, plan_worker=pw_comp, plan_ref=plan_170,
            )
            self.assertEqual(spec_comp3["completedAcceptance"], [reopen_only_cmd])
            self.assertNotIn("reopenedAcceptance", spec_comp3)
            self.assertNotIn(reopen_only_cmd, spec_comp3["context"])

            # SOL-5 Round 30 probe: later PASS placed directly inside reopenedAcceptance / reopened_acceptance
            # (passed: True, result: "PASS", status: "PASS") clears reopen state on worker, sidecar, and disk manifest
            nine_extra = [f"r30-open-{i:02d} -> exit 0" for i in range(1, 10)]
            for rk_name, rk_item in (
                ("reopenedAcceptance", {"check": reopen_only_cmd, "passed": True}),
                ("reopenedAcceptance", {"check": reopen_only_cmd, "result": "PASS"}),
                ("reopened_acceptance", {"check": reopen_only_cmd, "status": "PASS"}),
            ):
                w_r30 = {
                    **dict(w_comp_ro),
                    "worker": "w-r30",
                    "run_id": "r-r30-1",
                    "replaceCount": 1,
                    "acceptance": [reopen_only_cmd, *nine_extra[:7]],
                    "fullAcceptance": [reopen_only_cmd, *nine_extra],
                    "omittedAcceptance": nine_extra[7:],
                    "reopenedAcceptance": [reopen_only_cmd],
                }
                mf_r30 = Path(td) / "r30-manifest.json"
                mf_r30.write_text(json.dumps({"workers": [dict(w_r30)]}), encoding="utf-8")
                s_row_r30 = {**row7, "run_id": "r-r30-1", rk_name: [rk_item]}
                spec_r30 = reb.build_replacement_spec(
                    w_r30, s_row_r30, {**health7, "run_id": "r-r30-1"}, tel, plan_worker=pw_comp, plan_ref=plan_170,
                )
                self.assertIn(reopen_only_cmd, spec_r30["completedAcceptance"])
                self.assertNotIn("reopenedAcceptance", spec_r30)
                self.assertNotIn(reopen_only_cmd, spec_r30["acceptance"])
                self.assertNotIn(reopen_only_cmd, spec_r30["fullAcceptance"])
                cap_r30 = []
                e_r30, upd_r30 = reb._respawn_entry(
                    w_r30, spec_r30, {**health7, "run_id": "r-r30-1"}, apply=True, store_dir=store_iso, max_replacements=3,
                    delegate_fn=lambda g, a, p, **kw: (cap_r30.append({"acceptance": a, **kw}) or {"ok": True, "run_id": "r-r30-2", "state": "PENDING"}),
                    handoff_claim_fn=lambda *a, **kw: None,
                )
                self.assertTrue(e_r30["ok"])
                self.assertNotIn(reopen_only_cmd, cap_r30[0]["acceptance"])
                self.assertNotIn(reopen_only_cmd, cap_r30[0]["context"])
                self.assertNotIn("reopenedAcceptance", w_r30)
                r30_sc = json.loads(Path(spec_r30["fullAcceptanceRef"]).read_text(encoding="utf-8"))
                self.assertIn(reopen_only_cmd, r30_sc["completedAcceptance"])
                self.assertNotIn("reopenedAcceptance", r30_sc)
                reb._merge_respawns_to_manifest(mf_r30, {}, {"w-r30": upd_r30})
                disk_r30 = json.loads(mf_r30.read_text(encoding="utf-8"))["workers"][0]
                self.assertNotIn("reopenedAcceptance", disk_r30)

            # SOL-5 Round 31 probes: structured check carrying `reason` alongside `check` attributes FAIL/PENDING and PASS
            # strictly to `check` (never dispatching `fixture timed out` or recording `fixture confirmed` as completed)
            cmd_r31 = "python -B scripts/fixture_r31_target.py --strict -> exit 0"
            for r31_res in ("FAIL", "PENDING"):
                spec_r31_reopen = reb.build_replacement_spec(
                    {"worker": "w-r31", "run_id": "r-31-0", "completedAcceptance": [cmd_r31], "acceptance": [cmd_r31], "allowed_paths": []},
                    {**row7, "run_id": "r-31-0", "acceptance": [{"check": cmd_r31, "result": r31_res, "reason": "fixture timed out"}]},
                    {**health7, "run_id": "r-31-0"},
                    tel,
                )
                self.assertNotIn("completedAcceptance", spec_r31_reopen)
                self.assertEqual(spec_r31_reopen["acceptance"], [cmd_r31])
                self.assertEqual(spec_r31_reopen["fullAcceptance"], [cmd_r31])
                self.assertNotIn("fixture timed out", spec_r31_reopen["context"])
                self.assertIn(cmd_r31, spec_r31_reopen["context"])

            spec_r31_pass = reb.build_replacement_spec(
                {"worker": "w-r31", "run_id": "r-31-1", "acceptance": [cmd_r31, "keep-open -> exit 0"], "allowed_paths": []},
                {**row7, "run_id": "r-31-1", "acceptance": [{"check": cmd_r31, "result": "PASS", "reason": "fixture confirmed"}]},
                {**health7, "run_id": "r-31-1"},
                tel,
            )
            self.assertEqual(spec_r31_pass["completedAcceptance"], [cmd_r31])
            self.assertEqual(spec_r31_pass["acceptance"], ["keep-open -> exit 0"])
            self.assertNotIn(cmd_r31, spec_r31_pass["context"])
            self.assertNotIn("fixture confirmed", spec_r31_pass["completedAcceptance"])

            # SOL-5 Round 32 probe: live completedAcceptance supplying {"check": cmd, "passed": True, "result": None}
            # or {"check": cmd, "passed": True, "status": ""} clears reopened check across delegate, sidecar, and manifest
            for ph_fields in ({"result": None}, {"status": ""}):
                w_r32 = {
                    **dict(w_comp_ro),
                    "worker": "w-r32",
                    "run_id": "r-32-1",
                    "replaceCount": 1,
                    "acceptance": [reopen_only_cmd, *nine_extra[:7]],
                    "fullAcceptance": [reopen_only_cmd, *nine_extra],
                    "omittedAcceptance": nine_extra[7:],
                    "reopenedAcceptance": [reopen_only_cmd],
                }
                mf_r32 = Path(td) / "r32-manifest.json"
                mf_r32.write_text(json.dumps({"workers": [dict(w_r32)]}), encoding="utf-8")
                s_row_r32 = {**row7, "run_id": "r-32-1", "completedAcceptance": [{"check": reopen_only_cmd, "passed": True, **ph_fields}]}
                spec_r32 = reb.build_replacement_spec(
                    w_r32, s_row_r32, {**health7, "run_id": "r-32-1"}, tel, plan_worker=pw_comp, plan_ref=plan_170,
                )
                self.assertIn(reopen_only_cmd, spec_r32["completedAcceptance"])
                self.assertNotIn("reopenedAcceptance", spec_r32)
                self.assertNotIn(reopen_only_cmd, spec_r32["acceptance"])
                cap_r32 = []
                e_r32, upd_r32 = reb._respawn_entry(
                    w_r32, spec_r32, {**health7, "run_id": "r-32-1"}, apply=True, store_dir=store_iso, max_replacements=3,
                    delegate_fn=lambda g, a, p, **kw: (cap_r32.append({"acceptance": a, **kw}) or {"ok": True, "run_id": "r-32-2", "state": "PENDING"}),
                    handoff_claim_fn=lambda *a, **kw: None,
                )
                self.assertTrue(e_r32["ok"])
                self.assertNotIn(reopen_only_cmd, cap_r32[0]["acceptance"])
                self.assertNotIn(reopen_only_cmd, cap_r32[0]["context"])
                r32_sc = json.loads(Path(spec_r32["fullAcceptanceRef"]).read_text(encoding="utf-8"))
                self.assertIn(reopen_only_cmd, r32_sc["completedAcceptance"])
                self.assertNotIn("reopenedAcceptance", r32_sc)
                reb._merge_respawns_to_manifest(mf_r32, {}, {"w-r32": upd_r32})
                disk_r32 = json.loads(mf_r32.read_text(encoding="utf-8"))["workers"][0]
                self.assertNotIn("reopenedAcceptance", disk_r32)
                self.assertIn(reopen_only_cmd, disk_r32["completedAcceptance"])

            # SOL-5 Round 33 probe: canonical copy wrapped at `\n    --mode` + single-space ` --mode` PASS receipt
            # excludes completed check from mocked delegate, and supplying both forms open deduplicates to one row
            wrap_cmd = "python -B scripts/fixture_wrap_r33.py\n    --mode strict -> exit 0"
            flat_cmd = "python -B scripts/fixture_wrap_r33.py --mode strict -> exit 0"
            spec_r33_done = reb.build_replacement_spec(
                {"worker": "w-r33", "run_id": "r-33-0", "acceptance": [wrap_cmd, "r33-open -> exit 0"], "allowed_paths": []},
                {**row7, "run_id": "r-33-0", "acceptance": [{"check": flat_cmd, "result": "PASS"}]},
                {**health7, "run_id": "r-33-0"},
                tel,
            )
            self.assertEqual(spec_r33_done["completedAcceptance"], [flat_cmd])
            self.assertEqual(spec_r33_done["acceptance"], ["r33-open -> exit 0"])
            self.assertNotIn("fixture_wrap_r33.py", spec_r33_done["context"])
            cap_r33 = []
            e_r33, _ = reb._respawn_entry(
                {"worker": "w-r33", "run_id": "r-33-0", "access": "read-only"},
                spec_r33_done, {**health7, "run_id": "r-33-0"}, apply=True, store_dir=store_iso,
                delegate_fn=lambda g, a, p, **kw: (cap_r33.append({"acceptance": a, **kw}) or {"ok": True, "run_id": "r-33-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: None,
            )
            self.assertTrue(e_r33["ok"])
            self.assertEqual(cap_r33[0]["acceptance"], ["r33-open -> exit 0"])

            spec_r33_both = reb.build_replacement_spec(
                {"worker": "w-r33-dup", "run_id": "r-33-d0", "acceptance": [wrap_cmd], "remaining": [flat_cmd], "allowed_paths": []},
                {**row7, "run_id": "r-33-d0"},
                {**health7, "run_id": "r-33-d0"},
                tel,
            )
            self.assertEqual(spec_r33_both["acceptance"], [flat_cmd])
            self.assertEqual(spec_r33_both["context"].count("fixture_wrap_r33.py"), 1)

            # SOL-5 Round 34 probe: internal double spaces inside quoted command literals (`'A  B'`) survive verbatim
            # in mocked dispatch and are never suppressed by a single-space (`'A B'`) PASS receipt
            cmd_2sp = "python -B -c \"assert 'A  B'.count(chr(32)) == 2\""
            cmd_1sp = "python -B -c \"assert 'A B'.count(chr(32)) == 2\""
            spec_r34 = reb.build_replacement_spec(
                {"worker": "w-r34", "run_id": "r-34-0", "acceptance": [cmd_2sp], "allowed_paths": []},
                {**row7, "run_id": "r-34-0", "acceptance": [{"check": cmd_1sp, "result": "PASS"}]},
                {**health7, "run_id": "r-34-0"},
                tel,
            )
            self.assertEqual(spec_r34["acceptance"], [cmd_2sp])
            self.assertIn(cmd_2sp, spec_r34["context"])
            cap_r34 = []
            e_r34, _ = reb._respawn_entry(
                {"worker": "w-r34", "run_id": "r-34-0", "access": "read-only"},
                spec_r34, {**health7, "run_id": "r-34-0"}, apply=True, store_dir=store_iso,
                delegate_fn=lambda g, a, p, **kw: (cap_r34.append({"acceptance": a, **kw}) or {"ok": True, "run_id": "r-34-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: None,
            )
            self.assertTrue(e_r34["ok"])
            self.assertEqual(cap_r34[0]["acceptance"], [cmd_2sp])
            self.assertIn(cmd_2sp, cap_r34[0]["context"])

            # SOL-5 Round 35 probe: literal newline inside quoted Python argument (`'''A\nB'''`) survives verbatim
            # in mocked dispatch (still exiting 0 when executed) and is never suppressed by space-form (`'''A B'''`) PASS
            import shlex as _shlex
            import subprocess as _sp
            cmd_q_nl = f"\"{sys.executable}\" -B -c \"assert chr(10) in '''A\nB'''\""
            cmd_q_sp = f"\"{sys.executable}\" -B -c \"assert chr(10) in '''A B'''\""
            self.assertEqual(_sp.run(_shlex.split(cmd_q_nl), check=False).returncode, 0)
            spec_r35 = reb.build_replacement_spec(
                {"worker": "w-r35", "run_id": "r-35-0", "acceptance": [cmd_q_nl], "allowed_paths": []},
                {**row7, "run_id": "r-35-0", "acceptance": [{"check": cmd_q_sp, "result": "PASS"}]},
                {**health7, "run_id": "r-35-0"},
                tel,
            )
            self.assertEqual(spec_r35["acceptance"], [cmd_q_nl])
            self.assertIn("'''A\nB'''", spec_r35["context"])
            cap_r35 = []
            e_r35, _ = reb._respawn_entry(
                {"worker": "w-r35", "run_id": "r-35-0", "access": "read-only"},
                spec_r35, {**health7, "run_id": "r-35-0"}, apply=True, store_dir=store_iso,
                delegate_fn=lambda g, a, p, **kw: (cap_r35.append({"acceptance": a, **kw}) or {"ok": True, "run_id": "r-35-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: None,
            )
            self.assertTrue(e_r35["ok"])
            self.assertEqual(cap_r35[0]["acceptance"], [cmd_q_nl])
            self.assertEqual(_sp.run(_shlex.split(cap_r35[0]["acceptance"][0]), check=False).returncode, 0)

            # SOL-5 Round 36 probe: native PowerShell backtick-escaped double quote (`"`) + literal newline,
            # PowerShell here-string `@"..."@`, doubled quotes, and trailing backslash survive verbatim in mocked dispatch
            # (exiting 0 in PowerShell) and are never suppressed by synthetic space-form PASS receipts
            ps_bt_nl = '$s = "`"A\nB`""; if ($s.Contains([char]10)) { exit 0 } else { exit 1 }'
            ps_bt_sp = '$s = "`"A B`""; if ($s.Contains([char]10)) { exit 0 } else { exit 1 }'
            ps_hs_nl = '$p = "C:\\temp\\"; $h = @"\nA\nB\n"@; if ($p.EndsWith("\\") -and $h.Contains([char]10)) { exit 0 } else { exit 1 }'
            self.assertEqual(_sp.run(["powershell", "-NoProfile", "-Command", ps_bt_nl], check=False).returncode, 0)
            self.assertEqual(_sp.run(["powershell", "-NoProfile", "-Command", ps_hs_nl], check=False).returncode, 0)
            spec_r36 = reb.build_replacement_spec(
                {"worker": "w-r36", "run_id": "r-36-0", "acceptance": [ps_bt_nl, ps_hs_nl], "allowed_paths": []},
                {**row7, "run_id": "r-36-0", "acceptance": [{"check": ps_bt_sp, "result": "PASS"}]},
                {**health7, "run_id": "r-36-0"},
                tel,
            )
            self.assertEqual(spec_r36["acceptance"], [ps_bt_nl, ps_hs_nl])
            cap_r36 = []
            e_r36, _ = reb._respawn_entry(
                {"worker": "w-r36", "run_id": "r-36-0", "access": "read-only"},
                spec_r36, {**health7, "run_id": "r-36-0"}, apply=True, store_dir=store_iso,
                delegate_fn=lambda g, a, p, **kw: (cap_r36.append({"acceptance": a, **kw}) or {"ok": True, "run_id": "r-36-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: None,
            )
            self.assertTrue(e_r36["ok"])
            self.assertEqual(cap_r36[0]["acceptance"], [ps_bt_nl, ps_hs_nl])
            for dispatched_ps in cap_r36[0]["acceptance"]:
                self.assertEqual(_sp.run(["powershell", "-NoProfile", "-Command", dispatched_ps], check=False).returncode, 0)

            # SOL-5 Round 37 probes:
            # (37a) Here-string followed by `if` on the next line preserves the mandatory newline after `"@` (exits 0)
            # (37b) Ordinary assignment followed by `if` on the next line preserves statement newline (exits 0)
            ps_hs_stmt = '$h = @"\nA\nB\n"@\nif ($h.Contains([char]10)) { exit 0 } else { exit 1 }'
            ps_as_stmt = '$x = 1\nif ($x -eq 1) { exit 0 } else { exit 1 }'
            self.assertEqual(_sp.run(["powershell", "-NoProfile", "-Command", ps_hs_stmt], check=False).returncode, 0)
            self.assertEqual(_sp.run(["powershell", "-NoProfile", "-Command", ps_as_stmt], check=False).returncode, 0)
            spec_r37 = reb.build_replacement_spec(
                {"worker": "w-r37", "run_id": "r-37-0", "acceptance": [ps_hs_stmt, ps_as_stmt], "allowed_paths": []},
                {
                    **row7,
                    "run_id": "r-37-0",
                    "acceptance": [
                        {"check": '$h = @"\nA\nB\n"@ if ($h.Contains([char]10)) { exit 0 } else { exit 1 }', "result": "PASS"},
                        {"check": '$x = 1 if ($x -eq 1) { exit 0 } else { exit 1 }', "result": "PASS"},
                    ],
                },
                {**health7, "run_id": "r-37-0"},
                tel,
            )
            self.assertEqual(spec_r37["acceptance"], [ps_hs_stmt, ps_as_stmt])
            cap_r37 = []
            e_r37, _ = reb._respawn_entry(
                {"worker": "w-r37", "run_id": "r-37-0", "access": "read-only"},
                spec_r37, {**health7, "run_id": "r-37-0"}, apply=True, store_dir=store_iso,
                delegate_fn=lambda g, a, p, **kw: (cap_r37.append({"acceptance": a, **kw}) or {"ok": True, "run_id": "r-37-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: None,
            )
            self.assertTrue(e_r37["ok"])
            self.assertEqual(cap_r37[0]["acceptance"], [ps_hs_stmt, ps_as_stmt])
            for dispatched_r37 in cap_r37[0]["acceptance"]:
                self.assertEqual(_sp.run(["powershell", "-NoProfile", "-Command", dispatched_r37], check=False).returncode, 0)

            # SOL-5 Round 38 probes:
            # (38a) PowerShell backtick continuation followed by a blank line preserves statement boundary (exits 0)
            # (38b) Python indented standalone `-x` is never merged into `x = 2 -x` (exits 0)
            ps_bt_blank = "$x = 1 `\n\nif ($x -eq 1) { exit 0 } else { exit 1 }"
            py_ind_neg = "if True:\n    x = 2\n    -x"
            self.assertEqual(_sp.run(["powershell", "-NoProfile", "-Command", ps_bt_blank], check=False).returncode, 0)
            self.assertEqual(_sp.run([sys.executable, "-B", "-c", py_ind_neg], check=False).returncode, 0)
            spec_r38 = reb.build_replacement_spec(
                {"worker": "w-r38", "run_id": "r-38-0", "acceptance": [ps_bt_blank, py_ind_neg], "allowed_paths": []},
                {
                    **row7,
                    "run_id": "r-38-0",
                    "acceptance": [
                        {"check": "$x = 1 if ($x -eq 1) { exit 0 } else { exit 1 }", "result": "PASS"},
                        {"check": "if True:\n    x = 2 -x", "result": "PASS"},
                    ],
                },
                {**health7, "run_id": "r-38-0"},
                tel,
            )
            self.assertEqual(spec_r38["acceptance"], [ps_bt_blank, py_ind_neg])
            cap_r38 = []
            e_r38, _ = reb._respawn_entry(
                {"worker": "w-r38", "run_id": "r-38-0", "access": "read-only"},
                spec_r38, {**health7, "run_id": "r-38-0"}, apply=True, store_dir=store_iso,
                delegate_fn=lambda g, a, p, **kw: (cap_r38.append({"acceptance": a, **kw}) or {"ok": True, "run_id": "r-38-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: None,
            )
            self.assertTrue(e_r38["ok"])
            self.assertEqual(cap_r38[0]["acceptance"], [ps_bt_blank, py_ind_neg])
            self.assertEqual(_sp.run(["powershell", "-NoProfile", "-Command", cap_r38[0]["acceptance"][0]], check=False).returncode, 0)
            self.assertEqual(_sp.run([sys.executable, "-B", "-c", cap_r38[0]["acceptance"][1]], check=False).returncode, 0)

            # SOL-5 Round 39 probes:
            # (39a) POSIX mid-word `A\\\nB` (`<AB>`) is never suppressed by `A B` (`<A><B>`) PASS receipt
            # (39b) Supplying both `test A\\\nB = AB` (exit 0) and `test A B = AB` (exit 2) keeps both distinct
            sh_ab_cont = "printf '<%s>' A\\\nB"
            sh_ab_spc = "printf '<%s>' A B"
            spec_r39a = reb.build_replacement_spec(
                {"worker": "w-r39", "run_id": "r-39-0", "acceptance": [sh_ab_cont], "allowed_paths": []},
                {**row7, "run_id": "r-39-0", "acceptance": [{"check": sh_ab_spc, "result": "PASS"}]},
                {**health7, "run_id": "r-39-0"},
                tel,
            )
            self.assertEqual(spec_r39a["acceptance"], [sh_ab_cont])

            test_ab_cont = "test A\\\nB = AB"
            test_ab_spc = "test A B = AB"
            spec_r39b = reb.build_replacement_spec(
                {"worker": "w-r39b", "run_id": "r-39-1", "acceptance": [test_ab_cont, test_ab_spc], "allowed_paths": []},
                {**row7, "run_id": "r-39-1"},
                {**health7, "run_id": "r-39-1"},
                tel,
            )
            self.assertEqual(spec_r39b["acceptance"], [test_ab_cont, test_ab_spc])
            git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
            if git_bash.is_file():
                self.assertEqual(_sp.run([str(git_bash), "-c", spec_r39b["acceptance"][0]], check=False).returncode, 0)
                self.assertEqual(_sp.run([str(git_bash), "-c", spec_r39b["acceptance"][1]], check=False).returncode, 2)

            # SOL-5 Round 40 probes:
            # (40a) Bash escaped space before continuation + indentation (`<A ><B>`) vs single-line `A\ B` (`<A B>`)
            # (40b) PowerShell `Write-Output A`\nB` (2 lines) vs `Write-Output AB` (1 line)
            sh_r40_cont = "printf '<%s>' A\\ \\\n    B"
            sh_r40_flat = "printf '<%s>' A\\ B"
            ps_r40_cont = "Write-Output A`\nB"
            ps_r40_flat = "Write-Output AB"
            spec_r40_pass = reb.build_replacement_spec(
                {"worker": "w-r40a", "run_id": "r-40-0", "acceptance": [sh_r40_cont, ps_r40_cont], "allowed_paths": []},
                {
                    **row7,
                    "run_id": "r-40-0",
                    "acceptance": [
                        {"check": sh_r40_flat, "result": "PASS"},
                        {"check": ps_r40_flat, "result": "PASS"},
                    ],
                },
                {**health7, "run_id": "r-40-0"},
                tel,
            )
            self.assertEqual(spec_r40_pass["acceptance"], [sh_r40_cont, ps_r40_cont])
            spec_r40_both = reb.build_replacement_spec(
                {"worker": "w-r40b", "run_id": "r-40-1", "acceptance": [sh_r40_cont, sh_r40_flat, ps_r40_cont, ps_r40_flat], "allowed_paths": []},
                {**row7, "run_id": "r-40-1"},
                {**health7, "run_id": "r-40-1"},
                tel,
            )
            self.assertEqual(spec_r40_both["acceptance"], [sh_r40_cont, sh_r40_flat, ps_r40_cont, ps_r40_flat])
            ps_out_cont = _sp.run(["powershell", "-NoProfile", "-Command", ps_r40_cont], capture_output=True, text=True, check=False).stdout.splitlines()
            ps_out_flat = _sp.run(["powershell", "-NoProfile", "-Command", ps_r40_flat], capture_output=True, text=True, check=False).stdout.splitlines()
            self.assertEqual(ps_out_cont, ["A", "B"])
            self.assertEqual(ps_out_flat, ["AB"])
            if git_bash.is_file():
                b_out_cont = _sp.run([str(git_bash), "-c", sh_r40_cont], capture_output=True, text=True, check=False).stdout
                b_out_flat = _sp.run([str(git_bash), "-c", sh_r40_flat], capture_output=True, text=True, check=False).stdout
                self.assertEqual(b_out_cont, "<A ><B>")
                self.assertEqual(b_out_flat, "<A B>")

            # SOL-5 Round 41 probes:
            # (41a) Explicit `command` field with `type -t type\ntype -t pwd` reaches delegate verbatim (exiting 0)
            # (41b) `pwd -P\npwd -L` (2 lines) is never suppressed by `pwd -P pwd -L` (1 line) PASS receipt
            # (41c) Flagless 2-line Bash builtin `umask\numask` (exit 0) is never suppressed by `umask umask` (exit 1)
            r41_type = "type -t type\ntype -t pwd"
            r41_pwd = "pwd -P\npwd -L"
            r41_umask = "umask\numask"
            spec_r41 = reb.build_replacement_spec(
                {
                    "worker": "w-r41",
                    "run_id": "r-41-0",
                    "acceptance": [{"command": r41_type, "result": "PENDING"}, r41_pwd, r41_umask],
                    "allowed_paths": [],
                },
                {
                    **row7,
                    "run_id": "r-41-0",
                    "acceptance": [
                        {"check": "type -t type type -t pwd", "result": "PASS"},
                        {"check": "pwd -P pwd -L", "result": "PASS"},
                        {"check": "umask umask", "result": "PASS"},
                    ],
                },
                {**health7, "run_id": "r-41-0"},
                tel,
            )
            self.assertEqual(spec_r41["acceptance"], [r41_type, r41_pwd, r41_umask])
            cap_r41 = []
            e_r41, _ = reb._respawn_entry(
                {"worker": "w-r41", "run_id": "r-41-0", "access": "read-only"},
                spec_r41, {**health7, "run_id": "r-41-0"}, apply=True, store_dir=store_iso,
                delegate_fn=lambda g, a, p, **kw: (cap_r41.append({"acceptance": a, **kw}) or {"ok": True, "run_id": "r-41-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: None,
            )
            self.assertTrue(e_r41["ok"])
            self.assertEqual(cap_r41[0]["acceptance"], [r41_type, r41_pwd, r41_umask])
            if git_bash.is_file():
                self.assertEqual(_sp.run([str(git_bash), "-c", cap_r41[0]["acceptance"][0]], check=False).returncode, 0)
                self.assertEqual(len(_sp.run([str(git_bash), "-c", cap_r41[0]["acceptance"][1]], capture_output=True, text=True, check=False).stdout.splitlines()), 2)
                self.assertEqual(_sp.run([str(git_bash), "-c", cap_r41[0]["acceptance"][2]], check=False).returncode, 0)

            # SOL-5 Round 42 probes: explicit `command` identity survives extraction into recovery assembly,
            # outgoing acceptance deduplication, PASS filtering, and compressedContext rendering (including unknown shell-local functions)
            for fn_2ln, fn_1ln in (
                ("localfn A\nlocalfn B", "localfn A localfn B"),
                ("alphafn A\nbetafn B", "alphafn A betafn B"),
            ):
                # (42a) Only two-line command supplied -> rendered verbatim (not joined) in context
                spec_r42a = reb.build_replacement_spec(
                    {"worker": "w-r42a", "run_id": "r-42-0", "acceptance": [{"command": fn_2ln, "result": "PENDING"}], "allowed_paths": []},
                    {**row7, "run_id": "r-42-0"},
                    {**health7, "run_id": "r-42-0"},
                    tel,
                )
                self.assertEqual(spec_r42a["acceptance"], [fn_2ln])
                self.assertIn(fn_2ln, spec_r42a["context"])
                self.assertNotIn(fn_1ln, spec_r42a["context"])

                # (42b) Both two-line command and joined form supplied -> both survive in outgoing acceptance and context
                spec_r42b = reb.build_replacement_spec(
                    {"worker": "w-r42b", "run_id": "r-42-1", "acceptance": [{"command": fn_2ln, "result": "PENDING"}, fn_1ln], "allowed_paths": []},
                    {**row7, "run_id": "r-42-1"},
                    {**health7, "run_id": "r-42-1"},
                    tel,
                )
                self.assertEqual(spec_r42b["acceptance"], [fn_2ln, fn_1ln])
                self.assertIn(fn_2ln, spec_r42b["context"])
                self.assertIn(fn_1ln, spec_r42b["context"])

                # (42c) Joined form has PASS receipt -> two-line command stays in acceptance AND rendered context
                spec_r42c = reb.build_replacement_spec(
                    {"worker": "w-r42c", "run_id": "r-42-2", "acceptance": [{"command": fn_2ln, "result": "PENDING"}], "allowed_paths": []},
                    {**row7, "run_id": "r-42-2", "acceptance": [{"check": fn_1ln, "result": "PASS"}]},
                    {**health7, "run_id": "r-42-2"},
                    tel,
                )
                self.assertEqual(spec_r42c["acceptance"], [fn_2ln])
                self.assertIn(fn_2ln, spec_r42c["context"])

                # SOL-5 Round 43 probe: JSON round-trip of worker (with `commandChecks` intact, plus overflow sidecar)
                # retains prior two-line `command` completion when distinct joined form arrives as PENDING on next recovery
                extra_pad8 = [f"r43-pad-{i:02d} -> exit 0" for i in range(1, 9)]
                w_r43 = {
                    "worker": "w-r43",
                    "run_id": "r-43-0",
                    "acceptance": [{"command": fn_2ln, "result": "PASS"}, *extra_pad8],
                    "allowed_paths": [],
                    "access": "read-only",
                }
                spec_r43_1 = reb.build_replacement_spec(
                    w_r43, {**row7, "run_id": "r-43-0"}, {**health7, "run_id": "r-43-0"}, tel, plan_ref=plan_170,
                )
                e_r43_1, _ = reb._respawn_entry(
                    w_r43, spec_r43_1, {**health7, "run_id": "r-43-0"}, apply=True, store_dir=store_iso, max_replacements=3,
                    delegate_fn=lambda g, a, p, **kw: {"ok": True, "run_id": "r-43-1", "state": "PENDING"},
                    handoff_claim_fn=lambda *a, **kw: None,
                )
                self.assertTrue(e_r43_1["ok"])
                w_r43_reloaded = json.loads(json.dumps(w_r43))
                self.assertIn(fn_2ln, w_r43_reloaded.get("commandChecks", []))
                s_row_r43_2 = {**row7, "run_id": "r-43-1", "acceptance": [{"check": fn_1ln, "result": "PENDING"}]}
                spec_r43_2 = reb.build_replacement_spec(
                    w_r43_reloaded, s_row_r43_2, {**health7, "run_id": "r-43-1"}, tel, plan_ref=plan_170,
                )
                self.assertIn(fn_2ln, spec_r43_2["completedAcceptance"])
                self.assertNotIn(fn_2ln, spec_r43_2["acceptance"])
                self.assertNotIn(fn_2ln, spec_r43_2["fullAcceptance"])
                cap_r43_2 = []
                e_r43_2, _ = reb._respawn_entry(
                    w_r43_reloaded, spec_r43_2, {**health7, "run_id": "r-43-1"}, apply=True, store_dir=store_iso, max_replacements=3,
                    delegate_fn=lambda g, a, p, **kw: (cap_r43_2.append({"acceptance": a, **kw}) or {"ok": True, "run_id": "r-43-2", "state": "PENDING"}),
                    handoff_claim_fn=lambda *a, **kw: None,
                )
                self.assertTrue(e_r43_2["ok"])
                self.assertNotIn(fn_2ln, cap_r43_2[0]["acceptance"])
                self.assertIn(fn_1ln, cap_r43_2[0]["context"])
                self.assertNotIn(fn_2ln, cap_r43_2[0]["context"])

            # SOL-5 Round 44 probe: 10 open checks where check #1 is a PowerShell here-string containing literal
            # `- planRef=fixture.txt` and `- fullAcceptanceRef=fixture.txt` dispatches cleanly (never mistaken for BASE refs)
            ps_ref_hs = (
                '$doc = @"\n'
                '- planRef=fixture.txt\n'
                '- fullAcceptanceRef=fixture.txt\n'
                '"@\n'
                'if ($doc.Contains("planRef=fixture.txt") -and $doc.Contains("fullAcceptanceRef=fixture.txt")) { exit 0 } else { exit 1 }'
            )
            self.assertEqual(_sp.run(["powershell", "-NoProfile", "-Command", ps_ref_hs], check=False).returncode, 0)
            ten_r44 = [ps_ref_hs, *[f"r44-open-{i:02d} -> exit 0" for i in range(2, 11)]]
            for strip_rh in (False, True):
                spec_r44 = reb.build_replacement_spec(
                    {"worker": "w-r44", "run_id": "r-44-0", "acceptance": ten_r44, "allowed_paths": [], "access": "read-only"},
                    {**row7, "run_id": "r-44-0"},
                    {**health7, "run_id": "r-44-0"},
                    tel,
                    plan_ref=plan_170,
                )
                if strip_rh:
                    spec_r44.pop("recoveryHandoff", None)
                cap_r44 = []
                e_r44, _ = reb._respawn_entry(
                    {"worker": "w-r44", "run_id": "r-44-0", "access": "read-only"},
                    spec_r44, {**health7, "run_id": "r-44-0"}, apply=True, store_dir=store_iso,
                    delegate_fn=lambda g, a, p, **kw: (cap_r44.append({"acceptance": a, **kw}) or {"ok": True, "run_id": "r-44-1", "state": "PENDING"}),
                    handoff_claim_fn=lambda *a, **kw: None,
                )
                self.assertTrue(e_r44["ok"], repr(e_r44))
                self.assertEqual(cap_r44[0]["acceptance"][0], ps_ref_hs)
                self.assertEqual(_sp.run(["powershell", "-NoProfile", "-Command", cap_r44[0]["acceptance"][0]], check=False).returncode, 0)

            # SOL-5 Round 45 probe: Bash here-document containing literal `BASE:` followed by `- planRef=fixture.txt`
            # and `- fullAcceptanceRef=fixture.txt` dispatches cleanly at 10 open checks in both handoff modes
            sh_base_hd = (
                "cat <<'EOF' | grep -Fx -- '- planRef=fixture.txt' >/dev/null\n"
                "BASE:\n"
                "- planRef=fixture.txt\n"
                "- fullAcceptanceRef=fixture.txt\n"
                "EOF"
            )
            if git_bash.is_file():
                self.assertEqual(_sp.run([str(git_bash), "-c", sh_base_hd], check=False).returncode, 0)
            ten_r45 = [sh_base_hd, *[f"r45-open-{i:02d} -> exit 0" for i in range(2, 11)]]
            for strip_rh45 in (False, True):
                spec_r45 = reb.build_replacement_spec(
                    {"worker": "w-r45", "run_id": "r-45-0", "acceptance": ten_r45, "nextCheck": sh_base_hd, "allowed_paths": [], "access": "read-only"},
                    {**row7, "run_id": "r-45-0"},
                    {**health7, "run_id": "r-45-0"},
                    tel,
                    plan_ref=plan_170,
                )
                if strip_rh45:
                    spec_r45.pop("recoveryHandoff", None)
                cap_r45 = []
                e_r45, _ = reb._respawn_entry(
                    {"worker": "w-r45", "run_id": "r-45-0", "access": "read-only"},
                    spec_r45, {**health7, "run_id": "r-45-0"}, apply=True, store_dir=store_iso,
                    delegate_fn=lambda g, a, p, **kw: (cap_r45.append({"acceptance": a, **kw}) or {"ok": True, "run_id": "r-45-1", "state": "PENDING"}),
                    handoff_claim_fn=lambda *a, **kw: None,
                )
                self.assertTrue(e_r45["ok"], repr(e_r45))
                self.assertEqual(cap_r45[0]["acceptance"][0], sh_base_hd)
                if git_bash.is_file():
                    self.assertEqual(_sp.run([str(git_bash), "-c", cap_r45[0]["acceptance"][0]], check=False).returncode, 0)

            # SOL-5 Round 46 probes:
            # (46a) Ordinary apostrophe in goal text (`Verify user's fixture`) + `printf '%s\n' fixture` across 10 checks
            # dispatches cleanly in both handoff modes (never merging GOAL + BASE + command)
            # (46b) Apostrophes/unmatched quotes in cause, failedApproaches, prose checks (`Verify owner's fixture`, `test users' fixture`)
            printf_fix = "printf '%s\\n' fixture"
            if git_bash.is_file():
                self.assertEqual(_sp.run([str(git_bash), "-c", printf_fix], check=False).returncode, 0)
            ten_r46 = [
                "Verify owner's fixture -> exit 0",
                "test users' fixture -> exit 0",
                printf_fix,
                *[f"r46-open-{i:02d} -> exit 0" for i in range(4, 11)],
            ]
            for strip_rh46 in (False, True):
                spec_r46 = reb.build_replacement_spec(
                    {
                        "worker": "w-r46",
                        "run_id": "r-46-0",
                        "goal": "Verify user's fixture",
                        "cause": "User's session hit context limit",
                        "failedApproaches": ["Didn't pass smoke check on user's branch"],
                        "acceptance": ten_r46,
                        "nextCheck": "Verify owner's fixture -> exit 0",
                        "allowed_paths": [],
                        "access": "read-only",
                    },
                    {**row7, "run_id": "r-46-0"},
                    {**health7, "run_id": "r-46-0"},
                    tel,
                    plan_ref=plan_170,
                )
                if strip_rh46:
                    spec_r46.pop("recoveryHandoff", None)
                cap_r46 = []
                e_r46, _ = reb._respawn_entry(
                    {"worker": "w-r46", "run_id": "r-46-0", "access": "read-only"},
                    spec_r46, {**health7, "run_id": "r-46-0"}, apply=True, store_dir=store_iso,
                    delegate_fn=lambda g, a, p, **kw: (cap_r46.append({"acceptance": a, **kw}) or {"ok": True, "run_id": "r-46-1", "state": "PENDING"}),
                    handoff_claim_fn=lambda *a, **kw: None,
                )
                self.assertTrue(e_r46["ok"], repr(e_r46))
                self.assertEqual(cap_r46[0]["acceptance"][2], printf_fix)
                self.assertIn("GOAL: Verify user's fixture", cap_r46[0]["context"])
                if git_bash.is_file():
                    self.assertEqual(_sp.run([str(git_bash), "-c", cap_r46[0]["acceptance"][2]], check=False).returncode, 0)

            # SOL-5 Round 47 probe: multiple Bash here-documents (`<<'FIRST' <<'SECOND'`) printing literal `ACCEPTANCE:`
            # and `- nextCheck=compare archived tooltip -> exit 0` never promote check-body data into `nextCheck`
            # when `recoveryHandoff` is stripped (both modes produce one literal copy and `nextCheck: None` in sidecar)
            two_hd_cmd = (
                "{ cat <<'FIRST'; cat <<'SECOND'; } | grep -Fx -- '- nextCheck=compare archived tooltip -> exit 0' >/dev/null\n"
                "first body\n"
                "FIRST\n"
                "ACCEPTANCE:\n"
                "- nextCheck=compare archived tooltip -> exit 0\n"
                "SECOND"
            )
            if git_bash.is_file():
                self.assertEqual(_sp.run([str(git_bash), "-c", two_hd_cmd], check=False).returncode, 0)
            ten_r47 = [two_hd_cmd, *[f"r47-open-{i:02d} -> exit 0" for i in range(2, 11)]]
            ctxs_r47 = []
            for strip_rh47 in (False, True):
                spec_r47 = reb.build_replacement_spec(
                    {"worker": "w-r47", "run_id": "r-47-0", "acceptance": ten_r47, "allowed_paths": [], "access": "read-only"},
                    {**row7, "run_id": "r-47-0"},
                    {**health7, "run_id": "r-47-0"},
                    tel,
                    plan_ref=plan_170,
                )
                if strip_rh47:
                    spec_r47.pop("recoveryHandoff", None)
                cap_r47 = []
                e_r47, _ = reb._respawn_entry(
                    {"worker": "w-r47", "run_id": "r-47-0", "access": "read-only"},
                    spec_r47, {**health7, "run_id": "r-47-0"}, apply=True, store_dir=store_iso,
                    delegate_fn=lambda g, a, p, **kw: (cap_r47.append({"acceptance": a, **kw}) or {"ok": True, "run_id": "r-47-1", "state": "PENDING"}),
                    handoff_claim_fn=lambda *a, **kw: None,
                )
                self.assertTrue(e_r47["ok"], repr(e_r47))
                self.assertEqual(cap_r47[0]["acceptance"][0], two_hd_cmd)
                self.assertEqual(cap_r47[0]["context"].count("compare archived tooltip -> exit 0"), 2)  # once in grep arg, once in SECOND body
                sc_r47 = json.loads(Path(spec_r47["fullAcceptanceRef"]).read_text(encoding="utf-8"))
                self.assertIsNone(sc_r47["nextCheck"])
                ctxs_r47.append(cap_r47[0]["context"])
                if git_bash.is_file():
                    self.assertEqual(_sp.run([str(git_bash), "-c", cap_r47[0]["acceptance"][0]], check=False).returncode, 0)
            self.assertEqual(ctxs_r47[0], ctxs_r47[1])

            # SOL-5 Round 48 probe: mixed-quoted Bash delimiter (`<<'EN'D`) printing literal `- nextCheck=check fixture 02 -> exit 0`
            # (matching an actual open check!) keeps sidecar `nextCheck=None` and byte-identical context across both handoff modes
            mixed_hd_cmd = (
                "cat <<'EN'D | grep -Fx -- '- nextCheck=check fixture 02 -> exit 0' >/dev/null\n"
                "- nextCheck=check fixture 02 -> exit 0\n"
                "END"
            )
            if git_bash.is_file():
                self.assertEqual(_sp.run([str(git_bash), "-c", mixed_hd_cmd], check=False).returncode, 0)
            ten_r48 = [
                mixed_hd_cmd,
                "check fixture 02 -> exit 0",
                *[f"check fixture {i:02d} -> exit 0" for i in range(3, 11)],
            ]
            ctxs_r48 = []
            for strip_rh48 in (False, True):
                spec_r48 = reb.build_replacement_spec(
                    {"worker": "w-r48", "run_id": "r-48-0", "acceptance": ten_r48, "allowed_paths": [], "access": "read-only"},
                    {**row7, "run_id": "r-48-0"},
                    {**health7, "run_id": "r-48-0"},
                    tel,
                    plan_ref=plan_170,
                )
                if strip_rh48:
                    spec_r48.pop("recoveryHandoff", None)
                cap_r48 = []
                e_r48, _ = reb._respawn_entry(
                    {"worker": "w-r48", "run_id": "r-48-0", "access": "read-only"},
                    spec_r48, {**health7, "run_id": "r-48-0"}, apply=True, store_dir=store_iso,
                    delegate_fn=lambda g, a, p, **kw: (cap_r48.append({"acceptance": a, **kw}) or {"ok": True, "run_id": "r-48-1", "state": "PENDING"}),
                    handoff_claim_fn=lambda *a, **kw: None,
                )
                self.assertTrue(e_r48["ok"], repr(e_r48))
                self.assertEqual(cap_r48[0]["acceptance"][0], mixed_hd_cmd)
                sc_r48 = json.loads(Path(spec_r48["fullAcceptanceRef"]).read_text(encoding="utf-8"))
                self.assertIsNone(sc_r48["nextCheck"])
                self.assertIsNone(spec_r48.get("nextCheck"))
                ctxs_r48.append(cap_r48[0]["context"])
                if git_bash.is_file():
                    self.assertEqual(_sp.run([str(git_bash), "-c", cap_r48[0]["acceptance"][0]], check=False).returncode, 0)
            self.assertEqual(ctxs_r48[0], ctxs_r48[1])

            # SOL-5 Round 49 probe: prefix-ambiguous multi-line check starting with designated `nextCheck`
            # (`printf '%s\n' fixture` vs `printf '%s\n' fixture\n- nextCheck=compare fixture status`)
            # preserves the true designated `nextCheck` even when BOTH `recoveryHandoff` and top-level `nextCheck` are removed
            short_nc_cmd = "printf '%s\\n' fixture"
            longer_pref_cmd = "printf '%s\\n' '- nextCheck=compare fixture status' >/dev/null && printf '%s\\n' fixture\n:"
            exact_pref_cmd = "printf '%s\\n' fixture\nprintf '%s\\n' '- nextCheck=compare fixture status' >/dev/null"
            body_pref_cmd = "printf '%s\\n' fixture <<'EOF' >/dev/null\n- nextCheck=compare fixture status\nEOF"
            if git_bash.is_file():
                self.assertEqual(_sp.run([str(git_bash), "-c", short_nc_cmd], check=False).returncode, 0)
                self.assertEqual(_sp.run([str(git_bash), "-c", body_pref_cmd], check=False).returncode, 0)
            # Test both: (a) longer check at index 1, and (b) longer check at index 7 (immediately before Group 2 `- nextCheck=`)
            for ten_r49 in (
                [
                    short_nc_cmd,
                    "printf '%s\\n' fixture\n- nextCheck=compare fixture status",
                    "compare fixture status",
                    *[f"r49-open-{i:02d} -> exit 0" for i in range(4, 11)],
                ],
                [
                    *[f"r49b-open-{i:02d} -> exit 0" for i in range(1, 7)],
                    short_nc_cmd,
                    body_pref_cmd,
                    "compare fixture status",
                    "r49b-open-10 -> exit 0",
                ],
            ):
                spec_r49_keep = reb.build_replacement_spec(
                    {"worker": "w-r49", "run_id": "r-49-0", "acceptance": ten_r49, "nextCheck": short_nc_cmd, "allowed_paths": [], "access": "read-only"},
                    {**row7, "run_id": "r-49-0"},
                    {**health7, "run_id": "r-49-0"},
                    tel,
                    plan_ref=plan_170,
                )
                spec_r49_strip = dict(spec_r49_keep)
                spec_r49_strip.pop("recoveryHandoff", None)
                spec_r49_strip.pop("nextCheck", None)
                cap_keep49, cap_strip49 = [], []
                e_k49, _ = reb._respawn_entry(
                    {"worker": "w-r49", "run_id": "r-49-0", "access": "read-only"},
                    spec_r49_keep, {**health7, "run_id": "r-49-0"}, apply=True, store_dir=store_iso,
                    delegate_fn=lambda g, a, p, **kw: (cap_keep49.append(kw) or {"ok": True, "run_id": "r-49-1", "state": "PENDING"}),
                    handoff_claim_fn=lambda *a, **kw: None,
                )
                e_s49, _ = reb._respawn_entry(
                    {"worker": "w-r49", "run_id": "r-49-0", "access": "read-only"},
                    spec_r49_strip, {**health7, "run_id": "r-49-0"}, apply=True, store_dir=store_iso,
                    delegate_fn=lambda g, a, p, **kw: (cap_strip49.append(kw) or {"ok": True, "run_id": "r-49-2", "state": "PENDING"}),
                    handoff_claim_fn=lambda *a, **kw: None,
                )
                self.assertTrue(e_k49["ok"] and e_s49["ok"])
                sc_s49 = json.loads(Path(spec_r49_strip["fullAcceptanceRef"]).read_text(encoding="utf-8"))
                self.assertEqual(sc_s49["nextCheck"], short_nc_cmd)
                self.assertEqual(spec_r49_strip["nextCheck"], short_nc_cmd)
                self.assertEqual(cap_strip49[0]["context"], cap_keep49[0]["context"])

            # SOL-5 Round 50 probe: 1,100+ open checks (40+ inline overflow rows within <=1,200 chars) never raise
            # RecursionError when `recoveryHandoff` (or both `recoveryHandoff` and `nextCheck`) is removed
            checks_1100 = [f"c{i:04d}" for i in range(1, 1101)]
            spec_1100_keep = reb.build_replacement_spec(
                {"worker": "w-r50", "run_id": "r-50-0", "acceptance": checks_1100, "allowed_paths": [], "access": "read-only"},
                {**row7, "run_id": "r-50-0"},
                {**health7, "run_id": "r-50-0"},
                tel,
                plan_ref=plan_170,
            )
            spec_1100_strip = dict(spec_1100_keep)
            spec_1100_strip.pop("recoveryHandoff", None)
            cap_k50, cap_s50 = [], []
            e_k50, _ = reb._respawn_entry(
                {"worker": "w-r50", "run_id": "r-50-0", "access": "read-only"},
                spec_1100_keep, {**health7, "run_id": "r-50-0"}, apply=True, store_dir=store_iso,
                delegate_fn=lambda g, a, p, **kw: (cap_k50.append(kw) or {"ok": True, "run_id": "r-50-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: None,
            )
            e_s50, _ = reb._respawn_entry(
                {"worker": "w-r50", "run_id": "r-50-0", "access": "read-only"},
                spec_1100_strip, {**health7, "run_id": "r-50-0"}, apply=True, store_dir=store_iso,
                delegate_fn=lambda g, a, p, **kw: (cap_s50.append(kw) or {"ok": True, "run_id": "r-50-2", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: None,
            )
            self.assertTrue(e_k50["ok"] and e_s50["ok"])
            sc_s50 = json.loads(Path(spec_1100_strip["fullAcceptanceRef"]).read_text(encoding="utf-8"))
            self.assertEqual(len(sc_s50["fullAcceptance"]), 1100)
            self.assertIsNone(sc_s50["nextCheck"])
            self.assertEqual(cap_s50[0]["context"], cap_k50[0]["context"])

            # Also verify 1,100 checks WITH `- nextCheck=` present in context and BOTH `recoveryHandoff` + `nextCheck` stripped
            import time as _time
            t_50b = _time.perf_counter()
            checks_1100_nc = [short_nc_cmd, "printf '%s\\n' fixture\n- nextCheck=c0003", *[f"c{i:04d}" for i in range(3, 1101)]]
            spec_1100_nc_keep = reb.build_replacement_spec(
                {"worker": "w-r50b", "run_id": "r-50b-0", "acceptance": checks_1100_nc, "nextCheck": short_nc_cmd, "allowed_paths": [], "access": "read-only"},
                {**row7, "run_id": "r-50b-0"},
                {**health7, "run_id": "r-50b-0"},
                tel,
                plan_ref=plan_170,
            )
            spec_1100_nc_strip = dict(spec_1100_nc_keep)
            spec_1100_nc_strip.pop("recoveryHandoff", None)
            spec_1100_nc_strip.pop("nextCheck", None)
            cap_k50b, cap_s50b = [], []
            e_k50b, _ = reb._respawn_entry(
                {"worker": "w-r50b", "run_id": "r-50b-0", "access": "read-only"},
                spec_1100_nc_keep, {**health7, "run_id": "r-50b-0"}, apply=True, store_dir=store_iso,
                delegate_fn=lambda g, a, p, **kw: (cap_k50b.append(kw) or {"ok": True, "run_id": "r-50b-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: None,
            )
            e_s50b, _ = reb._respawn_entry(
                {"worker": "w-r50b", "run_id": "r-50b-0", "access": "read-only"},
                spec_1100_nc_strip, {**health7, "run_id": "r-50b-0"}, apply=True, store_dir=store_iso,
                delegate_fn=lambda g, a, p, **kw: (cap_s50b.append(kw) or {"ok": True, "run_id": "r-50b-2", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: None,
            )
            self.assertLess(_time.perf_counter() - t_50b, 1.0)
            self.assertTrue(e_k50b["ok"] and e_s50b["ok"])
            self.assertEqual(spec_1100_nc_strip["nextCheck"], short_nc_cmd)
            self.assertEqual(cap_s50b[0]["context"], cap_k50b[0]["context"])

            # SOL-5 Round 51 probe: wrapped multi-line prose `nextCheck` (`confirm archived\n    fixture metadata`)
            # preserves designated `nextCheck` in sidecar, spec, and rendered context when both `recoveryHandoff` and `nextCheck` are removed
            for wrapped_nc in (
                "confirm archived\n    fixture metadata",
                "confirm archived " + ("x" * 170) + "\n    fixture metadata",
            ):
                ten_r51 = [wrapped_nc, *[f"r51-open-{i:02d} -> exit 0" for i in range(2, 11)]]
                spec_r51_keep = reb.build_replacement_spec(
                    {"worker": "w-r51", "run_id": "r-51-0", "acceptance": ten_r51, "nextCheck": wrapped_nc, "allowed_paths": [], "access": "read-only"},
                    {**row7, "run_id": "r-51-0"},
                    {**health7, "run_id": "r-51-0"},
                    tel,
                    plan_ref=plan_170,
                )
                spec_r51_strip = dict(spec_r51_keep)
                spec_r51_strip.pop("recoveryHandoff", None)
                spec_r51_strip.pop("nextCheck", None)
                cap_k51, cap_s51 = [], []
                e_k51, _ = reb._respawn_entry(
                    {"worker": "w-r51", "run_id": "r-51-0", "access": "read-only"},
                    spec_r51_keep, {**health7, "run_id": "r-51-0"}, apply=True, store_dir=store_iso,
                    delegate_fn=lambda g, a, p, **kw: (cap_k51.append(kw) or {"ok": True, "run_id": "r-51-1", "state": "PENDING"}),
                    handoff_claim_fn=lambda *a, **kw: None,
                )
                e_s51, _ = reb._respawn_entry(
                    {"worker": "w-r51", "run_id": "r-51-0", "access": "read-only"},
                    spec_r51_strip, {**health7, "run_id": "r-51-0"}, apply=True, store_dir=store_iso,
                    delegate_fn=lambda g, a, p, **kw: (cap_s51.append(kw) or {"ok": True, "run_id": "r-51-2", "state": "PENDING"}),
                    handoff_claim_fn=lambda *a, **kw: None,
                )
                self.assertTrue(e_k51["ok"] and e_s51["ok"])
                sc_s51 = json.loads(Path(spec_r51_strip["fullAcceptanceRef"]).read_text(encoding="utf-8"))
                self.assertEqual(sc_s51["nextCheck"], wrapped_nc)
                self.assertEqual(spec_r51_strip["nextCheck"], wrapped_nc)
                self.assertEqual(cap_s51[0]["context"], cap_k51[0]["context"])

            # SOL-5 Round 52 probes: 1-char designated `nextCheck` (`v`) and 1-2 char overflow items (`q`, `qa`)
            # never read across newline in prefix filters when both `recoveryHandoff` and `nextCheck` are removed
            for ten_r52, exp_nc52 in (
                (["v", *[f"r52a-{i:02d} -> exit 0" for i in range(2, 11)]], "v"),
                (["c0001", *[f"r52b-{i:02d} -> exit 0" for i in range(2, 9)], "qa", "q"], "c0001"),
            ):
                spec_r52_keep = reb.build_replacement_spec(
                    {"worker": "w-r52", "run_id": "r-52-0", "acceptance": ten_r52, "nextCheck": exp_nc52, "allowed_paths": [], "access": "read-only"},
                    {**row7, "run_id": "r-52-0"},
                    {**health7, "run_id": "r-52-0"},
                    tel,
                    plan_ref=plan_170,
                )
                spec_r52_strip = dict(spec_r52_keep)
                spec_r52_strip.pop("recoveryHandoff", None)
                spec_r52_strip.pop("nextCheck", None)
                cap_k52, cap_s52 = [], []
                e_k52, _ = reb._respawn_entry(
                    {"worker": "w-r52", "run_id": "r-52-0", "access": "read-only"},
                    spec_r52_keep, {**health7, "run_id": "r-52-0"}, apply=True, store_dir=store_iso,
                    delegate_fn=lambda g, a, p, **kw: (cap_k52.append(kw) or {"ok": True, "run_id": "r-52-1", "state": "PENDING"}),
                    handoff_claim_fn=lambda *a, **kw: None,
                )
                e_s52, _ = reb._respawn_entry(
                    {"worker": "w-r52", "run_id": "r-52-0", "access": "read-only"},
                    spec_r52_strip, {**health7, "run_id": "r-52-0"}, apply=True, store_dir=store_iso,
                    delegate_fn=lambda g, a, p, **kw: (cap_s52.append(kw) or {"ok": True, "run_id": "r-52-2", "state": "PENDING"}),
                    handoff_claim_fn=lambda *a, **kw: None,
                )
                self.assertTrue(e_k52["ok"] and e_s52["ok"])
                sc_s52 = json.loads(Path(spec_r52_strip["fullAcceptanceRef"]).read_text(encoding="utf-8"))
                self.assertEqual(sc_s52["nextCheck"], exp_nc52)
                self.assertEqual(spec_r52_strip["nextCheck"], exp_nc52)
                self.assertEqual(cap_s52[0]["context"], cap_k52[0]["context"])

            # SOL-5 Round 53 probes: injective `nextCheckSig` disambiguates a single multi-line designated check
            # (`L1\n- nextCheck=L2`) from two separate designated checks (`[L1, L2]`) AND `[L1\n- nextCheck=L2, L3]`
            # from `[L1, L2\n- nextCheck=L3]` even when all candidate items sit beyond the inline overflow preview
            ml_12 = "printf '%s\\n' fixture\n- nextCheck=compare fixture status"
            ml_23 = "compare fixture status\n- nextCheck=verify final badge"
            c_l1 = "printf '%s\\n' fixture"
            c_l2 = "compare fixture status"
            c_l3 = "verify final badge"
            checks_122 = [*[f"r53-item-{i:03d} -> exit 0" for i in range(1, 118)], ml_12, ml_23, c_l1, c_l2, c_l3]
            for desig_53 in (
                ml_12,
                [c_l1, c_l2],
                [ml_12, c_l3],
                [c_l1, ml_23],
            ):
                spec_r53_keep = reb.build_replacement_spec(
                    {"worker": "w-r53", "run_id": "r-53-0", "acceptance": checks_122, "nextCheck": desig_53, "allowed_paths": [], "access": "read-only"},
                    {**row7, "run_id": "r-53-0"},
                    {**health7, "run_id": "r-53-0"},
                    tel,
                    plan_ref=plan_170,
                )
                spec_r53_strip = dict(spec_r53_keep)
                spec_r53_strip.pop("recoveryHandoff", None)
                spec_r53_strip.pop("nextCheck", None)
                cap_k53, cap_s53 = [], []
                e_k53, _ = reb._respawn_entry(
                    {"worker": "w-r53", "run_id": "r-53-0", "access": "read-only"},
                    spec_r53_keep, {**health7, "run_id": "r-53-0"}, apply=True, store_dir=store_iso,
                    delegate_fn=lambda g, a, p, **kw: (cap_k53.append(kw) or {"ok": True, "run_id": "r-53-1", "state": "PENDING"}),
                    handoff_claim_fn=lambda *a, **kw: None,
                )
                e_s53, _ = reb._respawn_entry(
                    {"worker": "w-r53", "run_id": "r-53-0", "access": "read-only"},
                    spec_r53_strip, {**health7, "run_id": "r-53-0"}, apply=True, store_dir=store_iso,
                    delegate_fn=lambda g, a, p, **kw: (cap_s53.append(kw) or {"ok": True, "run_id": "r-53-2", "state": "PENDING"}),
                    handoff_claim_fn=lambda *a, **kw: None,
                )
                self.assertTrue(e_k53["ok"] and e_s53["ok"])
                sc_s53 = json.loads(Path(spec_r53_strip["fullAcceptanceRef"]).read_text(encoding="utf-8"))
                self.assertEqual(sc_s53["nextCheck"], desig_53)
                self.assertEqual(spec_r53_strip["nextCheck"], desig_53)
                rem_head_s53 = cap_s53[0]["context"].split("\nREMAINING:\n", 1)[1].split("\n- overflow=", 1)[0]
                rem_head_k53 = cap_k53[0]["context"].split("\nREMAINING:\n", 1)[1].split("\n- overflow=", 1)[0]
                self.assertEqual(rem_head_s53, rem_head_k53)

            # SOL-5 Round 54 probes:
            # (54a) 65 designated checks where only ~59 fit in input context: `nextCheckSig` signs the actually rendered
            # subset so removing both `recoveryHandoff` and `nextCheck` preserves all visible designations (never null)
            checks_65 = [f"c{i:02d}" for i in range(1, 66)]
            spec_r54a = reb.build_replacement_spec(
                {"worker": "w-r54a", "run_id": "r-54a-0", "acceptance": checks_65, "nextCheck": checks_65, "allowed_paths": [], "access": "read-only"},
                {**row7, "run_id": "r-54a-0"},
                {**health7, "run_id": "r-54a-0"},
                tel,
                plan_ref=plan_170,
            )
            printed_nc_count = spec_r54a["context"].count("- nextCheck=")
            self.assertGreater(printed_nc_count, 40)
            self.assertLess(printed_nc_count, 65)
            spec_r54a.pop("recoveryHandoff", None)
            spec_r54a.pop("nextCheck", None)
            cap_s54a = []
            e_s54a, _ = reb._respawn_entry(
                {"worker": "w-r54a", "run_id": "r-54a-0", "access": "read-only"},
                spec_r54a, {**health7, "run_id": "r-54a-0"}, apply=True, store_dir=store_iso,
                delegate_fn=lambda g, a, p, **kw: (cap_s54a.append(kw) or {"ok": True, "run_id": "r-54a-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: None,
            )
            self.assertTrue(e_s54a["ok"])
            sc_s54a = json.loads(Path(spec_r54a["fullAcceptanceRef"]).read_text(encoding="utf-8"))
            self.assertEqual(sc_s54a["nextCheck"], checks_65[:printed_nc_count])
            self.assertEqual(spec_r54a["nextCheck"], checks_65[:printed_nc_count])
            self.assertGreater(cap_s54a[0]["context"].count("- nextCheck="), 35)

            # (54b) Legacy unsigned `omittedAcceptance=N (check fullAcceptance/planRef)` context preserves its visible designation
            checks_10_leg = [f"leg-{i:02d} -> exit 0" for i in range(1, 11)]
            spec_r54b = reb.build_replacement_spec(
                {"worker": "w-r54b", "run_id": "r-54b-0", "acceptance": checks_10_leg, "nextCheck": checks_10_leg[0], "allowed_paths": [], "access": "read-only"},
                {**row7, "run_id": "r-54b-0"},
                {**health7, "run_id": "r-54b-0"},
                tel,
                plan_ref=plan_170,
            )
            import re as _re
            spec_r54b["context"] = _re.sub(r"nextCheckSig=\d+:[0-9a-f]{8};\s*", "", spec_r54b["context"])
            self.assertNotIn("nextCheckSig=", spec_r54b["context"])
            spec_r54b.pop("recoveryHandoff", None)
            spec_r54b.pop("nextCheck", None)
            cap_s54b = []
            e_s54b, _ = reb._respawn_entry(
                {"worker": "w-r54b", "run_id": "r-54b-0", "access": "read-only"},
                spec_r54b, {**health7, "run_id": "r-54b-0"}, apply=True, store_dir=store_iso,
                delegate_fn=lambda g, a, p, **kw: (cap_s54b.append(kw) or {"ok": True, "run_id": "r-54b-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: None,
            )
            self.assertTrue(e_s54b["ok"])
            sc_s54b = json.loads(Path(spec_r54b["fullAcceptanceRef"]).read_text(encoding="utf-8"))
            self.assertEqual(sc_s54b["nextCheck"], checks_10_leg[0])
            self.assertEqual(spec_r54b["nextCheck"], checks_10_leg[0])
            self.assertIn(f"- nextCheck={checks_10_leg[0]}", cap_s54b[0]["context"])

            # SOL-5 Round 55 probe: runnable shell variable-assignment checks starting with `omittedAcceptance=`,
            # `nextCheck=`, or `overflow=` are never overwritten by signature metadata or misclassified as metadata rows
            omitted_var_cmd = 'omittedAcceptance=fixture; test "$omittedAcceptance" = fixture'
            next_var_cmd = 'nextCheck=fixture; test "$nextCheck" = fixture'
            ovf_var_cmd = 'overflow=fixture; test "$overflow" = fixture'
            if git_bash.is_file():
                for vcmd in (omitted_var_cmd, next_var_cmd, ovf_var_cmd):
                    self.assertEqual(_sp.run([str(git_bash), "-c", vcmd], check=False).returncode, 0)
            ten_r55 = [
                omitted_var_cmd,
                next_var_cmd,
                ovf_var_cmd,
                *[f"r55-open-{i:02d} -> exit 0" for i in range(4, 11)],
            ]
            spec_r55_keep = reb.build_replacement_spec(
                {"worker": "w-r55", "run_id": "r-55-0", "acceptance": ten_r55, "nextCheck": ten_r55[-1], "allowed_paths": [], "access": "read-only"},
                {**row7, "run_id": "r-55-0"},
                {**health7, "run_id": "r-55-0"},
                tel,
                plan_ref=plan_170,
            )
            self.assertNotIn("00000000", spec_r55_keep["context"])
            self.assertIn(f"- {omitted_var_cmd}", spec_r55_keep["context"])
            self.assertIn(f"- {next_var_cmd}", spec_r55_keep["context"])
            self.assertIn(f"- {ovf_var_cmd}", spec_r55_keep["context"])
            spec_r55_strip = dict(spec_r55_keep)
            spec_r55_strip.pop("recoveryHandoff", None)
            spec_r55_strip.pop("nextCheck", None)
            cap_k55, cap_s55 = [], []
            e_k55, _ = reb._respawn_entry(
                {"worker": "w-r55", "run_id": "r-55-0", "access": "read-only"},
                spec_r55_keep, {**health7, "run_id": "r-55-0"}, apply=True, store_dir=store_iso,
                delegate_fn=lambda g, a, p, **kw: (cap_k55.append({"acceptance": a, **kw}) or {"ok": True, "run_id": "r-55-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: None,
            )
            e_s55, _ = reb._respawn_entry(
                {"worker": "w-r55", "run_id": "r-55-0", "access": "read-only"},
                spec_r55_strip, {**health7, "run_id": "r-55-0"}, apply=True, store_dir=store_iso,
                delegate_fn=lambda g, a, p, **kw: (cap_s55.append({"acceptance": a, **kw}) or {"ok": True, "run_id": "r-55-2", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: None,
            )
            self.assertTrue(e_k55["ok"] and e_s55["ok"])
            self.assertNotIn("00000000", cap_k55[0]["context"])
            self.assertIn(f"- {omitted_var_cmd}", cap_k55[0]["context"])
            self.assertEqual(cap_s55[0]["context"], cap_k55[0]["context"])
            sc_s55 = json.loads(Path(spec_r55_strip["fullAcceptanceRef"]).read_text(encoding="utf-8"))
            self.assertEqual(sc_s55["nextCheck"], ten_r55[-1])
            self.assertEqual(spec_r55_strip["nextCheck"], ten_r55[-1])

            # SOL-5 Round 56 probes: final overflow check ending with a Bash here-doc delimiter matching
            # `recoveryHint=...` or a valid `Worktree isolation: ...` line is never mistaken for a standalone trailer
            # (preserving both the intact check body and an independent designated `nextCheck` across all strip modes)
            hint_delim = "recoveryHint=compile_error: Fix the first compiler error before rebuilding."
            iso_delim = f"Worktree isolation: worktreePath={iso_518} canonicalRoot={reb.ROOT} writableRoot={iso_518} canonicalWrites=rejected"
            for delim_line in (hint_delim, iso_delim):
                hd_tail_cmd = f"cat <<'{delim_line}' >/dev/null\npayload\n{delim_line}"
                if git_bash.is_file():
                    self.assertEqual(_sp.run([str(git_bash), "-c", hd_tail_cmd], check=False).returncode, 0)
                ten_r56 = [f"r56-open-{i:02d} -> exit 0" for i in range(1, 10)] + [hd_tail_cmd]
                spec_r56_keep = reb.build_replacement_spec(
                    {"worker": "w-r56", "run_id": "r-56-0", "acceptance": ten_r56, "nextCheck": ten_r56[0], "allowed_paths": [], "access": "read-only"},
                    {**row7, "run_id": "r-56-0"},
                    {**health7, "run_id": "r-56-0"},
                    tel,
                    plan_ref=plan_170,
                )
                cap_k56 = []
                e_k56, _ = reb._respawn_entry(
                    {"worker": "w-r56", "run_id": "r-56-0", "access": "read-only"},
                    dict(spec_r56_keep), {**health7, "run_id": "r-56-0"}, apply=True, store_dir=store_iso,
                    delegate_fn=lambda g, a, p, **kw: (cap_k56.append(kw) or {"ok": True, "run_id": "r-56-1", "state": "PENDING"}),
                    handoff_claim_fn=lambda *a, **kw: None,
                )
                self.assertTrue(e_k56["ok"])
                for pop_keys in (
                    ("recoveryHandoff",),
                    ("recoveryHandoff", "nextCheck"),
                    ("recoveryHandoff", "nextCheck", "contextSuffix"),
                ):
                    spec_r56_s = dict(spec_r56_keep)
                    for pk in pop_keys:
                        spec_r56_s.pop(pk, None)
                    cap_s56 = []
                    e_s56, _ = reb._respawn_entry(
                        {"worker": "w-r56", "run_id": "r-56-0", "access": "read-only"},
                        spec_r56_s, {**health7, "run_id": "r-56-0"}, apply=True, store_dir=store_iso,
                        delegate_fn=lambda g, a, p, **kw: (cap_s56.append(kw) or {"ok": True, "run_id": "r-56-2", "state": "PENDING"}),
                        handoff_claim_fn=lambda *a, **kw: None,
                    )
                    self.assertTrue(e_s56["ok"])
                    sc_s56 = json.loads(Path(spec_r56_s["fullAcceptanceRef"]).read_text(encoding="utf-8"))
                    self.assertEqual(sc_s56["nextCheck"], ten_r56[0])
                    self.assertEqual(spec_r56_s["nextCheck"], ten_r56[0])
                    self.assertEqual(cap_s56[0]["context"], cap_k56[0]["context"])

            # SOL-5 Round 57 probe: final overflow check closed by literal `[truncated]` delimiter preserves
            # designated `nextCheck` and byte-identical context across all strip modes (and when followed by real `[truncated]`)
            trunc_hd_cmd = "cat <<'[truncated]' >/dev/null\npayload\n[truncated]"
            if git_bash.is_file():
                self.assertEqual(_sp.run([str(git_bash), "-c", trunc_hd_cmd], check=False).returncode, 0)
            ten_r57 = [f"r57-open-{i:02d} -> exit 0" for i in range(1, 10)] + [trunc_hd_cmd]
            spec_r57_keep = reb.build_replacement_spec(
                {"worker": "w-r57", "run_id": "r-57-0", "acceptance": ten_r57, "nextCheck": ten_r57[0], "allowed_paths": [], "access": "read-only"},
                {**row7, "run_id": "r-57-0"},
                {**health7, "run_id": "r-57-0"},
                tel,
                plan_ref=plan_170,
            )
            cap_k57 = []
            e_k57, _ = reb._respawn_entry(
                {"worker": "w-r57", "run_id": "r-57-0", "access": "read-only"},
                dict(spec_r57_keep), {**health7, "run_id": "r-57-0"}, apply=True, store_dir=store_iso,
                delegate_fn=lambda g, a, p, **kw: (cap_k57.append(kw) or {"ok": True, "run_id": "r-57-1", "state": "PENDING"}),
                handoff_claim_fn=lambda *a, **kw: None,
            )
            self.assertTrue(e_k57["ok"])
            for pop_keys57 in (
                ("recoveryHandoff", "nextCheck"),
                ("recoveryHandoff", "nextCheck", "contextSuffix"),
            ):
                spec_r57_s = dict(spec_r57_keep)
                for pk in pop_keys57:
                    spec_r57_s.pop(pk, None)
                cap_s57 = []
                e_s57, _ = reb._respawn_entry(
                    {"worker": "w-r57", "run_id": "r-57-0", "access": "read-only"},
                    spec_r57_s, {**health7, "run_id": "r-57-0"}, apply=True, store_dir=store_iso,
                    delegate_fn=lambda g, a, p, **kw: (cap_s57.append(kw) or {"ok": True, "run_id": "r-57-2", "state": "PENDING"}),
                    handoff_claim_fn=lambda *a, **kw: None,
                )
                self.assertTrue(e_s57["ok"])
                sc_s57 = json.loads(Path(spec_r57_s["fullAcceptanceRef"]).read_text(encoding="utf-8"))
                self.assertEqual(sc_s57["nextCheck"], ten_r57[0])
                self.assertEqual(spec_r57_s["nextCheck"], ten_r57[0])
                self.assertEqual(cap_s57[0]["context"], cap_k57[0]["context"])

    def test_locate_atif_export_respects_pinned_dir_and_token_boundaries(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            pinned = base / "pinned-run-3"
            pinned.mkdir()
            decoy = base / "runs" / "20261206-000000_PASTE_DEVIN_codexsub-run-30_deadbeef"
            decoy.mkdir(parents=True)
            (decoy / "conversation.export").write_text('{"steps":[{"source":"tool","observation":"HTTP 401"}]}', encoding="utf-8")
            reb._RUNS_INDEX_CACHE.clear()
            self.assertIsNone(reb.locate_atif_export(
                {"run_id": "run-3", "devin_run_dir": str(pinned)},
                runs_dir=base / "runs", sub_runs_dir=base / "no-sub", dispatch_state=base / "no-state.json",
            ))
            self.assertIsNone(reb.locate_atif_export(
                {"run_id": "run-3"},
                runs_dir=base / "runs", sub_runs_dir=base / "no-sub", dispatch_state=base / "no-state.json",
            ))

    def test_run_sol_fallback_isolated_turns_exception_into_delivery_hold(self):
        def boom():
            raise RuntimeError("injected-failure")
        res = reb._run_sol_fallback_isolated(boom)
        self.assertFalse(res["ok"])
        self.assertFalse(res["accepted"])
        self.assertEqual("SOL_DELIVERY_HOLD", res["stage"])
        self.assertEqual("DELIVERY_UNKNOWN", res["state"])
        self.assertIn("RuntimeError", res["reason"])


if __name__ == "__main__":
    unittest.main()
