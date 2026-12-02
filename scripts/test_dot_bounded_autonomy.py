"""Focused tests for scripts/dot_bounded_autonomy.py (t337u-01-core).

Run exactly:  python -B -m unittest scripts.test_dot_bounded_autonomy
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import scripts.dot_bounded_autonomy as dba  # noqa: E402

NOW = 1_760_000_000.0  # fixed epoch for deterministic tests


def good_goal(gid="G-1", **kw):
    goal = {
        "id": gid,
        "kind": "patch",
        "title": "Fix the thing for %s" % gid,
        "provenActionable": True,
        "ownProject": True,
        "allowedFiles": ["scripts/example_%s.py" % gid.lower().replace("-", "_")],
        "targetHashes": {"scripts/example_%s.py" % gid.lower().replace("-", "_"): None},
        "testCommand": "python -B -m unittest scripts.test_example_%s"
                       % gid.lower().replace("-", "_"),
        "evidence": "report t337u-07",
        "priority": 3,
    }
    goal.update(kw)
    return goal


def base_state(now=NOW, **kw):
    state = dba.initial_state(now - 100)
    state.update(kw)
    return state


def base_inv(**kw):
    inv = {
        "activeDotCodex": 0,
        "unknownDotCodex": 0,
        "freeRamGB": 32.0,
        "cooldownUntil": None,
        "authBlockUntil": None,
        "stopSentinel": False,
        "unknownGoalHashes": [],
        "blockedTargets": [],
    }
    inv.update(kw)
    return inv


def fake_classifier(verdict, action="none", reason="test"):
    def _fn(run, processes, now):
        return {"schemaVersion": "awx.dot-autonomy-recovery.v1",
                "verdict": verdict, "action": action, "reason": reason,
                "terminal": False, "preventNewJobs": False, "audit": {}}
    return _fn


class GoalValidationTests(unittest.TestCase):
    def test_valid_goal_normalizes(self):
        goal, reasons = dba.normalize_goal(good_goal())
        self.assertEqual(reasons, [])
        self.assertEqual(goal["id"], "G-1")
        self.assertTrue(goal["allowedFiles"])
        self.assertIsNotNone(dba.goal_hash(goal))

    def test_reject_missing_allowed_files(self):
        _, reasons = dba.normalize_goal(good_goal(allowedFiles=[]))
        self.assertIn("allowed_files_missing", reasons)

    def test_reject_protected_paths(self):
        for bad in ([".env"], [".env.shared"], [".secrets/x"], ["auth.json"],
                    [".git/config"], ["app/id_rsa.pem"], ["creds/apikey.ps1"]):
            goal, reasons = dba.normalize_goal(good_goal(allowedFiles=bad))
            self.assertIn("protected_or_invalid_path", reasons, bad)

    def test_reject_path_escape_and_absolute(self):
        for bad in (["../outside.py"], ["/abs/x.py"], ["C:/x.py"],
                    ["scripts/../x.py"], ["~/x.py"]):
            _, reasons = dba.normalize_goal(good_goal(allowedFiles=bad))
            self.assertIn("protected_or_invalid_path", reasons, bad)

    def test_reject_glob_scope(self):
        _, reasons = dba.normalize_goal(good_goal(allowedFiles=["scripts/*.py"]))
        self.assertIn("protected_or_invalid_path", reasons)

    def test_reject_untrusted_commands(self):
        for bad in ("python x.py; rm -rf /", "python -B a.py | tee out",
                    "gradlew test && echo hi", "cmd /c del x",
                    "python -B -m unittest scripts.x > out.txt",
                    "powershell -File x.ps1 -Arg $(whoami)"):
            _, reasons = dba.normalize_goal(good_goal(testCommand=bad))
            self.assertIn("untrusted_command", reasons, bad)

    def test_allow_listed_commands(self):
        for ok in ("python -B -m unittest scripts.test_x",
                   "python -B scripts/x.py --arg v",
                   "gradlew.bat test --tests \"com.example.XTest\"",
                   ".\\gradlew test --tests com.example.XTest --console=plain",
                   "node --test src/test/js/x.test.cjs",
                   "node tools/x.cjs a=b",
                   "powershell -NoProfile -ExecutionPolicy Bypass -File scripts/x.ps1"):
            _, reasons = dba.normalize_goal(good_goal(testCommand=ok))
            self.assertNotIn("untrusted_command", reasons, ok)

    def test_reject_not_actionable_and_foreign(self):
        _, r1 = dba.normalize_goal(good_goal(provenActionable=False))
        self.assertIn("not_proven_actionable", r1)
        _, r2 = dba.normalize_goal(good_goal(ownProject=False))
        self.assertIn("foreign_project", r2)

    def test_reject_protected_action_text(self):
        _, reasons = dba.normalize_goal(good_goal(
            title="run git push then patch"))
        self.assertIn("protected_action", reasons)

    def test_status_alias_actionable(self):
        goal, reasons = dba.normalize_goal(good_goal(
            provenActionable=False, status="proven-actionable"))
        self.assertEqual(reasons, [])

    def test_goal_hash_stable_and_distinct(self):
        g1, _ = dba.normalize_goal(good_goal("A"))
        g2, _ = dba.normalize_goal(good_goal("A"))
        g3, _ = dba.normalize_goal(good_goal("B"))
        self.assertEqual(dba.goal_hash(g1), dba.goal_hash(g2))
        self.assertNotEqual(dba.goal_hash(g1), dba.goal_hash(g3))


class PlanTickTests(unittest.TestCase):
    def test_empty_goals_cheap_noop(self):
        plan = dba.plan_tick(base_state(), [], base_inv(), NOW)
        self.assertEqual(plan["action"], "NOOP")
        self.assertEqual(plan["reason"], "no_goals")
        self.assertEqual(plan["admissions"], [])
        self.assertTrue(plan["noop"])

    def test_admits_up_to_slots_with_stagger(self):
        goals = [good_goal("A"), good_goal("B")]
        plan = dba.plan_tick(base_state(), goals, base_inv(), NOW)
        self.assertEqual(plan["action"], "ADMIT")
        self.assertEqual(len(plan["admissions"]), 2)
        times = [dba._epoch(a["notBeforeUtc"]) for a in plan["admissions"]]
        self.assertEqual(times[1] - times[0], dba.DEFAULTS["startStaggerSec"])

    def test_slots_full_when_active_at_cap(self):
        plan = dba.plan_tick(base_state(), [good_goal("A")],
                             base_inv(activeDotCodex=3), NOW)
        self.assertEqual(plan["action"], "NOOP")
        self.assertEqual(plan["reason"], "slots_full")
        self.assertEqual(plan["admissions"], [])

    def test_max_codex_clamped_3_to_5(self):
        state = base_state()
        state["config"]["maxCodex"] = 9
        plan = dba.plan_tick(state, [good_goal("A")], base_inv(), NOW)
        self.assertEqual(plan["capacity"]["maxCodex"], 5)
        state["config"]["maxCodex"] = 1
        plan = dba.plan_tick(state, [good_goal("A")], base_inv(), NOW)
        self.assertEqual(plan["capacity"]["maxCodex"], 3)

    def test_file_overlap_queues_second(self):
        goals = [good_goal("A", allowedFiles=["scripts/shared.py"]),
                 good_goal("B", allowedFiles=["scripts/shared.py"])]
        plan = dba.plan_tick(base_state(), goals, base_inv(), NOW)
        self.assertEqual(len(plan["admissions"]), 1)
        self.assertEqual(plan["queued"][0]["reason"], "file_overlap")

    def test_overlap_with_running_job_queues(self):
        state = base_state()
        state["jobs"]["j1"] = {"status": "running",
                               "allowedFiles": ["scripts/shared.py"],
                               "integration": False}
        plan = dba.plan_tick(state, [good_goal("A", allowedFiles=["scripts/shared.py"])],
                             base_inv(), NOW)
        self.assertEqual(plan["queued"][0]["reason"], "file_overlap")

    def test_integration_captain_single(self):
        goals = [good_goal("A", kind="integration"),
                 good_goal("B", kind="integration")]
        plan = dba.plan_tick(base_state(), goals, base_inv(), NOW)
        self.assertEqual(len(plan["admissions"]), 1)
        self.assertTrue(plan["admissions"][0]["integration"])
        self.assertEqual(plan["queued"][0]["reason"], "captain_busy")

    def test_per_tick_cap_three(self):
        goals = [good_goal(c) for c in "ABCDE"]
        plan = dba.plan_tick(base_state(), goals, base_inv(), NOW)
        self.assertEqual(len(plan["admissions"]), 3)
        self.assertEqual(len(plan["queued"]), 2)
        self.assertEqual(plan["queued"][0]["reason"], "per_tick_cap")

    def test_done_goal_skipped(self):
        state = base_state()
        g, _ = dba.normalize_goal(good_goal("A"))
        gh = dba.goal_hash(g)
        state["goalCursor"][gh] = {"status": "done", "attempts": 0}
        plan = dba.plan_tick(state, [good_goal("A")], base_inv(), NOW)
        self.assertEqual(plan["skipped"][0]["reason"], "already_done")

    def test_in_flight_and_unknown_no_duplicate(self):
        state = base_state()
        g, _ = dba.normalize_goal(good_goal("A"))
        gh = dba.goal_hash(g)
        state["goalCursor"][gh] = {"status": "admitted", "attempts": 0}
        plan = dba.plan_tick(state, [good_goal("A")],
                             base_inv(unknownGoalHashes=[gh]), NOW)
        self.assertEqual(plan["skipped"][0]["reason"],
                         "unknown_transport_no_duplicate")
        self.assertEqual(plan["admissions"], [])

    def test_retry_exhausted_skipped(self):
        state = base_state()
        g, _ = dba.normalize_goal(good_goal("A"))
        state["goalCursor"][dba.goal_hash(g)] = {"status": "failed", "attempts": 1}
        plan = dba.plan_tick(state, [good_goal("A")], base_inv(), NOW)
        self.assertEqual(plan["skipped"][0]["reason"], "retry_exhausted")

    def test_expired_deadline_no_admission(self):
        state = base_state()
        state["deadline"] = NOW - 1
        plan = dba.plan_tick(state, [good_goal("A")], base_inv(), NOW)
        self.assertEqual(plan["action"], "EXPIRED")
        self.assertEqual(plan["admissions"], [])

    def test_disabled_and_stop_sentinel(self):
        plan = dba.plan_tick(base_state(enabled=False), [good_goal("A")],
                             base_inv(), NOW)
        self.assertEqual(plan["action"], "STOPPED")
        plan = dba.plan_tick(base_state(), [good_goal("A")],
                             base_inv(stopSentinel=True), NOW)
        self.assertEqual(plan["action"], "STOPPED")
        self.assertEqual(plan["reason"], "stop_sentinel")

    def test_cooldown_and_auth_block(self):
        plan = dba.plan_tick(base_state(), [good_goal("A")],
                             base_inv(cooldownUntil=NOW + 60), NOW)
        self.assertEqual(plan["action"], "COOLDOWN")
        plan = dba.plan_tick(base_state(), [good_goal("A")],
                             base_inv(authBlockUntil=NOW + 60), NOW)
        self.assertEqual(plan["action"], "HOLD")
        self.assertEqual(plan["reason"], "auth_blocked")

    def test_ram_backpressure_and_unmeasured(self):
        plan = dba.plan_tick(base_state(), [good_goal("A")],
                             base_inv(freeRamGB=2.0), NOW)
        self.assertEqual(plan["action"], "BACKPRESSURE")
        self.assertEqual(plan["reason"], "low_ram")
        plan = dba.plan_tick(base_state(), [good_goal("A")],
                             base_inv(freeRamGB=None), NOW)
        self.assertEqual(plan["action"], "HOLD")
        self.assertEqual(plan["reason"], "ram_unmeasured")

    def test_goal_own_deadline_skipped(self):
        plan = dba.plan_tick(base_state(),
                             [good_goal("A", deadlineUtc=NOW - 5)], base_inv(), NOW)
        self.assertEqual(plan["skipped"][0]["reason"], "goal_expired")

    def test_denied_cursor_never_readmitted(self):
        state = base_state()
        g, _ = dba.normalize_goal(good_goal("A"))
        state["goalCursor"][dba.goal_hash(g)] = {"status": "denied"}
        plan = dba.plan_tick(state, [good_goal("A")], base_inv(), NOW)
        self.assertEqual(plan["skipped"][0]["reason"], "cursor_denied")
        self.assertEqual(plan["admissions"], [])


class RefreshTests(unittest.TestCase):
    def _job(self, **kw):
        job = {"jobId": "j1", "runId": "j1", "taskId": "t", "goalId": "G",
               "goalHash": "gh1", "status": "running", "owner": dba.RUN_OWNER,
               "claimedBy": dba.RUN_OWNER, "pid": 1234, "startedAt": NOW - 60,
               "expiresAt": NOW + 1440, "lastToolAt": NOW - 10,
               "heartbeatStaleSec": 300, "runTimeoutSeconds": 1500,
               "failures": [], "evidence": [], "interactive": False,
               "recovery": {"attempts": 0, "maxAttempts": 1},
               "allowedFiles": [], "integration": False}
        job.update(kw)
        return job

    def _refresh(self, job, classifier=None, processes=None):
        state = base_state()
        state["jobs"][job["jobId"]] = job
        return state, dba.refresh_jobs(
            state, processes, NOW, classifier=classifier)

    def test_done_marks_goal_done(self):
        state, out = self._refresh(self._job(),
                                   classifier=fake_classifier("DONE"))
        self.assertEqual(state["jobs"]["j1"]["status"], "passed")
        self.assertEqual(state["goalCursor"]["gh1"]["status"], "done")

    def test_denied_final_cursor_denied(self):
        state, out = self._refresh(self._job(),
                                   classifier=fake_classifier("DENIED_FINAL"))
        self.assertEqual(state["goalCursor"]["gh1"]["status"], "denied")
        self.assertEqual(state["jobs"]["j1"]["status"], "failed")

    def test_429_sets_rate_limit_cooldown(self):
        state, _ = self._refresh(
            self._job(), classifier=fake_classifier(
                "STOP_NO_RETRY", reason="http_429"))
        self.assertGreater(state["rateLimit"]["cooldownUntil"], NOW)
        self.assertEqual(state["goalCursor"]["gh1"]["status"], "failed")

    def test_401_cursor_failed_auth_no_retry(self):
        state, _ = self._refresh(
            self._job(), classifier=fake_classifier(
                "STOP_NO_RETRY", reason="http_401"))
        self.assertEqual(state["goalCursor"]["gh1"]["status"], "failed_auth")

    def test_retryable_requeues_once(self):
        state, _ = self._refresh(
            self._job(), classifier=fake_classifier(
                "FAILED_RETRYABLE", action="resume"))
        self.assertEqual(state["goalCursor"]["gh1"]["status"], "queued")
        self.assertEqual(state["goalCursor"]["gh1"]["attempts"], 1)
        # budget spent: a second failure stays failed
        job2 = self._job(jobId="j2", status="running")
        state["jobs"]["j2"] = job2
        dba.refresh_jobs(state, None, NOW + 60,
                         classifier=fake_classifier(
                             "FAILED_RETRYABLE", action="resume"))
        self.assertEqual(state["goalCursor"]["gh1"]["status"], "failed")

    def test_orphaned_finalize_marks_failed(self):
        state, _ = self._refresh(
            self._job(), classifier=fake_classifier(
                "ORPHANED", action="finalize"))
        self.assertEqual(state["jobs"]["j1"]["status"], "failed")

    def test_needs_ui_awaits_approval(self):
        state, _ = self._refresh(
            self._job(), classifier=fake_classifier(
                "NEEDS_UI", action="needs_ui"))
        self.assertEqual(state["jobs"]["j1"]["status"], "awaiting_approval")
        self.assertTrue(state["jobs"]["j1"]["needsUi"])

    def test_transport_unknown_blocks_redup(self):
        state, out = self._refresh(
            self._job(), classifier=fake_classifier(
                "TRANSPORT_UNKNOWN", action="observe"))
        self.assertIn("gh1", out["unknownGoalHashes"])

    def test_stalled_flags_review(self):
        state, _ = self._refresh(
            self._job(), classifier=fake_classifier(
                "STALLED", action="stop_review"))
        self.assertTrue(state["jobs"]["j1"]["stalled"])
        self.assertEqual(state["jobs"]["j1"]["review"], "stop_review")

    def test_timeout_interrupt_then_expire(self):
        job = self._job(expiresAt=NOW - 1)
        state, out = self._refresh(
            job, classifier=fake_classifier("EXPIRED", action="finalize"))
        self.assertEqual(state["jobs"]["j1"]["status"], "interrupted")
        self.assertEqual(state["jobs"]["j1"]["interruptionReason"], "timeout")

    def test_classifier_unavailable_gives_hold(self):
        decision = dba.classify_job(self._job(), None, NOW,
                                    classifier=lambda *a, **k: None)
        with mock.patch.object(dba, "load_recovery_classifier",
                               return_value=(None, None)):
            decision = dba.classify_job(self._job(), None, NOW)
        self.assertEqual(decision["verdict"], "HOLD")
        self.assertEqual(decision["reason"], "classifier_unavailable")

    def test_classifier_exception_gives_hold(self):
        def boom(run, processes, now):
            raise RuntimeError("x")
        decision = dba.classify_job(self._job(), None, NOW, classifier=boom)
        self.assertEqual(decision["verdict"], "HOLD")
        self.assertEqual(decision["reason"], "classifier_error")

    def test_real_classifier_wiring(self):
        """The real t337u-09 module must be importable and return a verdict."""
        fn, name = dba.load_recovery_classifier()
        self.assertIsNotNone(fn, "09 classifier missing")
        job = self._job(pid=None, status="running", lastToolAt=NOW - 10)
        decision = dba.classify_job(job, [], NOW, classifier=fn)
        self.assertIn(decision["verdict"],
                      ("ALIVE", "STALLED", "ORPHANED", "TRANSPORT_UNKNOWN",
                       "NEEDS_UI", "EXPIRED", "FAILED_RETRYABLE",
                       "RETRY_EXHAUSTED", "PARTIAL", "EXITED_UNVERIFIED"))


class InventoryTests(unittest.TestCase):
    def test_count_own_running_job(self):
        jobs = [{"jobId": "j1", "status": "running", "pid": os.getpid(),
                 "runDir": "r1"}]
        out = dba.count_dot_codex("nonexistent-dir", jobs)
        self.assertEqual(out["active"], 1)

    def test_awaiting_approval_counts_unknown(self):
        jobs = [{"jobId": "j1", "status": "awaiting_approval", "pid": 1,
                 "runDir": "r1"}]
        out = dba.count_dot_codex("nonexistent-dir", jobs)
        self.assertEqual(out["unknown"], 1)

    def test_terminal_run_dir_not_counted(self):
        with tempfile.TemporaryDirectory() as td:
            run_root = Path(td) / "runs"
            rd = run_root / "r1"
            rd.mkdir(parents=True)
            (rd / "exit_code.txt").write_text("0", encoding="ascii")
            (run_root / "taskmap.json").write_text(json.dumps(
                {"t1": {"runDir": str(rd), "pid": 999999}}), encoding="utf-8")
            out = dba.count_dot_codex(run_root, [])
            self.assertEqual(out["active"], 0)
            self.assertEqual(out["unknown"], 0)

    def test_error_marker_scan(self):
        with tempfile.TemporaryDirectory() as td:
            run_root = Path(td)
            rd = run_root / "r1"
            rd.mkdir()
            (rd / "stderr.txt").write_text("HTTP 429 rate_limit hit",
                                           encoding="utf-8")
            out = dba.scan_error_markers(run_root, time.time(), 3600)
            self.assertIsNotNone(out["rateLimitAt"])

    def test_pid_probe_self(self):
        self.assertTrue(dba.pid_alive(os.getpid()) in (True, None))
        self.assertFalse(dba.pid_alive(-1))


class TickExecutionTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.root = Path(self.td.name)
        (self.root / "var" / "dot-bounded-autonomy").mkdir(parents=True)
        (self.root / "var" / "dot-cli-runs").mkdir(parents=True)

    def _launch_meta(self, brief, task):
        return 0, {"ok": True, "runDir": str(self.root / "var/dot-cli-runs/x"),
                   "pid": os.getpid(), "startedAt": "2025-11-09T00:00:00Z",
                   "model": "gpt-6.1-sol", "effort": "ultra",
                   "briefHash": "abc"}

    def test_dry_run_writes_nothing(self):
        state_dir = self.root / "var" / "dot-bounded-autonomy"
        with mock.patch.object(dba, "free_ram_gb", return_value=32.0), \
             mock.patch.object(dba, "time") as mt:
            mt.time.return_value = NOW
            plan, code = dba.run_tick(self.root, [good_goal("A")],
                                      execute=False, now=NOW)
        self.assertEqual(plan["action"], "ADMIT")
        self.assertTrue(plan["writesNothing"])
        self.assertFalse((state_dir / "state.json").exists())
        self.assertFalse((state_dir / "briefs").exists())

    def test_execute_records_job(self):
        with mock.patch.object(dba, "free_ram_gb", return_value=32.0), \
             mock.patch.object(dba.time, "sleep"):
            plan, code = dba.run_tick(self.root, [good_goal("A")],
                                      execute=True, launcher=self._launch_meta,
                                      now=NOW)
        self.assertEqual(code, 0)
        self.assertEqual(plan["launches"][0]["status"], "running")
        state = dba.load_state(self.root / "var" / "dot-bounded-autonomy")
        job = list(state["jobs"].values())[0]
        self.assertEqual(job["pid"], os.getpid())
        self.assertEqual(job["model"], "gpt-6.1-sol")
        self.assertTrue(job["briefHash"])
        self.assertEqual(state["goalCursor"][job["goalHash"]]["status"],
                         "admitted")
        self.assertTrue((self.root / "var/dot-bounded-autonomy/briefs").is_dir())

    def test_execute_duplicate_suppressed(self):
        def dup(brief, task):
            return 3, {"ok": False, "reason": "duplicate_brief_running"}
        with mock.patch.object(dba, "free_ram_gb", return_value=32.0):
            plan, code = dba.run_tick(self.root, [good_goal("A")],
                                      execute=True, launcher=dup, now=NOW)
        self.assertEqual(plan["launches"][0]["reason"], "duplicate_suppressed")
        state = dba.load_state(self.root / "var" / "dot-bounded-autonomy")
        job = list(state["jobs"].values())[0]
        self.assertEqual(job["status"], "queued")

    def test_queued_behind_keeps_serialization(self):
        def behind(brief, task):
            return 1, {"ok": False, "reason": "launch_admission"}
        with mock.patch.object(dba, "free_ram_gb", return_value=32.0):
            plan, code = dba.run_tick(self.root, [good_goal("A")],
                                      execute=True, launcher=behind, now=NOW)
        job = list(dba.load_state(
            self.root / "var/dot-bounded-autonomy")["jobs"].values())[0]
        self.assertEqual(job["status"], "queued")

    def test_brief_contents_are_data_only(self):
        with mock.patch.object(dba, "free_ram_gb", return_value=32.0), \
             mock.patch.object(dba.time, "sleep"):
            dba.run_tick(self.root, [good_goal("A")], execute=True,
                         launcher=self._launch_meta, now=NOW)
        briefs = list((self.root / "var/dot-bounded-autonomy/briefs")
                      .glob("*.txt"))
        self.assertEqual(len(briefs), 1)
        text = briefs[0].read_text(encoding="utf-8")
        self.assertIn("DOT bounded-autonomy job", text)
        self.assertIn("deny:", text)
        self.assertIn("no 401/403/429 retry", text)
        self.assertNotIn("-Execute", text)

    def test_corrupt_state_holds(self):
        state_dir = self.root / "var" / "dot-bounded-autonomy"
        (state_dir / "state.json").write_text("{not json", encoding="utf-8")
        plan, code = dba.run_tick(self.root, [], execute=False, now=NOW)
        self.assertEqual(plan["action"], "HOLD")
        self.assertEqual(plan["reason"], "state_corrupt")
        self.assertEqual(code, 1)


FAKE_DETACH_KIT = r"""
param([string]$Brief = '', [string]$TaskId = '', [string]$Root = '',
      [string]$RunRoot = '', [string]$Model = '', [string]$Effort = '',
      [switch]$Execute)
$psi = New-Object Diagnostics.ProcessStartInfo
$psi.FileName = 'powershell.exe'
$psi.Arguments = '-NoProfile -Command "Start-Sleep -Seconds __SLEEP__"'
$psi.UseShellExecute = $false
$psi.CreateNoWindow = $true
$psi.WorkingDirectory = $env:TEMP
[Diagnostics.Process]::Start($psi) | Out-Null
[Console]::Out.WriteLine('{"ok":true,"pid":424242}')
exit 0
"""


class KitLaunchTests(unittest.TestCase):
    """kit_launch must return on the direct child's exit even when the kit
    detaches a transport that keeps the inherited capture sink open."""

    def test_detached_child_does_not_hang_launch(self):
        with tempfile.TemporaryDirectory() as td:
            kit = Path(td) / "fake_kit.ps1"
            kit.write_text(FAKE_DETACH_KIT.replace("__SLEEP__", "15"),
                           encoding="utf-8")
            start = time.monotonic()
            code, meta = dba.kit_launch(kit, "b.txt", "t-1", td, td, timeout=8)
            elapsed = time.monotonic() - start
        self.assertLess(elapsed, 10.0)
        self.assertEqual(code, 0)
        self.assertEqual(meta.get("ok"), True)
        self.assertEqual(meta.get("pid"), 424242)


class CliAndContractTests(unittest.TestCase):
    def test_contract_doc_fields(self):
        doc = dba.contract_doc()
        self.assertIn("plan_tick", json.dumps(doc["publicApi"]))
        self.assertEqual(doc["bounds"]["maxCodex"], 3)
        self.assertIn("401/403/429 retry", " ".join(doc["never"]))

    def test_main_status_json(self):
        with tempfile.TemporaryDirectory() as td:
            code = dba.main(["--root", td, "status", "--json"])
            self.assertEqual(code, 0)

    def test_main_tick_dry_run_noop(self):
        with tempfile.TemporaryDirectory() as td:
            code = dba.main(["--root", td, "tick", "--dry-run"])
            self.assertEqual(code, 0)

    def test_main_disable_then_tick_stopped(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(dba.main(["--root", td, "disable"]), 0)
            goals = Path(td) / "GOALS.json"
            goals.write_text(json.dumps([good_goal("A")]), encoding="utf-8")
            with mock.patch.object(dba, "free_ram_gb", return_value=32.0):
                code = dba.main(["--root", td, "--goals", str(goals),
                                 "tick", "--dry-run"])
            self.assertEqual(code, 4)

    def test_main_tick_malformed_goals(self):
        with tempfile.TemporaryDirectory() as td:
            goals = Path(td) / "GOALS.json"
            goals.write_text("{broken", encoding="utf-8")
            code = dba.main(["--root", td, "--goals", str(goals),
                             "tick", "--dry-run"])
            self.assertEqual(code, 5)


if __name__ == "__main__":
    unittest.main()
