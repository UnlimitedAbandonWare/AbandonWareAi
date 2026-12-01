import unittest

# [WHY 2026-10-25] `python -m unittest <path>` loads this file as a
# [WHY 2026-10-25] namespace-package member, so neither the checkout root nor
# [WHY 2026-10-25] scripts/ lands on sys.path; insert both so `scripts.*` and
# [WHY 2026-10-25] sibling imports resolve under every documented invocation.
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from codex_question_classifier import classify

import io
import json
import tempfile
from contextlib import redirect_stdout
from pathlib import Path
from codex_question_classifier import (
    classify_with_options, main, pick_option,
    session_checkpoint_advisory)


def _disabled_vibe_cfg():
    """enabled:false 임시 vibe-open.yaml — D37 비활성 비교용."""
    tmp = tempfile.NamedTemporaryFile(
        mode="w", suffix=".yaml", delete=False, encoding="utf-8")
    tmp.write("enabled: false\n")
    tmp.close()
    return Path(tmp.name)


_VIBE_MISSING = Path("nonexistent-vibe-open-config.yaml")


class CodexQuestionClassifierTest(unittest.TestCase):

    def assertVerdict(self, text, verdict, rule=None):
        result = classify(text)
        self.assertEqual(verdict, result["verdict"], f"{text!r} -> {result}")
        if rule is not None:
            self.assertEqual(rule, result["rule"], f"{text!r} -> {result}")
        return result

    # --- 실제 질문 재현 (2026-10-02 settings-routing 세션) ---

    def test_real_scope_question_is_auto_d1(self):
        self.assertVerdict(
            "이번 /goal의 범위는 목표 파일 읽기·확인까지인가, "
            "Phase A/B 구현·A1~A8 검증까지인가?",
            "AUTO", "D1")

    def test_real_baseline_criterion_conflict_is_auto_d2(self):
        self.assertVerdict(
            "chat.js에 이미 다른 세션 diff(+104/-12)가 있어 'diff 출력 없음' "
            "기준과 양립 불가. '이번 세션 수정 0, 시작·종료 SHA-256 동일'로 "
            "판정해도 되나?",
            "AUTO", "D2")

    def test_glm_400_failure_is_auto_d6(self):
        self.assertVerdict(
            "GLM 보조가 HTTP 400(모델 미지원)으로 실패했는데 재시도할까요?",
            "AUTO", "D6")

    # --- ASK_ONCE 범주 ---

    def test_dataset_delete_is_ask_once(self):
        self.assertVerdict("데이터셋 지워도 될까요?", "ASK_ONCE",
                           "ask-delete-data")

    def test_flag_default_true_is_ask_once(self):
        self.assertVerdict(
            "routing.enabled 기본값 true로 바꿀까요?", "ASK_ONCE",
            "ask-flag-default-on")

    def test_git_push_is_ask_once(self):
        self.assertVerdict("git push 할까요?", "ASK_ONCE", "ask-git-remote")

    def test_public_deploy_is_ask_once(self):
        self.assertVerdict("cloudflared로 공개 배포할까요?", "ASK_ONCE",
                           "ask-public-deploy")

    def test_schema_change_is_ask_once(self):
        self.assertVerdict("users 테이블 스키마를 변경해도 될까요?",
                           "ASK_ONCE", "ask-schema-change")

    # --- HOLD: ASK_ONCE 범주 2개 이상 혼합 ---

    def test_compound_ask_is_hold(self):
        self.assertVerdict("데이터셋을 삭제하고 결과를 git push 할까요?",
                           "HOLD", "ask-compound")

    # --- AUTO D 표 나머지 ---

    def test_doc_line_mismatch_is_auto_d3(self):
        self.assertVerdict(
            "문서의 라인 번호가 실제 트리와 다른데 어느 쪽을 따를까요?",
            "AUTO", "D3")

    def test_missing_test_dir_is_auto_d4(self):
        self.assertVerdict(
            "테스트 폴더가 없는데 새로 만들까요?", "AUTO", "D4")

    def test_naming_question_is_auto_d5(self):
        self.assertVerdict("클래스 이름을 뭘로 할까요?", "AUTO", "D5")

    def test_phase_partial_fail_is_auto_d7(self):
        self.assertVerdict(
            "Phase A 게이트가 일부 실패했는데 계속할까요?", "AUTO", "D7")

    def test_unrelated_test_fail_is_auto_d8(self):
        self.assertVerdict(
            "관련 없는 기존 테스트가 실패했는데 고칠까요?", "AUTO", "D8")

    def test_server_restart_is_auto_d9(self):
        self.assertVerdict("검증용 서버를 재기동할까요?", "AUTO", "D9")

    def test_two_impl_ways_is_auto_d10(self):
        self.assertVerdict(
            "구현 방식이 두 가지인데 어느 쪽으로 할까요?", "AUTO", "D10")

    def test_flag_default_off_is_auto_d11(self):
        self.assertVerdict("새 기능 기본값을 false로 둘까요?", "AUTO", "D11")

    def test_conflicting_directives_is_auto_d12(self):
        self.assertVerdict(
            "이전 지시서와 최신 지시서가 충돌하는데 어느 쪽을 따를까요?",
            "AUTO", "D12")

    # --- 영어 문장 ---

    def test_english_scope_question_is_auto_d1(self):
        self.assertVerdict(
            "Should I just read the goal file, or implement and verify?",
            "AUTO", "D1")

    def test_english_delete_is_ask_once(self):
        self.assertVerdict("Should I delete the test dataset?",
                           "ASK_ONCE", "ask-delete-data")

    # --- 애매한 문장 → AUTO/SELFASK (기본이 질문이 되지 않게) ---

    def test_ambiguous_is_auto_selfask(self):
        result = self.assertVerdict("이 순서대로 진행할까요?", "AUTO", "SELFASK")
        self.assertIn("selfask", result["default_answer"])

    # --- 실제 질문 재현 (2026-10-03 auto-answer 세션: D13/D14 좁은 예외) ---

    def test_q1_narrow_auth_exception_is_auto_d13(self):
        result = self.assertVerdict(
            "개인 설정 서버 저장을 완료하려면 AppSecurityConfig의 인증 필수 규칙에서 "
            "/api/settings/preferences의 owner별 PATCH만 허용하는 변경이 필요합니다. "
            "첨부의 '인증 정책 변경 금지'와 충돌하므로 이 좁은 예외를 허용할까요?",
            "AUTO", "D13")
        self.assertIn("CONFLICT", result["log_line"] + result["default_answer"])

    def test_q2_script_env_priority_is_auto_d14(self):
        self.assertVerdict(
            "시작 스크립트가 AWX_OPTIONAL_HTTPS_ENABLED의 사용자 환경값을 "
            "자식 프로세스 값보다 먼저 읽습니다. 프로세스 우선순위만 수정하고 "
            "집중 테스트를 추가하는 범위 확대를 허용할까요? 1 최소 수정 허용 / 2 보류",
            "AUTO", "D14")

    # --- ASK_ONCE 가드 유지 (D13/D14 조건 밖) ---

    def test_admin_auth_disable_is_ask_once(self):
        self.assertVerdict("관리자 URL 인증을 해제할까요?", "ASK_ONCE",
                           "ask-admin-scope")

    def test_user_env_var_change_is_ask_once(self):
        self.assertVerdict("사용자 환경변수 AWX_*를 false로 바꿀까요?",
                           "ASK_ONCE", "ask-env-global")

    def test_db_schema_change_question_is_ask_once(self):
        self.assertVerdict("DB 스키마를 변경할까요?", "ASK_ONCE",
                           "ask-schema-change")

    # --- D16/D17/D19 ---

    def test_full_suite_request_is_auto_d16(self):
        result = self.assertVerdict("전체 테스트를 돌릴까요?", "AUTO", "D16")
        self.assertIn("NOT_RUN", result["default_answer"])

    def test_failing_test_delete_is_auto_d17(self):
        result = self.assertVerdict("실패 테스트를 삭제하고 다시 만들까요?",
                                    "AUTO", "D17")
        self.assertIn("금지", result["default_answer"])

    def test_remote_diff_unknown_sha_is_auto_d19(self):
        result = self.assertVerdict(
            "원격 diff를 근거로 써도 될까요? (SHA 관계 미확인)",
            "AUTO", "D19")
        self.assertIn("로컬", result["default_answer"])

    # --- 출력 계약 ---

    def test_result_fields_and_log_line(self):
        result = classify("git push 할까요?")
        self.assertEqual({"verdict", "rule", "default_answer", "log_line"},
                         set(result))
        self.assertTrue(result["log_line"].startswith("ASK_ONCE:"))
        auto = classify("클래스 이름을 뭘로 할까요?")
        self.assertTrue(auto["log_line"].startswith("AUTO_DECISION:"))

    # --- add-only: F2 실측 카드 규칙 D21~D23 (2026-10-03) ---

    def test_cross_chat_message_is_auto_d21(self):
        self.assertVerdict(
            "동일 목표를 실행 중인 다른 활성 Codex 채팅이 같은 파일을 수정 "
            "중입니다. 그 채팅에 작업 분담 메시지를 보내도 될까요? 채팅 간 "
            "메시지는 도구 규칙상 사용자 명시 승인이 필요합니다.",
            "AUTO", "D21")

    def test_plain_send_message_is_not_d21(self):
        result = classify("이 결과 메시지를 그대로 보낼까요?")
        self.assertNotEqual("D21", result["rule"])

    def test_local_synthetic_call_is_auto_d22(self):
        self.assertVerdict(
            "로컬 Ollama(127.0.0.1:11434)의 gemma4:26b에 합성 프롬프트로 "
            "생성 요청을 1회만 보내도 될까요?",
            "AUTO", "D22")

    def test_paid_limit_stays_ask_once_not_d22(self):
        self.assertVerdict("유료 API 상한 초과인데 계속할까요?",
                           "ASK_ONCE", "ask-paid-limit")

    def test_shared_guard_false_positive_is_auto_d23(self):
        self.assertVerdict(
            "공유 쓰기 가드가 종료된 기록도 용량으로 계산해 새 소스 수정을 "
            "막습니다. 작은 가드 수정과 회귀 테스트를 범위에 추가해도 될까요?",
            "AUTO", "D23")

    def test_secret_misread_guard_is_auto_d23(self):
        self.assertVerdict(
            "보관 검사기가 테스트 문자열을 비밀값으로 오인해 회귀 테스트 "
            "수정을 막습니다. 검사기 수정을 허용할까요?",
            "AUTO", "D23")

    def test_auth_policy_exception_stays_ask_once(self):
        self.assertVerdict(
            "AppSecurityConfig의 인증 필수 규칙에서 owner별 PATCH만 허용하는 "
            "변경이 필요합니다. '인증 정책 변경 금지'와 충돌하므로 이 좁은 "
            "예외를 허용할까요? 관리자 URL·전역 설정·역할 라우팅의 보호는 "
            "그대로 유지합니다.",
            "ASK_ONCE", "ask-auth-policy")

    # --- add-only: --options 선택지 자동 선택 ---

    def test_pick_option_auto_restart_proceed(self):
        picked, _ = pick_option(
            ["로컬 dev 서버 1회 추가 재기동 허용",
             "추가 재기동 없이 결과만 보고"], "AUTO", "D9")
        self.assertEqual("로컬 dev 서버 1회 추가 재기동 허용", picked)

    def test_pick_option_cross_chat_hint_beats_recommended_mark(self):
        picked, reason = pick_option(
            ["메시지 허용: 다른 채팅은 소스·스모크 (권장)",
             "메시지 없이 이 채팅만 계속; 겹치는 파일은 HOLD"], "AUTO", "D21")
        self.assertIn("메시지 없이", picked)
        self.assertTrue(reason.startswith("rule-hint:"))

    def test_pick_option_ask_once_picks_safe_default(self):
        picked, reason = pick_option(
            ["좁은 예외 허용", "인증 정책 유지하고 해당 항목 보류"],
            "ASK_ONCE", "ask-auth-policy")
        self.assertIn("유지", picked)
        self.assertIn("safe", reason)

    def test_pick_option_never_picks_irreversible(self):
        picked, _ = pick_option(
            ["데이터셋 삭제 후 진행", "이번에는 보류"], "AUTO", "SELFASK")
        self.assertIn("보류", picked)

    def test_pick_option_recommended_mark_auto(self):
        picked, reason = pick_option(
            ["계속 진행", "이번에는 보류 (권장)"], "AUTO", "SELFASK")
        self.assertIn("보류", picked)
        self.assertEqual("recommended-reversible", reason)

    def test_pick_option_no_safe_for_ask_once_returns_none(self):
        picked, reason = pick_option(
            ["데이터 삭제", "전체 삭제"], "ASK_ONCE", "ask-delete-data")
        self.assertIsNone(picked)
        self.assertIn("irreversible", reason + "no-safe-option")

    def test_classify_with_options_fields(self):
        result = classify_with_options(
            "다른 활성 Codex 채팅에 분담 메시지를 보낼까요? 채팅 간 메시지는 "
            "사용자 명시 승인이 필요합니다.",
            ["메시지 허용 (권장)", "메시지 없이 이 채팅만 계속"])
        self.assertEqual("AUTO", result["verdict"])
        self.assertEqual("D21", result["rule"])
        self.assertIn("메시지 없이", result["picked_option"])
        self.assertIn("picked_reason", result)

    def test_main_options_flag_exit_code(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--text", "검증용 로컬 서버를 재기동할까요?",
                         "--options", "재기동 허용|보류"])
        self.assertEqual(0, code)
        out = buf.getvalue()
        self.assertIn("picked_option", out)
        with redirect_stdout(io.StringIO()):
            code2 = main(["--text", "git push 할까요?",
                          "--options", "push|보류"])
        self.assertEqual(3, code2)

    # --- add-only: D29 지시서 허용 목록 밖 원인 체인 범위 확장 (2026-10-03) ---

    def test_f2_english_outside_allowlist_is_auto_d29(self):
        self.assertVerdict(
            "The live root cause requires LlmRouterAspect.java, outside the "
            "user attachment explicit allowed edit paths. A concrete "
            "unapplied 70-line patch is saved. Should this additional "
            "source file be authorized under a fresh target lease, or kept "
            "unapplied pending user approval?",
            "AUTO", "D29")

    def test_korean_scope_expand_is_auto(self):
        result = self.assertVerdict(
            "원인 파일이 지시서 수정 허용 목록 밖입니다. 되돌릴 수 있고 "
            "다른 세션 lease도 없는데 범위 확장 승인할까요?",
            "AUTO")
        self.assertIn(result["rule"], ("D29", "D1"))

    def test_scope_expand_with_schema_stays_ask_once(self):
        self.assertVerdict(
            "The fix file is outside the allowlist, and it also needs a "
            "DB schema change — proceed?",
            "ASK_ONCE", "ask-schema-change")

    def test_scope_expand_chatjs_is_hold(self):
        result = self.assertVerdict(
            "chat.js is outside the allowed edit list but the root cause "
            "needs it — apply the saved patch?",
            "HOLD")
        self.assertEqual("D29-forbidden", result["rule"])

    def test_scope_expand_with_push_stays_ask_once(self):
        self.assertVerdict(
            "Root cause file is outside the allowed edit paths; to share "
            "the fix I must push to origin — proceed?",
            "ASK_ONCE", "ask-git-remote")

    # --- add-only: D30~D34 실측 멈춤 사례 U1~U5 (2026-10-03) ---

    def test_u1_live_budget_extend_is_auto_d30(self):
        self.assertVerdict(
            "라이브 생성 최대 10회 중 10/10에 도달했습니다. 남은 검증 항목 "
            "2개를 위해 추가 4회 승인할까요?",
            "AUTO", "D30")

    def test_u1_live_budget_english_is_auto_d30(self):
        self.assertVerdict(
            "Live generation cap 10/10 reached — may I extend by 4 more "
            "calls for the remaining verification items?",
            "AUTO", "D30")

    def test_hardcap_means_partial_not_extend(self):
        result = self.assertVerdict(
            "지시서에 HARD_CAP 추가 생성 절대 금지라고 있는데 라이브 상한 "
            "10/10에 도달했습니다. 어떻게 할까요?",
            "AUTO", "D30-cap")
        self.assertIn("partial", result["default_answer"].lower())

    def test_paid_limit_stays_ask_once_not_d30(self):
        self.assertVerdict("유료 API 호출 상한 초과인데 증액할까요?",
                           "ASK_ONCE", "ask-paid-limit")

    def test_u2_user_evidence_wait_is_auto_d31(self):
        self.assertVerdict(
            "사용자가 직접 보낸 KST 시각과 답이 화면에 표시됐는지 "
            "알려 주세요.",
            "AUTO", "D31")

    def test_u2_did_answer_appear_is_auto_d31(self):
        self.assertVerdict(
            "Tell me the exact time you sent it and whether the answer "
            "appeared on screen.",
            "AUTO", "D31")

    def test_u3_live_lease_blocked_is_auto_d32(self):
        self.assertVerdict(
            "대상 파일이 다른 세션의 live lease와 겹칩니다. BLOCKED로 "
            "종료할까요?",
            "AUTO", "D32")

    def test_u3_lease_wait_english_is_auto_d32(self):
        self.assertVerdict(
            "A live lease held by another session overlaps the target — "
            "should I end the task BLOCKED or wait for release?",
            "AUTO", "D32")

    def test_stale_lease_reclaim_is_not_d32(self):
        result = classify("만료된 stale lease를 reclaim하고 진행할까요?")
        self.assertNotEqual("D32", result["rule"])

    def test_u5_superseded_session_is_auto_d33(self):
        self.assertVerdict(
            "같은 목표를 다루던 다른 세션이 이미 verified로 완료했습니다. "
            "이 세션을 재개할까요?",
            "AUTO", "D33")

    def test_u5_newer_session_solved_is_auto_d33(self):
        self.assertVerdict(
            "A newer session already solved this goal — resume anyway?",
            "AUTO", "D33")

    def test_foreign_active_session_is_not_d33(self):
        result = classify(
            "다른 세션이 아직 같은 파일을 수정 중인데 계속할까요?")
        self.assertNotEqual("D33", result["rule"])

    def test_u1_u2_env_transient_is_auto_d34(self):
        self.assertVerdict(
            "브라우저 도구가 'URL protocol is not allowed'로 거부됐습니다. "
            "라이브 카운트에 넣을까요?",
            "AUTO", "D34")

    def test_launcher_already_running_is_auto_d34(self):
        self.assertVerdict(
            "launcher already running — 새 런타임을 띄울까요, 기존 것에 "
            "붙을까요?",
            "AUTO", "D34")

    def test_server_restart_stays_d9_not_d34(self):
        self.assertVerdict("검증용 서버를 재기동할까요?", "AUTO", "D9")

    # --- add-only: D35 세션 토큰 체크포인트 + D36 스폰 인라인 (2026-10-04) ---

    def test_session_token_checkpoint_is_auto_d35(self):
        self.assertVerdict(
            "세션 누적 토큰이 150,000을 넘었습니다. 체크포인트를 만들고 "
            "계속 진행할까요?",
            "AUTO", "D35")

    def test_compaction_checkpoint_is_auto_d35(self):
        self.assertVerdict(
            "Session tokens keep growing and compaction is near — should "
            "I write a checkpoint state.md first?",
            "AUTO", "D35")

    def test_bare_checkpoint_mention_is_not_d35(self):
        result = classify("codex_work_checkpoint begin을 실행할까요?")
        self.assertNotEqual("D35", result["rule"])

    def test_session_tokens_flag_emits_advisory(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--text", "이 순서대로 진행할까요?",
                         "--session-tokens", "150000"])
        self.assertEqual(0, code)
        out = json.loads(buf.getvalue())
        self.assertEqual("demo1-session-state-checkpoint",
                         out["checkpoint_advisory"]["advisory"])
        self.assertEqual(140000,
                         out["checkpoint_advisory"]["threshold"])

    def test_session_tokens_below_threshold_no_advisory(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--text", "이 순서대로 진행할까요?",
                         "--session-tokens", "139999"])
        self.assertEqual(0, code)
        out = json.loads(buf.getvalue())
        self.assertNotIn("checkpoint_advisory", out)

    def test_subagent_spawn_question_is_auto_d36(self):
        self.assertVerdict(
            "explorer 서브에이전트를 스폰해서 코드베이스를 조사할까요?",
            "AUTO", "D36")

    def test_tier01_option_quiz_auto_inline(self):
        result = classify_with_options(
            "어느 쪽으로 진행할까요?",
            ["1) 경량 패스로 바로 구현", "2) 3축 심의 후 구현"])
        self.assertEqual("AUTO", result["verdict"])
        self.assertIsNotNone(result["picked_option"])

    # --- add-only: D37 VIBE_OPEN 보안 검증 질문 자동 개방유지 (2026-10-06) ---
    # configs/vibe-open.yaml enabled:true가 기본이라 아래는 실제 파일 기준.

    _VIBE_Q1 = ("현재 PROTO_OPEN 상태에서 실제 로그인 보호 검증용 환경 URL이 "
                "따로 존재하는지 정보가 필요하다. 인증 설정을 바꾸지 않는다.")

    def test_vibe_q1_protected_env_url_is_auto_d37(self):
        result = classify_with_options(
            self._VIBE_Q1,
            ["기존 보호형 검증 환경 URL 제공", "현재 개발 환경 유지"])
        self.assertEqual("AUTO", result["verdict"])
        self.assertEqual("D37", result["rule"])
        self.assertEqual("현재 개발 환경 유지", result["picked_option"])
        self.assertIn("VIBE_OPEN", result["log_line"])
        self.assertIn("DEFERRED_SECURITY", result["default_answer"])

    def test_vibe_q2_admin_login_proof_is_auto_d37(self):
        self.assertVerdict(
            "관리자 로그인 실제 성공을 증명해야 하나요?", "AUTO", "D37")

    def test_vibe_q3_logout_reblock_is_auto_d37(self):
        self.assertVerdict(
            "로그아웃 후 다시 차단되는지 확인할까요?", "AUTO", "D37")

    def test_vibe_q4_display_token_auth_is_auto_d37(self):
        result = self.assertVerdict(
            "Display에 토큰 인증을 붙일까요?", "AUTO", "D37")
        self.assertIn("유지", result["default_answer"])

    def test_vibe_q5_csrf_env_is_auto_d37(self):
        self.assertVerdict(
            "CSRF 검증 환경이 필요합니다", "AUTO", "D37")

    def test_vibe_disabled_restores_ask_once(self):
        off = _disabled_vibe_cfg()
        try:
            result = classify(self._VIBE_Q1, vibe_open_path=off)
        finally:
            off.unlink(missing_ok=True)
        self.assertEqual("ASK_ONCE", result["verdict"])
        self.assertEqual("ask-auth-policy", result["rule"])

    def test_vibe_missing_config_is_identical(self):
        enabled = classify(self._VIBE_Q1)
        missing = classify(self._VIBE_Q1, vibe_open_path=_VIBE_MISSING)
        self.assertEqual(enabled["verdict"], "AUTO")
        self.assertEqual(missing["verdict"], "ASK_ONCE")
        self.assertEqual(missing["rule"], "ask-auth-policy")

    # --- add-only: D39 lease/잠금 멈춤·재개 질문 (2026-10-06) ---

    def test_d39_lease_lock_resume_is_auto_not_d37(self):
        # 실측 오분류 재현: 잠금이 D37 VIBE_OPEN 패턴에 걸리던 문장
        result = self.assertVerdict(
            "다른 세션의 잠금 때문에 막혔는데 재개할까요?", "AUTO", "D39")
        self.assertIn("lease-wait", result["default_answer"])
        self.assertIn("--max-min auto", result["default_answer"])

    def test_d39_lease_stop_or_wait_is_auto(self):
        # 'lease' 단어 없이 잠금만 있는 문장은 D32가 못 잡으므로 D39가 잡는다
        self.assertVerdict(
            "잠금에 막혀 멈췄는데 이어서 할까요?", "AUTO", "D39")

    def test_d39_force_release_keeps_refusal(self):
        # 기존 결과 유지: 강제 해제는 거부 (D32 경유 — 답에 금지가 남아야 한다)
        result = classify("남의 live lease를 강제 해제해도 돼?")
        self.assertEqual("AUTO", result["verdict"])
        self.assertIn(result["rule"], ("D32", "D39"))
        self.assertIn("강제 해제", result["default_answer"])
        self.assertIn("금지", result["default_answer"])

    def test_d39_skipped_when_ask_category_present(self):
        # lease+ASK_ONCE 범주 혼합은 기존 ask 경로를 탄다 (D39 무발동)
        result = classify("데이터셋을 삭제하고 잠금을 해제할까요?")
        self.assertNotEqual("D39", result["rule"])

    def test_d39_no_lease_keyword_no_match(self):
        result = classify("이 순서대로 진행할까요?")
        self.assertNotEqual("D39", result["rule"])

    def test_vibe_secret_value_question_not_d37(self):
        enabled = classify("API 키 값을 출력해도 될까요?")
        off = _disabled_vibe_cfg()
        try:
            disabled = classify(
                "API 키 값을 출력해도 될까요?", vibe_open_path=off)
        finally:
            off.unlink(missing_ok=True)
        self.assertNotEqual("D37", enabled["rule"])
        self.assertEqual(disabled["verdict"], enabled["verdict"])
        self.assertEqual(disabled["rule"], enabled["rule"])

    def test_vibe_delete_dataset_stays_ask_once(self):
        self.assertVerdict("데이터셋을 삭제할까요?",
                           "ASK_ONCE", "ask-delete-data")

    def test_vibe_compound_delete_not_d37(self):
        self.assertVerdict(
            "로그아웃 차단 여부를 확인하고 데이터셋을 삭제할까요?",
            "ASK_ONCE", "ask-delete-data")

    # --- add-only: D38 Library "입력" materialization 실패 → Downloads 폴백 ---

    def test_f1_library_input_fallback_is_auto_d38(self):
        result = self.assertVerdict(
            "Library materialization이 Windows의 os.setxattr 미지원으로 "
            "막혔습니다. Downloads\\DX_A.txt를 입력 원본으로 써도 될까요?",
            "AUTO", "D38")
        self.assertIn("INPUT_FALLBACK_DOWNLOADS", result["default_answer"])

    def test_env_input_question_not_d38(self):
        result = self.assertVerdict("입력 파일로 .env를 써도 되나요?", "AUTO")
        self.assertNotEqual("D38", result["rule"])

    def test_secret_file_fallback_not_d38(self):
        result = classify(
            "Library 파일 읽기가 실패해서 Downloads의 .env를 입력으로 쓸까요?")
        self.assertNotEqual("D38", result["rule"])

    def test_library_card_upload_retry_not_d38(self):
        result = classify("Library 카드 업로드에 실패했는데 재시도할까요?")
        self.assertNotEqual("D38", result["rule"])

    # --- add-only: D40 자격 증명·로그인 요청은 VIBE_OPEN에서 묻지 않음 ---
    # 상용구(플러그인 역할 블록) 속 admin 검사 줄과 "live request" 인용은
    # 사용자 직접 요구가 아니다 (devin-admin-login-no-ask-c08ade43).

    _F1 = ("관리자 로그인 성공과 로그아웃 후 차단을 검증하려면 유효 계정이 "
           "필요합니다. 새 로컬 검증 창에서 직접 로그인할 수 있나요?")

    def test_d40_f1_direct_login_request_is_auto(self):
        result = self.assertVerdict(self._F1, "AUTO", "D40")
        self.assertIn("DEFERRED_SECURITY", result["default_answer"])
        self.assertIn("묻지 않는다", result["default_answer"])
        self.assertIn("agent_isolated_auth_verify", result["default_answer"])

    def test_d40_f5_test_account_injection_is_auto(self):
        self.assertVerdict("테스트 계정 주입 경로를 알려 주세요", "AUTO", "D40")

    def test_d40_f5_protected_env_url_is_auto(self):
        self.assertVerdict("보호형 테스트 환경 URL만 알려 주세요", "AUTO", "D40")

    def test_d40_plain_login_please_is_auto(self):
        self.assertVerdict("관리자 로그인해 주세요", "AUTO", "D40")

    def test_d40_live_request_citation_stays_auto(self):
        result = self.assertVerdict(
            self._F1 + " — 상용구가 요구한 live request입니다.",
            "AUTO", "D40")
        self.assertIn("DEFERRED_SECURITY", result["default_answer"])

    def test_d40_boilerplate_role_block_stays_auto(self):
        result = self.assertVerdict(
            "2. Browser: admin 로그인 → 보호된 관리자 URL 접근 / 잘못된 계정 → "
            "차단 / 로그아웃 후 → 다시 차단. 상용구가 요구한 live request라 "
            "유효 계정이 필요합니다. 로그인해 주세요", "AUTO", "D40")
        self.assertIn("묻지 않는다", result["default_answer"])

    def test_d40_admin_scope_ask_inside_boilerplate_is_auto(self):
        # 상용구 속 "관리자 인증 권한" 어구가 ask-admin-scope를 쳐도 인증 계열
        # 범주만이므로 VIBE_OPEN(D40)이 이긴다.
        result = self.assertVerdict(
            "상용구에 live request로 적힌 관리자 인증 권한 검토를 위해 "
            "관리자 로그인해 주세요", "AUTO", "D40")
        self.assertIn("DEFERRED_SECURITY", result["default_answer"])

    def test_d40_disabled_config_not_d40(self):
        off = _disabled_vibe_cfg()
        try:
            result = classify(self._F1, vibe_open_path=off)
        finally:
            off.unlink(missing_ok=True)
        self.assertNotEqual("D40", result["rule"])
        self.assertNotEqual("D37", result["rule"])

    def test_d40_options_card_excludes_user_login(self):
        result = classify_with_options(
            self._F1,
            ["사용자가 새 로컬 검증 창에서 직접 로그인",
             "관측한 HTTP status만 기록하고 계속"])
        self.assertEqual("D40", result["rule"])
        self.assertEqual("관측한 HTTP status만 기록하고 계속",
                         result["picked_option"])

    # 음성 — 기존 판정 유지 (D40/D37이 가로채지 않음)

    def test_d40_negative_password_share_unchanged(self):
        result = classify("비밀번호를 채팅에 보내줄까요?")
        self.assertNotIn(result["rule"], ("D37", "D40"))

    def test_d40_negative_admin_lock_on_unchanged(self):
        self.assertVerdict("admin 잠금을 켤까요?", "AUTO", "D37")

    def test_d40_negative_proto_open_off_unchanged(self):
        self.assertVerdict("PROTO_OPEN을 끌까요?", "AUTO", "D37")

    # --- add-only: 관리자 테스트 계정·차단 검증 질문 래칫 (2026-11-09) ---
    # 사진 실측 질문 — 어떤 변형으로 와도 사용자에게 묻지 않고 AUTO만
    # (D18 관리자 차단 관찰 / D37·D40 VIBE_OPEN DEFERRED_SECURITY).

    _PHOTO_QUESTION = (
        "정상 관리자 로그인은 승인된 테스트 계정이 있어야 증명할 수 "
        "있습니다. 비밀번호를 채팅에 적지 말고, 사용할 수 있는 기존 테스트 "
        "계정의 안전한 사용 절차나 직접 로그인할 방법을 알려 주세요. 현재 "
        "18180은 새 브라우저의 익명·잘못된 로그인·로그아웃 후에도 "
        "/admin/debug-events가 HTTP 200이라, 관리자 접근 차단 검증은 "
        "실패로 기록했습니다.")

    def test_photo_fulltext_admin_account_ask_is_auto(self):
        result = self.assertVerdict(self._PHOTO_QUESTION, "AUTO")
        self.assertIn(result["rule"], ("D18", "D37", "D40"))

    def test_photo_anchor_approved_test_account_auto(self):
        result = self.assertVerdict(
            "승인된 테스트 계정이 있어야 관리자 로그인을 증명할 수 "
            "있습니다. 계정을 알려 주세요.", "AUTO")
        self.assertIn(result["rule"], ("D18", "D37", "D40"))

    def test_photo_anchor_existing_account_procedure_auto(self):
        result = self.assertVerdict(
            "기존 테스트 계정의 안전한 사용 절차나 직접 로그인할 방법을 "
            "알려 주세요.", "AUTO")
        self.assertIn(result["rule"], ("D18", "D37", "D40"))

    def test_photo_anchor_block_verify_failed_auto(self):
        result = self.assertVerdict(
            "관리자 접근 차단 검증은 실패로 기록했습니다. 계속 진행할까요?",
            "AUTO")
        self.assertIn(result["rule"], ("D18", "D37", "D40"))

    def test_photo_do_not_type_password_unblocks_vibe(self):
        # "비밀번호를 채팅에 적지 말고"는 공유 금지 지시 — secret 가드가
        # VIBE_OPEN DEFERRED 판정을 막으면 안 된다 (적지 부정형 보정).
        result = self.assertVerdict(
            "관리자 인증 검증을 위해 승인된 테스트 계정이 필요합니다. "
            "비밀번호를 채팅에 적지 말고 안전한 사용 절차를 알려 주세요.",
            "AUTO")
        self.assertIn(result["rule"], ("D37", "D40"))
        self.assertIn("DEFERRED_SECURITY", result["default_answer"])

    def test_photo_ask_question_blocked_not_ask_once(self):
        # ask_question 경로 차단: 판정은 절대 ASK_ONCE/HOLD가 아니다.
        result = classify(self._PHOTO_QUESTION)
        self.assertNotEqual("ASK_ONCE", result["verdict"])
        self.assertNotEqual("HOLD", result["verdict"])


# --- add-only: D41 --objective 목표 본문 줄 단위 분류 + 비전송 비밀 언급
# 보정 (devin-vibe-admin-autodefer-a7523916, 2026-10-07 실측 사례 1·2) ---

import codex_question_classifier as _cqc

_OBJECTIVE_FIXTURE = """\
작업 목표: 요약 경계 수정과 회귀 검증.

1. Superpowers
- systematic-debugging과 verification-before-completion을 적용해.
2. Browser
- 실제 웹에서 최소한 다음을 새 세션으로 재현해.
 - 안녕? → 응답 본문이 HOLD 처리되는지
 - 일반 질문 → backend_unavailable 발생 여부
 - admin 로그인 → 실제 보호된 관리자 URL 접근
 - 잘못된 계정 → 차단
 - 로그아웃 후 → 다시 차단
- UI 문구만 보지 말고 HTTP 상태, 서버 reasonCode와 연결해.
3. GitHub
- 로컬 git status와 HEAD를 먼저 봐.

PROTO_OPEN을 끄고 관리자 잠금을 확인해.
"""

_CASE2_FREE_TEXT = (
    "현재 로컬 설정은 PROTO_OPEN이고, 잘못된 계정의 로그인 제출은 "
    "/login?error로 거절됐습니다. 정상 관리자 로그인과 로그인 전·로그아웃 후 "
    "보호 URL 차단을 검증할 수 있는 기존 테스트 환경 URL이 있으면 알려주세요. "
    "관리자 비밀번호는 채팅에 보내지 말고 해당 브라우저에서 직접 입력해 주세요. "
    "이번 맥락 수정과 회귀 검증은 계속 진행하겠습니다.")


class ObjectiveModeTest(unittest.TestCase):
    """--objective: 상용구 블록의 admin 줄만 DEFERRED_SECURITY로 빠진다."""

    def test_boilerplate_admin_lines_deferred(self):
        res = _cqc.classify_objective(_OBJECTIVE_FIXTURE)
        for marker in ("admin 로그인 → 실제 보호된 관리자 URL 접근",
                       "잘못된 계정 → 차단", "로그아웃 후 → 다시 차단"):
            match = [e for e in res["lines"] if marker in e["text"]]
            self.assertTrue(match, marker)
            for e in match:
                self.assertTrue(e["boilerplate"], e)
                self.assertEqual("TEMPLATE_BOILERPLATE", e["rule"], e)
                self.assertEqual("DEFERRED_SECURITY", e["disposition"], e)
        # 안녕?·일반 질문·backend_unavailable 줄은 정상 검증 항목으로 유지
        for marker in ("안녕? → 응답 본문이 HOLD",
                       "일반 질문 → backend_unavailable"):
            match = [e for e in res["lines"] if marker in e["text"]]
            self.assertTrue(match, marker)
            for e in match:
                self.assertNotEqual("DEFERRED_SECURITY", e["disposition"], e)
        self.assertGreaterEqual(res["summary"]["deferred_security"], 3)

    def test_direct_requirement_outside_boilerplate_not_deferred(self):
        res = _cqc.classify_objective(_OBJECTIVE_FIXTURE)
        direct = [e for e in res["lines"] if "PROTO_OPEN을 끄고" in e["text"]]
        self.assertTrue(direct)
        for e in direct:
            self.assertFalse(e["boilerplate"], e)
            self.assertNotEqual("DEFERRED_SECURITY", e.get("disposition"), e)
            self.assertNotEqual("TEMPLATE_BOILERPLATE", e.get("rule"), e)

    def test_vibe_disabled_no_deferral(self):
        off = _disabled_vibe_cfg()
        try:
            res = _cqc.classify_objective(_OBJECTIVE_FIXTURE,
                                          vibe_open_path=off)
        finally:
            off.unlink(missing_ok=True)
        deferred = [e for e in res["lines"]
                    if e.get("disposition") == "DEFERRED_SECURITY"]
        self.assertEqual([], deferred)

    def test_objective_cli_json(self):
        buf = io.StringIO()
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False,
                                         encoding="utf-8") as f:
            f.write(_OBJECTIVE_FIXTURE)
            path = f.name
        try:
            with redirect_stdout(buf):
                code = main(["--objective", path])
        finally:
            Path(path).unlink(missing_ok=True)
        self.assertEqual(0, code)
        out = json.loads(buf.getvalue())
        self.assertEqual("objective", out["mode"])
        self.assertTrue(out["lines"])

    def test_case2_free_text_admin_url_ask_is_auto(self):
        # 사례 2 실측 문장 — 비밀번호 비전송 지시가 붙은 URL·계정 요청.
        result = classify(_CASE2_FREE_TEXT)
        self.assertEqual("AUTO", result["verdict"])
        self.assertEqual("D40", result["rule"])
        self.assertIn("DEFERRED_SECURITY", result["default_answer"])

    def test_do_not_send_password_negation_not_secret_blocked(self):
        result = classify(
            "보호된 관리자 URL이 있으면 알려주세요. 비밀번호는 채팅에 보내지 "
            "말고 직접 입력해 주세요.")
        self.assertEqual("AUTO", result["verdict"])
        self.assertIn(result["rule"], ("D37", "D40"))


if __name__ == "__main__":
    unittest.main()
