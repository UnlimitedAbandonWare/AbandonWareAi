#!/usr/bin/env python3
"""Offline unit tests for scripts/devin_fleet_orchestrate.py.

All subprocess calls (devin_sub delegate/status, central_exec_coordinator
claim/release, chat_patch_verify_cycle) are mocked: no real Devin worker is
ever spawned and no coordination store is touched.
"""
import ast
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parent))
import devin_fleet_orchestrate as fleet  # noqa: E402
import devin_orch_router as router  # noqa: E402
from devin_fleet_orchestrate_test_cases import (  # noqa: E402
    FinalizeTests, RID_A, StatusTests, run_cli,
)
VALID = {"title": "fix-flaky-sync", "access": "edit",
         "goal": "fix the flaky sync test in scripts/foo.py now",
         "allowed_paths": ["scripts/foo.py"],
         "acceptance": ["python -B scripts/foo_test.py -> PASS"],
         "context": ""}
def write_plan(td, tasks):
    plan = Path(td) / "plan.json"
    plan.write_text(json.dumps({"tasks": tasks}), encoding="utf-8")
    return plan
class LoadPlanTests(unittest.TestCase):
    def test_dict_list_and_bad_files(self):
        with tempfile.TemporaryDirectory() as td:
            plan = write_plan(td, [VALID])
            tasks, err = fleet.load_plan(str(plan))
            self.assertIsNone(err)
            self.assertEqual(len(tasks), 1)
            bare = Path(td) / "bare.json"
            bare.write_text(json.dumps([VALID]), encoding="utf-8")
            tasks, err = fleet.load_plan(str(bare))
            self.assertEqual(len(tasks), 1)
            code, out = run_cli(["validate", "--plan",
                                 str(Path(td) / "nope.json")])
            self.assertEqual(code, 1)
            self.assertIn("plan_unreadable", out["issues"][0])
class ValidatePlanTests(unittest.TestCase):
    def test_valid_plan_and_worker_ids(self):
        norms, issues, conflicts = fleet.validate_plan([
            dict(VALID, allowed_paths=["scripts/a.py"]),
            dict(VALID, title="ro", access="read-only", allowed_paths=[]),
            dict(VALID, title="named", worker="ops worker!!",
                 allowed_paths=["scripts/c.py"])])
        self.assertEqual(issues, [])
        self.assertEqual(conflicts, [])
        self.assertEqual(norms[2]["worker"], "ops-worker")
    def test_cap_guards_and_nondict(self):
        norms, issues, _ = fleet.validate_plan(
            [VALID] * 21, max_workers=40)
        self.assertIsNone(norms)
        self.assertIn("max_workers 20", issues[0])
        _, issues, _ = fleet.validate_plan(["oops"])
        self.assertIn("not an object", issues[0])
        _, issues, _ = fleet.validate_plan(
            [dict(VALID, worker="w1"), dict(VALID, title="t2", worker="w1",
                                          allowed_paths=["scripts/z.py"])])
        self.assertTrue(any("duplicate worker" in i for i in issues))
    def test_strict_file_disjointness(self):
        tasks = [dict(VALID, title="a", allowed_paths=["scripts/sub"]),
                 dict(VALID, title="b", allowed_paths=["scripts/sub/x.py"])]
        with tempfile.TemporaryDirectory() as td:
            plan = write_plan(td, tasks)
            code, out = run_cli(["validate", "--plan", str(plan)])
        self.assertEqual(code, 1)
        self.assertFalse(out["ok"])
        self.assertEqual(out["conflicts"][0]["reason"], "scope_overlap")
    def test_validate_ok_cli(self):
        with tempfile.TemporaryDirectory() as td:
            plan = write_plan(td, [
                dict(VALID, title="a", allowed_paths=["scripts/a.py"]),
                dict(VALID, title="b", allowed_paths=["scripts/b.py"])])
            code, out = run_cli(["validate", "--plan", str(plan)])
        self.assertEqual(code, 0)
        self.assertTrue(out["ok"])
        self.assertEqual(out["taskCount"], 2)
class LaunchTests(unittest.TestCase):
    def test_interrupted_session_does_not_resubmit_original_plan(self):
        from scripts.orch import devin_session_hub as hub
        from scripts.orch.dyn import bridges
        task = dict(VALID, worker="w0", index=0)
        decision = dict(decision="RESUME_OR_CONTINUATION", existingRunId=RID_A,
                        spawnNewSession=True, continuation={"replacesRunId": RID_A})
        args = mock.Mock(preflight_reuse=True, role_catalog=None, party_optimize=False, jev_mode="off")
        options = {}
        with mock.patch.object(hub, "preflight_dispatch", return_value=decision):
            ready, deferred = bridges.partition_preflight([task], options, args)
        self.assertFalse(ready)
        self.assertEqual(deferred[0]["existingRunId"], RID_A)
        self.assertIsNone(deferred[0]["run_id"])
        self.assertEqual(options["preflightReuse"]["reusableOrInFlight"], 1)

    def test_preflight_blocks_claim_and_preserves_existing_id_without_adopting_it(self):
        from scripts.orch import devin_session_hub as hub
        decisions = [
            dict(decision="REUSE_VERIFIED_ARTIFACT", existingRunId=RID_A, spawnNewSession=False),
            dict(decision="BLOCK_FORBIDDEN_CONFLICT", spawnNewSession=False),
            dict(decision="DISPATCH_RESIDUAL", spawnNewSession=True),
        ]
        pc, ps, claims, subs = self._patch(run_id="residual")
        with pc, ps, tempfile.TemporaryDirectory() as td, mock.patch.object(
                hub, "preflight_dispatch", side_effect=decisions):
            tasks = [dict(VALID, title=title, allowed_paths=["scripts/" + title + ".py"])
                     for title in ("existing", "conflict")]
            tasks.append(dict(VALID, title="independent", access="read-only", allowed_paths=[]))
            plan = write_plan(td, tasks)
            path = Path(td) / "manifest.json"
            code, out = run_cli(["launch", "--plan", str(plan), "--preflight-reuse",
                                 "--manifest", str(path), "--sequential"])
            self.assertNotEqual(code, 0)
            self.assertEqual(len(subs), 1)
            self.assertFalse(any("scripts/conflict.py" in str(c) or "scripts/existing.py" in str(c)
                                 for c in claims))
            doc = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(doc["preflightReuse"], out["preflightReuse"])
            self.assertEqual(doc["workers"][0]["existingRunId"], RID_A)
            self.assertIsNone(doc["workers"][0]["accepted"])
            self.assertEqual(doc["workers"][1]["reason"], "BLOCK_FORBIDDEN_CONFLICT")
            self.assertTrue(doc["workers"][2]["delegated"])

    def test_mixed_collection_keeps_holds_and_blocks_replay(self):
        from scripts.orch import devin_session_hub as hub
        residual = "20261125-173131-task-two-abcd12"
        status = {"run_id": residual, "state": "DONE", "terminal": True,
                  "accepted": True, "acceptanceStatus": "PASS", "returned": True}
        decisions = {
            "reuse": {"decision": "REUSE_VERIFIED_ARTIFACT", "existingRunId": RID_A},
            "conflict": {"decision": "BLOCK_FORBIDDEN_CONFLICT"},
            "residual": {"decision": "DISPATCH_RESIDUAL", "spawnNewSession": True},
        }
        with tempfile.TemporaryDirectory() as td, mock.patch.object(
                hub, "preflight_dispatch", side_effect=lambda _, task: decisions[task["worker"]]), \
                mock.patch.object(fleet, "run_devin_sub", side_effect=[
                    {"ok": True, "run_id": residual, "state": "QUEUED"},
                    *([{"ok": True, "runs": [status]}] * 4),
                ]) as native:
            plan = write_plan(td, [dict(VALID, worker=worker, access="read-only", allowed_paths=[])
                                   for worker in decisions])
            manifest = Path(td) / "fleet.json"
            launch = ["launch", "--plan", str(plan), "--preflight-reuse", "--sequential",
                      "--manifest", str(manifest)]
            self.assertEqual(run_cli(launch)[0], 1)
            for _ in range(2):
                code, observed = run_cli(["status", "--manifest", str(manifest)])
                self.assertEqual(code, 0)
                self.assertEqual(observed["runs"][0]["state"], "HOLD")
                self.assertEqual(run_cli(["finalize", "--manifest", str(manifest)])[0], 1)
            before = manifest.read_bytes()
            for flags in ([], ["--dry-run"], ["--force"]):
                self.assertEqual(run_cli(launch + flags)[1]["reason"], "manifest_already_exists")
            self.assertEqual(manifest.read_bytes(), before)
            reused, conflict, dispatched = json.loads(before)["workers"]
            self.assertEqual([(w["state"], w["accepted"]) for w in (reused, conflict)],
                             [("HOLD", None), ("HOLD", None)])
            self.assertEqual(reused["existingRunId"], RID_A)
            self.assertTrue(dispatched["accepted"])
            self.assertEqual([call.args[0] for call in native.call_args_list[1:]],
                             [["status", "--run-id", residual]] * 4)

    def test_uncertain_launch_reservation_blocks_competitor_and_collection(self):
        with tempfile.TemporaryDirectory() as td:
            plan = write_plan(td, [dict(VALID, worker="residual", access="read-only", allowed_paths=[])])
            manifest = Path(td) / "fleet.json"
            args = ["launch", "--plan", str(plan), "--manifest", str(manifest), "--sequential"]

            def interrupted(*unused_args, **unused_kwargs):
                if native.call_count > 1:
                    raise AssertionError("duplicate delegation")
                # The competing launch runs before the first receipt returns.
                self.assertEqual(run_cli(args)[1]["reason"], "manifest_already_exists")
                raise KeyboardInterrupt

            with mock.patch.object(fleet, "run_devin_sub", side_effect=interrupted) as native:
                with self.assertRaises(KeyboardInterrupt):
                    run_cli(args)
                self.assertEqual(run_cli(args)[1]["reason"], "manifest_already_exists")
                for command in ("status", "finalize"):
                    code, out = run_cli([command, "--manifest", str(manifest)])
                    self.assertEqual((code, out["reason"]), (1, "manifest_launch_pending_reconcile"))
                native.assert_called_once()
            marker = json.loads(manifest.read_bytes())
            self.assertEqual(marker["plan"], str(plan))
            self.assertEqual(marker["workers"][0]["worker"], "residual")

    def test_interrupted_launch_observes_only_previously_returned_registration(self):
        with tempfile.TemporaryDirectory() as td:
            plan = write_plan(td, [dict(VALID, worker=worker, access="read-only", allowed_paths=[])
                                   for worker in ("returned", "unconfirmed")])
            manifest = Path(td) / "fleet.json"
            launch = ["launch", "--plan", str(plan), "--manifest", str(manifest), "--sequential"]
            receipt = {"run_id": RID_A, "state": "DONE", "accepted": True,
                       "acceptanceStatus": "PASS", "terminal": True, "returned": True}
            with mock.patch.object(fleet, "run_devin_sub", side_effect=[
                    {"ok": True, "run_id": RID_A, "state": "QUEUED"}, KeyboardInterrupt,
                    {"ok": True, "runs": [receipt]},
            ]) as native:
                with self.assertRaises(KeyboardInterrupt):
                    run_cli(launch)
                marker = json.loads(manifest.read_bytes())
                self.assertEqual(marker["workers"][0]["run_id"], RID_A)
                self.assertFalse(marker["workers"][1].get("run_id"))
                code, status = run_cli(["status", "--manifest", str(manifest)])
                self.assertEqual((code, status["reason"]), (1, "manifest_launch_pending_reconcile"))
                self.assertTrue(status["runs"][0]["nativeAcceptance"]["accepted"])
                self.assertIsNone(status["runs"][0]["accepted"])
                self.assertEqual(run_cli(["finalize", "--manifest", str(manifest)])[0], 1)
                self.assertEqual(run_cli(launch)[1]["reason"], "manifest_already_exists")
                self.assertEqual(native.call_count, 3)
                self.assertEqual(native.call_args.args[0], ["status", "--run-id", RID_A])

    def test_parallel_interruption_keeps_both_observed_registration_ids(self):
        from threading import Barrier, Event
        import devin_fleet_legacy_manifest as manifests
        ids = {"first": RID_A, "second": "20261125-173131-task-two-abcd12"}
        ready, written = Barrier(2), Event()
        write = manifests.write_manifest

        def record(path, doc):
            result = write(path, doc)
            if all(w.get("run_id") for w in doc["workers"][:2]):
                written.set()
            return result

        def delegate(argv, *args, **kwargs):
            name = argv[argv.index("--goal") + 1].split()[0]
            if name in ids:
                ready.wait(timeout=3)
                return {"ok": True, "run_id": ids[name], "state": "QUEUED"}
            self.assertTrue(written.wait(timeout=3))
            raise KeyboardInterrupt

        with tempfile.TemporaryDirectory() as td, mock.patch.object(
                manifests, "write_manifest", side_effect=record), \
                mock.patch.object(fleet, "run_devin_sub", side_effect=delegate):
            plan = write_plan(td, [dict(VALID, worker=name, goal=f"{name} verify a local harness",
                                        access="read-only", allowed_paths=[]) for name in (*ids, "unknown")])
            manifest = Path(td) / "fleet.json"
            with self.assertRaises(KeyboardInterrupt):
                run_cli(["launch", "--plan", str(plan), "--manifest", str(manifest), "--no-rolling-stagger"])
            self.assertEqual([row.get("run_id") for row in json.loads(manifest.read_bytes())["workers"]],
                             [*ids.values(), None])

    def _patch(self, claim_status="claimed", run_id=RID_A):
        claims = []
        def fake_proc(argv, timeout=180):
            claims.append(list(argv))
            return {"status": claim_status, "claim": {"paths": ["x"]},
                    "exit": 0}
        subs = []
        def fake_sub(argv, devin_sub=None, timeout=180):
            subs.append(list(argv))
            return {"ok": True, "run_id": run_id, "state": "QUEUED"}
        return mock.patch.object(fleet, "run_process", fake_proc), \
            mock.patch.object(fleet, "run_devin_sub", fake_sub), \
            claims, subs
    def test_dry_run_never_claims_but_writes_manifest(self):
        pc, ps, claims, subs = self._patch()
        with pc, ps, tempfile.TemporaryDirectory() as td:
            plan = write_plan(td, [dict(VALID, allowed_paths=["scripts/a.py"])])
            mpath = Path(td) / "m.json"
            code, out = run_cli(["launch", "--plan", str(plan), "--dry-run",
                                 "--manifest", str(mpath)])
            self.assertEqual(code, 0)
            self.assertEqual(claims, [])
            self.assertIn("--dry-run", subs[0])
            doc = json.loads(mpath.read_text(encoding="utf-8"))
            self.assertTrue(doc["dryRun"])
            self.assertEqual(doc["workers"][0]["run_id"], RID_A)
            self.assertEqual(out["manifest"], str(mpath))
    def test_edit_claims_then_delegate_and_claim_conflict_skips(self):
        pc, ps, claims, subs = self._patch()
        with pc, ps, tempfile.TemporaryDirectory() as td:
            plan = write_plan(td, [
                dict(VALID, title="e", allowed_paths=["scripts/a.py"]),
                dict(VALID, title="r", access="read-only",
                     allowed_paths=[])])
            code, out = run_cli(["launch", "--plan", str(plan),
                                 "--store", r"X:\store",
                                 "--manifest", str(Path(td) / "m.json")])
            self.assertEqual(code, 0)
            self.assertEqual(len(claims), 1)  # read-only worker never claims
            self.assertIn("claim-edit", claims[0])
            self.assertIn("--store", claims[0])
            self.assertEqual(len(subs), 2)
        pc2, ps2, claims2, subs2 = self._patch(claim_status="conflict")
        with pc2, ps2, tempfile.TemporaryDirectory() as td:
            plan = write_plan(td, [dict(VALID, allowed_paths=["scripts/a.py"])])
            code, out = run_cli(["launch", "--plan", str(plan),
                                 "--manifest", str(Path(td) / "m.json")])
            self.assertEqual(code, 1)
            self.assertEqual(subs2, [])
            self.assertEqual(out["delegated"][0]["claimStatus"], "conflict")
    def test_invalid_plan_never_launches(self):
        with mock.patch.object(fleet, "run_process",
                               lambda *a, **k: self.fail("no claim")), \
             mock.patch.object(fleet, "run_devin_sub",
                               lambda *a, **k: self.fail("no delegate")), \
             tempfile.TemporaryDirectory() as td:
            plan = write_plan(td, [
                dict(VALID, title="a", allowed_paths=["scripts/x.py"]),
                dict(VALID, title="b", allowed_paths=["scripts/x.py"])])
            code, out = run_cli(["launch", "--plan", str(plan),
                                 "--manifest", str(Path(td) / "m.json")])
            self.assertEqual(code, 1)
            self.assertEqual(out["reason"], "validate_failed")
class RollingAdmissionTests(unittest.TestCase):
    def _tasks(self, count):
        return [dict(VALID, title="roll-%d" % i, worker="roll-%d" % i,
                     allowed_paths=["scripts/roll_%d.py" % i])
                for i in range(count)]
    def test_fake_clock_rolls_at_most_four_starts_per_window(self):
        pc, ps, _claims, subs = LaunchTests._patch(self)
        now, slept = [100.0], []
        def clock():
            return now[0]
        def sleep(seconds):
            slept.append(seconds)
            now[0] += seconds
        qs = '{"free_ram_gb":16,"queue_depth":0,"cooldown_hits_lookback":0,"burst_rate_limit_prob":0.2}'
        with pc, ps, mock.patch.object(fleet, "admission_clock", clock),              mock.patch.object(fleet, "admission_sleep", sleep), tempfile.TemporaryDirectory() as td:
            plan = write_plan(td, self._tasks(5))
            code, out = run_cli(["launch", "--plan", str(plan), "--dry-run", "--queue-state", qs,
                                 "--manifest", str(Path(td) / "m.json")])
        self.assertEqual(code, 0, out)
        self.assertEqual(len(subs), 5)
        self.assertEqual(slept, [24.0])
        self.assertEqual(out["admissionPacing"]["startsPerWindow"], 4)
        self.assertGreaterEqual(out["admissionPacing"]["windowSec"], 24.0)
    def test_cooldown_and_low_ram_shrink_rolling_pacing(self):
        tasks = self._tasks(8)
        base = router.rolling_admission_plan(tasks, {"free_ram_gb": 16, "burst_rate_limit_prob": 0.2})
        low = router.rolling_admission_plan(tasks, {"free_ram_gb": 8, "burst_rate_limit_prob": 0.2})
        cool = router.rolling_admission_plan(tasks, {"free_ram_gb": 16, "cooldown_hits_lookback": 2,
                                                     "burst_rate_limit_prob": 0.2})
        self.assertEqual(base["startsPerWindow"], 4)
        self.assertLessEqual(low["startsPerWindow"], 2)
        self.assertLess(cool["startsPerWindow"], base["startsPerWindow"])
        self.assertGreaterEqual(cool["windowSec"], base["windowSec"])
class FreePoolAndIsolationTests(unittest.TestCase):
    def test_automatic_and_explicit_plans_use_canonical_alternate_eligibility(self):
        with mock.patch.object(fleet, "managed_model_id", return_value="swe-2-1-max"), \
                mock.patch.object(router, "managed_candidate_models", return_value=("swe-2-max",)):
            tasks = [dict(VALID, worker="auto", model="auto"),
                     dict(VALID, worker="pinned", model="swe-2-max", allowed_paths=["scripts/bar.py"])]
            for auto_route in (False, True):
                with self.subTest(auto_route=auto_route):
                    norms, issues, conflicts = fleet.validate_plan(
                        tasks, auto_route=auto_route, free_verifier=lambda model: model == "swe-2-max")
                    self.assertEqual((issues, conflicts), ([], []))
                    self.assertEqual({n["worker"]: n["model"] for n in norms},
                                     {"auto": "swe-2-max", "pinned": "swe-2-max"})
                    self.assertFalse(any(n.get("modelBlocked") for n in norms))

    def test_validate_exposes_canonical_model_hold_without_delegating(self):
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(fleet, "managed_model_id", return_value="swe-2-1-max"), \
                mock.patch.object(router, "managed_candidate_models", return_value=("swe-2-max",)), \
                mock.patch.object(router, "verified_free_models", return_value=[]), \
                mock.patch.object(fleet, "run_devin_sub") as delegate:
            plan = write_plan(td, [dict(VALID, model="auto")])
            code, out = run_cli(["validate", "--plan", str(plan)])
            self.assertEqual((code, out["ok"]), (1, False))
            self.assertEqual(out["tasks"][0]["modelBlocked"], "outside_free_pool_blocked")
            code, out = run_cli(["launch", "--plan", str(plan), "--dry-run",
                                 "--manifest", str(Path(td) / "fleet.json")])
            self.assertEqual((code, out["reason"]), (1, "model_admission_hold"))
            delegate.assert_not_called()

    @mock.patch.object(router, "managed_candidate_models", return_value=("swe-2-1-max", "swe-2-max"))
    def test_unverified_pin_stays_on_hold_instead_of_using_primary(self, _eligible):
        task = dict(VALID, model="swe-2-max")
        for auto_route in (False, True):
            with self.subTest(auto_route=auto_route):
                norms, issues, conflicts = fleet.validate_plan(
                    [task], auto_route=auto_route, free_verifier=lambda model: model == "swe-2-1-max")
                self.assertEqual((issues, conflicts), ([], []))
                self.assertEqual(norms[0]["model"], "swe-2-max")
                self.assertEqual(norms[0]["modelBlocked"], "free_model_evidence_needed")

    @mock.patch.object(router, "managed_candidate_models",
                       return_value=("swe-2-1-max", "swe-2-max", "swe-2-flash-max"))
    def test_free_pool_switchback_balances_and_blocks_paid_fallback(self, _eligible):
        tasks = [dict(VALID, title="fp-%d" % i, worker="fp-%d" % i,
                      allowed_paths=["scripts/fp_%d.py" % i]) for i in range(6)]
        qs = {"modelCap": {"swe-2-1-max": 1}, "modelRunning": {"swe-2-1-max": 1},
              "throttledModels": ["swe-2-1-max"]}
        norms, issues, conflicts = fleet.validate_plan(
            tasks, queue_state=qs, free_verifier=lambda model: True)
        self.assertEqual((issues, conflicts), ([], []))
        models = [n["model"] for n in norms]
        self.assertIn("swe-2-max", models)
        self.assertIn("swe-2-flash-max", models)
        self.assertNotIn("swe-2-1-lightning", models)
        qs_cap_only = {"modelCap": {"swe-2-1-max": 3}, "throttledModels": ["swe-2-1-max"]}
        norms_cap, _, _ = fleet.validate_plan(tasks, queue_state=qs_cap_only,
                                              free_verifier=lambda model: True)
        self.assertNotIn("swe-2-1-max", [n["model"] for n in norms_cap])
        norms2, _, _ = fleet.validate_plan(
            tasks, queue_state=qs, free_verifier=lambda model: model != "swe-2-max")
        self.assertNotIn("swe-2-max", [n["model"] for n in norms2])
        bad, bad_issues, _ = fleet.validate_plan([dict(VALID, model="swe-2-1-lightning")])
        self.assertTrue(any("paid_cloud_lightning_blocked" in x for x in bad_issues), bad_issues)
    def test_live_state_concurrency_replaces_fixed_three(self):
        with tempfile.TemporaryDirectory() as td:
            live = Path(td) / "LIVE_STATE.json"
            live.write_text(json.dumps({"devinConfig": {"maxConcurrent": 77, "hardCapAbsolute": 88}}),
                            encoding="utf-8")
            self.assertEqual(router.live_state_max_concurrency(live_state_json=live), 77)
    def test_worktree_boundary_denies_canonical_writes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wt, canon = root / "wt", root / "canon"
            wt.mkdir(); canon.mkdir()
            iso = router.attest_worktree_isolation(wt, canon, wt)
            self.assertTrue(iso["ok"])
            self.assertTrue(iso["isolated"])
            self.assertTrue(iso["canonicalWritesRejected"])
            self.assertEqual(iso["worktreePath"], str(wt.resolve()))
            self.assertEqual(iso["canonicalRoot"], str(canon.resolve()))
            self.assertEqual(iso["writableRoot"], str(wt.resolve()))
            inside = router.check_isolated_write("scripts/x.py", iso)
            self.assertTrue(inside["ok"], inside)
            denied = router.check_isolated_write(canon / "scripts" / "x.py", iso)
            self.assertFalse(denied["ok"])
            self.assertEqual(denied["reason"], "canonical_write_rejected")
            bad = router.attest_worktree_isolation(wt, canon, canon)
            self.assertFalse(bad["ok"])
class SelfGuardTests(unittest.TestCase):
    def test_file_and_function_budgets(self):
        for name in ("devin_fleet_orchestrate.py",
                     "devin_fleet_legacy_finalize.py",
                     "test_devin_fleet_orchestrate.py",
                     "devin_fleet_orchestrate_test_cases.py"):
            src = Path(__file__).resolve().parent / name
            text = src.read_text(encoding="utf-8")
            self.assertLessEqual(len(text.splitlines()), 450, name)
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    self.assertLessEqual(node.end_lineno - node.lineno, 60,
                                         "%s:%s" % (name, node.name))
if __name__ == "__main__":
    unittest.main()
