import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "scripts"))
import demo1_vibe_skill_router as router
import dot_tool_pick as picker
from vibe_preflight import tool_pick_route


class Route(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = router.load_index(ROOT, router.DEFAULT_INDEX)

    def expect(self, query, skill):
        plan = router.resolve(self.index, query, ROOT)
        self.assertEqual(plan.get("primary"), skill)
        picked = picker.pick(ROOT, query)
        self.assertEqual(tool_pick_route(picked)["skill"], skill)
        self.assertEqual(picked["executionStatus"], "NOT_RUN")
        self.assertFalse(picked.get("primaryCommand"))
        self.assertFalse(picked["preflight"].get("nextCommand"))

    def test_organizer(self):
        for query in ("PowerShell 스크립트 정리해줘", "PowerShell 스크립트 정리해 줘",
                      "개발 도구와 MCP 관련 파일 정리", "파이썬 스크립트 분류해 주세요",
                      "이 폴더 개발도구 목록만 보여 줘", "Python 스크립트 중복 사본 보관해줘",
                      "이 폴더 도구를 용도별로 정리해 줘", "MCP 서버 도구 정리해줘",
                      "개발 도구 분류해 줘. 삭제 없이 진행하고 복원 방법까지 알려 주세요.",
                      "개발 도구를 정리하고 미사용 사본은 보관해 줘. 삭제하지 마.",
                      "방금 정리한 개발 도구 되돌려 줘", "$organize-windows-dev-tools 이 폴더 정리해줘",
                      "MCP 도구의 미사용 중복 사본은 정리보관으로 옮겨 주세요"):
            with self.subTest(query=query):
                self.expect(query, "organize-windows-dev-tools")

    def test_no_execution(self):
        for query in ("PowerShell 스크립트 정리해줘. 그만", "파이썬 스크립트 정리하지 마",
                      "PowerShell 스크립트 정리해줘라는 문안을 작성해 줘", "화면: MCP 도구 정리해줘",
                      "파일에 적힌 'Python 스크립트 정리해줘' 인용", "Python 스크립트 정리해줘. 실행하지 마",
                      "PowerShell 스크립트 정리 작업 상태 조회", "PowerShell 스크립트는 정리 안 해도 돼",
                      "‘PowerShell 스크립트 정리해줘’", "Python 스크립트 정리 방법을 설명해줘"):
            with self.subTest(query=query):
                self.expect(query, None)

    def test_existing_routes(self):
        for query, intent in (("지시서 정리해줘", "handoff-reply"), ("빌드 캐시 정리해줘", "gradle-build"),
                              ("프로세스 정리해줘", "safe-cleanup")):
            self.assertEqual(picker.pick(ROOT, query)["intent"], intent)
        self.expect("[SD접수] 연결 확인 | 테스트", "demo1-skydive-intake")
        self.expect("[SD개발] | 정산 모듈 소스 정리해 줘", "demo1-skydive-develop")
        self.expect("[SD개발] 파일 정리해줘", None)
        self.expect("[SD개발] | 정산 모듈 소스 정리해 줘. 문안만", None)


if __name__ == "__main__":
    unittest.main()
