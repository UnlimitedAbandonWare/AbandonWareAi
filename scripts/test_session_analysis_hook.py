import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / ".codex" / "hooks" / "project_capabilities_hook.ps1"
POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")
AUTOROUTE = Path.home() / "grokbot-tools" / "auto-route" / "auto_route.cmd"


@unittest.skipUnless(POWERSHELL and HOOK.is_file(), "PowerShell hook unavailable")
class SessionAnalysisHookTest(unittest.TestCase):
    def run_hook(self, prompt, disabled=False, route_enabled=False):
        env = os.environ.copy()
        env["AWX_AUTO_ROUTE_DISABLE"] = "0" if route_enabled else "1"
        env["AWX_DESKTOP_DEVIN_EXPLORATION"] = "0"
        env.pop("AWX_AUTO_ROUTE_DEPTH", None)
        env.pop("DEVIN_SUB_DEPTH", None)
        env["AWX_SESSION_ANALYSIS_DISABLE"] = "1" if disabled else "0"
        proc = subprocess.run(
            [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(HOOK)],
            input=json.dumps({"hookEventName": "UserPromptSubmit", "prompt": prompt},
                             ensure_ascii=False).encode("utf-8"),
            capture_output=True, cwd=ROOT, env=env, timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        if not proc.stdout.strip():
            return ""
        envelope = json.loads(proc.stdout.decode("utf-8", errors="replace"))
        self.assertEqual(envelope["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")
        return envelope["hookSpecificOutput"]["additionalContext"]

    def test_korean_and_english_session_requests(self):
        for prompt in ("최근 코덱스 세션을 읽어줘.", "Can you analyze the recent Codex sessions?",
                       "최근 세션 로그 읽고 자주 실패한 도구를 알려줘.",
                       "Do not read credentials. Review the last 5 sessions."):
            with self.subTest(prompt=prompt):
                self.assertTrue(self.run_hook(prompt).startswith("SESSION_ANALYSIS:"))

    def test_unrelated_explanatory_and_quoted_prompts(self):
        for prompt in ("세션 타임아웃 수정해줘.", "Explain how to analyze Codex sessions.",
                       "Read the docs about login sessions.", "세션 타임아웃을 수정하고 문서를 읽어줘.",
                       "Read sessions from the database to debug expiration.",
                       "비코덱스 세션을 보고 디스패처를 조사해줘.",
                       "문서에 '코덱스 세션을 읽어줘'라는 문장을 넣어줘.",
                       "코덱스 세션 분석 방법을 설명해줘.", "Print the example.\n```\nRead Codex sessions.\n```",
                       "Use the brief.\n<<<REQUEST\n코덱스 세션을 읽어줘.\nREQUEST>>>"):
            with self.subTest(prompt=prompt):
                self.assertNotIn("SESSION_ANALYSIS:", self.run_hook(prompt))

    def test_prompt_and_environment_opt_out(self):
        for prompt in ("Read recent Codex sessions, but skip metrics.",
                       "코덱스 세션을 읽어줘. 정량 분석은 생략해.",
                       "코덱스 세션을 보지 마. 코덱스 세션을 보고 오라는 말은 취소야.",
                       "Review recent Codex sessions, but do not run the metrics.",
                       "Do not read Codex sessions."):
            with self.subTest(prompt=prompt):
                self.assertNotIn("SESSION_ANALYSIS:", self.run_hook(prompt))
        self.assertNotIn("SESSION_ANALYSIS:", self.run_hook("Review Codex sessions.", disabled=True))

    def test_explicit_session_usage_quantification(self):
        self.assertIn('SESSION_ANALYSIS:', self.run_hook(
            'Please quantify the tool usage in recent Codex sessions.'))

    def test_antigravity_requests_route_the_registered_summary(self):
        for prompt in ("Review the recent Antigravity sessions.",
                       "Antigravity의 작업 방식에서 문제점을 찾아 줘.",
                       "Codex·Antigravity 세션 분석을 해 줘."):
            with self.subTest(prompt=prompt):
                context = self.run_hook(prompt)
                self.assertIn("SESSION_ANALYSIS:", context)
                self.assertIn("registered Antigravity", context)
        for prompt in ("Do not review Antigravity sessions.",
                       "Explain how to analyze Antigravity sessions.",
                       "Antigravity 세션을 분석하지 마. Antigravity의 작업 방식에서 문제점을 찾아 줘.",
                       "Antigravity 세션을 보지 마. Antigravity의 작업 방식에서 문제점을 찾아 줘.",
                       "Antigravity의 작업 방식에서 문제점을 찾지 마.",
                       "세션 기록과 실제 소스를 비교하지 마.",
                       "Open Antigravity and fix the test."):
            with self.subTest(prompt=prompt):
                self.assertNotIn("SESSION_ANALYSIS:", self.run_hook(prompt))

    def test_korean_analysis_connective_with_browser_setup(self):
        self.assertIn("SESSION_ANALYSIS:", self.run_hook(
            "코덱스 세션을 분석하여 자주 쓰는 도구를 선별하고 브라우저도 준비해 줘."
        ))

    @unittest.skipUnless(AUTOROUTE.is_file(), "local route classifier unavailable")
    def test_devin_fleet_session_review_uses_managed_specs(self):
        for separator in (" ", ", "):
            with self.subTest(separator=separator):
                prompt = ("SOL 6.2 두 개와 데빈 스무 개를 활용해 디스패처를 개선해줘. "
                          f"코덱스 세션을 보고{separator}어디에서 실패했는지 확인해줘.")
                context = self.run_hook(prompt, route_enabled=True)
                self.assertTrue(context.startswith("SESSION_ANALYSIS:"))
                self.assertIn("Use devin_sub", context)
                self.assertIn("exact run IDs", context)
                self.assertNotIn("verbatim prompt", context)

    @unittest.skipUnless(AUTOROUTE.is_file(), "local route classifier unavailable")
    def test_explicit_fleet_work_stays_with_parent_without_session_analysis(self):
        prompt = "SOL 6.2 두 개는 검수에 쓰고 데빈 스무 개를 활용해 디스패처를 개선해줘."
        context = self.run_hook(prompt, route_enabled=True, disabled=True)
        self.assertIn("AUTO_ROUTE(lane=devin,access=edit)", context)
        self.assertIn("Reserve requested SOL lanes for review", context)
        self.assertIn("exact run IDs", context)
        self.assertNotIn("verbatim prompt", context)
        self.assertNotIn("AUTO_ROUTE(", self.run_hook(f"위임하지 마. {prompt}", route_enabled=True))
        self.assertNotIn("Coordinate the requested fleet", self.run_hook(
            "문서에 '데빈 스무 개를 활용'이라는 예시를 넣어줘.", route_enabled=True))

    @unittest.skipUnless(AUTOROUTE.is_file(), "local route classifier unavailable")
    def test_default_edits_keep_desktop_as_devin_supervisor(self):
        for prompt in ("Fix the synthetic fixture error.",
                       "Fix the fixture in scripts/a.py.",
                       "SOL 6.2 supervisor and Devin executor: fix scripts/a.py.",
                       "Devin executor and SOL 6.2 supervisor: fix scripts/a.py.",
                       "SOL 6.2로 지휘하고 데빈에게 scripts/a.py의 오류를 고치게 해줘."):
            with self.subTest(prompt=prompt):
                context = self.run_hook(prompt, route_enabled=True)
                self.assertIn("AUTO_ROUTE(lane=devin,access=edit): real work request.", context)
                self.assertIn("Use devin_sub with scoped, rewritten specs", context)
                self.assertIn("bounded read-only discovery first", context)
                self.assertIn("Use SOL for review and integration", context)
                self.assertNotIn("verbatim prompt", context)

    @unittest.skipUnless(AUTOROUTE.is_file(), "local route classifier unavailable")
    def test_explicit_codex_and_no_delegation_keep_their_routes(self):
        work = "Codex만 써서 scripts/a.py를 수정해줘."
        self.assertIn("AUTO_ROUTE(lane=codex,access=edit)", self.run_hook(work, route_enabled=True))
        for prompt in (f"위임하지 마. {work}", "데빈 없이 scripts/a.py를 수정해줘.",
                       "Fix scripts/a.py without Devin.", "Fix scripts/a.py. Do not delegate."):
            with self.subTest(prompt=prompt):
                self.assertNotIn("AUTO_ROUTE(", self.run_hook(prompt, route_enabled=True))

    @unittest.skipUnless(AUTOROUTE.is_file(), "local route classifier unavailable")
    def test_work_and_session_analysis_share_the_hook(self):
        work = "Devin으로 디스패처 문제를 scripts/test_hooks_contract.py에서 수정해줘."
        analysis = "코덱스 세션을 분석해."
        for prompt in (f"{analysis} {work}", f"{work} {analysis}"):
            with self.subTest(prompt=prompt):
                context = self.run_hook(prompt, route_enabled=True)[:512]
                self.assertTrue(context.startswith("SESSION_ANALYSIS:"))
                self.assertIn("AUTO_ROUTE(", context)
                self.assertIn("Use devin_sub", context)
                self.assertIn("rewritten specs", context)
                self.assertIn("terminal receipts and result files", context)
                self.assertNotIn("verbatim prompt", context)
        self.assertNotIn("AUTO_ROUTE(", self.run_hook(analysis, route_enabled=True))
        self.assertNotIn("AUTO_ROUTE(", self.run_hook(
            f"데빈 호출 수를 집계해. {analysis}", route_enabled=True))
        self.assertIn("AUTO_ROUTE(lane=devin,access=read-only)", self.run_hook(
            f"{analysis} Devin으로 디스패처 원인을 읽기 전용으로 조사해줘.",
            route_enabled=True)[:512])
        self.assertNotIn("AUTO_ROUTE(", self.run_hook(
            f"{analysis} 위임하지 마. {work}", route_enabled=True))
