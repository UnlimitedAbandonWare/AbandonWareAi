#!/usr/bin/env python3
"""Offline unit tests for scripts/devin_orch_router.py and fleet auto-routing."""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import devin_fleet_orchestrate as fleet  # noqa: E402
import devin_fleet_parallel_ext as parallel  # noqa: E402
import devin_orch_router as router  # noqa: E402


class RollingSubmissionTests(unittest.TestCase):
    def _run_batches(self, *, count=20, first_duration=50.0, wall_shift=0.0,
                     failure=None, backoff=0.0):
        elapsed, wall_offset = 0.0, 1000.0
        starts, sizes, submitted = [], [], []
        tasks = [{"index": i, "worker": f"w{i}"} for i in range(count)]

        def sleep(seconds):
            nonlocal elapsed
            self.assertGreater(seconds, 0)
            elapsed += seconds

        def delegate(group, args, cap):
            nonlocal elapsed, wall_offset
            starts.append(elapsed)
            sizes.append(len(group))
            submitted.extend(row["index"] for row in group)
            rows = [dict(row, delegated=True, run_id=f"r{row['index']}", state="PENDING") for row in group]
            if len(starts) == 1:
                elapsed += first_duration
                wall_offset += wall_shift
                rows[0].update(failure or {})
            return rows

        governor = router._governor_mod()
        with (mock.patch("time.monotonic", side_effect=lambda: elapsed),
              mock.patch("time.time", side_effect=lambda: wall_offset + elapsed),
              mock.patch.object(router, "managed_primary_model", return_value="swe-2-1-max"),
              mock.patch.object(router, "assign_free_pool_models", side_effect=lambda group, *a, **k: (group, {})),
              mock.patch.object(parallel, "parallel_claim_and_delegate", side_effect=delegate),
              mock.patch.object(governor, "compute_backoff_delay", return_value={"delaySec": backoff})):
            rows = router.rolling_parallel_launch(
                tasks, SimpleNamespace(rolling_max_starts=8, rolling_window_sec=24.0,
                                       queue_state={"free_ram_gb": 32.0}),
                sleep=sleep)
        return starts, sizes, submitted, rows

    def test_late_response_does_not_collapse_next_window(self):
        starts, sizes, submitted, rows = self._run_batches()
        self.assertEqual(starts, [0.0, 50.0, 74.0])
        self.assertEqual(sizes, [8, 8, 4])
        self.assertEqual(submitted, list(range(20)))
        self.assertEqual([row["run_id"] for row in rows], [f"r{i}" for i in range(20)])

    def test_transient_backoff_begins_when_response_is_observed(self):
        failure = {"delegated": False, "state": "FAILED", "reason": "command_timeout"}
        starts, _, submitted, rows = self._run_batches(failure=failure, backoff=11.0)
        self.assertEqual(starts, [0.0, 61.0, 85.0])
        self.assertEqual(submitted, list(range(20)))
        self.assertEqual(rows[0]["failureClass"], "LOCAL_TIMEOUT")
        self.assertEqual(rows[0]["run_id"], "r0")

    def test_short_backoff_cannot_shorten_submission_window(self):
        failure = {"delegated": False, "state": "FAILED", "reason": "connectionreset"}
        starts, _, _, rows = self._run_batches(first_duration=2.0, failure=failure, backoff=11.0)
        self.assertEqual(starts, [0.0, 24.0, 48.0])
        self.assertEqual(rows[0]["failureClass"], "NETWORK_ERROR")

    def test_wall_clock_change_does_not_affect_submission_windows(self):
        for shift in (-120.0, 120.0):
            with self.subTest(shift=shift):
                starts, _, _, _ = self._run_batches(first_duration=2.0, wall_shift=shift)
                self.assertEqual(starts, [0.0, 24.0, 48.0])

    def test_small_plans_submit_each_worker_once(self):
        for count, expected_sizes in ((1, [1]), (5, [5]), (10, [8, 2])):
            with self.subTest(count=count):
                _, sizes, submitted, rows = self._run_batches(count=count)
                self.assertEqual(sizes, expected_sizes)
                self.assertEqual(submitted, list(range(count)))
                self.assertTrue(all(row["state"] == "PENDING" for row in rows))

    def test_uncertain_registration_keeps_existing_id_without_replay(self):
        failure = {"delegated": False, "state": "DELIVERY_UNKNOWN", "reason": "registration_unknown"}
        starts, _, submitted, rows = self._run_batches(failure=failure)
        self.assertEqual(starts, [0.0, 50.0, 74.0])
        self.assertEqual(submitted, list(range(20)))
        self.assertEqual(rows[0]["run_id"], "r0")
        self.assertEqual(rows[0]["failureClass"], "AMBIGUOUS_DELIVERY")
        self.assertTrue(all(row["state"] == "PENDING" for row in rows[1:]))

    def test_confirmed_http_stop_keeps_registered_id_and_defers_later_batches(self):
        for status, expected in ((401, "AUTH_ERROR"), (403, "AUTH_ERROR"), (429, "RATE_LIMIT")):
            with self.subTest(status=status):
                failure = {"httpStatus": status, "reason": "dispatch_receipt"}
                starts, _, submitted, rows = self._run_batches(failure=failure)
                self.assertEqual(starts, [0.0])
                self.assertEqual(submitted, list(range(8)))
                self.assertEqual(rows[0]["failureClass"], expected)
                self.assertEqual(rows[0]["run_id"], "r0")
                self.assertTrue(rows[0]["delegated"])
                self.assertTrue(all(row["state"] == "DEFERRED_CIRCUIT_OPEN" for row in rows[8:]))


class RouterUnitTests(unittest.TestCase):
    def test_difficulty_and_model_routing_by_nature(self):
        ro = router.route_task({
            "title": "audit logs", "access": "read-only", "allowed_paths": [],
            "goal": "inspect session telemetry logs safely", "acceptance": ["exit 0"],
        })
        self.assertEqual(ro["model"], "swe-2-1-max")
        self.assertEqual(ro["difficulty"], "low")
        self.assertEqual(ro["priority"], 2)

        java_edit = router.route_task({
            "title": "fix workflow", "access": "edit", "priority": "P0",
            "allowed_paths": ["main/java/com/example/lms/service/ChatWorkflow.java"],
            "goal": "repair workflow prompt build", "acceptance": ["test -> PASS"],
        })
        self.assertEqual(java_edit["model"], "swe-2-1-max")
        self.assertEqual(java_edit["difficulty"], "high")
        self.assertEqual(java_edit["priority"], 0)

        single_doc = router.route_task({
            "title": "doc update", "access": "edit",
            "allowed_paths": ["docs/agents-rules/DEMO1-ROUTING-TABLE.md"],
            "goal": "update routing table", "acceptance": ["grep PASS"],
        })
        self.assertEqual(single_doc["model"], "swe-2-1-max")
        self.assertEqual(single_doc["difficulty"], "low")

    def test_order_workers_puts_p0_before_p1_and_p2(self):
        ordered = router.order_workers_for_launch([
            {"worker": "w-ro", "index": 0, "access": "read-only", "priority": 2, "model": "swe-2-flash-max"},
            {"worker": "w-p0", "index": 1, "access": "edit", "priority": 0, "model": "swe-2-max"},
            {"worker": "w-p1", "index": 2, "access": "edit", "priority": 1, "model": "swe-2-flash-max"},
        ])
        self.assertEqual([w["worker"] for w in ordered], ["w-p0", "w-p1", "w-ro"])

    def test_failure_reallocation_respects_no_429_retry(self):
        prelaunch = router.classify_failure_action(
            {"worker": "w1", "state": "PENDING", "pid": 0},
            {"state": "PENDING", "reason": "model_cooldown_wait", "pid": 0, "devin_run_dir": ""},
        )
        self.assertEqual(prelaunch["action"], "WAIT_IN_FLIGHT")
        self.assertFalse(prelaunch["retrySafe"])

        for reason in ("ratelimit_cooldown", "HTTP 429 rate limit", "401 unauthorized", "403 forbidden"):
            blocked = router.classify_failure_action(
                {"worker": "w-no-retry", "state": "PENDING", "pid": 0},
                {"state": "PENDING", "reason": reason, "pid": 0, "devin_run_dir": ""},
            )
            self.assertEqual(blocked["action"], "HOLD_RATELIMIT_NEEDS_CONFIRM", reason)
            self.assertFalse(blocked["retrySafe"])
            self.assertNotEqual(blocked["target"], "swe-2-flash-max")

        admitted = {"worker": "w1-queued", "run_id": "r1", "state": "PENDING",
                    "reason": "model_cooldown_wait"}
        for reason in ("model_cooldown_wait", "free_capacity_wait", "free_recovery_wait",
                       "claim_conflict: scoped lease"):
            waiting = router.classify_failure_action(admitted, {"state": "PENDING", "reason": reason})
            self.assertEqual(waiting["action"], "WAIT_IN_FLIGHT")
            self.assertFalse(waiting["retrySafe"])
        for row in (None, {"state": "UNKNOWN", "reason": "unknown_run_id"}):
            held = router.classify_failure_action(admitted, row)
            self.assertEqual(held["action"], "HOLD_STATUS_UNOBSERVED")
            self.assertFalse(held["retrySafe"])

        pacing = router.classify_failure_action(
            {"worker": "w1b", "state": "PENDING", "pid": 0},
            {"state": "PENDING", "reason": "free_pacing_wait", "pid": 0, "devin_run_dir": ""},
        )
        self.assertEqual(pacing["action"], "WAIT_IN_FLIGHT")

        started_429 = router.classify_failure_action(
            {"worker": "w2", "state": "NEEDS_CONFIRM", "pid": 99},
            {"state": "NEEDS_CONFIRM", "verdict": "RATE_LIMITED",
             "reason": "rate_limit_no_replay", "devin_run_dir": "D:/runs/x"},
        )
        self.assertEqual(started_429["action"], "HOLD_RATELIMIT_NEEDS_CONFIRM")
        self.assertFalse(started_429["retrySafe"])

    def test_free_pool_blocks_inactive_models_with_free_evidence_and_preserves_holds(self):
        explicit = [{"worker": "legacy", "model": "swe-2-max"}]
        for queue in ({}, {"throttledModels": ["swe-2-max"]},
                      {"models": {"swe-2-max": {"cooldownUntilUtc": "2999-01-01T00:00:00Z"}}}):
            with self.subTest(queue=queue):
                out, meta = router.assign_free_pool_models(
                    explicit, queue, primary="swe-2-1-max", verifier=lambda model: True)
                self.assertEqual(out[0]["model"], "swe-2-max")
                self.assertEqual(out[0]["modelBlocked"], "outside_free_pool_blocked")
                self.assertEqual(meta["assignments"], {})

        out, meta = router.assign_free_pool_models(
            [{"worker": "auto"}], {"account": {"cooldownUntilUtc": "2999-01-01T00:00:00Z"}},
            primary="swe-2-1-max", verifier=lambda model: True)
        self.assertEqual(out[0]["model"], "swe-2-1-max")
        self.assertEqual(meta["globalModelHold"], "account-cooldown-active")

        auto_primary, _meta = router.assign_free_pool_models(
            [{"worker": "auto-primary", "model": "swe-2-1-max"}],
            {"throttledModels": ["swe-2-1-max"]},
            primary="swe-2-1-max", verifier=lambda model: True)
        self.assertEqual(auto_primary[0]["model"], "swe-2-1-max")
        self.assertEqual(auto_primary[0]["modelRouteReason"], "free-pool-exhausted-primary-pending")

        tasks = [{"worker": "auto"}, {"worker": "legacy-flash", "model": "swe-2-flash-max"}]
        out, meta = router.assign_free_pool_models(
            tasks, {"hardBlockedAllModels": True, "throttledModels": ["swe-2-1-max"]},
            primary="swe-2-1-max", verifier=lambda model: True)
        self.assertEqual(out[0]["model"], "swe-2-1-max")
        self.assertEqual(out[1]["modelBlocked"], "outside_free_pool_blocked")
        self.assertEqual(meta["globalModelHold"], "hard-blocked-all-models")
        self.assertNotIn("swe-2-flash-max", meta["assignments"].values())

    def test_recommend_model_uses_managed_primary_and_valid_policy_selection(self):
        with mock.patch.object(router, "managed_model_id", return_value="swe-2-1-max"):
            model, reason = router.recommend_model({"access": "read-only"})
            self.assertEqual(model, "swe-2-1-max")
            self.assertTrue(reason.startswith("managed-primary-"))

        policy = {
            "maxUntilExclusive": "2026-12-09T08:00:00Z",
            "flashUntilExclusive": "2026-12-09T08:00:00Z",
            "maxModels": ["swe-2-max"],
            "flashModels": ["swe-2-flash-max"],
            "fallbackModels": ["swe-2-1-max"],
            "paidFallback": False,
        }
        catalog = {"families": [{"family_uid": "swe-2", "variants": [
            {"model_uid": "swe-2-max", "cost_tier": "Free"},
        ]}]}
        now = datetime(2026, 11, 30, tzinfo=timezone.utc)
        model, _reason = router.recommend_model(
            {"access": "edit"}, primary="swe-2-1-max",
            free_policy=policy, free_catalog=catalog, now=now)
        self.assertEqual(model, "swe-2-1-max")

        model, reason = router.recommend_model(
            {"access": "edit", "model": "swe-2-max"}, primary="swe-2-1-max",
            verifier=lambda candidate: False)
        self.assertEqual(model, "swe-2-max")
        self.assertEqual(reason, "explicit-managed-model-held")

    def test_reverified_model_can_take_new_work_only_outside_account_recovery(self):
        tasks = [{"worker": "auto"}, {"worker": "pinned", "model": "swe-2-max"}]
        caps = {"swe-2-1-max": 0, "swe-2-max": 1}
        with mock.patch.object(router, "managed_candidate_models", return_value=("swe-2-1-max", "swe-2-max")):
            out, _ = router.assign_free_pool_models(tasks[:1], {"modelCaps": caps}, verifier=lambda _: True)
            self.assertEqual(out[0]["model"], "swe-2-max")
            out, _ = router.assign_free_pool_models(tasks[1:], {"modelCaps": caps}, verifier=lambda _: True)
            self.assertEqual(out[0]["model"], "swe-2-max")
            self.assertEqual(out[0]["modelRouteReason"], "explicit-verified-model")
            out, meta = router.assign_free_pool_models(
                tasks[:1], {"modelCap": 0, "reason": "free_recovery_wait"}, verifier=lambda _: True)
            self.assertEqual(out[0]["model"], "swe-2-1-max")
            self.assertEqual(meta["globalModelHold"], "account-recovery-hold")

    def test_rolling_admission_clamps_negative_cooldown_and_hard_blocked_parallelism(self):
        tasks = [{"worker": "w%d" % i, "access": "read-only", "allowed_paths": []} for i in range(4)]
        base = router.rolling_admission_plan(
            tasks, {"free_ram_gb": 16, "cooldownHits": 0, "burst_rate_limit_prob": 0.2})
        negative = router.rolling_admission_plan(
            tasks, {"free_ram_gb": 16, "cooldownHits": -4, "burst_rate_limit_prob": 0.2})
        self.assertEqual(negative["cooldownHits"], 0)
        self.assertEqual(negative["startsPerWindow"], base["startsPerWindow"])

        hard = router.rolling_admission_plan(
            tasks, {"free_ram_gb": 16, "hardBlockedAllModels": True, "burst_rate_limit_prob": 0.2})
        self.assertTrue(hard["hardBlockedAllModels"])
        self.assertEqual(hard["startsPerWindow"], 1)
        self.assertEqual(len({row["wave"] for row in hard["entries"]}), len(tasks))
        self.assertGreaterEqual(hard["entries"][1]["startsAfterSec"], hard["windowSec"])

    def test_sol_digest_written_compactly(self):
        manifest = {"fleetId": "t26", "workers": [
            {"worker": "w1", "run_id": "r1", "access": "edit", "model": "swe-2-max"},
            {"worker": "w2", "run_id": "r2", "access": "read-only", "model": "swe-2-flash-max"},
        ]}
        rollup = {"packetBytes": 900, "workers": [
            {"worker": "w1", "packet": {"changedFiles": [{"path": "scripts/a.py", "sha256": "abc1234567890"}]}}
        ]}
        by_id = {
            "r1": {"state": "DONE", "accepted": True, "modelArg": "swe-2-max"},
            "r2": {"state": "NEEDS_CONFIRM", "accepted": False, "reason": "rate_limit_no_replay", "devin_run_dir": "d"},
        }
        with tempfile.TemporaryDirectory() as td:
            md_path = Path(td) / "SOL_DIGEST.md"
            meta = router.write_sol_digest(md_path, manifest, rollup=rollup, by_id=by_id)
            self.assertLess(meta["mdBytes"], 2048)
            self.assertTrue(md_path.is_file())
            self.assertTrue(md_path.with_suffix(".json").is_file())
            self.assertIn("HOLD_RATELIMIT_NEEDS_CONFIRM", md_path.read_text(encoding="utf-8"))


class PassiveRollupTests(unittest.TestCase):
    ids = ["20261228-120000-w%d-abc123" % n for n in range(3)]

    def receipt(self, rid):
        return {"run_id": rid, "ok": True, "state": "DONE", "accepted": True,
                "acceptanceStatus": "PASS", "result_dir": "runs/" + rid,
                "result_json": {"status": "DONE", "summary": "private summary",
                                "acceptance": [{"check": "case", "result": "PASS",
                                                "evidence": "main/java/Fixture.java:23 private detail"}]}}

    def test_passive_readback_uses_one_status_for_missing_paths_and_rejects_stale_success(self):
        a, b, c = self.ids
        replies = [self.receipt(i) for i in self.ids]
        for row in replies:
            row.pop("result_dir")
        replies[1]["ok"] = False
        replies[2]["state"] = "PENDING"
        status = {"runs": [{"run_id": a, "result_dir": "runs/" + a}]}
        with mock.patch.object(fleet, "run_devin_sub", side_effect=[{"ok": True, "results": replies}, status]) as call:
            result = parallel.collect_results(self.ids)
        self.assertEqual([args.args[0][0] for args in call.call_args_list], ["result", "status"])
        self.assertEqual(call.call_args_list[-1].args[0], ["status", "--run-id", a])
        self.assertEqual(result["runs"][0]["result_dir"], "runs/" + a)
        self.assertFalse(result["allAccepted"])
        self.assertEqual([row["accepted"] for row in result["runs"]], [True, False, False])

    def test_reuse_requires_current_bound_result_and_strict_boolean(self):
        rid = self.ids[0]
        row = self.receipt(rid)
        row.pop("result_dir")
        with tempfile.TemporaryDirectory() as td:
            path = Path(td).resolve() / "data/agent-handoff/devin-sub" / rid
            path.mkdir(parents=True)
            target = path / "result.json"
            target.write_text(json.dumps(row["result_json"]), encoding="utf-8")
            job = dict(worker="w", run_id=rid, access="read-only", resultDir=str(path),
                       resultSha256=fleet.progress.result_digest(row["result_json"]))
            reply = {"ok": True, "results": [row]}
            with mock.patch.object(fleet, "run_devin_sub", side_effect=[reply]) as call:
                matched = parallel.collect_results([rid], workers=[job], repo_root=td)
            call.assert_called_once_with(["result", "--max-chars", "0", "--run-id", rid], None)
            self.assertEqual(matched["runs"][0]["result_dir"], str(path))
            target.write_text("{}", encoding="utf-8")
            with mock.patch.object(fleet, "run_devin_sub", side_effect=[reply, {"runs": []}]) as call:
                stale = parallel.collect_results([rid], workers=[job], repo_root=td)
            self.assertIsNone(stale["runs"][0]["result_dir"])
            self.assertEqual(call.call_count, 2)
            row["accepted"] = "false"
            with mock.patch.object(fleet, "run_devin_sub", side_effect=[reply, {"runs": []}]):
                self.assertFalse(parallel.collect_results([rid])["allAccepted"])

    def test_one_passive_call_preserves_order_and_suppresses_duplicate_receipts(self):
        a, b, c = self.ids
        reply = {"ok": True, "results": [self.receipt(i) for i in (b, a, b, "foreign")]}
        with mock.patch.object(fleet, "run_devin_sub", return_value=reply) as call:
            result = parallel.collect_results([a, b, c, a])
        call.assert_called_once_with(["result", "--max-chars", "0", *fleet.progress.run_id_args(self.ids)], None)
        self.assertEqual([row["run_id"] for row in result["runs"]], self.ids)
        self.assertEqual([bool(row["accepted"]) for row in result["runs"]], [True, False, False])
        self.assertFalse(result["ok"] or result["allTerminal"] or result["allAccepted"])

    def test_failed_batch_never_replays_or_promotes_rows(self):
        for error in (TimeoutError(), {"ok": False, "reason": "provider_http_429",
                                      "results": [self.receipt(i) for i in self.ids]}):
            with mock.patch.object(fleet, "run_devin_sub", side_effect=[error]) as call:
                result = parallel.collect_results(self.ids)
            self.assertEqual(call.call_count, 1)
            self.assertFalse(result["ok"] or result["allAccepted"])

    def test_read_only_locator_is_bound_and_does_not_leak_text(self):
        replies = [self.receipt(i) for i in self.ids]
        workers = [dict(worker="w%d" % n, access="read-only", run_id=r["run_id"],
                        resultSha256=fleet.progress.result_digest(r["result_json"]))
                   for n, r in enumerate(replies)]
        workers[1]["resultSha256"] = "0" * 64
        workers[2]["access"] = "edit"
        by_id = {r["run_id"]: r for r in replies}
        with mock.patch.object(fleet, "run_devin_sub", return_value={"ok": True, "results": replies}), \
                mock.patch.object(parallel.rebalancer, "_locate_via_devin_sub_ledger", return_value=None):
            roll = parallel.evidence_rollup(workers, packet_builder=lambda *_: {})
        doc = {"workers": workers}
        digest = router.build_fleet_digest(doc, roll, by_id)
        md = router.render_sol_digest_md(digest)
        self.assertEqual([r["worker"] for r in digest["readOnlyEvidence"]], ["w0"])
        self.assertIn("Fixture.java:23", md)
        self.assertIn(self.ids[0], md)
        self.assertNotIn("private", md + json.dumps(digest))
        by_id[self.ids[0]] = {"state": "PENDING", "accepted": False}
        self.assertFalse(router.build_fleet_digest(doc, roll, by_id).get("readOnlyEvidence"))


class FleetAutoRouteIntegrationTests(unittest.TestCase):
    def test_validate_auto_route_and_reallocate_cli(self):
        plan_doc = {"tasks": [
            {"worker": "w-ro", "title": "audit one", "access": "read-only",
             "goal": "inspect scripts logging carefully", "allowed_paths": [],
             "acceptance": ["exit 0"]},
            {"worker": "w-fix", "title": "fix blocker", "access": "edit", "priority": "P0",
             "goal": "fix failing unit test suite cleanly",
             "allowed_paths": ["scripts/a.py", "scripts/b.py"],
             "acceptance": ["unittest -> OK"]},
        ]}
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "plan.json"
            p.write_text(json.dumps(plan_doc), encoding="utf-8")
            buf = io.StringIO()
            with mock.patch.object(fleet, "managed_model_id", return_value="swe-2-1-max"), redirect_stdout(buf):
                rc = fleet.main(["validate", "--plan", str(p), "--auto-route"])
            out = json.loads(buf.getvalue())
            self.assertEqual(rc, 0)
            self.assertEqual([t["worker"] for t in out["tasks"]], ["w-fix", "w-ro"])
            self.assertEqual([task["model"] for task in out["tasks"]], ["swe-2-1-max", "swe-2-1-max"])

            m = Path(td) / "m.json"
            m.write_text(json.dumps({
                "fleetId": "demo", "workers": [{"worker": "w-fix", "run_id": "20261126-000001-fix-abcdef", "access": "edit"}]
            }), encoding="utf-8")
            buf2 = io.StringIO()
            with mock.patch.object(fleet, "run_devin_sub", return_value={
                "ok": True, "runs": [{"run_id": "20261126-000001-fix-abcdef", "state": "DONE", "accepted": True}]
            }), redirect_stdout(buf2):
                rc2 = fleet.main(["reallocate", "--manifest", str(m)])
            out2 = json.loads(buf2.getvalue())
            self.assertEqual(rc2, 0)
            self.assertEqual(out2["actionCounts"], {"KEEP_ACCEPTED": 1})

            buf3 = io.StringIO()
            with mock.patch.object(fleet, "run_devin_sub", return_value={
                "ok": False, "runs": [{"run_id": "20261126-000001-fix-abcdef",
                                       "state": "UNKNOWN", "reason": "unknown_run_id"}]
            }), redirect_stdout(buf3):
                rc3 = fleet.main(["reallocate", "--manifest", str(m)])
            self.assertEqual(rc3, 1)
            self.assertEqual(json.loads(buf3.getvalue())["actionCounts"],
                             {"HOLD_STATUS_UNOBSERVED": 1})

    def test_rolling_admission_floor_and_parallel_tiebreak_and_cooldown_decay(self):
        from scripts.orch.contracts import TaskDescriptor
        from scripts.orch.dyn.pacing_hazard import compare_execution_modes
        tasks = [{"worker": f"w{i}", "access": "read-only", "allowed_paths": []} for i in range(8)]
        plan = router.rolling_admission_plan(tasks, queue_state={"free_ram_gb": 64, "cooldownHits": 2, "burst_rate_limit_prob": 0.2})
        self.assertEqual(plan["maxStartsPerWindow"], 8)
        self.assertGreaterEqual(plan["startsPerWindow"], 2)
        descs = [TaskDescriptor.normalize(t, i) for i, t in enumerate(tasks[:4])]
        cmp_res = compare_execution_modes(descs, free_ram_gb=64.0, burst_rate_limit_prob=0.05)
        self.assertNotEqual(cmp_res["recommended_mode"], "SEQUENTIAL_CHAIN")
        cap_state = router.model_capacity_state({"modelCaps": {"swe-2-1-max": 20}, "admissionSource": "test-src"})
        self.assertEqual(cap_state["admissionSource"], "test-src")


class PositiveToolReuseTests(unittest.TestCase):
    def test_handler_failure_counts_only_the_invoked_tool_and_client(self):
        import awx_mcp_toolbox as toolbox
        from tool_usage_history import summarize_tool_usage
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "audit.jsonl"
            payload = dict(audit_log=str(path), client="codex", capability="read_audit", body="never-log")
            with mock.patch.object(toolbox, "schema", side_effect=ValueError("private-error")), \
                    mock.patch.object(toolbox, "load_payload", return_value=payload), redirect_stdout(io.StringIO()):
                for tool in ("unknown_tool", "schema"):
                    with mock.patch.object(sys, "argv", ["toolbox", tool]):
                        self.assertEqual(toolbox.main(), 1)
            self.assertTrue(path.is_file())
            raw = path.read_text(encoding="utf8")
            self.assertNotIn("never-log", raw)
            self.assertNotIn("private-error", raw)
            row, = summarize_tool_usage(json.loads(line) for line in raw.splitlines())
            self.assertEqual((row["client"], row["id"], row["calls"], row["successRate"]),
                             ("codex", "schema", 1, 0))

    def test_optional_logs_share_one_invocation_and_missing_outcome_stays_unknown(self):
        import awx_mcp_toolbox as toolbox
        import time
        from tool_usage_history import summarize_tool_usage
        with tempfile.TemporaryDirectory() as td:
            logs = [Path(td) / name for name in ("audit.jsonl", "verify.jsonl")]
            payload = dict(audit_log=str(logs[0]), verify_log=str(logs[1]), capability="build")
            for result in ({}, {"ok": False}):
                toolbox.finalize("build.error.mine", payload, result, time.monotonic())
            events = [json.loads(line) for path in logs for line in path.read_text(encoding="utf8").splitlines()]
            self.assertEqual(len(events), 4)
            row, = summarize_tool_usage(events)
            self.assertEqual((row["calls"], row["known"], row["successes"]), (2, 1, 0))

    def test_empty_eligible_set_cannot_be_repopulated_by_usage(self):
        task = {"capability": "search_local", "access": "read-only"}
        usage = [dict(id="rg", capability="search_local", successes=9, known=9, calls=9)]
        class Restricted:
            _SPECS = [{"id": "rg", "capabilities": ["search_local"], "allowed_scope": "localhost"}]

            @staticmethod
            def resolve(capability, scope):
                return []

        route = router.resolve_tool_route(task, registry=Restricted, history={"toolUsage": usage})
        self.assertIsNone(route["primary"])

    def test_usage_is_scoped_to_actual_calls_and_exact_server(self):
        from tool_usage_history import summarize_tool_usage
        base = dict(client="codex", server="awx_mcp_toolbox", capability="build",
                    requestId="task", callId="call", event="call")
        events = [dict(base, toolName=name) for name in ("build.error.mine", "build.error_miner", "build_error_miner")]
        events += [dict(base, toolName="build_error_mine", event="result", ok=True, elapsedMs=15),
                   dict(base, toolName="build_error_mine", event="adopted", accepted=True),
                   dict(base, toolName="build_error_mine", event="mention"),
                   dict(base, toolName="build_error_mine", event="recommendation"),
                   dict(base, toolName="build_error_mine", event="call", attempt=2, ok=False),
                   dict(base, toolName="build_error_mine", event="call", attempt=3),
                   dict(base, toolName="build_error_mine", server="other"),
                   dict(base, toolName="rg", callId=None), dict(base, toolName="rg", callId=None),
                   dict(base, toolName="python", event="mention")]
        rows = summarize_tool_usage(events)
        by_key = {(r["server"], r["id"]): r for r in rows}
        r = by_key["awx_mcp_toolbox", "build_error_mine"]
        self.assertEqual((r["calls"], r["retries"], r["successes"], r["known"], r["adopted"]), (3, 2, 1, 2, 1))
        self.assertEqual((r["mentions"], r["recommendations"], r["p95Ms"]), (1, 1, 15))
        self.assertEqual(by_key["awx_mcp_toolbox", "rg"]["calls"], 2)
        self.assertEqual(by_key["awx_mcp_toolbox", "python"]["calls"], 0)
        self.assertIsNone(by_key["other", "build_error_mine"]["successRate"])
        self.assertEqual(r["next"], {"rg": 1})
        self.assertNotIn("callId", json.dumps(rows))

    def test_adopted_success_breaks_an_otherwise_identical_history_tie(self):
        task = dict(capability="search_local", access="read-only")
        tools = [self.candidate(id=name) for name in ("a", "b")]
        events = [dict(toolName=t["id"], capability="search_local", event="call",
                       sessionId="s", requestId="r", callId=str(i), ok=i < 3)
                  for t in tools for i in range(4)]

        def pick(*extra):
            return router.resolve_tool_route(task, registry=lambda *a, **k: tools,
                                             history={"toolEvents": events + list(extra)})["primary"]["id"]

        adopted = dict(events[4], event="adopted", accepted=True)
        self.assertEqual(pick(dict(adopted, event="recommendation")), "a")
        self.assertEqual(pick(dict(adopted, requestId="other")), "a")
        self.assertEqual(pick(dict(adopted, callId="3")), "a")
        self.assertEqual(pick(adopted, adopted), "b")
        self.assertEqual(pick(adopted, adopted, dict(adopted, toolName="a")), "a")

    def test_usage_is_a_tie_breaker_only_for_available_eligible_tools(self):
        tools = [self.candidate(id="a"), self.candidate(id="b")]
        task = {"capability": "search_local", "access": "read-only"}
        events = [dict(toolName="b", capability="search_local", event="call", ok=True, callId=str(i))
                  for i in range(4)]
        def pick(rows, **fields):
            return router.resolve_tool_route(task, registry=lambda *a, **k: [tools[0], dict(tools[1], **fields)],
                                             history={"toolEvents": rows})["primary"]["id"]
        self.assertEqual(pick(events), "b")
        self.assertEqual(pick(events[:1]), "a")
        self.assertEqual(pick([dict(e, capability="other") for e in events]), "a")
        self.assertEqual(pick([dict(e, ok=False) for e in events]), "a")
        self.assertEqual(pick(events, suitability=69), "a")
        for block in (dict(probe_status="429"), dict(probe_status="disabled"), dict(enabled=False),
                      dict(cooldown=True), dict(configured=False), dict(allowed_scope="localhost")):
            self.assertEqual(pick(events, suitability=100, **block), "a")

    def test_toolbox_audit_is_consumable_without_payload_or_command_replay(self):
        import awx_mcp_toolbox as toolbox
        import time
        from tool_usage_history import summarize_tool_usage
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "audit.jsonl"
            payload = dict(audit_log=str(path), requestId="r", callId="run-A", capability="build", body="private-body")
            for ok in (True, True):
                toolbox.finalize("build.error.mine", payload, {"ok": ok}, time.monotonic())
            raw = path.read_text(encoding="utf8")
            self.assertNotIn("private-body", raw)
            self.assertNotIn("run-A", raw)
            rows = summarize_tool_usage(json.loads(line) for line in raw.splitlines())
            self.assertEqual((rows[0]["id"], rows[0]["calls"], rows[0]["successes"]), ("build_error_mine", 1, 1))

    def candidate(self, **overrides):
        row = {
            "id": "playwright", "probe_status": "available", "configured": True,
            "allowed_scope": "read-only", "suitability": 70, "est_latency_ms": 0,
            "est_token_overhead": 0, "cost_tier": "free", "transport": "test",
        }
        row.update(overrides)
        return row

    def test_positive_boost_is_capped_contextual_and_post_eligibility(self):
        task = {"capability": "browser_verify", "access": "read-only", "surface": "browser"}
        history = {"tool:playwright": {
            "positiveBoost": 40.0, "capability": "browser_verify", "surface": "browser",
            "access": "read-only", "evidenceRefs": ["trace/r1/result.json:1"],
        }}
        base, eligible, _ = router.score_candidate_tool(self.candidate(), task=task, history=None)
        boosted, boosted_eligible, _ = router.score_candidate_tool(self.candidate(), task=task, history=history)
        self.assertTrue(eligible and boosted_eligible)
        self.assertEqual(round(boosted - base, 2), router.POSITIVE_BOOST_TRIAL_CAP)

        wrong_context = {"capability": "code_edit", "access": "read-only", "task_class": "python_script_edit"}
        wrong, wrong_eligible, _ = router.score_candidate_tool(self.candidate(), task=wrong_context, history=history)
        self.assertTrue(wrong_eligible)
        self.assertEqual(wrong, base)

        blocked, blocked_eligible, reason = router.score_candidate_tool(
            self.candidate(probe_status="429"), task=task, history=history)
        self.assertEqual((blocked, blocked_eligible, reason), (-1000.0, False, "non_retryable_429"))

    def test_needs_confirm_unverified_done_and_duplicate_receipts_get_zero_or_one_win(self):
        task = {"capability": "browser_verify", "access": "read-only", "surface": "browser"}
        base = router.score_candidate_tool(self.candidate(), task=task, history=None)[0]
        for bad in (
            {"state": "NEEDS_CONFIRM", "accepted": True, "acceptanceStatus": "PASS", "positiveBoost": 8},
            {"state": "DONE", "positiveBoost": 8},
        ):
            score = router.score_candidate_tool(self.candidate(), task=task, history={"playwright": bad})[0]
            self.assertEqual(score, base)

        receipt = {
            "run_id": "r1", "attempt_id": 1, "accepted": True, "acceptanceStatus": "PASS",
            "capability": "browser_verify", "surface": "browser", "access": "read-only",
        }
        history = {"playwright": {"receipts": [receipt, dict(receipt)]}}
        score = router.score_candidate_tool(self.candidate(), task=task, history=history)[0]
        self.assertEqual(round(score - base, 2), 3.0)

        combined = {"playwright": {"positiveBoost": 4.0, "capability": "browser_verify", "receipts": [receipt]}}
        combined_score = router.score_candidate_tool(self.candidate(), task=task, history=combined)[0]
        self.assertEqual(round(combined_score - base, 2), 4.0)

    def test_tool_route_rows_expose_positive_audit_metadata(self):
        task = {"capability": "browser_verify", "access": "read-only", "surface": "browser"}
        history = {"tool:playwright": {
            "positiveBoost": 5.0, "capability": "browser_verify", "surface": "browser",
            "access": "read-only", "evidenceRefs": ["artifact/result.json:3"],
        }}
        plan = router.resolve_tool_route(task, registry=[self.candidate()], history=history)
        self.assertEqual(plan["primary"]["positiveBoost"], 5.0)
        self.assertEqual(plan["primary"]["positiveBoostSource"], "aggregate")
        self.assertEqual(plan["primary"]["positiveEvidenceRefs"], ["artifact/result.json:3"])

    def test_allocator_nested_context_shape_is_matched_before_boosting(self):
        nested = {"arms": {"tool:playwright": {"positiveBoost": 9.0, "contexts": {"k": {
            "context": {"capability": "browser_verify", "access": "read-only", "surface": "browser"},
            "positiveBoost": 9.0, "evidenceRefs": ["trace/r1/evidence.json:2"],
        }}}}}
        browser_task = {"capability": "browser_verify", "access": "read-only", "surface": "browser"}
        edit_task = {"capability": "code_edit", "access": "read-only", "task_class": "python_script_edit"}
        base_browser = router.score_candidate_tool(self.candidate(), task=browser_task)[0]
        base_edit = router.score_candidate_tool(self.candidate(), task=edit_task)[0]
        self.assertEqual(round(router.score_candidate_tool(self.candidate(), task=browser_task, history=nested)[0] - base_browser, 2), 9.0)
        self.assertEqual(router.score_candidate_tool(self.candidate(), task=edit_task, history=nested)[0], base_edit)


if __name__ == "__main__":
    unittest.main()
