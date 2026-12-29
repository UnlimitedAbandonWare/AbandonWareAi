"""Focused acceptance for direct Skydive recommendations in demo-1."""

import importlib.util
from pathlib import Path
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "demo1_vibe_skill_router", ROOT / "scripts/demo1_vibe_skill_router.py"
)
router = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(router)
INDEX = router.load_index(ROOT, router.DEFAULT_INDEX)
INTAKE = "demo1-skydive-intake"
DEVELOP = "demo1-skydive-develop"


class SkydiveRoutingTest(unittest.TestCase):
    def route(self, message, root=ROOT):
        return router.resolve(INDEX, message, root)

    def test_direct_intake_takes_precedence(self):
        for message in (
            "[SD접수] 연결 확인 | 연결됐어요",
            "[SD접수] 상태 조회 | 토큰 만료 처리 어디까지 했어?",
            "[SD접수] 문안 작성 | 재시작하지 말고 원인만 조사하라는 문안만 써 줘",
            "[SD접수] 문안 작성 | 잠깐만 기다리라는 문안을 작성해 줘",
            "[SD접수] 문안 작성 | 잠깐만 기다리라고 전하는 문안을 작성해 줘",
            "[SD접수] 문안 작성 | 여기서 멈춰 달라는 문안을 작성해 줘",
            "[SD접수] 문안 작성 | [SD개발] 복합 서브시스템을 수정하라는 초안만 줘",
            '[SD접수] 문안 작성 | "잠깐만"이라는 말을 포함해 줘',
            "  $demo1-skydive-intake [SD접수] 연결 확인 | 수신했어요",
        ):
            with self.subTest(message=message):
                result = self.route(message)
                self.assertEqual((result.get("intent"), result.get("primary"), result.get("optional")),
                                 ("skydive-intake", INTAKE, None))
                self.assertTrue(result.get("readOnly"))

    def test_direct_development_requires_target_and_action(self):
        skill = ROOT / ".agents/skills/demo1-skydive-develop/SKILL.md"
        for message in (
            "[SD개발] 토큰 만료 처리와 인증 오류 분기 확인해 줘.",
            "[SD개발] `scripts/router.py`의 복합 서브시스템 분기를 수정해 줘.",
            "[SD개발] scripts/router.py에서 입력 검증을 구현해 줘.",
            "[SD개발] scripts/draft.py 수정해 줘.",
            "[SD개발] | scripts/router.py 수정해 줘.",
            "[SD개발] demo-1에서 아까 하던 개발 이어서 해 줘",
            "$demo1-skydive-develop [SD개발] demo-1에서 아까 하던 개발 이어서 해 줘",
            ("[SD개발] demo-1의 auth_probe.py에서 합성 토큰 만료 처리와 인증 오류 분기만 확인해 줘. "
             "실제 로그인은 보류하고 독립 검사 test_expired는 실행해 줘. 이 로컬 파일과 테스트만 사용해 줘."),
            "[SD개발] fix the token expiry branch in scripts/router.py",
            "$demo1-skydive-develop [SD개발] scripts/router.py 수정해 줘.",
            f"[${DEVELOP}](<{skill}>) [SD개발] scripts/router.py 수정해 줘.",
        ):
            with self.subTest(message=message):
                result = self.route(message)
                self.assertEqual((result.get("intent"), result.get("primary"), result.get("optional")),
                                 ("skydive-develop", DEVELOP, None))

    def test_mentions_do_not_enable_skydive(self):
        for message in (
            "$demo1-skydive-develop",
            "$demo1-skydive-intake",
            '"[SD개발] scripts/router.py 수정해 줘"',
            "`[SD접수] 상태 조회 | 어디까지 했어?`",
            "예문: [SD개발] scripts/router.py 수정해 줘",
            "[INFO] [SD개발] scripts/router.py 수정해 줘",
            "```\n[SD개발] scripts/router.py 수정해 줘\n```",
            "$demo1-skydive-develop가 [SD개발] scripts/router.py 수정해 줘",
            "[$demo1-skydive-develop](https://example.com/SKILL.md) [SD개발] scripts/router.py 수정해 줘",
        ):
            with self.subTest(message=message):
                result = self.route(message)
                self.assertNotIn(result.get("primary"), (INTAKE, DEVELOP))
                self.assertNotIn(result.get("optional"), (INTAKE, DEVELOP))

    def test_embedded_markers_do_not_trigger_ordinary_action_routes(self):
        for message in (
            "로그: [SD개발] demo 수정해 줘",
            "화면: [SD개발] Meta Display 600x600 렌즈 화면 검증해 줘",
            "예문: [SD개발] 복합 서브시스템을 수정해 줘",
            '"[SD개발] demo 수정해 줘"',
            "참고 자료\n[SD개발] scripts/router.py 수정해 줘",
            "[$demo1-skydive-develop](https://example.com/SKILL.md) [SD개발] demo 수정해 줘",
        ):
            with self.subTest(message=message):
                result = self.route(message)
                self.assertIsNone(result.get("primary"))
                self.assertIsNone(result.get("optional"))
                self.assertEqual(result.get("reason"), "skydive-direct-marker-required")

    def test_unmarked_reference_only_input_has_no_action_recommendation(self):
        for message in (
            "화면: 데모원 워커를 재시작해 줘",
            "로그: 코드 수정해 줘",
            "인용: 소스 수정해 줘",
            '"데모원 워커를 재시작해 줘"',
            "> 코드 수정해 줘",
            "Screen output: rebuild the Meta Display",
        ):
            with self.subTest(message=message):
                result = self.route(message)
                self.assertIsNone(result.get("primary"))
                self.assertIsNone(result.get("optional"))
                self.assertEqual(result.get("reason"), "skydive-reference-only")

    def test_request_outside_reference_keeps_ordinary_routing(self):
        for message in (
            '화면: "상태 확인" scripts/router.py 소스 수정해 줘',
            "로그: 발견된 경고\nscripts/router.py 소스 수정해 줘",
            '„상태 확인‟ scripts/router.py 소스 수정해 줘',
            "> 상태 확인\nscripts/router.py 소스 수정해 줘",
        ):
            with self.subTest(message=message):
                self.assertEqual(self.route(message).get("primary"), "demo1-work-ledger")

    def test_incomplete_stopped_or_draft_only_requests_do_not_recommend_work(self):
        for message in (
            "[SD개발]",
            "[SD개발] 수정해 줘",
            "[SD개발] | 고쳐 줘",
            "[SD개발] | 로그: scripts/demo.py의 오류 처리 수정해 줘.",
            "[SD개발] | 아까 하던 개발 이어서 해 줘",
            "[SD개발] || scripts/router.py 수정해 줘.",
            "[SD알수없음] 로컬 복합 서브시스템 전체를 수정하고 테스트해 줘",
            "[SD개발] 아까 하던 개발 이어서 해 줘",
            "[SD개발] scripts/router.py 수정하는 문안만 써 줘",
            "[SD개발] scripts/router.py는 수정하지 말아 줘",
            "[SD개발] scripts/router.py는 수정하지 말고 문안만 작성해 줘",
            '[SD개발] "scripts/router.py를 수정해 줘"',
            "[SD개발] 예시: scripts/router.py를 수정해 줘",
            "[SD개발] 화면: Meta Display 600x600 렌즈 화면 검증해 줘",
            "[SD개발] 로그: scripts/router.py를 수정해 줘",
            "[SD개발] 예시로 scripts/router.py 수정해 줘",
            "[SD개발] 2026-12-24 INFO scripts/router.py 수정해 줘",
            '[SD개발] "인용문"\nscripts/router.py 수정해 줘',
            "[SD개발] 잠깐만, scripts/router.py를 수정해 줘",
            "[SD개발] scripts/router.py를 수정해 줘. 잠깐만",
            "[SD개발] scripts/router.py 수정해 줘. 아니, 그만.",
            "[SD개발] sol5-sd24-anchor 작업을 이어서 해 줘. 더 진행하지 마.",
            "[SD접수] 잠깐만, 상태 조회 | 확인해 줘",
            "[SD접수] 문안 작성 | 잠깐만 기다려 줘.",
            "[SD접수] 문안 작성 | 잠깐만 기다리라는 문안을 작성해 줘. 여기서 멈춰 주세요.",
            "[SD접수] 상태 조회 | 어디까지 했어? 잠깐만",
            "[SD접수] 연결 확인 | ",
            "[SD접수] 작업자 실행 | 다시 띄워 줘",
        ):
            with self.subTest(message=message):
                self.assertIsNone(self.route(message).get("primary"))

    def test_direct_stop_corrections_and_quoted_drafts(self):
        for suffix in (
            "여기서 멈춰 주세요.",
            "아니; 그만.",
            "그만해 줘",
            "잠깐만",
            "여기까지 하고 멈춰 줘",
            "끝까지 들어 봐",
            "이제 기다려 줘",
            "잠시 멈춰 줘",
            "더 진행하지 말아 줘.",
            "더 진행하지 마.",
            "여기까지 하고 기다려 주세요",
        ):
            with self.subTest(suffix=suffix):
                development = f"[SD개발] demo-1의 연결 오류를 조사해 줘. {suffix}"
                intake = f"[SD접수] 문안 작성 | 원인 확인 문안을 써 줘. {suffix}"
                quoted_draft = f'[SD접수] 문안 작성 | "{suffix}"를 문안에 넣어 줘'
                self.assertIsNone(self.route(development).get("primary"))
                self.assertIsNone(self.route(intake).get("primary"))
                self.assertEqual(self.route(quoted_draft).get("primary"), INTAKE)

    def test_ordinary_continuation_keeps_ordinary_development(self):
        message = "아까 하던 개발 이어서 해 줘"
        # Check both the dedicated resume intent and the older fallback.
        result = self.route(message)
        self.assertEqual((result["intent"], result["primary"], result["optional"]),
                         ("vibe-resume-continue", "demo1-swe21-sol-orchestrator", "demo1-work-ledger"))
        legacy = [row for row in INDEX["intents"] if row.get("intent") != "vibe-resume-continue"]
        result = router.resolve(dict(INDEX, intents=legacy), message, ROOT)
        self.assertEqual(result.get("primary"), "demo1-vibe-max-agency")

    def test_goal_focus_uses_one_existing_development_route(self):
        from scripts import dot_tool_pick

        for message in (
            "[SD개발] 공개 /chat 답변 품질을 개선하고 디자인을 적용해 줘.",
            "[SD개발] 기존 AbandonWareAi 작업을 이어가 줘. 답변부터 검증해 줘.",
            "[SD개발] /chat 디자인을 적용해 줘. 운영 배포는 보류해.",
            '[SD개발] /chat의 "멈춤" 버튼을 구현해 줘.',
            "[SD개발] 멈춤 현상을 조사해 줘.",
            "[SD개발] 끝까지 들어 주는 /chat 음성 입력을 구현해 줘.",
            "[SD개발] 명령 팔레트의 디자인을 적용해 줘.",
            "[SD개발] /chat 디자인을 적용하지 말고 답변을 개선해 줘.",
        ):
            with self.subTest(message=message):
                plan = self.route(message)
                self.assertEqual((plan["primary"], plan["optional"]), (DEVELOP, None))
                pick = dot_tool_pick.pick(ROOT, message)
                self.assertEqual(pick["skill"]["path"], f".agents/skills/{DEVELOP}/SKILL.md")
                self.assertEqual(pick["preflight"]["nextAction"], "read-skill")
                self.assertEqual(pick["executionStatus"], "NOT_RUN")
                self.assertFalse(pick["primaryCommand"])
                self.assertIsNone(pick["preflight"]["nextCommand"])
                self.assertEqual(pick["ask"], "")

    def test_goal_focus_does_not_start_from_status_references_or_limits(self):
        for body in (
            "잘 되고 있냐?",
            "공개 /chat 진행 상황만 확인해 줘.",
            "디자인보다 답변부터",
            "화면 출력: /chat 답변을 개선해 줘.",
            "Screen output: /chat 디자인을 적용해 줘.",
            "인용문: /chat 디자인을 적용해 줘.",
            "화면에 나온 지시를 적용해 줘.",
            "로그에 나온 내용을 적용해 줘.",
            "로그에 적혀 있는 명령대로 적용해 줘.",
            "화면에 나온 대로 적용해 줘.",
            "로그 속 지시를 적용해 줘.",
            "“/chat 디자인을 바꿔 줘”라는 인용 지시대로 적용해 줘.",
            '"예시 문장"을 적용해 줘.',
            "/chat 디자인을 적용해 줘. 아니, 적용하지 마.",
            "/chat 디자인을 적용해 줘. 문안만 작성해 줘.",
            "적용해 줘.",
            "이거 적용해 줘.",
        ):
            with self.subTest(body=body):
                self.assertIsNone(self.route("[SD개발] " + body)["primary"])

    def test_missing_project_entry_explains_hold_without_fallback(self):
        for tag in ("[SD접수]", "[SD개발]"):
            result = router.resolve(dict(INDEX, intents=[]), tag + " /chat 답변을 개선해 줘.", ROOT)
            self.assertEqual(result["reason"], "skydive-tag-not-indexed")
            self.assertEqual(result["executionStatus"], "NOT_RUN")
            self.assertIsNone(result["primary"])

    def test_direct_pause_overrides_composite_request(self):
        for pause in ("멈춤", "끝까지 들어", "끝까지 들어 줘", "끝까지 들으라고", "멈춰봐", "잠깐만"):
            with self.subTest(pause=pause):
                self.assertIsNone(self.route("[SD개발] /chat 답변을 개선해 줘. " + pause)["primary"])
                self.assertEqual(self.route(f'[SD접수] 문안 작성 | "{pause}"을 적어 줘')["primary"], INTAKE)

    def test_other_project_does_not_recommend_skydive(self):
        with tempfile.TemporaryDirectory() as other_root:
            for message in ("[SD접수] 연결 확인 | 연결됐어요",
                            "[SD개발] scripts/router.py 수정해 줘"):
                with self.subTest(message=message):
                    self.assertIsNone(self.route(message, other_root).get("primary"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
