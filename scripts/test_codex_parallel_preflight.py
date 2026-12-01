"""Preflight golden scenarios (DV12 1-8, 11). Temp-root only; every fixture
is synthetic - no real journal/lease/claim is touched."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "scripts" / "codex_parallel_preflight.py"
sys.path.insert(0, str(TOOL.parent))
import codex_parallel_preflight as PF
JBASE = "data/agent-handoff/codex-autonomy"
PLAN_BASE = "data/agent-handoff/parallel-lanes"
GOAL = "DEMO1-CODEX-CHAT-TIMEOUT-FAILOVER-V2-20261002"


def now():
    return datetime.now(timezone.utc)


def iso(when):
    return when.isoformat()


class PreflightScenarios(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="awx-lanes-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / JBASE).mkdir(parents=True)
        (self.root / "scripts").mkdir()

    # ---- fixture helpers -------------------------------------------------
    def write_journal(self, task, purpose, scope, status="in_progress",
                      age_min=0, events=None, lane=None):
        d = self.root / JBASE / task
        d.mkdir(parents=True, exist_ok=True)
        doc = {"schemaVersion": "awx.work_journal.v1", "taskId": task,
               "agent": "peer-agent", "purpose": purpose,
               "plannedScope": scope, "status": status,
               "startedAtUtc": iso(now() - timedelta(minutes=age_min + 10)),
               "updatedAtUtc": iso(now() - timedelta(minutes=age_min)),
               "endedAtUtc": iso(now() - timedelta(minutes=age_min))
               if status != "in_progress" else None,
               "events": events or []}
        if lane:
            doc["purpose"] += f" [LANE: {lane[0]}/{lane[1]} of 3 role=X]"
        path = d / "journal.json"
        path.write_text(json.dumps(doc), encoding="utf-8")
        if age_min:
            old = (now() - timedelta(minutes=age_min)).timestamp()
            os.utime(path, (old, old))
        return d

    def write_checkpoint(self, task, cycle, postimages, preimages=None,
                         age_min=0):
        d = self.root / JBASE / task / cycle
        d.mkdir(parents=True, exist_ok=True)
        targets = [{"path": p, "existed": True,
                    "preimageSha256": (preimages or {}).get(p, "0" * 64)}
                   for p in postimages]
        manifest = d / "manifest.json"
        checkpoint = d / "checkpoint.json"
        manifest.write_text(json.dumps(
            {"version": 1, "targets": targets}), encoding="utf-8")
        checkpoint.write_text(json.dumps(
            {"status": "sealed", "postimages": postimages,
             "updatedAtUtc": iso(now() - timedelta(minutes=age_min))}),
            encoding="utf-8")
        if age_min:
            old = (now() - timedelta(minutes=age_min)).timestamp()
            os.utime(manifest, (old, old))
            os.utime(checkpoint, (old, old))

    def write_claim(self, task, topic, targets, released=False):
        d = self.root / JBASE / task
        d.mkdir(parents=True, exist_ok=True)
        doc = {"schemaVersion": "awx.agent-scope-claim.v1", "taskId": task,
               "agent": "other-agent", "topic": topic, "targets":
               [{"path": t, "sha256": None} for t in targets],
               "released": released,
               "claimedAtUtc": iso(now() - timedelta(minutes=5))}
        path = d / f"scope-claim-{topic}.json"
        path.write_text(json.dumps(doc), encoding="utf-8")
        return path

    def write_lease(self, topic, task, targets):
        lock = (self.root / "__patch_drop__" / "source-edit-locks"
                / f"{topic}.lock")
        lock.mkdir(parents=True)
        (lock / "lease.json").write_text(json.dumps({
            "leaseId": "0" * 32, "topic": topic,
            "taskIdHash": hashlib.sha256(str(task).encode("utf-8")).hexdigest(),
            "ownerProcessId": 0,
            "expiresAtUtc": iso(now() + timedelta(hours=1)),
            "targetPaths": targets}), encoding="utf-8")
        return lock

    def write_plan(self, plan_id="plan-test0001", lanes=None):
        d = self.root / PLAN_BASE / plan_id
        d.mkdir(parents=True, exist_ok=True)
        lanes = lanes or [
            {"laneId": "A", "role": "OWNER", "wps": ["WP1"],
             "writeScope": ["scripts/a.py"], "readScope": ["scripts/a.py"],
             "buildHostId": "codex-lane-a", "quota": {}, "dependsOn": []},
            {"laneId": "B", "role": "OWNER", "wps": ["WP2"],
             "writeScope": ["scripts/b.py"], "readScope": ["scripts/b.py"],
             "buildHostId": "codex-lane-b", "quota": {}, "dependsOn": []},
            {"laneId": "INT", "role": "INTEGRATOR", "wps": ["integration"],
             "writeScope": ["docs/project_status.md"],
             "readScope": ["scripts/a.py", "scripts/b.py"],
             "buildHostId": "codex-lane-int", "quota": {}, "dependsOn": ["A", "B"]}]
        (d / "plan.json").write_text(json.dumps(
            {"schemaVersion": "awx.parallel-lane-plan.v1", "planId": plan_id,
             "goalKey": "goal:" + GOAL, "createdAtUtc": iso(now()),
             "lanes": lanes, "quotaPolicy": {"chatSmokePlanTotal": 2,
                                           "gradleConcurrent": 2}},
            ), encoding="utf-8")
        return plan_id

    def call(self, *args):
        proc = subprocess.run(
            [sys.executable, "-B", str(TOOL), "--root", str(self.root), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=120)
        try:
            return proc, json.loads(proc.stdout)
        except json.JSONDecodeError:
            return proc, {}

    # ---- scenarios -------------------------------------------------------
    def peer_journal(self, task="peer-same-goal-aaaabbbb", age_min=3,
                     status="in_progress", scope=None, lane=None, events=None):
        return self.write_journal(
            task, f"{GOAL}: same goal twin", scope or [
                "main/java/com/example/lms/llm/gateway/FallbackAwareChatModel.java",
                "src/test/java"],
            status=status, age_min=age_min, lane=lane, events=events)

    def test_s1_duplicate_live_gives_verifier(self):
        self.peer_journal(age_min=3)
        proc, row = self.call("--goal-key", GOAL,
                              "--scope", "src/test/java,main/java/com/example/lms")
        self.assertEqual(proc.returncode, 0, proc.stderr[-300:])
        self.assertEqual(row["verdict"], "DUPLICATE_GOAL_LIVE")
        self.assertEqual(row["role"], "VERIFIER")
        self.assertTrue(row["duplicates"])
        self.assertIn("summaryKo", row)

    def test_s2_quiet_peer_gives_takeover_with_baseline(self):
        d = self.peer_journal(age_min=40)
        post_sha = "f" * 64
        self.write_checkpoint("peer-same-goal-aaaabbbb", "cycle-01",
                              {"scripts/old.py": post_sha}, age_min=40)
        proc, row = self.call("--goal-key", GOAL, "--scope", "src/test/java")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(row["verdict"], "DUPLICATE_GOAL_QUIET")
        self.assertEqual(row["role"], "TAKEOVER")
        self.assertEqual(row["baseline"]["taskId"], "peer-same-goal-aaaabbbb")
        self.assertEqual(row["baseline"]["postimages"].get("scripts/old.py"),
                         post_sha)

    def test_s3_peer_handoff_gives_takeover(self):
        d = self.peer_journal(age_min=3)
        (d / "handoff.json").write_text(json.dumps(
            {"schemaVersion": "awx.parallel-handoff.v1",
             "fromTask": "peer-same-goal-aaaabbbb"}), encoding="utf-8")
        proc, row = self.call("--goal-key", GOAL, "--scope", "src/test/java")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(row["verdict"], "DUPLICATE_GOAL_HANDOFF")
        self.assertEqual(row["role"], "TAKEOVER")

    def test_s4_same_plan_other_lane_is_not_duplicate(self):
        plan_id = self.write_plan()
        self.peer_journal(age_min=1, scope=["scripts/b.py"],
                          lane=(plan_id, "B"))
        proc, row = self.call("--goal-key", GOAL,
                              "--lane", f"{plan_id}/A",
                              "--scope", "scripts/a.py")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(row["verdict"], "CLEAR")
        self.assertEqual(row["role"], "OWNER")
        self.assertEqual(row["duplicates"], [])

    def test_s5_foreign_claim_overlap_gives_wait_and_free_scope(self):
        self.write_claim("other-goal-ccccdddd", "other-topic",
                         ["scripts/a.py"])
        proc, row = self.call("--goal-key", GOAL,
                              "--scope", "scripts/a.py,scripts/free.py")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(row["verdict"], "FOREIGN_CLAIM_OVERLAP")
        self.assertEqual(row["role"], "WAIT")
        self.assertIn("scripts/free.py", row["freeScope"])
        self.assertTrue(any("scripts/a.py" in c["paths"]
                            for c in row["blockingClaims"]))

    def test_s6_unclaimed_edit_detected(self):
        target = self.root / "scripts" / "hot_edit.py"
        target.write_text("x=1\n", encoding="utf-8")
        proc, row = self.call("--goal-key", GOAL, "--scope", "scripts/hot_edit.py")
        self.assertEqual(proc.returncode, 0)
        paths = [e["path"] for e in row["unclaimedEdits"]]
        self.assertIn("scripts/hot_edit.py", paths)

    def test_s7_stale_claim_reported_dry_run(self):
        self.write_journal("old-goal-eeeeffff", "DEMO1-OLD-GOAL done",
                           ["scripts/stale.py"], status="closed", age_min=2000)
        claim_path = self.write_claim("old-goal-eeeeffff", "stale-topic",
                                      ["scripts/stale.py"])
        before = hashlib.sha256(claim_path.read_bytes()).hexdigest()
        proc, row = self.call("--goal-key", GOAL, "--scope", "scripts/other.py")
        self.assertEqual(proc.returncode, 0)
        topics = [c["topic"] for c in row["staleClaims"]["candidates"]]
        self.assertIn("stale-topic", topics)
        self.assertEqual(before,
                         hashlib.sha256(claim_path.read_bytes()).hexdigest())

    def test_s9_duplicate_live_reports_peer_task_and_occupied_files(self):
        # WP4: DUPLICATE_GOAL_LIVE 시 상대 taskId와 실제 점유 파일이 드러나야 한다.
        task = "peer-same-goal-aaaabbbb"
        self.peer_journal(task=task, age_min=3)
        self.write_claim(task, "peer-topic", ["scripts/held.py"])
        lock = (self.root / "__patch_drop__" / "source-edit-locks"
                / "peer-topic.lock")
        lock.mkdir(parents=True)
        (lock / "lease.json").write_text(json.dumps({
            "leaseId": "0" * 32, "topic": "peer-topic",
            "taskIdHash": hashlib.sha256(task.encode()).hexdigest(),
            "ownerProcessId": 0,
            "expiresAtUtc": iso(now() + timedelta(hours=1)),
            "targetPaths": ["scripts/leased.py"]}), encoding="utf-8")
        coop = self.root / "data/agent-handoff/coop-verify"
        coop.mkdir(parents=True)
        (coop / "state.json").write_text(json.dumps({
            "schemaVersion": "awx.coop-verify.v1",
            "writers": {"b1": {"editBatchId": "b1", "taskId": task,
                              "state": "EDITING",
                              "heartbeatAtUtc": iso(now()),
                              "changedPaths": ["scripts/writing.py"]}},
            "tickets": {}}), encoding="utf-8")
        proc, row = self.call(
            "--goal-key", GOAL,
            "--scope", "src/test/java,scripts/held.py,scripts/leased.py,scripts/writing.py")
        self.assertEqual(proc.returncode, 0, proc.stderr[-300:])
        self.assertEqual(row["verdict"], "DUPLICATE_GOAL_LIVE")
        dup = row["duplicates"][0]
        self.assertEqual(dup["taskId"], task)
        self.assertEqual(sorted(dup["occupiedPaths"]),
                         ["scripts/held.py", "scripts/leased.py",
                          "scripts/writing.py"])
        self.assertIn(task, row["summaryKo"])

    def test_s8_case_and_backslash_paths_match(self):
        self.write_journal("peer-case-gggghhhh",
                           f"{GOAL}: case twin",
                           ["Main\\Java\\Com\\Example\\Foo.java"], age_min=2)
        proc, row = self.call("--goal-key", GOAL,
                              "--scope", "main/java/com/example/foo.java")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(row["verdict"], "DUPLICATE_GOAL_LIVE")

    def test_s11_verifier_lane_write_is_violation(self):
        lanes = [{"laneId": "A", "role": "OWNER", "wps": ["WP1"],
                  "writeScope": ["scripts/a.py"], "readScope": ["scripts/a.py"],
                  "buildHostId": "codex-lane-a", "quota": {}, "dependsOn": []},
                 {"laneId": "V", "role": "VERIFIER", "wps": ["WP9"],
                  "writeScope": [], "readScope": ["scripts/a.py"],
                  "buildHostId": "codex-lane-v", "quota": {}, "dependsOn": []},
                 {"laneId": "INT", "role": "INTEGRATOR", "wps": ["i"],
                  "writeScope": ["docs/project_status.md"], "readScope": [],
                  "buildHostId": "codex-lane-int", "quota": {}, "dependsOn": ["A"]}]
        plan_id = self.write_plan("plan-viol0001", lanes)
        task = "lane-v-worker-iiiijjjj"
        self.write_journal(task, f"{GOAL}: verifier lane work",
                           ["scripts/a.py"], lane=(plan_id, "V"))
        # VERIFIER wrote a file outside data/agent-handoff -> violation.
        self.write_checkpoint(task, "cycle-01",
                              {"scripts/violated.py": "e" * 64})
        proc, row = self.call("--lane", f"{plan_id}/V", "--strict")
        self.assertEqual(proc.returncode, 7)
        self.assertEqual(row["verdict"], "LANE_VIOLATION")
        self.assertTrue(row["laneViolation"])



    def test_own_live_lease_is_excluded_from_overlapping_claims(self):
        # Caller taskIdHash == sha256(task) must not be reported as overlap.
        task = "self-lease-aaaabbbb"
        topic = "self-lease-topic"
        self.write_lease(topic, task, ["scripts/mine.py"])
        proc, row = self.call("--goal-key", GOAL, "--task", task,
                              "--scope", "scripts/mine.py")
        self.assertEqual(proc.returncode, 0, proc.stderr[-400:])
        self.assertNotIn(topic, [c.get("lease") for c in row["overlappingClaims"]])
        self.assertNotIn(topic, [c.get("lease") for c in row["blockingClaims"]])
        self.assertEqual(row["verdict"], "CLEAR")

    def test_foreign_live_lease_remains_foreign_claim_overlap(self):
        task = "self-lease-aaaabbbb"
        topic = "foreign-lease-topic"
        self.write_lease(topic, "other-lease-ccccdddd", ["scripts/theirs.py"])
        proc, row = self.call("--goal-key", GOAL, "--task", task,
                              "--scope", "scripts/theirs.py")
        self.assertEqual(proc.returncode, 0, proc.stderr[-400:])
        self.assertEqual(row["verdict"], "FOREIGN_CLAIM_OVERLAP")
        self.assertIn(topic, [c.get("lease") for c in row["overlappingClaims"]])
        self.assertIn(topic, [c.get("lease") for c in row["blockingClaims"]])

class TaskToolSelectionScenarios(unittest.TestCase):
    setUp = PreflightScenarios.setUp
    write_journal = PreflightScenarios.write_journal
    call = PreflightScenarios.call

    def test_registered_task_emits_one_local_advisory_not_execution(self):
        purpose = "check db tables; synthetic private task detail"
        self.write_journal("tool-task", purpose, ["scripts/db_agent.py"])
        (self.root / "scripts/db_agent.py").write_text(
            "raise AssertionError('must not execute')\n", encoding="utf-8")
        skill = self.root / ".agents/skills/demo1-db-agent-cli/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("---\nname: demo1-db-agent-cli\ndescription: synthetic db helper\n---\n", encoding="utf-8")
        proc, body = self.call("--task", "tool-task", "--scope", "scripts/db_agent.py", "--edit-minutes", "0")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("toolSelection", body)
        row = body["toolSelection"]
        self.assertEqual(row["status"], "assessed")
        self.assertTrue(row["advisoryOnly"])
        self.assertEqual(row["inputSource"], "task-journal-purpose")
        self.assertEqual(row["inputSha256"], hashlib.sha256(purpose.encode()).hexdigest())
        self.assertEqual(row["pick"]["intent"], "db-check")
        self.assertTrue(row["pick"]["verifiedExisting"])
        self.assertEqual(row["pick"]["skill"]["name"], "demo1-db-agent-cli")
        self.assertEqual(row["pick"]["executionStatus"], "NOT_RUN")
        self.assertEqual(row["skillExecutionStatus"], "NOT_RUN")
        self.assertEqual(row["mcpPreflight"]["status"], "NOT_RUN")
        self.assertNotIn("ask", row["pick"])
        self.assertNotIn(purpose, json.dumps(row))

    def test_no_explicit_task_skips_instead_of_guessing_from_goal_or_peer(self):
        self.write_journal("tempting-peer", "check db tables", [])
        proc, body = self.call("--goal-key", "check db tables", "--edit-minutes", "0")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("toolSelection", body)
        self.assertEqual(body["toolSelection"]["status"], "skipped")
        self.assertEqual(body["toolSelection"]["reason"], "task-not-provided")
        self.assertEqual(body["toolSelection"]["executionStatus"], "NOT_RUN")
        self.assertNotIn("pick", body["toolSelection"])

    def test_missing_task_records_unavailable_without_guessing(self):
        proc, body = self.call("--task", "missing-task", "--edit-minutes", "0")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("toolSelection", body)
        self.assertEqual(body["toolSelection"]["status"], "unavailable")
        self.assertEqual(body["toolSelection"]["reason"], "task-journal-missing")
        self.assertEqual(body["toolSelection"]["executionStatus"], "NOT_RUN")

    def test_unmapped_task_preserves_unavailable_fallback_and_not_run(self):
        self.write_journal("unmapped-task", "zzzq unmapped frobnicate", [])
        proc, body = self.call("--task", "unmapped-task", "--edit-minutes", "0")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("toolSelection", body)
        pick = body["toolSelection"]["pick"]
        self.assertFalse(pick["verifiedExisting"])
        self.assertEqual(pick["preflight"]["nextAction"], "report-unavailable")
        self.assertIsNone(pick["preflight"]["nextCommand"])
        self.assertEqual(pick["executionStatus"], "NOT_RUN")

    def test_denied_task_metadata_is_probed_once_and_picker_is_not_called(self):
        helper = getattr(PF, "task_tool_selection", None)
        self.assertTrue(callable(helper), "entry has no task-scoped tool selection")
        with mock.patch.object(PF.lib, "_journal_metadata", side_effect=PermissionError("private detail")) as read, \
                mock.patch("dot_tool_pick.pick") as pick:
            row = helper(self.root, "denied-task")
        read.assert_called_once()
        pick.assert_not_called()
        self.assertEqual(row["status"], "denied")
        self.assertEqual(row["reason"], "task-journal-access-denied")
        self.assertEqual(row["executionStatus"], "NOT_RUN")
        self.assertNotIn("private detail", json.dumps(row))

    def test_invalid_task_never_opens_metadata_or_picker(self):
        helper = getattr(PF, "task_tool_selection", None)
        self.assertTrue(callable(helper), "entry has no task-scoped tool selection")
        with mock.patch.object(PF.lib, "_journal_metadata") as read, mock.patch("dot_tool_pick.pick") as pick:
            row = helper(self.root, "../outside")
        read.assert_not_called()
        pick.assert_not_called()
        self.assertEqual(row["status"], "error")
        self.assertEqual(row["reason"], "invalid-task-id")
        self.assertEqual(row["executionStatus"], "NOT_RUN")

    def test_picker_denial_is_not_mislabeled_as_journal_denial(self):
        metadata = {"schemaVersion": "awx.work_journal.v1", "purpose": "check db tables"}
        with mock.patch.object(PF.lib, "_journal_metadata", return_value=metadata) as read, \
                mock.patch("dot_tool_pick.pick", side_effect=PermissionError("private detail")) as pick:
            row = PF.task_tool_selection(self.root, "picker-denied-task")
        read.assert_called_once()
        pick.assert_called_once()
        self.assertEqual(row["status"], "denied")
        self.assertEqual(row["reason"], "picker-access-denied")
        self.assertEqual(row["executionStatus"], "NOT_RUN")
        self.assertEqual(row["mcpPreflight"]["status"], "NOT_RUN")
        self.assertNotIn("private detail", json.dumps(row))


class FullRunMetadataFailureScenarios(unittest.TestCase):
    setUp = PreflightScenarios.setUp
    write_journal = PreflightScenarios.write_journal

    def selected_task(self):
        target = self.write_journal("selected-task", "check db tables", ["scripts/fake.py"]) / "journal.json"
        args = argparse.Namespace(lane="", scope="scripts/fake.py", goal_key="DEMO1-ENTRY-BOUNDARY",
                                  task="selected-task", agent="synthetic-review", live_minutes=20,
                                  edit_minutes=0, stale_hours=24, strict=False)
        return target, args

    def test_full_run_reuses_observed_denial_without_reopening_metadata(self):
        self.check_full_run_failure(PermissionError, "denied", "task-journal-access-denied")

    def test_full_run_reuses_observed_io_error_without_reopening_metadata(self):
        self.check_full_run_failure(OSError, "error", "task-journal-invalid-or-unavailable")

    def check_full_run_failure(self, error_type, status, reason):
        target, args = self.selected_task()
        original, attempts = PF.lib._journal_metadata, []

        def failed(path, stats):
            if Path(path) == target:
                attempts.append(path)
                raise error_type("synthetic private marker; no native read")
            return original(path, stats)

        with mock.patch.object(PF.lib, "_journal_metadata", side_effect=failed), mock.patch("dot_tool_pick.pick") as picker:
            body, code = PF.run(self.root, args)
        self.assertEqual(len(attempts), 1, "whole run must reuse its earlier metadata failure")
        picker.assert_not_called()
        self.assertEqual(code, 0)
        self.assertEqual(body["role"], "OWNER")
        self.assertEqual(body["verdict"], "CLEAR")
        self.assertEqual(body["quota"], {"available": "no-plan"})
        self.assertEqual(body["toolSelection"]["status"], status)
        self.assertEqual(body["toolSelection"]["reason"], reason)
        self.assertEqual(body["toolSelection"]["executionStatus"], "NOT_RUN")
        self.assertEqual(body["toolSelection"]["skillExecutionStatus"], "NOT_RUN")
        self.assertEqual(body["toolSelection"]["mcpPreflight"]["status"], "NOT_RUN")
        self.assertNotIn("synthetic private marker", json.dumps(body))

    def test_failure_observations_end_with_each_invocation(self):
        target, args = self.selected_task()
        original, attempts = PF.lib._journal_metadata, []

        def denied(path, stats):
            if Path(path) == target:
                attempts.append(path)
                raise PermissionError("synthetic; no native read")
            return original(path, stats)

        with mock.patch.object(PF.lib, "_journal_metadata", side_effect=denied), mock.patch("dot_tool_pick.pick") as picker:
            for _ in range(2):
                before = len(attempts)
                body, code = PF.run(self.root, args)
                self.assertEqual(len(attempts) - before, 1)
                self.assertEqual(code, 0)
                self.assertEqual(body["toolSelection"]["executionStatus"], "NOT_RUN")
        picker.assert_not_called()

    def test_failure_observations_are_discarded_after_exceptional_exit(self):
        target, args = self.selected_task()
        original, attempts = PF.lib._journal_metadata, []

        def denied(path, stats):
            if Path(path) == target:
                attempts.append(path)
                raise PermissionError("synthetic; no native read")
            return original(path, stats)

        with mock.patch.object(PF.lib, "_journal_metadata", side_effect=denied), mock.patch("dot_tool_pick.pick") as picker:
            with mock.patch.object(PF.lib, "stale_claims", side_effect=RuntimeError("synthetic abort")):
                with self.assertRaisesRegex(RuntimeError, "synthetic abort"):
                    PF.run(self.root, args)
            row = PF.task_tool_selection(self.root, "selected-task")
        self.assertEqual(len(attempts), 2)  # aborted run, then a separate standalone observation
        self.assertEqual(row["status"], "denied")
        self.assertEqual(row["executionStatus"], "NOT_RUN")
        picker.assert_not_called()


# [WHY 2026-10-25] --one-line/--for-dot gives dot a single greppable verdict
# line; the flag must never change the default JSON contract.
class OneLineCompactScenarios(unittest.TestCase):
    setUp = PreflightScenarios.setUp
    write_journal = PreflightScenarios.write_journal
    write_claim = PreflightScenarios.write_claim
    write_plan = PreflightScenarios.write_plan
    peer_journal = PreflightScenarios.peer_journal

    def call_text(self, *args):
        return subprocess.run(
            [sys.executable, "-B", str(TOOL), "--root", str(self.root), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=120)

    def test_one_line_clear_reports_go(self):
        proc = self.call_text("--goal-key", GOAL, "--scope", "scripts/a.py",
                              "--edit-minutes", "0", "--one-line")
        self.assertEqual(proc.returncode, 0, proc.stderr[-300:])
        self.assertEqual(proc.stdout.strip(),
                         "PARALLEL_PREFLIGHT status=GO active_lanes=0 overlaps=0")

    def test_for_dot_alias_emits_identical_line(self):
        args = ("--goal-key", GOAL, "--scope", "scripts/a.py", "--edit-minutes", "0")
        one = self.call_text(*args, "--one-line")
        dot = self.call_text(*args, "--for-dot")
        self.assertEqual(one.returncode, 0, one.stderr[-300:])
        self.assertEqual(dot.stdout, one.stdout)

    def test_one_line_output_is_exactly_one_line(self):
        proc = self.call_text("--one-line")
        self.assertEqual(proc.returncode, 0, proc.stderr[-300:])
        self.assertEqual(len(proc.stdout.strip().splitlines()), 1)
        self.assertTrue(proc.stdout.startswith("PARALLEL_PREFLIGHT "))

    def test_one_line_live_duplicate_reports_hold(self):
        self.peer_journal(age_min=3)
        proc = self.call_text("--goal-key", GOAL,
                              "--scope", "src/test/java,main/java/com/example/lms",
                              "--one-line")
        self.assertEqual(proc.returncode, 0, proc.stderr[-300:])
        self.assertEqual(proc.stdout.strip(),
                         "PARALLEL_PREFLIGHT status=HOLD active_lanes=1 overlaps=0")

    def test_one_line_foreign_claim_reports_overlap(self):
        self.write_claim("other-goal-ccccdddd", "other-topic", ["scripts/a.py"])
        proc = self.call_text("--goal-key", GOAL,
                              "--scope", "scripts/a.py,scripts/free.py",
                              "--one-line")
        self.assertEqual(proc.returncode, 0, proc.stderr[-300:])
        self.assertEqual(proc.stdout.strip(),
                         "PARALLEL_PREFLIGHT status=HOLD active_lanes=0 overlaps=1")

    def test_one_line_strict_duplicate_keeps_exit_7(self):
        self.peer_journal(age_min=3)
        proc = self.call_text("--goal-key", GOAL, "--scope", "src/test/java",
                              "--strict", "--one-line")
        self.assertEqual(proc.returncode, 7)
        self.assertTrue(proc.stdout.startswith("PARALLEL_PREFLIGHT status=HOLD"))

    def test_one_line_missing_plan_reports_hold_not_json(self):
        proc = self.call_text("--lane", "plan-missing999/A", "--one-line")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout.strip(),
                         "PARALLEL_PREFLIGHT status=HOLD active_lanes=0 overlaps=0")

    def test_default_invocation_still_emits_json(self):
        proc = self.call_text("--goal-key", GOAL, "--scope", "scripts/a.py",
                              "--edit-minutes", "0")
        self.assertEqual(proc.returncode, 0, proc.stderr[-300:])
        self.assertEqual(json.loads(proc.stdout)["verdict"], "CLEAR")


if __name__ == "__main__":
    unittest.main()
