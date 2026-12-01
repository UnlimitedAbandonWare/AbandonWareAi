"""t337u-09 classify_recovery 엣지 케이스 검증.

정확한 실행 명령: python -B -m unittest scripts.test_dot_autonomy_recovery
모든 케이스는 순수 분류만 검증한다 — 실제 kill/resume/프로세스 접근 없음.
"""
import copy
import subprocess
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scripts import dot_autonomy_recovery as rec  # noqa: E402

NOW = 1_762_600_000.0
T0 = NOW - 120.0  # run 시작 시각 (epoch)


def base_run(**kw):
    run = {
        "runId": "11111111-2222-3333-4444-555555555555",
        "pid": 4242,
        "status": "running",
        "startedAt": T0,
        "owner": "GrokBot-t337u-09-recovery",
        "lastHeartbeatAt": NOW - 10.0,
        "commandArgv": ["C:/bin/devin.exe", "-p"],
    }
    run.update(kw)
    return run


def proc(pid, **kw):
    row = {"pid": pid, "createdAt": T0 + 1.0, "path": "C:/bin/devin.exe",
           "runId": "11111111-2222-3333-4444-555555555555"}
    row.update(kw)
    return row


class TestMeta(unittest.TestCase):
    def test_verdict_and_action_in_vocab(self):
        run = base_run()
        result = rec.classify_recovery(run, [proc(4242)], NOW)
        self.assertIn(result["verdict"], rec.VERDICTS)
        self.assertIn(result["action"], rec.ACTIONS)
        self.assertEqual(result["schemaVersion"], rec.SCHEMA_VERSION)

    def test_no_import_side_effects(self):
        # 임포트 부작용 없음: stdout/stderr 무출력 + 정상 종료
        root = Path(__file__).resolve().parent.parent
        result = subprocess.run(
            [sys.executable, "-B", "-c",
             "import scripts.dot_autonomy_recovery"],
            cwd=str(root), capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, "")


class TestInvalidAndOwnership(unittest.TestCase):
    def test_missing_runid_invalid(self):
        result = rec.classify_recovery({"status": "running"}, [], NOW)
        self.assertEqual(result["verdict"], "INVALID")
        self.assertTrue(result["terminal"])
        self.assertTrue(result["preventNewJobs"])
        self.assertEqual(result["action"], "none")

    def test_non_dict_run_invalid(self):
        result = rec.classify_recovery("garbage", [], NOW)
        self.assertEqual(result["verdict"], "INVALID")

    def test_foreign_claim_never_acted(self):
        # 회복 클레임 소유권: claimant != owner -> 외국 작업 보존
        run = base_run(claimedBy="other-agent")
        result = rec.classify_recovery(run, [proc(4242)], NOW)
        self.assertEqual(result["verdict"], "FOREIGN")
        self.assertTrue(result["claim"]["foreign"])
        self.assertFalse(result["claim"]["claimable"])
        self.assertEqual(result["action"], "none")
        self.assertTrue(result["terminal"])

    def test_same_owner_claim_not_foreign(self):
        run = base_run(claimedBy="GrokBot-t337u-09-recovery")
        result = rec.classify_recovery(run, [proc(4242)], NOW)
        self.assertNotEqual(result["verdict"], "FOREIGN")
        self.assertTrue(result["claim"]["claimable"])

    def test_missing_owner_not_claimable(self):
        run = base_run(owner=None)
        result = rec.classify_recovery(run, [proc(4242)], NOW)
        self.assertFalse(result["claim"]["claimable"])
        self.assertEqual(result["claim"]["claimableReason"], "owner_unrecorded")


class TestTerminalClasses(unittest.TestCase):
    def test_done_passed(self):
        run = base_run(status="passed", exitCode=0)
        result = rec.classify_recovery(run, [], NOW)
        self.assertEqual(result["verdict"], "DONE")
        self.assertFalse(result["preventNewJobs"])
        self.assertTrue(result["terminal"])

    def test_done_beats_stray_stop_marker(self):
        # 종결 증거가 stray stop 마커보다 우선
        run = base_run(status="passed", exitCode=0,
                       failures=["stop_unconfirmed"])
        result = rec.classify_recovery(run, [], NOW)
        self.assertEqual(result["verdict"], "DONE")

    def test_explicit_denial_final_no_route(self):
        # 진짜 사용자 거부 = FINAL, 어떤 방법/경로 재시도도 없음
        run = base_run(status="failed", userDenied=True, exitCode=1)
        result = rec.classify_recovery(run, [], NOW)
        self.assertEqual(result["verdict"], "DENIED_FINAL")
        self.assertTrue(result["terminal"])
        self.assertTrue(result["preventNewJobs"])
        self.assertNotIn(result["action"], ("resume", "needs_ui"))
        self.assertTrue(result["audit"]["neverReplay"])

    def test_denial_beats_passed(self):
        run = base_run(status="passed", userDenied=True, exitCode=0)
        result = rec.classify_recovery(run, [], NOW)
        self.assertEqual(result["verdict"], "DENIED_FINAL")

    def test_ambiguous_rejected_is_needs_ui_not_denial(self):
        # t336u-10 규칙: 답변자 증거 없는 'rejected' 는 거부가 아니라 UI 부재
        run = base_run(status="failed", failures=["rejected"], exitCode=1)
        result = rec.classify_recovery(run, [], NOW)
        self.assertEqual(result["verdict"], "NEEDS_UI")
        self.assertEqual(result["action"], "needs_ui")
        self.assertFalse(result["terminal"])

    def test_awaiting_approval_noninteractive_needs_ui(self):
        # 비대화형 UI 부재 -> 정상 가시 재개, 자동 승인 아님
        run = base_run(status="awaiting_approval", interactive=False)
        result = rec.classify_recovery(run, [], NOW)
        self.assertEqual(result["verdict"], "NEEDS_UI")
        self.assertEqual(result["reason"], "missing_interactive_ui")
        self.assertEqual(result["action"], "needs_ui")

    def test_blocked_hold_statuses_need_ui(self):
        for status in ("blocked", "hold"):
            run = base_run(status=status)
            result = rec.classify_recovery(run, [], NOW)
            self.assertEqual(result["verdict"], "NEEDS_UI",
                             "status %r" % status)

    def test_http_401_403_429_stop_no_retry(self):
        # rate/auth 오류는 절대 재시도 금지
        for code in (401, 403, 429):
            run = base_run(status="failed", exitCode=1,
                           lastError={"httpStatus": code})
            result = rec.classify_recovery(run, [], NOW)
            self.assertEqual(result["verdict"], "STOP_NO_RETRY",
                             "http %d" % code)
            self.assertTrue(result["terminal"])
            self.assertTrue(result["preventNewJobs"])
            self.assertEqual(result["action"], "finalize")

    def test_rate_limit_marker_stops(self):
        run = base_run(status="failed", exitCode=1, failures=["rate_limit"])
        result = rec.classify_recovery(run, [], NOW)
        self.assertEqual(result["verdict"], "STOP_NO_RETRY")
        self.assertEqual(result["reason"], "rate_limit")

    def test_stopped_and_interrupted_status_stop(self):
        for status in ("stopped", "interrupted"):
            run = base_run(status=status)
            result = rec.classify_recovery(run, [], NOW)
            self.assertEqual(result["verdict"], "STOP_NO_RETRY",
                             "status %r" % status)

    def test_timeout_interruption_is_expired(self):
        run = base_run(status="interrupted",
                       interruptionReason="timeout")
        result = rec.classify_recovery(run, [], NOW)
        self.assertEqual(result["verdict"], "EXPIRED")
        self.assertTrue(result["preventNewJobs"])

    def test_deadline_passed_expired_blocks_new_jobs(self):
        # 만료된 run은 신규 잡 시작을 막는다
        run = base_run(runTimeoutSeconds=60)
        result = rec.classify_recovery(
            run, [proc(4242)], NOW)
        self.assertEqual(result["verdict"], "EXPIRED")
        self.assertTrue(result["preventNewJobs"])
        self.assertTrue(result["terminal"])
        # 만료돼도 프로세스가 살아있으면 감사에 남긴다 (모듈이 kill 하지 않음)
        self.assertTrue(result["process"]["stillAlive"])

    def test_deadline_not_yet_reached_not_expired(self):
        run = base_run(runTimeoutSeconds=3600)
        result = rec.classify_recovery(run, [proc(4242)], NOW)
        self.assertNotEqual(result["verdict"], "EXPIRED")


class TestEvidenceClasses(unittest.TestCase):
    def test_exit_zero_without_done_evidence(self):
        # exit 0 만으로 DONE 이 아니다 — 증거 수집 필요
        run = base_run(status="failed", exitCode=0)
        result = rec.classify_recovery(run, [], NOW)
        self.assertEqual(result["verdict"], "EXITED_UNVERIFIED")
        self.assertEqual(result["action"], "collect_evidence")
        self.assertFalse(result["terminal"])

    def test_partial_tests_not_full_verdict(self):
        run = base_run(status="failed", exitCode=1,
                       testEvidence={"status": "partial_summary"})
        result = rec.classify_recovery(run, [], NOW)
        self.assertEqual(result["verdict"], "PARTIAL")
        self.assertEqual(result["action"], "collect_evidence")

    def test_suite_list_mismatch_is_partial(self):
        run = base_run(status="failed", exitCode=1,
                       expectedSuites=["a", "b"], observedSuites=["a"])
        result = rec.classify_recovery(run, [], NOW)
        self.assertEqual(result["verdict"], "PARTIAL")

    def test_other_failure_bounded_retry(self):
        # 'other' 분류는 정확히 하나의 bounded 재시도
        run = base_run(status="failed", exitCode=1)
        result = rec.classify_recovery(run, [], NOW)
        self.assertEqual(result["verdict"], "FAILED_RETRYABLE")
        self.assertEqual(result["action"], "resume")
        self.assertEqual(result["failureClass"], "other")
        self.assertTrue(result["retry"]["allowed"])
        self.assertEqual(result["retry"]["max"], 1)

    def test_other_failure_retry_exhausted(self):
        run = base_run(status="failed", exitCode=1,
                       recovery={"attempts": 1, "maxAttempts": 1})
        result = rec.classify_recovery(run, [], NOW)
        self.assertEqual(result["verdict"], "RETRY_EXHAUSTED")
        self.assertTrue(result["terminal"])
        self.assertTrue(result["preventNewJobs"])
        self.assertFalse(result["retry"]["allowed"])


class TestLiveEvaluation(unittest.TestCase):
    def test_processes_none_is_transport_unknown_not_dead(self):
        # transport 미확인은 절대 죽음이 아니다
        result = rec.classify_recovery(base_run(), None, NOW)
        self.assertEqual(result["verdict"], "TRANSPORT_UNKNOWN")
        self.assertEqual(result["action"], "observe")
        self.assertFalse(result["terminal"])

    def test_garbage_processes_transport_unknown(self):
        result = rec.classify_recovery(base_run(), "not-a-list", NOW)
        self.assertEqual(result["verdict"], "TRANSPORT_UNKNOWN")

    def test_transport_marker_unknown(self):
        run = base_run(transport="unknown")
        result = rec.classify_recovery(run, [proc(4242)], NOW)
        self.assertEqual(result["verdict"], "TRANSPORT_UNKNOWN")

    def test_unrecorded_pid_transport_unknown(self):
        run = base_run(pid=None)
        result = rec.classify_recovery(run, [], NOW)
        self.assertEqual(result["verdict"], "TRANSPORT_UNKNOWN")
        self.assertEqual(result["reason"], "pid_unrecorded")

    def test_alive_fresh_heartbeat(self):
        result = rec.classify_recovery(base_run(), [proc(4242)], NOW)
        self.assertEqual(result["verdict"], "ALIVE")
        self.assertEqual(result["reason"], "alive_heartbeat_fresh")
        self.assertTrue(result["heartbeat"]["observed"])
        self.assertFalse(result["terminal"])

    def test_heartbeat_unobserved_not_stalled(self):
        # 실제 하트비트 없음은 stall 증거가 아니라 alive 의 별개 판정
        run = base_run()
        del run["lastHeartbeatAt"]
        result = rec.classify_recovery(run, [proc(4242)], NOW)
        self.assertEqual(result["verdict"], "ALIVE")
        self.assertEqual(result["reason"], "heartbeat_unobserved")

    def test_stale_heartbeat_stalled(self):
        run = base_run(lastHeartbeatAt=NOW - 999.0)
        result = rec.classify_recovery(run, [proc(4242)], NOW)
        self.assertEqual(result["verdict"], "STALLED")
        self.assertEqual(result["action"], "stop_review")
        self.assertFalse(result["terminal"])

    def test_heartbeat_boundary_not_stalled(self):
        # age == staleAfter 는 stall 아님 (초과만)
        run = base_run(lastHeartbeatAt=NOW - 300.0)
        result = rec.classify_recovery(run, [proc(4242)], NOW)
        self.assertEqual(result["verdict"], "ALIVE")

    def test_process_gone_orphaned_resume(self):
        result = rec.classify_recovery(base_run(), [], NOW)
        self.assertEqual(result["verdict"], "ORPHANED")
        self.assertEqual(result["reason"], "process_gone")
        self.assertEqual(result["action"], "resume")
        self.assertFalse(result["terminal"])

    def test_process_gone_retry_exhausted_finalizes(self):
        run = base_run(recoveryAttempts=1, maxRecoveryAttempts=1)
        result = rec.classify_recovery(run, [], NOW)
        self.assertEqual(result["verdict"], "ORPHANED")
        self.assertTrue(result["terminal"])
        self.assertTrue(result["preventNewJobs"])
        self.assertEqual(result["action"], "finalize")

    def test_surviving_children_reported(self):
        run = base_run()
        child = proc(9999, parentPid=4242, role="acp-child")
        result = rec.classify_recovery(run, [child], NOW)
        self.assertEqual(result["verdict"], "ORPHANED")
        self.assertIn(9999, result["survivingChildren"])

    def test_stale_pid_reuse_created_after_launch(self):
        # 같은 pid, 더 늦은 생성시각 = 재사용 — 절대 alive 로 보지 않는다
        reused = proc(4242, createdAt=T0 + 999.0)
        result = rec.classify_recovery(base_run(), [reused], NOW)
        self.assertEqual(result["verdict"], "ORPHANED")
        self.assertEqual(result["reason"], "pid_reused")
        self.assertTrue(result["process"]["pidReused"])
        self.assertIn("created_after_launch", result["process"]["reasons"])

    def test_stale_pid_reuse_runid_mismatch(self):
        reused = proc(4242, runId="99999999-aaaa-bbbb-cccc-dddddddddddd")
        result = rec.classify_recovery(base_run(), [reused], NOW)
        self.assertEqual(result["verdict"], "ORPHANED")
        self.assertEqual(result["reason"], "pid_reused")
        self.assertIn("runId_mismatch", result["process"]["reasons"])

    def test_stale_pid_reuse_image_mismatch(self):
        reused = proc(4242, path="C:/other/notepad.exe")
        result = rec.classify_recovery(base_run(), [reused], NOW)
        self.assertEqual(result["verdict"], "ORPHANED")
        self.assertIn("image_mismatch", result["process"]["reasons"])

    def test_pid_reuse_exhausted_is_terminal(self):
        reused = proc(4242, createdAt=T0 + 999.0)
        run = base_run(recoveryAttempts=5, maxRecoveryAttempts=1)
        result = rec.classify_recovery(run, [reused], NOW)
        self.assertTrue(result["terminal"])
        self.assertTrue(result["preventNewJobs"])
        self.assertEqual(result["action"], "finalize")

    def test_within_tolerance_alive(self):
        near = proc(4242, createdAt=T0 + 5.0)
        result = rec.classify_recovery(base_run(), [near], NOW)
        self.assertEqual(result["verdict"], "ALIVE")

    def test_dict_form_processes(self):
        result = rec.classify_recovery(
            base_run(), {4242: proc(4242)}, NOW)
        self.assertEqual(result["verdict"], "ALIVE")

    def test_single_process_dict(self):
        result = rec.classify_recovery(base_run(), proc(4242), NOW)
        self.assertEqual(result["verdict"], "ALIVE")


class TestJobCounting(unittest.TestCase):
    def test_node_wrapper_acp_child_not_extra_jobs(self):
        # node wrapper/ACP 자식은 별개 Devin/Codex 잡이 아니다
        rows = [
            proc(4242, role="run"),
            proc(5000, role="node-wrapper", parentPid=4242),
            proc(5001, role="acp-child", parentPid=5000),
        ]
        result = rec.classify_recovery(base_run(), rows, NOW)
        self.assertEqual(result["jobs"]["activeJobs"], 1)
        self.assertIn(5000, result["jobs"]["auxProcesses"])
        self.assertIn(5001, result["jobs"]["auxProcesses"])

    def test_distinct_runids_count(self):
        rows = [proc(1, runId="a"), proc(2, runId="a", role="acp-child"),
                proc(3, runId="b"), proc(4)]
        result = rec.classify_recovery(base_run(), rows, NOW)
        # run:a x1 + run:b x1 + 무명 비보조 proc x1 = 3
        self.assertEqual(result["jobs"]["activeJobs"], 3)

    def test_lone_aux_not_a_job(self):
        rows = [proc(4242), proc(7000, role="node-wrapper")]
        result = rec.classify_recovery(base_run(), rows, NOW)
        self.assertEqual(result["jobs"]["activeJobs"], 1)
        self.assertIn(7000, result["jobs"]["auxProcesses"])

    def test_uncounted_when_processes_unknown(self):
        result = rec.classify_recovery(base_run(), None, NOW)
        self.assertIsNone(result["jobs"]["activeJobs"])
        self.assertFalse(result["jobs"]["counted"])


class TestProgressObservations(unittest.TestCase):
    """Explicit evidence history cannot be replaced by fresh heartbeat."""

    def history(self, *fingerprints, baseline="a" * 64):
        return [{"observedAt": NOW - 90 + n * 30,
                 "observationStatus": "observed",
                 "baselineFingerprint": baseline, "evidenceFingerprint": value}
                for n, value in enumerate(fingerprints or ("b" * 64,) * 3)]

    def classify(self, history=None, **fields):
        run = base_run(baselineFingerprint="a" * 64,
                       progressObservations=self.history() if history is None else history)
        run.update(fields)
        return rec.classify_recovery(run, [proc(4242)], NOW)

    def test_live_process_with_two_unchanged_comparisons_collects_evidence(self):
        result = self.classify()
        self.assertEqual(result["verdict"], "ALIVE")
        self.assertTrue(result["process"]["stillAlive"])
        self.assertEqual(result["action"], "collect_evidence")
        self.assertEqual(result["progress"]["status"], "NO_NEW_EVIDENCE")
        self.assertEqual(result["progress"]["noNewEvidenceStreak"], 2)

    def test_missing_fields_preserve_legacy_action_and_explicit_not_run(self):
        result = rec.classify_recovery(base_run(), [proc(4242)], NOW)
        self.assertEqual(result["action"], "none")
        self.assertEqual(result["reason"], "alive_heartbeat_fresh")
        self.assertEqual(result["progress"]["status"], "NOT_RUN")

    def test_two_observations_record_only_one_unchanged_comparison(self):
        result = self.classify(self.history("b" * 64, "b" * 64))
        self.assertEqual(result["progress"]["noNewEvidenceStreak"], 1)
        self.assertEqual(result["action"], "none")

    def test_initial_observation_requires_comparison(self):
        result = self.classify(self.history("b" * 64))
        self.assertEqual(result["progress"]["status"], "BASELINE")
        self.assertEqual(result["action"], "observe")

    def test_new_evidence_resets_streak_without_claiming_done(self):
        result = self.classify(self.history("b" * 64, "b" * 64, "c" * 64))
        self.assertEqual(result["progress"]["status"], "NEW_EVIDENCE")
        self.assertEqual(result["progress"]["noNewEvidenceStreak"], 0)
        self.assertEqual(result["verdict"], "ALIVE")

    def test_changed_baseline_requires_revalidation(self):
        result = self.classify(baselineFingerprint="c" * 64)
        self.assertEqual(result["progress"]["status"], "BASELINE_CHANGED")
        self.assertEqual(result["progress"]["noNewEvidenceStreak"], 0)
        self.assertEqual(result["action"], "observe")

    def test_old_baseline_does_not_contribute_to_current_streak(self):
        history = self.history()
        history[-1]["baselineFingerprint"] = "c" * 64
        result = self.classify(history, baselineFingerprint="c" * 64)
        self.assertEqual(result["progress"]["status"], "BASELINE_CHANGED")
        self.assertEqual(result["progress"]["noNewEvidenceStreak"], 0)

    def test_invalid_unknown_stale_and_duplicate_observations_stay_unknown(self):
        mutations = [lambda h: h[-1].update(observationStatus="unknown"),
                     lambda h: h[-1].update(observedAt=h[-2]["observedAt"]),
                     lambda h: h[-1].update(observedAt=float("nan")),
                     lambda h: h[-1].update(observedAt=NOW + 1),
                     lambda h: h[-1].pop("evidenceFingerprint"),
                     lambda h: [r.update(observedAt=r["observedAt"] - 1000) for r in h]]
        for mutate in mutations:
            with self.subTest(mutation=mutations.index(mutate)):
                history = self.history()
                mutate(history)
                result = self.classify(history)
                self.assertEqual(result["progress"]["status"], "UNKNOWN")
                self.assertEqual(result["progress"]["noNewEvidenceStreak"], 0)
                self.assertEqual(result["action"], "observe")

    def test_acknowledged_collection_is_not_repeated_after_owner_change(self):
        key = self.classify()["progress"]["collectionFingerprint"]
        result = self.classify(lastProgressCollectionFingerprint=key,
                               owner="replacement-worker", claimedBy="replacement-worker",
                               recovery={"attempts": 1, "maxAttempts": 1})
        self.assertEqual(result["action"], "none")
        self.assertTrue(result["progress"]["collectionRequested"])
        self.assertEqual(result["retry"]["count"], 1)

    def test_stale_predecessors_cannot_establish_no_progress(self):
        for times in ((NOW - 1000, NOW - 900, NOW - 10),
                      (NOW - 121, NOW - 60, NOW - 10)):
            with self.subTest(times=times):
                history = self.history()
                for row, at in zip(history, times):
                    row["observedAt"] = at
                result = self.classify(history, heartbeatStaleSec=120)
                self.assertEqual(result["verdict"], "ALIVE")
                self.assertEqual(result["progress"]["status"], "UNKNOWN")
                self.assertEqual(result["progress"]["reason"], "progress_observation_stale")
                self.assertEqual(result["progress"]["noNewEvidenceStreak"], 0)
                self.assertEqual(result["action"], "observe")

    def test_fresh_history_including_exact_ttl_boundary_still_compares(self):
        history = self.history()
        history[0]["observedAt"] = NOW - 120
        result = self.classify(history, heartbeatStaleSec=120)
        self.assertEqual(result["progress"]["status"], "NO_NEW_EVIDENCE")
        self.assertEqual(result["progress"]["noNewEvidenceStreak"], 2)
        self.assertEqual(result["action"], "collect_evidence")

    def test_safety_priorities_cannot_be_overridden_by_progress(self):
        cases = [({"userDenied": True}, "DENIED_FINAL"),
                 ({"failures": ["auth_failed"]}, "STOP_NO_RETRY"),
                 ({"failures": ["rate_limit"]}, "STOP_NO_RETRY"),
                 ({"interruptionReason": "timeout"}, "EXPIRED"),
                 ({"claimedBy": "foreign-owner"}, "FOREIGN")]
        for fields, verdict in cases:
            with self.subTest(verdict=verdict):
                result = self.classify(**fields)
                self.assertEqual(result["verdict"], verdict)
                self.assertNotEqual(result["action"], "collect_evidence")
                self.assertEqual(result["progress"]["status"], "NOT_RUN")

    def test_unknown_transport_never_uses_evidence_to_infer_liveness(self):
        result = self.classify(transport="unknown")
        self.assertEqual(result["verdict"], "TRANSPORT_UNKNOWN")
        self.assertEqual(result["progress"]["status"], "NOT_RUN")

    def test_inputs_are_not_mutated(self):
        history = self.history()
        original = copy.deepcopy(history)
        self.classify(history)
        self.assertEqual(history, original)

    def test_caller_without_forwarding_fields_remains_not_run(self):
        from scripts import dot_bounded_autonomy as bounded
        job = base_run(baselineFingerprint="a" * 64,
                       progressObservations=self.history(), lastToolAt=NOW - 10)
        result = bounded.classify_job(job, [proc(4242)], NOW)
        self.assertEqual(result["progress"]["status"], "NOT_RUN")
        self.assertEqual(result["action"], "none")


class TestTimeCoercion(unittest.TestCase):
    def test_iso_now_and_records(self):
        run = base_run(startedAt="2026-11-08T12:00:00+00:00",
                       lastHeartbeatAt="2026-11-08T12:01:00+00:00")
        result = rec.classify_recovery(
            run, [proc(4242)], "2026-11-08T12:01:10+00:00")
        self.assertEqual(result["verdict"], "ALIVE")

    def test_datetime_now(self):
        run = base_run()
        result = rec.classify_recovery(
            run, [proc(4242)],
            datetime.fromtimestamp(NOW, timezone.utc))
        self.assertEqual(result["verdict"], "ALIVE")

    def test_iso_start_anchor_for_reuse(self):
        run = base_run(startedAt="2026-11-08T12:00:00Z")
        reused = proc(4242, createdAt="2026-11-08T14:00:00Z")
        result = rec.classify_recovery(
            run, [reused], "2026-11-08T14:30:00Z")
        self.assertEqual(result["reason"], "pid_reused")


if __name__ == "__main__":
    unittest.main()
