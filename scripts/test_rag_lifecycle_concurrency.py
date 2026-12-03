"""Focused fixture tests for rag_lifecycle_concurrency.

All coordination state is written below temporary fabricated roots.  Process
liveness and the restart-guard subprocess are injected through module seams;
these tests never probe real service owners or invoke the real guard CLI.
"""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import rag_lifecycle_concurrency as rlc  # noqa: E402
import rag_main_lifecycle as rml  # noqa: E402


HOST = "rag-lifecycle-test-host"


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def future_iso(minutes=30):
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


def fake_liveness(live_pids=()):
    live = {int(pid) for pid in live_pids}

    def probe(pid):
        try:
            number = int(pid)
        except (TypeError, ValueError):
            return "unknown", None
        if number == os.getpid() or number in live:
            return "alive", None
        return "exited", None

    return patch.multiple(rlc, pid_state=probe, machine_host_hash=lambda: HOST)


def write_lifecycle_row(root: Path, operation: str, pid: int, state="active") -> dict:
    now = datetime.now(timezone.utc).isoformat()
    entry = {
        "id": "fixture-" + operation,
        "operation": operation,
        "state": state,
        "pid": pid,
        "hostHash": HOST,
        "acquiredAtUtc": now,
        "heartbeatAtUtc": now,
        "caller": "fixture-agent",
        "callerKind": "agent",
    }
    write_json(root / rlc.LIFECYCLE_STATE, {
        "schema": rlc.SCHEMA_LIFECYCLE,
        "updatedAtUtc": now,
        "operations": {operation: entry},
        "activeOperation": entry if state == "active" else None,
    })
    return entry


def write_central_state(root: Path, claims=(), port_auth=None) -> None:
    state = {"claims": list(claims)}
    if port_auth is not None:
        state["portAuth"] = port_auth
    write_json(root / rlc.CENTRAL_STATE, state)


def central_row(pid: int, paths, row_id="fixture-claim", worker="fixture-writer") -> dict:
    return {
        "id": row_id,
        "worker": worker,
        "pid": pid,
        "hostHash": HOST,
        "paths": list(paths),
    }


def write_source_lease(root: Path, target_paths, topic="fixture-topic", pid=4242) -> Path:
    started = datetime.now(timezone.utc) - timedelta(minutes=5)
    lease = {
        "leaseId": "a" * 32,
        "status": "active",
        "ownerProcessId": pid,
        "ownerHostHash": HOST,
        "ownerProcessStartedAtUtc": started.isoformat(),
        "startedAtUtc": started.isoformat(),
        "expiresAtUtc": future_iso(60),
        "targetPaths": list(target_paths),
    }
    path = root / rlc.SOURCE_EDIT_LOCKS / (topic + ".lock") / "lease.json"
    write_json(path, lease)
    return path


class TempRootTest(unittest.TestCase):
    def make_root(self) -> Path:
        temp = tempfile.TemporaryDirectory(prefix="awx-rag-lifecycle-test-")
        self.addCleanup(temp.cleanup)
        return Path(temp.name).resolve()


class CallerClassificationTests(TempRootTest):
    def test_explicit_user_agent_and_ci_labels_are_classified(self):
        cases = [
            ("desktop-user", "user"),
            ("devin-sub", "agent"),
            ("github-actions", "ci"),
        ]
        for label, expected in cases:
            with self.subTest(label=label):
                result = rlc.classify_caller(env={}, explicit_caller=label)
                self.assertEqual(result["caller"], label)
                self.assertEqual(result["kind"], expected)
                self.assertEqual(result["isUser"], expected == "user")
                self.assertEqual(result["isAgent"], expected == "agent")
                self.assertEqual(result["isCI"], expected == "ci")
                self.assertEqual(result["source"], "explicit")

    def test_environment_names_are_evidence_and_secret_values_never_leak(self):
        canary = "UNITTEST_CALLER_CANARY"
        assignment_name = "api" + "_key"
        env = {
            "AWX_CALLER": assignment_name + "=" + canary,
            "DEVIN_SESSION_ID": canary,
        }
        result = rlc.classify_caller(env=env)
        serialized = json.dumps(result, sort_keys=True)
        self.assertEqual(result["caller"], "redacted")
        self.assertEqual(result["kind"], "unknown")
        self.assertEqual(result["evidence"], ["env:AWX_CALLER"])
        self.assertNotIn(canary, serialized)
        self.assertNotIn("DEVIN_SESSION_ID", result["evidence"])

    def test_noninteractive_hint_fails_closed_to_agent(self):
        interactive = rlc.classify_caller(env={}, interactive_hint=True)
        noninteractive = rlc.classify_caller(env={}, interactive_hint=False)
        unknown = rlc.classify_caller(env={})
        self.assertEqual((interactive["kind"], interactive["confidence"]), ("user", "medium"))
        self.assertEqual((noninteractive["kind"], noninteractive["isAgent"]), ("agent", True))
        self.assertEqual((unknown["kind"], unknown["evidence"]), ("unknown", ["no-caller-evidence"]))


class LifecycleLockTests(TempRootTest):
    def test_byte_lock_mutual_exclusion_blocks_until_release(self):
        root = self.make_root()
        with fake_liveness():
            first = rlc.LifecycleLock(root, "start", caller_info={"caller": "desktop-user"}, timeout_s=0.2).acquire()
            self.addCleanup(first.release)
            self.assertEqual(first.result["decision"], "ACQUIRED")
            contender = rlc.LifecycleLock(root, "restart", caller_info={"caller": "devin"}, timeout_s=0.05)
            with self.assertRaises(rlc.LifecycleLockBusy) as caught:
                contender.acquire()
            self.assertEqual(caught.exception.result["decision"], "LOCK_BUSY")
            self.assertTrue(caught.exception.result["blocked"])
            first.release()
            second = rlc.LifecycleLock(root, "restart", caller_info={"caller": "devin"}, timeout_s=0.2).acquire()
            self.assertEqual(second.result["decision"], "ACQUIRED")
            second.release()
        state = read_json(root / rlc.LIFECYCLE_STATE)
        self.assertEqual(state["operations"], {})
        self.assertIsNone(state["activeOperation"])

    def test_dead_pid_state_row_is_reaped_before_new_acquisition(self):
        root = self.make_root()
        write_lifecycle_row(root, "start", pid=999001)
        with fake_liveness():
            lock = rlc.LifecycleLock(root, "restart", caller_info={"caller": "devin"}, timeout_s=0.2).acquire()
            self.addCleanup(lock.release)
            self.assertEqual(lock.result["decision"], "ACQUIRED")
            self.assertEqual(lock.result["staleReapedCount"], 1)
            self.assertEqual(lock.result["staleReaped"][0]["reason"], "dead_pid")
            state = read_json(root / rlc.LIFECYCLE_STATE)
            self.assertEqual(list(state["operations"]), ["restart"])
            self.assertEqual(state["activeOperation"]["operation"], "restart")

    def test_live_state_row_conflicts_even_when_byte_lock_is_free(self):
        root = self.make_root()
        write_lifecycle_row(root, "start", pid=4242)
        with fake_liveness({4242}):
            contender = rlc.LifecycleLock(root, "restart", caller_info={"caller": "devin"}, timeout_s=0.2)
            with self.assertRaises(rlc.LifecycleOperationConflict) as caught:
                contender.acquire()
            self.assertEqual(caught.exception.result["decision"], "OPERATION_CONFLICT")
            self.assertEqual(caught.exception.result["activeOperation"]["operation"], "start")
            self.assertFalse(caught.exception.result["acquired"])


class CoalescingTests(TempRootTest):
    def test_duplicate_start_and_restart_coalesce_while_cross_operation_conflicts(self):
        for operation in ("start", "restart"):
            with self.subTest(operation=operation):
                root = self.make_root()
                write_lifecycle_row(root, operation, pid=4242)
                other = "restart" if operation == "start" else "start"
                with fake_liveness({4242}):
                    duplicate = rlc.coalesce_active_operation(root, operation)
                    cross = rlc.coalesce_active_operation(root, other)
                self.assertEqual(duplicate["decision"], "COALESCED")
                self.assertTrue(duplicate["active"])
                self.assertTrue(duplicate["coalesced"])
                self.assertFalse(duplicate["conflict"])
                self.assertEqual(duplicate["existingOperation"]["operation"], operation)
                self.assertEqual(cross["decision"], "OPERATION_CONFLICT")
                self.assertTrue(cross["active"])
                self.assertFalse(cross["coalesced"])
                self.assertTrue(cross["conflict"])

    def test_busy_lock_without_published_state_is_conservatively_coalesced(self):
        root = self.make_root()
        lock_path = root / rlc.LIFECYCLE_LOCK
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        handle = lock_path.open("a+b")
        try:
            handle.write(b"\0")
            handle.flush()
            rlc._lock_byte(handle)
            result = rlc.coalesce_active_operation(root, "start")
        finally:
            rlc._unlock_byte(handle)
            handle.close()
        self.assertTrue(result["lockBusy"])
        self.assertEqual(result["decision"], "LOCK_BUSY")
        self.assertTrue(result["active"])
        self.assertTrue(result["coalesced"])
        self.assertFalse(result["conflict"])


class ConflictRuleTests(TempRootTest):
    def test_ai_defers_to_live_central_writer_and_port_authority(self):
        root = self.make_root()
        write_central_state(
            root,
            claims=[central_row(4242, ["main/java/com/example/Service.java"])],
            port_auth=central_row(4243, [], row_id="port-auth", worker="port-owner"),
        )
        with fake_liveness({4242, 4243}):
            result = rlc.check_agent_conflicts(root, "restart", {"caller": "devin", "kind": "agent"})
        codes = [row["code"] for row in result["blockers"]]
        self.assertFalse(result["allowed"])
        self.assertTrue(result["blocked"])
        self.assertIn("SOURCE_EDIT_CLAIM_ACTIVE", codes)
        self.assertIn("PORT_AUTHORITY_ACTIVE", codes)

    def test_dead_central_writer_and_port_authority_do_not_block(self):
        root = self.make_root()
        write_central_state(
            root,
            claims=[central_row(4242, ["main/java/com/example/Service.java"])],
            port_auth=central_row(4243, [], row_id="port-auth", worker="port-owner"),
        )
        with fake_liveness():
            result = rlc.check_agent_conflicts(root, "restart", {"caller": "devin", "kind": "agent"})
        self.assertTrue(result["allowed"], result)
        self.assertEqual(result["decision"], "ALLOWED")
        self.assertEqual(result["blockers"], [])

    def test_source_edit_lease_blocks_server_paths_and_every_build(self):
        root = self.make_root()
        write_source_lease(root, ["main/java/com/example/Service.java"], topic="server-topic", pid=4242)
        with fake_liveness({4242}):
            restart = rlc.check_agent_conflicts(root, "restart", {"caller": "devin", "kind": "agent"})
        self.assertIn("SOURCE_EDIT_LEASE_ACTIVE", [row["code"] for row in restart["blockers"]])
        self.assertFalse(restart["allowed"])

        doc_root = self.make_root()
        write_source_lease(doc_root, ["docs/note.md"], topic="docs-topic", pid=4242)
        with fake_liveness({4242}):
            restart_docs = rlc.check_agent_conflicts(doc_root, "restart", {"caller": "devin", "kind": "agent"})
            build_docs = rlc.check_agent_conflicts(doc_root, "gradle-build", {"caller": "devin", "kind": "agent"})
        self.assertTrue(restart_docs["allowed"], restart_docs)
        self.assertIn("SOURCE_EDIT_LEASE_ACTIVE", [row["code"] for row in build_docs["blockers"]])

        script_root = self.make_root()
        write_source_lease(script_root, ["scripts/gptpro_pack_eval.py", "scripts/test_gptpro_pack_eval.py"], topic="script-topic", pid=0)
        deploy_scripts = rlc.check_agent_conflicts(script_root, "deploy", {"caller": "agy", "kind": "agent"})
        self.assertTrue(deploy_scripts["allowed"], deploy_scripts)

        deploy_server_root = self.make_root()
        write_source_lease(deploy_server_root, ["main/java/com/example/Service.java"], topic="java-topic", pid=0)
        deploy_java = rlc.check_agent_conflicts(deploy_server_root, "deploy", {"caller": "agy", "kind": "agent"})
        self.assertFalse(deploy_java["allowed"])
        self.assertIn("SOURCE_EDIT_LEASE_ACTIVE", [row["code"] for row in deploy_java["blockers"]])

    def test_live_test_defers_ai_but_user_caller_retains_manual_precedence(self):
        root = self.make_root()
        write_json(root / rlc.LIVE_TEST_MARKER, {"untilKst": future_iso(30)})
        agent = rlc.check_agent_conflicts(root, "restart", {"caller": "devin", "kind": "agent"})
        user = rlc.check_agent_conflicts(root, "restart", {"caller": "desktop-user"})
        self.assertIn("LIVE_TEST_ACTIVE", [row["code"] for row in agent["blockers"]])
        self.assertFalse(agent["allowed"])
        self.assertTrue(user["allowed"], user)
        self.assertEqual(user["blockers"], [])


def lifecycle_preflight_document(port_ok=True, foreign=()):
    return {
        "ok": bool(port_ok),
        "requiredFailed": [] if port_ok else ["mainPortOwnership"],
        "warnings": [],
        "checks": [
            {
                "name": "mainPortOwnership",
                "ok": bool(port_ok),
                "status": "PASS" if port_ok else "FAIL",
                "required": True,
                "evidence": {"foreign": list(foreign)},
            }
        ],
    }


class MainLifecycleRegressionTests(TempRootTest):
    @staticmethod
    def fake_runner(argv, timeout, cwd):
        return {"exit": 0, "stdout": "", "stderr": ""}

    @staticmethod
    def fake_http(*args, **kwargs):
        return 200, "{}", "application/json", None

    @staticmethod
    def ready_deep():
        return {
            "ready": True,
            "reason": "ready",
            "pid": 4321,
            "checks": {
                "managerStatus": {"ok": True, "evidence": {"main": {"pid": 4321, "alive": True, "ready": True, "port": 18180}}},
                "exactPidPorts": {"ok": True, "evidence": {"ports": {"18180": {"exactPid": True, "owned": True}}}},
            },
        }

    @staticmethod
    def manage_fixture(verdict="owned"):
        calls = []

        def fake_manage(root, *args, timeout=90, runner=None):
            calls.append(tuple(args))
            if args[:1] == ("main-preflight",):
                return {"exit": 0, "json": {"verdict": verdict, "recordedPid": 4321, "owners": [4321]}}
            if args[:1] == ("stop-main",):
                return {"exit": 0, "json": {"portsVacant": True}}
            if args[:1] == ("status",):
                return {"exit": 0, "json": {"main": {"pid": 4321, "alive": True, "ready": True, "port": 18180}}}
            raise AssertionError("unexpected manage.py call: " + repr(args))

        return calls, fake_manage

    def run_managed_start(self, root, extra_args, *, fake_manage, deep_results, fresh, preflight=None):
        argv = [
            "start", "--root", str(root), "--json", "--caller", "desktop-user",
            "--log-dir", str(root / "logs"), *extra_args,
        ]
        stdout = io.StringIO()
        ensure_result = {"exit": 0, "json": {"running": True, "pid": 4321}}
        with patch.object(rml, "preflight", return_value=preflight or lifecycle_preflight_document()), \
                patch.object(rml, "source_freshness", return_value=fresh), \
                patch.object(rml, "deep_readiness", side_effect=deep_results), \
                patch.object(rml, "manage_json", side_effect=fake_manage), \
                patch.object(rml, "run_ensure", return_value=ensure_result) as ensure:
            with patch.object(sys, "stdout", stdout):
                code = rml.main(argv, runner=self.fake_runner, http=self.fake_http)
        return code, json.loads(stdout.getvalue()), ensure

    def test_start_accepts_managed_args_and_completes_first_attempt(self):
        root = self.make_root()
        manage_calls, fake_manage = self.manage_fixture()
        code, receipt, ensure = self.run_managed_start(
            root,
            ["--no-gpu", "--meta-display", "--force-restart"],
            fake_manage=fake_manage,
            deep_results=[
                {"ready": False, "reason": "main-not-running", "checks": {}},
                self.ready_deep(),
            ],
            fresh={"fresh": True, "status": "fresh"},
        )
        self.assertEqual(code, 0, receipt)
        self.assertTrue(receipt["ok"])
        self.assertEqual(receipt["decision"], "restarted-existing-fresh-release")
        self.assertEqual(receipt["attempt"]["exit"], 0)
        self.assertFalse(receipt["recovery"]["attempted"])
        self.assertEqual(manage_calls, [("main-preflight",), ("stop-main",), ("status",)])
        ensure.assert_called_once()

    def test_healthy_warm_reuse_tolerates_stale_build_and_unrelated_active_lease(self):
        root = self.make_root()
        write_source_lease(root, ["docs/note.md"], topic="unrelated-docs", pid=4242)
        manage_calls, fake_manage = self.manage_fixture()
        with fake_liveness({4242}):
            code, receipt, ensure = self.run_managed_start(
                root,
                [],
                fake_manage=fake_manage,
                deep_results=[self.ready_deep()],
                fresh={"fresh": False, "status": "stale-no-matching-verified-build"},
            )
        self.assertEqual(code, 0, receipt)
        self.assertEqual(receipt["decision"], "reused-healthy-running-server")
        self.assertEqual(receipt["freshness"]["status"], "stale-no-matching-verified-build")
        self.assertEqual(receipt["readiness"]["pid"], 4321)
        self.assertEqual(receipt["readiness"]["checks"]["managerStatus"]["evidence"]["main"]["port"], 18180)
        self.assertEqual(manage_calls, [("main-preflight",)])
        ensure.assert_not_called()

    def test_force_restart_is_fenced_by_active_lease_before_stop_main(self):
        root = self.make_root()
        write_source_lease(root, ["main/java/com/example/Service.java"], topic="strict-fence-server", pid=4242)
        manage_calls, fake_manage = self.manage_fixture()
        with fake_liveness({4242}):
            code, receipt, ensure = self.run_managed_start(
                root,
                ["--force-restart"],
                fake_manage=fake_manage,
                deep_results=[self.ready_deep()],
                fresh={"fresh": True, "status": "fresh"},
            )
        self.assertEqual(code, 2, receipt)
        self.assertEqual(receipt["status"], "deferred")
        self.assertEqual(receipt["decision"], "deferred-active-writer")
        self.assertIn("SOURCE_EDIT_LEASE_ACTIVE", receipt["conflicts"]["blockingReasons"])
        self.assertEqual(manage_calls, [("main-preflight",)])
        ensure.assert_not_called()

    def test_foreign_port_ownership_refuses_before_readiness_or_restart(self):
        root = self.make_root()
        manage_calls, fake_manage = self.manage_fixture()
        code, receipt, ensure = self.run_managed_start(
            root,
            ["--force-restart"],
            fake_manage=fake_manage,
            deep_results=[],
            fresh={"fresh": True, "status": "fresh"},
            preflight=lifecycle_preflight_document(port_ok=False, foreign=(18180,)),
        )
        self.assertEqual(code, 3, receipt)
        self.assertEqual(receipt["status"], "refused")
        self.assertEqual(receipt["decision"], "foreign-port-or-ownership-unproven")
        self.assertEqual(manage_calls, [("main-preflight",)])
        ensure.assert_not_called()


class ManualStopTests(TempRootTest):
    @staticmethod
    def completed_ok(command, **_kwargs):
        return subprocess.CompletedProcess(command, 0, stdout="{}", stderr="")

    def test_manual_stop_persists_atomically_syncs_guard_and_redacts_secret_material(self):
        root = self.make_root()
        assignment_canary = "UNITTEST_ASSIGNMENT_CANARY"
        bearer_canary = "UNITTEST_BEARER_CANARY"
        assignment_name = "api" + "_key"
        reason = "operator stop " + assignment_name + "=" + assignment_canary + " Bearer " + bearer_canary
        with patch.object(rlc.subprocess, "run", side_effect=self.completed_ok) as run:
            result = rlc.set_manual_stop(
                root,
                {"caller": "desktop-user"},
                reason=reason,
                pid_stopped=4321,
                release="fixture-release",
            )
        path = root / rlc.MANUAL_STOP
        raw = path.read_text(encoding="utf-8")
        disk = read_json(path)
        command = run.call_args[0][0]
        serialized = json.dumps(result, sort_keys=True) + raw + " ".join(command)
        self.assertTrue(result["ok"])
        self.assertEqual(result["decision"], "MANUAL_STOP_SET")
        self.assertTrue(disk["active"])
        self.assertEqual(disk["schema"], rlc.SCHEMA_MANUAL_STOP)
        self.assertEqual(disk["pidAtStop"], 4321)
        self.assertEqual(disk["guardSync"]["status"], "SYNCED")
        self.assertEqual(disk["guardSync"]["exitCode"], 0)
        self.assertEqual(list(path.parent.glob("*.tmp")), [])
        self.assertIn("manual-stop", command)
        self.assertIn(str(root / rlc.GUARD_STATE), command)
        self.assertIn("<redacted>", disk["reason"])
        self.assertNotIn(assignment_canary, serialized)
        self.assertNotIn(bearer_canary, serialized)

        agent_check = rlc.check_agent_conflicts(root, "start", {"caller": "devin", "kind": "agent"})
        user_check = rlc.check_agent_conflicts(root, "start", {"caller": "desktop-user"})
        self.assertIn("MANUAL_STOP_ACTIVE", [row["code"] for row in agent_check["blockers"]])
        self.assertTrue(user_check["allowed"], user_check)
        self.assertNotIn(assignment_canary, json.dumps(agent_check, sort_keys=True))

        with patch.object(rlc.subprocess, "run", side_effect=self.completed_ok) as clear_run:
            cleared = rlc.clear_manual_stop(root, {"caller": "desktop-user"}, reason="operator start")
        clear_command = clear_run.call_args[0][0]
        cleared_disk = read_json(path)
        self.assertTrue(cleared["ok"])
        self.assertEqual(cleared["decision"], "MANUAL_STOP_CLEARED")
        self.assertFalse(cleared_disk["active"])
        self.assertIsNotNone(cleared_disk["clearedAtUtc"])
        self.assertEqual(cleared_disk["guardSync"]["status"], "SYNCED")
        self.assertIn("clear-manual-stop", clear_command)
        self.assertEqual(list(path.parent.glob("*.tmp")), [])
        self.assertFalse(rlc.is_manual_stop_active(root))

    def test_manual_stop_ssot_survives_restart_guard_sync_failure(self):
        root = self.make_root()
        with patch.object(rlc.subprocess, "run", side_effect=OSError("fixture guard failure")):
            result = rlc.set_manual_stop(root, {"caller": "desktop-user"}, reason="operator stop")
        disk = read_json(root / rlc.MANUAL_STOP)
        self.assertTrue(result["ok"])
        self.assertEqual(result["guardSync"]["status"], "SYNC_FAILED")
        self.assertTrue(disk["active"])
        self.assertEqual(disk["guardSync"]["status"], "SYNC_FAILED")
        self.assertTrue(rlc.is_manual_stop_active(root))

    def test_agent_needs_explicit_manual_authority_and_cannot_clear_user_stop(self):
        root = self.make_root()
        path = root / rlc.MANUAL_STOP
        with patch.object(rlc.subprocess, "run", side_effect=self.completed_ok) as run:
            denied = rlc.set_manual_stop(root, {"caller": "devin", "kind": "agent"}, reason="agent stop")
            self.assertEqual(denied["decision"], "MANUAL_AUTHORITY_REQUIRED")
            self.assertFalse(denied["ok"])
            self.assertFalse(path.exists())
            run.assert_not_called()

            override = rlc.set_manual_stop(
                root,
                {"caller": "devin", "kind": "agent", "manual": True},
                reason="user-approved agent stop",
            )
            self.assertTrue(override["ok"])
            self.assertTrue(read_json(path)["active"])

            clear_denied = rlc.clear_manual_stop(root, {"caller": "devin", "kind": "agent"}, reason="agent clear")
            self.assertEqual(clear_denied["decision"], "MANUAL_AUTHORITY_REQUIRED")
            self.assertTrue(read_json(path)["active"])

            user_clear = rlc.clear_manual_stop(root, {"caller": "desktop-user"}, reason="user start")
            self.assertTrue(user_clear["ok"])
            self.assertFalse(read_json(path)["active"])
        actions = [call[0][0][call[0][0].index("--service") - 1] for call in run.call_args_list]
        self.assertEqual(actions, ["manual-stop", "clear-manual-stop"])
