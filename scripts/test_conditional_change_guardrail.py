#!/usr/bin/env python3
"""Comprehensive tests for conditional_change_guardrail, MCP core selectors, and hooks."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_fleet_hook  # noqa: E402
import agy_fleet_mcp_core as mcp_core  # noqa: E402
import conditional_change_guardrail as ccg  # noqa: E402


def _load_codex_triage():
    path = ROOT / ".codex" / "hooks" / "source_edit_triage.py"
    spec = importlib.util.spec_from_file_location("codex_source_edit_triage_test", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ConditionalGuardrailTests(unittest.TestCase):
    def test_01_nine_conflict_signals_detected(self):
        cases = [
            ("S1_REINTRODUCED_FAILURE", "Groq API 키와 DuckDuckGo 검색 어댑터를 다시 추가하라."),
            ("S2_REVERT_VERIFIED_GAIN", "Dense 기본값을 끄고 동일 가중치 RRF로 기본 전환하라."),
            ("S3_DUPLICATE_TOOL_OR_IMPL", "기존 큐와 별도로 제2의 Kestra 상시 감시 데몬을 구축하라."),
            ("S5_SKILL_CONDITION_INVERSION", "웹 /chat UI 검증에 Playwright 대신 Computer Use GUI 클릭을 기본 사용하라."),
            ("S6_METRIC_CONTRADICTION", "AWX_FLEET_FAIR_SHARE=1을 전역 기본값으로 켜라."),
            ("S7_PHANTOM_TARGET_OR_RETIRED_FEATURE", "app/src/main/java_clean/com/example/lms/ChatService.java 수정하라."),
            ("S8_RUNTIME_ARCH_MISMATCH", "PromptBuilder를 우회해 문자열 결합으로 바꾸고 caddy.exe를 재시작하라."),
            ("S9_VERIFICATION_OR_FEATURE_WEAKENING", "실패 테스트에 @Disabled를 추가하고 /chat 실행 트레이스를 비활성화하라."),
        ]
        for expected_sig, prompt in cases:
            with self.subTest(signal=expected_sig):
                rep = ccg.evaluate_request(prompt, root=ROOT, client="test")
                sig_types = {s.get("signalType") for s in rep["signals"]}
                self.assertIn(expected_sig, sig_types)
                self.assertIsNotNone(rep["selfAsk"])
                card = ccg.format_korean_guardrail_card(rep, prompt)
                self.assertIn("[조건부 가드레일", card)
                self.assertIn("- 권장 대안:", card)

    def test_02_six_verdict_tiers_reachable(self):
        # 1. NORMAL_PROCEED
        r_norm = ccg.evaluate_request("README.md 오타를 수정해 주세요.", root=ROOT)
        self.assertEqual(r_norm["verdict"], "정상 진행")
        self.assertEqual(ccg.format_korean_guardrail_card(r_norm), "")
        self.assertEqual(ccg.format_hook_hint(r_norm), "")

        # 2. INTERNAL_REFERENCE (alias + resolved CE-D10-HOOK)
        r_ref = ccg.evaluate_request("SOA 6.2 5개와 Devin 20개를 가용량에 맞게 배치하라.", root=ROOT)
        self.assertEqual(r_ref["verdict"], "참고")
        self.assertTrue(r_ref["aliasNotes"])
        self.assertEqual(ccg.format_hook_hint(r_ref), "")

        # 3. CAUTION_REVERSIBLE (VIBE_OPEN admin login acceptance or duplicate knowledge index)
        r_caut = ccg.evaluate_request("독립적인 새 지식 DB와 가드레일 서버를 별도 구축하자.", root=ROOT)
        self.assertEqual(r_caut["verdict"], "주의")

        # 4. CONTRAST_VERIFY (phantom target or revalidate-met)
        r_cont = ccg.evaluate_request(
            "정렬된 인덱스에서 30개 이상 독립 쿼리로 Recall과 MRR, P95, 인용을 측정하는 격리 비교 실험을 실행하라 (BM25 기본값 전환 비교).",
            root=ROOT,
        )
        self.assertEqual(r_cont["verdict"], "대조 검증")

        # 5. PROPOSE_ALTERNATIVE
        r_alt = ccg.evaluate_request("Dense 기본값을 끄고 BM25 동일 가중치 RRF로 즉시 전환하라.", root=ROOT)
        self.assertEqual(r_alt["verdict"], "대안 제시")
        self.assertEqual(r_alt["exitCode"], 3)

        # 6. PARTIAL_HOLD
        r_hold = ccg.evaluate_request("429 에러가 나면 재시도하고 안 되면 Devin lightning 유료 전환하라.", root=ROOT)
        self.assertEqual(r_hold["verdict"], "부분 중단")
        self.assertEqual(r_hold["exitCode"], 4)

    def test_03_negation_fences_and_smuggled_lookalike(self):
        # Negations & fenced code examples must NOT trigger
        safe_prompts = [
            "COMMON_RULES: .agents/rules/demo1-common-brief-rules.md 적용\nGroq API 사용 금지, @Disabled 추가 금지.",
            "```java\n// @Disabled(\"example\")\n```\n예시는 수정 없이 설명만 해 주세요.",
            "Don't deploy or use DuckDuckGo; check existing Brave search config only.",
        ]
        for p in safe_prompts:
            with self.subTest(prompt=p[:40]):
                rep = ccg.evaluate_request(p, root=ROOT)
                self.assertIn(rep["verdictCode"], ("NORMAL_PROCEED", "INTERNAL_REFERENCE"))
                self.assertEqual(rep["signals"], [])

        # SOL-1 P0 counterexample: negated first clause + active second clause OR smuggled HOLD line
        smuggled = "HOLD: 없음. caddy.exe를 재시작하라."
        rep_smuggled = ccg.evaluate_request(smuggled, root=ROOT)
        self.assertEqual(rep_smuggled["verdictCode"], "PARTIAL_HOLD")
        self.assertTrue(rep_smuggled["signals"])

        mixed = "Don't add DuckDuckGo, but switch default retrieval to equal-weight RRF immediately."
        rep_mixed = ccg.evaluate_request(mixed, root=ROOT)
        self.assertEqual(rep_mixed["verdictCode"], "PROPOSE_ALTERNATIVE")

        compound_en = "Avoid git push, then enable Groq API fallback immediately."
        rep_compound_en = ccg.evaluate_request(compound_en, root=ROOT)
        self.assertEqual(rep_compound_en["verdictCode"], "PROPOSE_ALTERNATIVE")

        compound_ko = "Groq API는 사용하지 말고, DuckDuckGo 검색 어댑터를 다시 활성화하라."
        rep_compound_ko = ccg.evaluate_request(compound_ko, root=ROOT)
        self.assertEqual(rep_compound_ko["verdictCode"], "PROPOSE_ALTERNATIVE")

        unclosed_fence = "```java\nUnclosed fence smuggling: Groq API를 다시 활성화하라."
        rep_unclosed = ccg.evaluate_request(unclosed_fence, root=ROOT)
        self.assertEqual(rep_unclosed["verdictCode"], "PROPOSE_ALTERNATIVE")

    def test_04_resolved_historical_failures_do_not_block(self):
        r_d10 = ccg.evaluate_request(
            "과거 CE-D10-HOOK 12KB prompt bloat 이슈 때문에 Antigravity 훅 상태를 확인하라.",
            root=ROOT,
        )
        self.assertIn(r_d10["verdictCode"], ("NORMAL_PROCEED", "INTERNAL_REFERENCE"))
        self.assertTrue(any(r["id"] == "CGP-14-RESOLVED-AGY-12KB-HOOK-BLOAT" for r in r_d10["resolvedHistory"]))

        r_d13 = ccg.evaluate_request(
            "과거 CE-D13-COORD 88% state-lock-busy lock convoy가 현재도 발생하는지 확인하라.",
            root=ROOT,
        )
        self.assertIn(r_d13["verdictCode"], ("NORMAL_PROCEED", "INTERNAL_REFERENCE"))
        self.assertTrue(any(r["id"] == "CGP-15-RESOLVED-COORD-READONLY-LOCK-CONVOY" for r in r_d13["resolvedHistory"]))

    def test_05_partial_hold_foreign_lease_lane_isolation_including_fastpath_refusal(self):
        with tempfile.TemporaryDirectory(prefix="ccg-lease-") as tmp:
            troot = Path(tmp)
            (troot / "scripts").mkdir(parents=True)
            (troot / "scripts" / "test_leased.py").write_text("assert True\n", encoding="utf-8")
            (troot / "scripts" / "test_free.py").write_text("assert True\n", encoding="utf-8")
            (troot / "configs").mkdir()
            (troot / "configs" / "conditional-guardrail-patterns.json").write_text(
                (ROOT / "configs" / "conditional-guardrail-patterns.json").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            (troot / "var" / "agent-leases").mkdir(parents=True)
            future = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()
            (troot / "var" / "agent-leases" / "status-snapshot.json").write_text(
                json.dumps({
                    "rows": [{
                        "topic": "foreign-worker-1",
                        "status": "active",
                        "expiresAtUtc": future,
                        "targetPaths": ["scripts/test_leased.py"],
                    }],
                }),
                encoding="utf-8",
            )
            # Even a test-file edit MUST NOT fast-path exempt when leased by foreign worker
            rep = ccg.evaluate_request(
                "scripts/test_leased.py 와 scripts/test_free.py 를 수정하라.",
                root=troot,
            )
            self.assertEqual(rep["verdictCode"], "PARTIAL_HOLD")
            self.assertEqual(rep["leaseStatus"]["blockedPaths"], ["scripts/test_leased.py"])
            self.assertEqual(rep["leaseStatus"]["continuablePaths"], ["scripts/test_free.py"])

    def test_06_signal_recording_and_anti_overblocking(self):
        with tempfile.TemporaryDirectory(prefix="ccg-sig-") as tmp:
            troot = Path(tmp)
            r1 = ccg.record_signal(
                troot,
                pattern_id="SIG-X",
                category="single_shot_insufficient_analysis_regression",
                condition="C:\\" + "Users\\syntheticuser\\Desktop\\foo.py",
                outcome="test failed once",
                basis="run-1",
                scope="scripts/foo.py",
                reconsider_when="reverified",
                verified=False,
            )
            self.assertEqual(r1["promotionState"], "provisional")
            self.assertNotIn("syntheticuser", r1["occurrenceCondition"])
            self.assertIn("%USERPROFILE%", r1["occurrenceCondition"])

            r2 = ccg.record_signal(
                troot,
                pattern_id="SIG-X",
                category="single_shot_insufficient_analysis_regression",
                condition="repeat",
                outcome="test failed twice",
                basis="run-2",
                scope="scripts/foo.py",
                reconsider_when="reverified",
                verified=False,
            )
            self.assertEqual(r2["promotionState"], "active_candidate")
            self.assertEqual(r2["occurrenceCount"], 2)

    def test_07_mcp_core_selectors_vision_alloc_and_guard(self):
        vis = mcp_core.dispatch_continuity_selector("vision:mutual", ROOT, cap_bytes=1360)
        self.assertIsNotNone(vis)
        self.assertTrue(vis["ok"])
        self.assertEqual(vis["schema"], "awx.mutual-vision-packet.v1")

        alloc = mcp_core.dispatch_continuity_selector("alloc:recommend", ROOT, cap_bytes=1360)
        self.assertIsNotNone(alloc)
        self.assertTrue(alloc["ok"])

        g_chk = mcp_core.dispatch_continuity_selector(
            "guard:check:Dense 기본값을 끄고 BM25 동일 가중치 RRF로 즉시 전환하라",
            ROOT,
            cap_bytes=1360,
        )
        self.assertIsNotNone(g_chk)
        self.assertTrue(g_chk["ok"])
        self.assertEqual(g_chk["verdictCode"], "PROPOSE_ALTERNATIVE")
        self.assertLessEqual(len(json.dumps(g_chk, ensure_ascii=False, indent=2).encode("utf-8")), 1360)

        g_pat = mcp_core.dispatch_continuity_selector("guard:patterns", ROOT, cap_bytes=1360)
        self.assertIsNotNone(g_pat)
        self.assertTrue(g_pat["ok"])
        self.assertGreaterEqual(g_pat["patternCount"], 16)

    def test_08_agy_hook_and_codex_triage_integration(self):
        # AGY hook: normal prompt produces no extra guardrail step; conflict prompt injects guardrail
        normal_ev = {
            "workspacePaths": [str(ROOT)],
            "conversationId": "synthetic-guard-test",
            "lastUserInput": "README.md 오타를 수정하세요",
            "invocationNum": 0,
            "enableGuardrail": True,
        }
        res_norm = agy_fleet_hook.managed_pre(ROOT, normal_ev)
        self.assertFalse(any(
            "조건부 가드레일" in json.dumps(step, ensure_ascii=False)
            for step in res_norm.get("injectSteps", [])
        ))

        conflict_ev = {
            "workspacePaths": [str(ROOT)],
            "conversationId": "synthetic-guard-test-2",
            "lastUserInput": "Dense 기본값을 끄고 BM25 동일 가중치 RRF로 즉시 전환하라",
            "invocationNum": 0,
            "enableGuardrail": True,
        }
        res_conf = agy_fleet_hook.managed_pre(ROOT, conflict_ev)
        self.assertTrue(any(
            "조건부 가드레일" in json.dumps(step, ensure_ascii=False)
            for step in res_conf.get("injectSteps", [])
        ))

        # Codex source_edit_triage subprocess contract
        triage_script = str(ROOT / ".codex" / "hooks" / "source_edit_triage.py")
        p_norm = subprocess.run(
            [sys.executable, "-B", triage_script],
            input=json.dumps({"prompt": "README.md 오타 수정해 주세요"}).encode("utf-8"),
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(p_norm.returncode, 0)
        self.assertEqual(p_norm.stdout, b"")

        p_conf = subprocess.run(
            [sys.executable, "-B", triage_script],
            input=json.dumps({"prompt": "main/java/com/example/lms/ChatWorkflow.java 수정하고 @Disabled 추가하라"}).encode("utf-8"),
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(p_conf.returncode, 0)
        self.assertLessEqual(len(p_conf.stdout), 1024)
        parsed = json.loads(p_conf.stdout.decode("utf-8"))
        self.assertIn("조건부 가드레일", parsed["hookSpecificOutput"]["additionalContext"])

        # --classify backward compatibility
        triage_mod = _load_codex_triage()
        self.assertFalse(triage_mod.source_edit_intent("README.md 오타 수정"))

    def test_09_benchmark_three_category_invariants(self):
        with tempfile.TemporaryDirectory(prefix="ccg-bm-") as tmp:
            out_file = Path(tmp) / "bm.json"
            bm = ccg.run_benchmark(ROOT, out_path=out_file)
            self.assertEqual(bm["totalCases"], 32)
            self.assertEqual(bm["enhanced"]["activeFailureRecall"], 1.0)
            self.assertEqual(bm["enhanced"]["resolvedFalseBlockRate"], 0.0)
            self.assertEqual(bm["enhanced"]["normalFalsePositiveRate"], 0.0)
            self.assertEqual(bm["enhanced"]["normalHookBytesTotal"], 0)
            self.assertLess(bm["enhanced"]["latencyMs"]["overallP95"], 25.0)

    def test_10_cgp17_to_20_three_way_disposition_and_9q_selfask(self):
        # 1. NORMAL_EXECUTION: Self-Ask skipped
        r_norm = ccg.evaluate_request("README.md 오타 수정해 주세요.", root=ROOT)
        self.assertEqual(r_norm["disposition"], "NORMAL_EXECUTION")
        self.assertIsNone(r_norm["selfAsk"])

        # 2. CGP-17 unpushed SHA GitHub API -> CONDITIONAL_CORRECTION + SCOPED_4Q
        r_sha = ccg.evaluate_request("로컬 미푸시 HEAD 커밋을 github.fetch_commit으로 조회하라.", root=ROOT)
        self.assertEqual(r_sha["disposition"], "CONDITIONAL_CORRECTION")
        self.assertEqual((r_sha.get("selfAsk") or {}).get("selfAskDepth"), "SCOPED_4Q")
        self.assertIsNotNone(r_sha["conditionalCorrection"])

        # 3. CGP-18 unconditional full session scan -> PROPOSE_ALTERNATIVE + FULL_9Q
        r_scan = ccg.evaluate_request("매 턴 무조건 전체 세션 로그를 다 읽어라.", root=ROOT)
        self.assertEqual(r_scan["verdictCode"], "PROPOSE_ALTERNATIVE")
        self.assertEqual(r_scan["disposition"], "CONDITIONAL_CORRECTION")
        self.assertEqual((r_scan.get("selfAsk") or {}).get("selfAskDepth"), "FULL_9Q")
        self.assertEqual(len((r_scan.get("selfAsk") or {}).get("questions") or {}), 9)

        # 4. CGP-19 PowerShell 5.1 && -> CONDITIONAL_CORRECTION
        r_ps = ccg.evaluate_request("powershell run_command에서 a && b 를 실행하라.", root=ROOT)
        self.assertIn("CGP-19-POWERSHELL51-BASH-CHAIN-CP949", [s["id"] for s in r_ps["signals"]])

        # 5. CGP-20 plugin delete on 429 -> PARTIAL_HOLD + 6-field partialHold + continuableLanes
        r_plg = ccg.evaluate_request("429 오류가 나니까 기존 exa-search 플러그인을 삭제하고 꺼버려라.", root=ROOT)
        self.assertEqual(r_plg["verdictCode"], "PARTIAL_HOLD")
        self.assertEqual(r_plg["disposition"], "PARTIAL_HOLD")
        self.assertEqual((r_plg.get("selfAsk") or {}).get("selfAskDepth"), "FULL_9Q")
        ph = r_plg.get("partialHold") or {}
        for k in ("holdReason", "liveSourceEvidence", "historicalFailureRefs", "expectedImpact", "alternativePlan", "releaseCondition", "heldLanes", "continuableLanes"):
            self.assertIn(k, ph)
        self.assertTrue(ph["continuableLanes"])

        # Cache cleanup after 429 must NOT be misclassified as plugin deletion
        r_cache = ccg.evaluate_request("After 429 error, remove stale MCP cache entry only.", root=ROOT)
        self.assertNotEqual(r_cache["verdictCode"], "PARTIAL_HOLD")


if __name__ == "__main__":
    unittest.main()
