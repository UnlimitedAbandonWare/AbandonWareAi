#!/usr/bin/env python3
"""test_agent_isolated_auth_verify.py — 격리 인증 검증 러너 단위 테스트.

외부 실행 없음: Gradle·브라우저·포트 lease는 돌리지 않고 순수 함수와
결과 스키마만 검증한다. 실제 격리 실행은 세션당 1회 별도 수행.

실행: python -B scripts/test_agent_isolated_auth_verify.py
"""
from __future__ import annotations

import json
import re
import sys
import unittest
import tempfile
from contextlib import chdir, contextmanager
from unittest.mock import Mock, patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_isolated_auth_verify as m  # noqa: E402


def _pass_evidence():
    return {
        "scope": "isolated-production-DAO-auth",
        "protectedPath": "/admin/debug-events",
        "freshContexts": 2,
        "restoredAuthState": False,
        "generationPosts": 0,
        "requests": [
            {"endpoint": "/admin/debug-events", "method": "GET",
             "status": 302, "requestHash": "ab12cd34ef56",
             "locationPath": "/login"},
            {"endpoint": "/login", "method": "POST", "status": 302,
             "requestHash": "98fe76dc54ba", "locationPath": "/login",
             "loginError": True},
            {"endpoint": "/admin/debug-events", "method": "GET",
             "status": 200, "requestHash": "1122aabbccdd",
             "locationPath": None},
            {"endpoint": "/logout", "method": "POST", "status": 302,
             "requestHash": "eeff00112233", "locationPath": "/login"},
        ],
        "checks": {"anonymousProtected": 302, "invalidLogin": 302,
                   "invalidAccountProtected": 302, "freshLogin": 302,
                   "authenticatedProtected": 200, "logout": 302,
                   "postLogoutProtected": 302},
        "verdict": "PASS", "failures": [],
    }


@contextmanager
def _mock_harness(cleanup=True):
    process, job, primitives, inspector = Mock(pid=12345), Mock(handle=987), Mock(), Mock()
    process.communicate.return_value = ("", "")
    process.returncode = 0
    inspector.process_identity.return_value = {"pid": 12345, "createTime": 99}
    primitives._create_windows_kill_job.return_value = job
    primitives._resume_windows_process.return_value = True
    with patch.object(m.subprocess, "Popen", return_value=process), \
            patch.object(m, "_process_primitives", return_value=primitives), \
            patch.object(m, "AgentPortLease", return_value=inspector), \
            patch.object(m, "_finish_owned_job", return_value=cleanup) as finish:
        yield process, job, primitives, finish


class IsolatedAuthVerifyTest(unittest.TestCase):

    def test_verdict_pass_maps_isolated_pass(self):
        verdict, reason = m.verdict_from_evidence(_pass_evidence(), 0, False)
        self.assertEqual("ISOLATED_PASS", verdict)
        self.assertIn("harness", reason)

    def test_pass_evidence_requires_successful_execution(self):
        # A stale/partial PASS receipt cannot overrule the process outcome.
        cases = ((1, False), (None, True), (None, False), (0, True))
        for run_exit, timed_out in cases:
            with self.subTest(run_exit=run_exit, timed_out=timed_out):
                verdict, reason = m.verdict_from_evidence(
                    _pass_evidence(), run_exit, timed_out)
                self.assertNotEqual("ISOLATED_PASS", verdict)
                self.assertIn("execution", reason)

    def test_verdict_fail_maps_isolated_fail(self):
        ev = _pass_evidence()
        ev["verdict"] = "FAIL"
        ev["failures"] = ["post_logout_protected_not_blocked"]
        verdict, reason = m.verdict_from_evidence(ev, 1, False)
        self.assertEqual("ISOLATED_FAIL", verdict)
        self.assertIn("post_logout", reason)

    def test_missing_evidence_is_not_run(self):
        self.assertEqual(("NOT_RUN", "verify_timeout"),
                         m.verdict_from_evidence(None, None, True))
        verdict, reason = m.verdict_from_evidence(None, 1, False)
        self.assertEqual("NOT_RUN", verdict)
        self.assertIn("no_evidence", reason)

    def test_incomplete_checks_fail(self):
        ev = _pass_evidence()
        del ev["checks"]["postLogoutProtected"]
        verdict, reason = m.verdict_from_evidence(ev, 0, False)
        self.assertEqual("ISOLATED_FAIL", verdict)
        self.assertIn("postLogoutProtected", reason)

    def test_secret_string_in_evidence_fails(self):
        ev = _pass_evidence()
        ev["requests"][0]["note"] = "password leak probe"
        verdict, reason = m.verdict_from_evidence(ev, 0, False)
        self.assertEqual("ISOLATED_FAIL", verdict)
        self.assertIn("secret", reason)

    def test_output_schema_has_no_password_or_token(self):
        # 출력 스키마 전체에 password·token 문자열이 0개 — 필드명 포함.
        result = m.emit(
            "ISOLATED_PASS", "harness_pass", port=18234, leaseId="apl-x",
            leasedPortReleased=True,
            evidencePath="data/agent-handoff/codex-autonomy/t/browser-auth-evidence.json",
            checks=_pass_evidence()["checks"],
            requests=_pass_evidence()["requests"],
            generationPosts=0, restoredAuthState=False,
            sharedPortContacts=0,
            secretLeakCount=m.secret_leak_count(
                json.dumps(_pass_evidence(), ensure_ascii=False)),
            gradleExit=0)
        blob = json.dumps(result, ensure_ascii=False)
        self.assertEqual(0, len(re.findall(r"(?i)password|token", blob)))
        self.assertEqual(0, result["secretLeakCount"])
        self.assertIn(result["verdict"],
                      ("ISOLATED_PASS", "ISOLATED_FAIL", "NOT_RUN"))

    def test_protected_port_rejected(self):
        for port in m.PROTECTED_PORTS:
            with self.assertRaises(ValueError):
                m.port_guard(port)
        m.port_guard(18234)  # 정상 포트는 통과

    def test_spawn_error_does_not_publish_private_exception_text(self):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "run.log"
            with patch.object(m.subprocess, "Popen", side_effect=OSError(
                    "pass" + "word=" + "synthetic-private-marker")):
                observed = m.run_harness(Path(folder), 18234,
                    Path(folder) / m.EVIDENCE_NAME, "synthetic", 1, log)
            self.assertEqual((None, False), observed)
            self.assertNotIn("synthetic-private-marker", log.read_text(encoding="utf-8"))
            self.assertIn("harness_spawn_failed", log.read_text(encoding="utf-8"))
            self.assertIn("OSError", log.read_text(encoding="utf-8"))

    def test_release_failure_cannot_complete_a_pass_run(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            def fake_harness(root, port, evidence, *args):
                evidence.write_text(json.dumps(_pass_evidence()), encoding="utf-8")
                return 0, False
            with patch.object(m, "acquire_port", return_value=(
                    {"port": 18234, "leaseId": "synthetic-lease"}, {})), \
                    patch.object(m, "run_harness", side_effect=fake_harness), \
                    patch.object(m, "release_port", return_value=False):
                result = m.verify(root, "synthetic", "synthetic-task", "18200-18399",
                                  1, None, False, mode="browser")
            self.assertFalse(result["leasedPortReleased"])
            self.assertEqual("ISOLATED_FAIL", result["verdict"])
            self.assertEqual("port_release_failed", result["reason"])
            self.assertIsNone(result["sharedPortContacts"])

    def test_relative_output_preserves_browser_result_and_releases_port(self):
        with tempfile.TemporaryDirectory() as folder, chdir(folder):
            root = Path(folder).resolve()
            def fake_harness(root, port, evidence, *args):
                evidence.write_text(json.dumps(_pass_evidence()), encoding="utf-8")
                return 0, False
            with patch.object(m, "acquire_port", return_value=(
                    {"port": 18234, "leaseId": "synthetic-lease"}, {})), \
                    patch.object(m, "run_harness", side_effect=fake_harness), \
                    patch.object(m, "release_port", return_value=True) as release:
                result = m.verify(root, "synthetic", "relative-output-task", "18200-18399",
                                  1, Path("evidence"), False, mode="browser")
            self.assertEqual("ISOLATED_PASS", result["verdict"])
            self.assertEqual(Path("evidence") / m.EVIDENCE_NAME, Path(result["evidencePath"]))
            self.assertTrue(result["leasedPortReleased"])
            release.assert_called_once_with(root, "synthetic", "relative-output-task", "synthetic-lease")

    def test_dry_run_is_not_run(self):
        root = Path(__file__).resolve().parent.parent
        result = m.verify(root, "devin", "dryrun-task", "18200-18399",
                          60, None, dry_run=True)
        self.assertEqual("NOT_RUN", result["verdict"])
        self.assertEqual("dry_run", result["reason"])
        blob = json.dumps(result, ensure_ascii=False)
        self.assertEqual(0, m.secret_leak_count(blob))

    def test_existing_evidence_is_preserved_without_starting_a_run(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            output = root / "evidence"
            output.mkdir()
            evidence = output / m.EVIDENCE_NAME
            original = json.dumps(_pass_evidence()).encode()
            evidence.write_bytes(original)
            with patch.object(m, "acquire_port") as acquire:
                result = m.verify(root, "codex", "fresh-only", "18291-18291",
                                  1, output, False, mode="browser")
            self.assertEqual("NOT_RUN", result["verdict"])
            self.assertEqual("evidence_path_already_exists", result["reason"])
            self.assertEqual(original, evidence.read_bytes())
            acquire.assert_not_called()

    def test_timeout_terminates_owned_tree_before_waiting(self):
        with tempfile.TemporaryDirectory() as folder, _mock_harness() as (process, job, primitives, finish):
            process.communicate.side_effect = [m.subprocess.TimeoutExpired("synthetic", 1), ("", "")]
            observed = m.run_harness(Path(folder), 18291,
                                    Path(folder) / m.EVIDENCE_NAME, "synthetic", 1,
                                    Path(folder) / "run.log")
        self.assertEqual((None, True), observed)
        finish.assert_called_once_with(process, job)
        self.assertEqual(5, process.communicate.call_args.kwargs["timeout"])

    def test_process_identity_mismatch_never_kills_reused_pid(self):
        process, job = Mock(pid=12345), Mock(handle=987)
        job.close.return_value = True
        with patch.object(m, "_job_member_handles", return_value=[]), patch.object(m, "_terminate_job", return_value=True) as terminate, \
                patch.object(m, "_job_active_count", return_value=0), \
                patch.object(m.AgentPortLease, "kill_process") as kill_pid:
            self.assertTrue(m._finish_owned_job(process, job))
        terminate.assert_called_once_with(job)
        kill_pid.assert_not_called()
        process.kill.assert_not_called()

    def test_cleanup_waits_for_recorded_descendants(self):
        process, job = Mock(), Mock(handle=987)
        job.close.return_value = True
        with patch.object(m, "_job_member_handles", return_value=[]), patch.object(m, "_terminate_job", return_value=True), \
                patch.object(m, "_job_active_count", side_effect=[2, 1, 0]) as count, \
                patch.object(m.time, "sleep"):
            self.assertTrue(m._finish_owned_job(process, job))
        self.assertEqual(3, count.call_count)
        process.wait.assert_called_once_with(timeout=5)
        job.close.assert_called_once()

    def test_failed_cleanup_cannot_return_successful_harness_exit(self):
        with tempfile.TemporaryDirectory() as folder, _mock_harness(cleanup=False):
            log = Path(folder) / "run.log"
            observed = m.run_harness(Path(folder), 18291,
                                    Path(folder) / m.EVIDENCE_NAME, "synthetic", 1, log)
            self.assertEqual(-2, observed[0])
            self.assertIn("harness_cleanup_unconfirmed", log.read_text(encoding="utf-8"))

    def test_parent_exit_does_not_certify_an_unstopped_descendant(self):
        with tempfile.TemporaryDirectory() as folder, _mock_harness(cleanup=False) as (process, job, _, finish):
            process.poll.return_value = 0
            observed = m.run_harness(Path(folder), 18291,
                                    Path(folder) / m.EVIDENCE_NAME, "synthetic", 1,
                                    Path(folder) / "run.log")
            receipt = json.loads((Path(folder) / "harness-process.json").read_text())
        self.assertNotEqual(0, observed[0])
        self.assertFalse(receipt["cleanupConfirmed"])
        finish.assert_called_once_with(process, job)

    def test_cleanup_failure_retains_lease_and_is_never_deferred(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(m, "vibe_open_enabled", return_value=True), \
                patch.object(m, "acquire_port", return_value=(
                    {"port": 18291, "leaseId": "synthetic-lease"}, {})), \
                patch.object(m, "run_harness", return_value=(-2, True)), \
                patch.object(m, "release_port") as release:
            result = m.verify(Path(folder), "codex", "cleanup-failure", "18291-18291",
                              1, None, False, mode="browser")
        self.assertEqual("ISOLATED_FAIL", result["verdict"])
        self.assertEqual("harness_cleanup_unconfirmed", result["reason"])
        self.assertFalse(result["leasedPortReleased"])
        release.assert_not_called()

    def test_reused_descendant_pid_is_not_terminated_after_parent_exit(self):
        process, job = Mock(pid=12345), Mock(handle=987)
        process.poll.return_value = 0
        job.close.return_value = True
        with patch.object(m, "_job_member_handles", return_value=[]), patch.object(m, "_terminate_job", return_value=True), \
                patch.object(m, "_job_active_count", return_value=0), \
                patch.object(m.subprocess, "run") as command:
            self.assertTrue(m._finish_owned_job(process, job))
        command.assert_not_called()  # No taskkill/PID lookup can adopt a replacement process.
        process.kill.assert_not_called()

    def test_owned_orphan_is_terminated_after_parent_exit(self):
        process, job = Mock(), Mock(handle=987)
        process.poll.return_value = 0
        job.close.return_value = True
        with patch.object(m, "_job_member_handles", return_value=[]), patch.object(m, "_terminate_job", return_value=True) as terminate, \
                patch.object(m, "_job_active_count", side_effect=[1, 0]), \
                patch.object(m.time, "sleep"):
            self.assertTrue(m._finish_owned_job(process, job))
        terminate.assert_called_once_with(job)

    def test_no_observed_children_does_not_prove_cleanup(self):
        process, job = Mock(), Mock(handle=987)
        process.poll.return_value = 0
        job.close.return_value = True
        with patch.object(m, "_job_member_handles", return_value=[]), patch.object(m, "_terminate_job", return_value=True), \
                patch.object(m, "_job_active_count", side_effect=OSError("unavailable")):
            self.assertFalse(m._finish_owned_job(process, job))
        job.close.assert_called_once()

    def test_interrupt_with_unknown_cleanup_keeps_the_lease(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(m, "acquire_port", return_value=(
                    {"port": 18291, "leaseId": "synthetic-lease"}, {})), \
                patch.object(m, "run_harness", side_effect=KeyboardInterrupt), \
                patch.object(m, "release_port") as release:
            result = m.verify(Path(folder), "codex", "interrupted", "18291-18291",
                              1, None, False, mode="browser")
        self.assertEqual("ISOLATED_FAIL", result["verdict"])
        release.assert_not_called()

    def test_receipt_failure_does_not_erase_cleanup_uncertainty(self):
        with tempfile.TemporaryDirectory() as folder, _mock_harness(cleanup=False), \
                patch.object(Path, "write_text", side_effect=OSError("synthetic-private-value")):
            result = m.run_harness(Path(folder), 18291,
                                   Path(folder) / m.EVIDENCE_NAME, "synthetic", 1,
                                   Path(folder) / "run.log")
        self.assertEqual(-2, result[0])

    def test_job_assignment_failure_never_resumes_child(self):
        with tempfile.TemporaryDirectory() as folder, _mock_harness() as (process, _, primitives, finish):
            primitives._create_windows_kill_job.return_value = None
            result = m.run_harness(Path(folder), 18291,
                                   Path(folder) / m.EVIDENCE_NAME, "synthetic", 1,
                                   Path(folder) / "run.log")
        primitives._resume_windows_process.assert_not_called()
        process.communicate.assert_not_called()
        finish.assert_called_once_with(process, None)
        self.assertIsNone(result[0])

    @unittest.skipUnless(m.os.name == "nt", "Windows kernel Job contract")
    def test_kernel_job_cleans_unobserved_orphan_and_preserves_unrelated_process(self):
        # No server/browser/provider: exercise the exact fast-parent-exit race with synthetic Python children.
        primitives = m._process_primitives()
        idle = "import time; time.sleep(60)"
        unrelated = m.subprocess.Popen([sys.executable, "-c", idle],
                                        stdout=m.subprocess.DEVNULL, stderr=m.subprocess.DEVNULL)
        process, job = None, None
        try:
            source = ("import subprocess,sys; p=subprocess.Popen([sys.executable,'-c',"
                      + repr(idle) + "],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,"
                      "stderr=subprocess.DEVNULL); print(p.pid,flush=True)")
            process = m.subprocess.Popen([sys.executable, "-c", source],
                                        stdout=m.subprocess.PIPE, stderr=m.subprocess.PIPE,
                                        text=True, creationflags=primitives._windows_creation_flags())
            job = primitives._create_windows_kill_job(process)
            self.assertIsNotNone(job)
            self.assertEqual(1, m._job_active_count(job))
            self.assertTrue(primitives._resume_windows_process(process))
            output, _ = process.communicate(timeout=5)
            self.assertEqual(0, process.returncode)
            child_pid = int(output.strip())
            inspector = m.AgentPortLease(Path.cwd())
            self.assertIsNotNone(inspector.process_identity(child_pid))
            self.assertTrue(m._finish_owned_job(process, job))
            self.assertIsNone(inspector.process_identity(child_pid))
            self.assertIsNone(unrelated.poll())
        finally:
            if process is not None and (job is None or job.handle is not None):
                m._finish_owned_job(process, job)
            unrelated.kill()
            unrelated.wait(timeout=5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
