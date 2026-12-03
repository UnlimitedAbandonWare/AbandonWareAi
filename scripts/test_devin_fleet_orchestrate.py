#!/usr/bin/env python3
"""Offline unit tests for scripts/devin_fleet_orchestrate.py.

All subprocess calls (devin_sub delegate/status, central_exec_coordinator
claim/release, chat_patch_verify_cycle) are mocked: no real Devin worker is
ever spawned and no coordination store is touched.
"""
import ast
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parent))
import devin_fleet_orchestrate as fleet  # noqa: E402
import devin_orch_router as router  # noqa: E402
import devin_fleet_parallel_ext as pext  # noqa: E402
RID_A = "20261125-173130-task-one-abcdef"
RID_B = "20261125-173131-task-two-123456"
VALID = {"title": "fix-flaky-sync", "access": "edit",
         "goal": "fix the flaky sync test in scripts/foo.py now",
         "allowed_paths": ["scripts/foo.py"],
         "acceptance": ["python -B scripts/foo_test.py -> PASS"],
         "context": ""}
def run_cli(argv):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = fleet.main(argv)
    text = buf.getvalue().strip()
    return code, (json.loads(text) if text else None)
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
            [VALID] * 21, max_workers=20)
        self.assertIsNone(norms)
        self.assertIn("max_workers", issues[0])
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
class StatusTests(unittest.TestCase):
    def _manifest(self, td, run_ids=(RID_A, RID_B)):
        doc = {"schema": "devin-fleet-orchestrate/v1",
               "store": r"X:\store",
               "workers": [{"index": i, "worker": "f-w%d" % i,
                            "title": "t%d" % i, "access": "edit",
                            "allowed_paths": ["scripts/%d.py" % i],
                            "run_id": r, "terminal": False,
                            "accepted": None, "released": False}
                           for i, r in enumerate(run_ids)]}
        p = Path(td) / "m.json"
        p.write_text(json.dumps(doc), encoding="utf-8")
        return p
    def _batch(self, terminal_b=True):
        return {"ok": True,
                "runs": [{"run_id": RID_A, "state": "DONE", "terminal": True,
                          "accepted": True, "acceptanceStatus": "PASS"},
                         {"run_id": RID_B, "state": "DONE" if terminal_b
                          else "RUNNING", "terminal": terminal_b,
                          "accepted": terminal_b,
                          "acceptanceStatus": "PASS" if terminal_b
                          else "UNKNOWN"}]}
    def test_compact_rows_and_all_terminal(self):
        with mock.patch.object(fleet, "run_devin_sub",
                               lambda *a, **k: self._batch(False)), \
             tempfile.TemporaryDirectory() as td:
            code, out = run_cli(["status", "--manifest",
                                 str(self._manifest(td))])
            self.assertEqual(code, 0)
            self.assertFalse(out["allTerminal"])
            self.assertEqual(out["runs"][0]["accepted"], True)
        with tempfile.TemporaryDirectory() as td:
            m = Path(td) / "empty.json"
            m.write_text(json.dumps({"workers": [{"worker": "w",
                                                  "access": "read-only",
                                                  "run_id": None}]}),
                         encoding="utf-8")
            code, out = run_cli(["status", "--manifest", str(m)])
            self.assertEqual(code, 1)
            self.assertIn("no run_ids", out["reason"])
    def test_status_reads_duplicate_registration_once(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.object(
            fleet, "run_devin_sub", return_value=self._batch()
        ) as status:
            manifest = self._manifest(td, run_ids=(RID_A, RID_A))
            code, out = run_cli(["status", "--manifest", str(manifest)])
        self.assertEqual(code, 0)
        self.assertEqual(status.call_args.args[0], ["status", "--run-id", RID_A])
        self.assertEqual(len(out["runs"]), 2)

    def test_recovery_reports_the_account_gate_and_preserves_native_start_evidence(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bridge = root / "devin-sub" / "devin_sub.py"
            gate = root / "devin-dispatch" / "ratelimit-cooldown.json"
            gate.parent.mkdir()
            gate.write_text(json.dumps({"scopeVersion": 1, "account": {"active": False, "cooldownUntilUtc": "2999-01-01T00:00:00Z"}, "recovery": {"probePending": True}, "ramp": {"cap": 6}}), encoding="utf-8")
            native = {"ok": True, "runs": [{"run_id": RID_A, "state": "PENDING", "started": False,
                       "returned": False, "terminal": False, "reason": "cpu_wait"}]}
            with mock.patch.object(fleet, "run_devin_sub", return_value=native):
                code, out = run_cli(["status", "--manifest", str(self._manifest(td, run_ids=(RID_A,))),
                                     "--devin-sub", str(bridge), "--recovery"])
        self.assertEqual(code, 0)
        self.assertEqual((out["recovery"]["state"], out["recovery"]["ramp"]["cap"], out["recovery"]["recovery"]["probePending"]), ("account_cooldown_wait", 6, True))
        self.assertFalse(out["runs"][0]["started"])
        self.assertEqual(out["runs"][0]["reasonCode"], "cpu_wait")

    def test_cooldown_expiry_and_confirmed_recovery_are_distinct(self):
        from datetime import datetime, timezone
        import devin_fleet_parallel_ext as ext
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bridge = root / "devin-sub" / "devin_sub.py"
            gate = root / "devin-dispatch" / "ratelimit-cooldown.json"
            gate.parent.mkdir()
            deadline = "2026-01-01T00:00:00Z"
            now = datetime(2026, 1, 2, tzinfo=timezone.utc)
            for recovered, expected in [("2025-01-01T00:00:00Z", "account_recovery_unconfirmed"),
                                         (deadline, "account_recovery_confirmed")]:
                gate.write_text(json.dumps({"scopeVersion": 1,
                    "account": {"cooldownUntilUtc": deadline, "recoveredUntilUtc": recovered}, "models": {
                    "swe-2-1-max": {"cooldownUntilUtc": deadline}}}), encoding="utf-8")
                states = ext.account_admission_status(bridge, now, ("swe-2-1-max",))
                self.assertEqual((states["state"], states["models"]["swe-2-1-max"]["state"]),
                                 (expected, "model_recovery_unconfirmed"))

class FinalizeTests(unittest.TestCase):
    def _manifest(self, td):
        return StatusTests._manifest(self, td)
    def test_terminal_releases_claims_and_updates_manifest(self):
        seen = []
        def fake_proc(argv, timeout=180):
            seen.append(list(argv))
            return {"status": "released", "exit": 0}
        with mock.patch.object(fleet, "run_process", fake_proc), \
             mock.patch.object(fleet, "run_devin_sub",
                               lambda *a, **k: StatusTests._batch(self)), \
             tempfile.TemporaryDirectory() as td:
            m = self._manifest(td)
            code, out = run_cli(["finalize", "--manifest", str(m)])
            self.assertEqual(code, 0)
            self.assertTrue(out["allTerminal"])
            self.assertEqual(out["released"], ["f-w0", "f-w1"])
            self.assertEqual([a[3] for a in seen], ["release-edit"] * 2)
            self.assertEqual(out["verifyChat"]["status"], "skipped")
            doc = json.loads(m.read_text(encoding="utf-8"))
            self.assertTrue(all(w["released"] for w in doc["workers"]))
    def test_open_workers_block_verify_but_done_claims_release(self):
        def fake_proc(argv, timeout=180):
            return {"status": "released", "exit": 0}
        with mock.patch.object(fleet, "run_process", fake_proc), \
             mock.patch.object(fleet, "run_devin_sub",
                               lambda *a, **k: self._batch_false()), \
             tempfile.TemporaryDirectory() as td:
            code, out = run_cli(["finalize", "--manifest",
                                 str(self._manifest(td)), "--verify-chat"])
            self.assertEqual(code, 1)
            self.assertEqual(out["released"], ["f-w0"])
            self.assertEqual(out["stillOpen"], ["f-w1"])
            self.assertEqual(out["verifyChat"]["reason"], "edit_workers_open")
    def _batch_false(self):
        return StatusTests._batch(self, terminal_b=False)
    def test_verify_chat_missing_and_ran(self):
        def fake_proc(argv, timeout=180):
            if "release-edit" in argv:
                return {"status": "released", "exit": 0}
            return {"status": "ok", "exit": 0}
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "absent.py"
            with mock.patch.object(fleet, "VERIFY_CYCLE", missing), \
                 mock.patch.object(fleet, "run_process", fake_proc), \
                 mock.patch.object(fleet, "run_devin_sub",
                                   lambda *a, **k: self._batch_true()):
                code, out = run_cli(["finalize", "--manifest",
                                     str(self._manifest(td)),
                                     "--verify-chat"])
                self.assertEqual(code, 1)
                self.assertEqual(out["verifyChat"]["status"],
                                 "missing_script")
            real = Path(td) / "chat_patch_verify_cycle.py"
            real.write_text("print('{}')\n", encoding="utf-8")
            seen = []
            def cap_proc(argv, **kw):
                seen.append(argv)
                return fake_proc(argv, **kw)
            with mock.patch.object(fleet, "VERIFY_CYCLE", real), \
                 mock.patch.object(fleet, "run_process", cap_proc), \
                 mock.patch.object(fleet, "run_devin_sub",
                                   lambda *a, **k: self._batch_true()):
                code, out = run_cli(["finalize", "--manifest",
                                     str(self._manifest(td)),
                                     "--verify-chat"])
                self.assertEqual(code, 0)
                self.assertEqual(out["verifyChat"]["status"], "ran")
                self.assertEqual(out["verifyChat"]["exit"], 0)
                vc = [a for a in seen if "chat_patch_verify_cycle.py" in str(a)]
                self.assertTrue(vc and "--target" in vc[0] and "main" in vc[0], vc)
    def _batch_true(self):
        return StatusTests._batch(self, terminal_b=True)
    def test_verify_chat_uses_manifest_store_and_honors_the_scheduled_owner(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            default_store = root / "var/central-coord"
            auto_state = root / "var/chat-vibe-refresh/automatic/state.json"
            auto_state.parent.mkdir(parents=True)
            auto_state.write_text('{"target":"main"}', encoding="utf-8")
            for store in (default_store, root / "custom-store"):
                with self.subTest(store=store), mock.patch.object(
                    fleet, "REPO_ROOT", root
                ), mock.patch.object(fleet, "DEFAULT_STORE", default_store), mock.patch.object(
                    fleet, "run_devin_sub", return_value=self._batch_true()
                ), mock.patch.object(pext, "observe_verified_tickets", return_value=[], create=True) as observed, \
                    mock.patch.object(fleet, "run_verify_cycle", return_value={
                        "status": "ran", "exit": 0, "verifiedTicketIds": ["ticket-f-w0", "ticket-f-w1"]
                    }) as verify:
                    m = self._manifest(td)
                    doc = json.loads(m.read_text(encoding="utf-8"))
                    doc["store"] = str(store)
                    for worker in doc["workers"]:
                        worker.update(released=True, verifyTicketId="ticket-" + worker["worker"])
                    m.write_text(json.dumps(doc), encoding="utf-8")
                    code, out = run_cli(["finalize", "--manifest", str(m), "--verify-chat"])
                    if store == default_store:
                        self.assertEqual(code, 1)
                        self.assertEqual(out["verifyChat"]["status"], "queued")
                        verify.assert_not_called()
                        observed.return_value = ["ticket-f-w0", "ticket-f-w1"]
                        code, out = run_cli(["finalize", "--manifest", str(m), "--verify-chat"])
                        self.assertEqual(code, 0)
                        self.assertEqual(out["verifyChat"]["status"], "observed")
                        verify.assert_not_called()
                    else:
                        self.assertEqual(code, 0)
                        verify.assert_called_once_with(
                            target="main", store=str(store), ticket_ids=["ticket-f-w0", "ticket-f-w1"]
                        )
                    self.assertEqual(len(out["verifyChat"]["ticketIds"]), 2)
    def test_dry_run_releases_without_mutating(self):
        with mock.patch.object(fleet, "run_process",
                               lambda *a, **k: self.fail("no proc")), \
             mock.patch.object(fleet, "run_devin_sub",
                               lambda *a, **k: self._batch_true()), \
             tempfile.TemporaryDirectory() as td:
            m = self._manifest(td)
            code, out = run_cli(["finalize", "--manifest", str(m),
                                 "--dry-run"])
            self.assertEqual(code, 0)
            self.assertEqual(out["released"], ["f-w0", "f-w1"])
            doc = json.loads(m.read_text(encoding="utf-8"))
            self.assertFalse(any(w["released"] for w in doc["workers"]))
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
    def test_free_pool_switchback_balances_and_blocks_paid_fallback(self):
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
                     "test_devin_fleet_orchestrate.py"):
            src = Path(__file__).resolve().parent / name
            text = src.read_text(encoding="utf-8")
            self.assertLessEqual(len(text.splitlines()), 450, name)
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    self.assertLessEqual(node.end_lineno - node.lineno, 60,
                                         "%s:%s" % (name, node.name))
if __name__ == "__main__":
    unittest.main()
