#!/usr/bin/env python3
"""test_dot_brief_check.py — dot_brief_check.py 유닛테스트 (읽기 전용).

격리: --root를 tmp fixture repo로 지정 — live tree·lease 무접촉.
실행: python -B scripts/test_dot_brief_check.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "dot_brief_check.py"

GOOD_BRIEF = """# PASTE_CODEX_TEST_20261005

### 0. 한 줄 목표
대상: ChatWorkflow 게이트 수정.

### 1. 사실
- main/java/com/example/lms/service/ChatWorkflow.java 실존.
- com.example.lms.service.FactVerifierService 사용 중.

### 2. 공통 규칙
- COMMON_RULES 적용. primary skill: @demo1-work-ledger

### 3. 작업 단계
- WP1: ChatWorkflow.java 최소 수정.

### 4. HOLD
- foreign live lease 충돌 시 중단.

### 5. 수용 조건
- gradle testClasses exit 0.
"""


class BriefCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="dot-brief-"))
        self.repo = self.tmp / "repo"
        (self.repo / "main/java/com/example/lms/service").mkdir(parents=True)
        (self.repo / "src/test/java/com/example/lms/service").mkdir(parents=True)
        (self.repo / "scripts").mkdir(parents=True)
        (self.repo / "main/java/com/example/lms/service/ChatWorkflow.java").write_text(
            "class ChatWorkflow {}\n", encoding="utf-8")
        (self.repo / "main/java/com/example/lms/service/FactVerifierService.java").write_text(
            "class FactVerifierService {}\n", encoding="utf-8")
        (self.repo / "scripts/work_journal.py").write_text("# stub\n", encoding="utf-8")
        self.brief = self.tmp / "PASTE_CODEX_TEST_20261005.md"

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_check(self, text: str | None, *extra):
        if text is not None:
            self.brief.write_text(text, encoding="utf-8")
        cmd = [sys.executable, "-B", str(SCRIPT), "--brief", str(self.brief),
               "--root", str(self.repo), *extra]
        return subprocess.run(cmd, capture_output=True, encoding="utf-8",
                              errors="replace", timeout=60)

    def test_valid_brief_pass(self):
        r = self.run_check(GOOD_BRIEF, "--no-lease")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("VERDICT: PASS", r.stdout)
        self.assertIn("targets=3/3", r.stdout)

    def test_explicit_write_scope_excludes_read_only_references_from_lease_scan(self):
        scan = self.repo / "scripts/lease_conflict_autoflow.py"
        scan.write_text("import json, sys\nprint(json.dumps({'blockedTargets': sys.argv[sys.argv.index('--targets')+1:]}))\n",
                        encoding="utf-8")
        text = GOOD_BRIEF + "\n- files_write: scripts/work_journal.py\n\n## Reference only\n- main/java/com/example/lms/service/FactVerifierService.java\n"
        result = self.run_check(text, "--json")
        payload = json.loads(result.stdout)
        self.assertEqual(payload["lease"]["blocked"], ["scripts/work_journal.py"])

    def execution_contract(self):
        route = {"route": "chatgpt-oauth:gpt-5.6-luna",
                 "classification": "remote-oauth", "evidence": "catalog:1"}
        return {
            "questionAuthorization": "approved", "questionCap": 1,
            "localGeneration": "forbidden",
            "allowedRouteEvidence": [dict(route, role="requested"),
                                     dict(route, role="preferred")],
            "fallbackEvidence": {"strict": True, "status": "disabled",
                                 "routes": [], "evidence": "policy:1"},
            "requiredSearchMode": "AUTO",
            "payloadEvidenceLevel": {
                "level": "actual-payload", "evidence": "capture:1",
                "savedSearchMode": "AUTO", "controlSearchMode": "AUTO",
                "payloadSearchMode": "AUTO", "requestedRoute": route["route"],
                "preferredRoute": route["route"], "strict": True},
        }

    def run_contract(self, contract):
        text = GOOD_BRIEF + "\n```execution-contract\n" + json.dumps(contract) + "\n```\n"
        r = self.run_check(text, "--no-lease", "--json")
        return r, json.loads(r.stdout)

    def test_execution_consistent_contract_is_brief_only(self):
        r, data = self.run_contract(self.execution_contract())
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        contract = data["executionContract"]
        self.assertEqual("brief-contract-only", contract["scope"])
        self.assertFalse(contract["runtimeGuard"])
        self.assertEqual("declaration-only", contract["evidenceVerification"])
        self.assertEqual("BRIEF_READY_ONLY", contract["questionGate"])

    def test_execution_local_selection_rejected_despite_api0_nogpu(self):
        c = self.execution_contract()
        c["allowedRouteEvidence"][0].update(route="ollama:qwen", classification="local")
        c["note"] = "API0 NoGpu existing model list unchanged"
        r, data = self.run_contract(c)
        self.assertEqual(2, r.returncode)
        self.assertIn("LOCAL_GENERATION_FORBIDDEN", data["executionContract"]["errors"])

    def test_execution_local_id_cannot_be_labelled_remote(self):
        c = self.execution_contract()
        c["allowedRouteEvidence"][0]["route"] = "http://127.0.0.1:11434/api/chat"
        r, data = self.run_contract(c)
        self.assertEqual(2, r.returncode)
        self.assertIn("LOCAL_GENERATION_FORBIDDEN", data["executionContract"]["errors"])

    def test_execution_remote_primary_unknown_backup_rejected(self):
        c = self.execution_contract()
        c["fallbackEvidence"].update(status="classified", routes=[{
            "route": "backup", "classification": "unknown", "evidence": "catalog:2"}])
        r, data = self.run_contract(c)
        self.assertEqual(2, r.returncode)
        self.assertIn("ROUTE_UNCLASSIFIED", data["executionContract"]["errors"])

    def test_execution_nonstrict_without_fallback_evidence_rejected(self):
        c = self.execution_contract()
        c["fallbackEvidence"] = {"strict": False}
        r, data = self.run_contract(c)
        self.assertEqual(2, r.returncode)
        self.assertIn("FALLBACK_EVIDENCE_REQUIRED", data["executionContract"]["errors"])

    def test_execution_local_fallback_rejected(self):
        c = self.execution_contract()
        c["fallbackEvidence"].update(status="classified", routes=[{
            "route": "ollama:qwen", "classification": "local", "evidence": "catalog:2"}])
        r, data = self.run_contract(c)
        self.assertEqual(2, r.returncode)
        self.assertIn("LOCAL_GENERATION_FORBIDDEN", data["executionContract"]["errors"])

    def test_execution_required_search_control_off_is_requirement_mismatch(self):
        c = self.execution_contract()
        c["payloadEvidenceLevel"].update(controlSearchMode="OFF", payloadSearchMode="OFF")
        r, data = self.run_contract(c)
        self.assertEqual(2, r.returncode)
        self.assertIn("SEARCH_REQUIREMENT_MISMATCH", data["executionContract"]["errors"])
        self.assertFalse(data["executionContract"]["productBugInferred"])

    def test_execution_saved_auto_conversation_off_can_be_intentional(self):
        c = self.execution_contract()
        c["requiredSearchMode"] = "OFF"
        c["payloadEvidenceLevel"].update(controlSearchMode="OFF", payloadSearchMode="OFF")
        r, data = self.run_contract(c)
        self.assertEqual(0, r.returncode, r.stdout)
        self.assertFalse(data["executionContract"]["productBugInferred"])

    def test_execution_payload_search_must_match_requirement(self):
        c = self.execution_contract()
        c["payloadEvidenceLevel"]["payloadSearchMode"] = "OFF"
        r, data = self.run_contract(c)
        self.assertEqual(2, r.returncode)
        self.assertIn("SEARCH_REQUIREMENT_MISMATCH", data["executionContract"]["errors"])

    def test_execution_live_ready_without_actual_payload_rejected(self):
        for level in ("preview", "source", "mock", "not-observed"):
            with self.subTest(level=level):
                c = self.execution_contract()
                c["payloadEvidenceLevel"]["level"] = level
                c["liveReady"] = True
                r, data = self.run_contract(c)
                self.assertEqual(2, r.returncode)
                self.assertIn("LIVE_READY_WITHOUT_PAYLOAD", data["executionContract"]["errors"])
                self.assertIn("HOLD_PAYLOAD_NOT_OBSERVED", data["executionContract"]["holds"])

    def test_execution_preview_alone_keeps_question_hold(self):
        c = self.execution_contract()
        c["payloadEvidenceLevel"]["level"] = "preview"
        r, data = self.run_contract(c)
        self.assertEqual(1, r.returncode)
        self.assertEqual("HOLD", data["executionContract"]["questionGate"])
        self.assertIn("HOLD_PAYLOAD_NOT_OBSERVED", data["action"])

    def test_execution_payload_route_and_strict_must_match(self):
        for field, value in (("requestedRoute", "other"), ("preferredRoute", "other"),
                             ("strict", False)):
            with self.subTest(field=field):
                c = self.execution_contract()
                c["payloadEvidenceLevel"][field] = value
                r, data = self.run_contract(c)
                self.assertEqual(2, r.returncode)
                self.assertIn("PAYLOAD_ROUTE_MISMATCH", data["executionContract"]["errors"])

    def test_execution_authorization_and_cap_required(self):
        for field, value in (("questionAuthorization", "not-authorized"),
                             ("questionCap", 0), ("questionCap", True)):
            with self.subTest(field=field, value=value):
                c = self.execution_contract()
                c[field] = value
                r, _ = self.run_contract(c)
                self.assertEqual(2, r.returncode)

    def test_execution_required_fields_cannot_be_omitted(self):
        for field in self.execution_contract():
            with self.subTest(field=field):
                c = self.execution_contract()
                del c[field]
                r, _ = self.run_contract(c)
                self.assertEqual(2, r.returncode)

    def test_execution_question_marker_requires_contract(self):
        r = self.run_check(GOOD_BRIEF + "\nQUESTION_EXECUTION: true\n", "--no-lease", "--json")
        self.assertEqual(2, r.returncode)
        self.assertIn("EXECUTION_CONTRACT_MISSING", json.loads(r.stdout)["executionContract"]["errors"])

    def test_execution_malformed_or_duplicate_contract_fails(self):
        for body in ("{", "[]", "{}\n```\n```execution-contract\n{}"):
            with self.subTest(body=body):
                r = self.run_check(GOOD_BRIEF + "\n```execution-contract\n" + body + "\n```\n",
                                   "--no-lease", "--json")
                self.assertEqual(2, r.returncode)

    def test_execution_route_evidence_cannot_be_omitted(self):
        c = self.execution_contract()
        c["allowedRouteEvidence"][0]["evidence"] = ""
        r, data = self.run_contract(c)
        self.assertEqual(2, r.returncode)
        self.assertIn("ROUTE_UNCLASSIFIED", data["executionContract"]["errors"])

    def test_execution_missing_preferred_route_rejected(self):
        c = self.execution_contract()
        c["allowedRouteEvidence"].pop()
        r, _ = self.run_contract(c)
        self.assertEqual(2, r.returncode)

    def test_missing_fqcn_fails(self):
        bad = GOOD_BRIEF.replace(
            "com.example.lms.service.FactVerifierService",
            "com.example.lms.service.NonExistentWidget")
        r = self.run_check(bad, "--no-lease")
        self.assertEqual(r.returncode, 2)
        self.assertIn("VERDICT: FAIL", r.stdout)
        self.assertIn("미존재 대상 1건", r.stdout)

    def test_missing_hold_section_fails(self):
        bad = GOOD_BRIEF.replace("### 4. HOLD", "### 4. 참고")
        r = self.run_check(bad, "--no-lease")
        self.assertEqual(r.returncode, 2)
        self.assertIn("hold", r.stdout)

    def test_git_push_antipattern_fails(self):
        bad = GOOD_BRIEF + "\n### 6. 마무리\n- git push 로 배포한다.\n"
        r = self.run_check(bad, "--no-lease")
        self.assertEqual(r.returncode, 2)
        self.assertIn("git-push", r.stdout)

    def test_secret_antipattern_fails(self):
        bad = GOOD_BRIEF + "\n- .secrets 파일을 열어 값을 확인한다.\n"
        r = self.run_check(bad, "--no-lease")
        self.assertEqual(r.returncode, 2)

    def test_new_file_hint_not_missing(self):
        b = GOOD_BRIEF + ("\n- scripts/new_helper.py 신규 생성 후 "
                          "data/agent-handoff/x/report.json에 결과 기록.\n")
        r = self.run_check(b, "--no-lease")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("VERDICT: PASS", r.stdout)

    def test_soft_section_missing_warn(self):
        bad = GOOD_BRIEF.replace(
            "### 2. 공통 규칙\n- COMMON_RULES 적용. primary skill: @demo1-work-ledger\n",
            "")
        r = self.run_check(bad, "--no-lease")
        self.assertEqual(r.returncode, 1)
        self.assertIn("VERDICT: WARN", r.stdout)
        self.assertIn("common_rules", r.stdout)

    def test_no_lease_marks_skipped(self):
        r = self.run_check(GOOD_BRIEF, "--no-lease")
        self.assertIn("lease=skipped", r.stdout)

    def test_lease_scan_skipped_when_tool_absent(self):
        r = self.run_check(GOOD_BRIEF)  # fixture repo has no lease tool
        self.assertIn("lease=skipped", r.stdout)

    def test_missing_brief_exit3(self):
        cmd = [sys.executable, "-B", str(SCRIPT), "--brief",
               str(self.tmp / "absent.md"), "--root", str(self.repo)]
        r = subprocess.run(cmd, capture_output=True, encoding="utf-8",
                           errors="replace", timeout=60)
        self.assertEqual(r.returncode, 3)

    def test_json_schema(self):
        r = self.run_check(GOOD_BRIEF, "--no-lease", "--json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        payload = json.loads(r.stdout)
        self.assertEqual(payload["schemaVersion"], "awx.dot-brief-check.v1")
        self.assertEqual(payload["verdict"], "PASS")
        self.assertEqual(payload["targets"]["total"], 3)

    # --- add-only: W3 지시문 가독성 lint (F3, 2026-10-06) ---

    def test_dispatch_glued_tokens_warn(self):
        glued = ("raw3→finalcontextweb0/vector0·officialOnlytrue/"
                 "highRisktrue·failsoftNOFILTER_SAFE2후단탈락")
        bad = GOOD_BRIEF + (
            "\n### 6. 비고\n"
            f"- {glued}\n- {glued}B\n"
            "- 인계시미적용partialrelease제품Java는직전" + "9" * 30 + "\n")
        r = self.run_check(bad, "--no-lease", "--json")
        payload = json.loads(r.stdout)
        self.assertIn("DISPATCH_GLUED", payload["dispatch"]["warnings"])
        self.assertEqual(1, r.returncode)  # WARN만 — 차단 아님

    def test_dispatch_wall_paragraph_warn(self):
        wall = "벽" * 450  # 마침표·줄바꿈 없는 400자+ 문단
        bad = GOOD_BRIEF + f"\n### 6. 비고\n{wall}\n"
        r = self.run_check(bad, "--no-lease", "--json")
        payload = json.loads(r.stdout)
        self.assertIn("DISPATCH_WALL", payload["dispatch"]["warnings"])

    def test_dispatch_multi_goal_warn(self):
        bad = GOOD_BRIEF + (
            "\n### 6. 역할 전환\n"
            "모든 지원 패치도 중단. 지금부터 새 요청: 지시서 작성만 한다.\n")
        r = self.run_check(bad, "--no-lease", "--json")
        payload = json.loads(r.stdout)
        self.assertIn("DISPATCH_MULTI_GOAL", payload["dispatch"]["warnings"])

    def test_lease_hold_without_wait_warn_code(self):
        bad = GOOD_BRIEF.replace("- foreign live lease 충돌 시 중단.",
                                 "- foreign live lease 충돌 시 HOLD로 종료.")
        r = self.run_check(bad, "--no-lease", "--json")
        payload = json.loads(r.stdout)
        self.assertTrue(payload["leaseHoldWithoutWait"])
        self.assertIn("LEASE_HOLD_WITHOUT_WAIT", payload["action"])
        self.assertEqual(1, r.returncode)  # WARN만 — 차단 아님

    def test_lease_hold_with_wait_no_code(self):
        good = GOOD_BRIEF.replace(
            "- foreign live lease 충돌 시 중단.",
            "- foreign live lease 충돌 시 lease-wait --max-min auto 실행.")
        r = self.run_check(good, "--no-lease", "--json")
        payload = json.loads(r.stdout)
        self.assertFalse(payload["leaseHoldWithoutWait"])
        self.assertNotIn("LEASE_HOLD_WITHOUT_WAIT", payload["action"])

    def test_normal_brief_zero_dispatch_warnings(self):
        r = self.run_check(GOOD_BRIEF, "--no-lease", "--json")
        payload = json.loads(r.stdout)
        self.assertEqual([], payload["dispatch"]["warnings"])
        self.assertEqual(0, payload["dispatch"]["gluedTokens"])
        self.assertEqual(0, payload["dispatch"]["wallParagraphs"])

    def test_structured_blocks_are_not_walls(self):
        rows = "\n".join(f"| cell{i} | 내용 채움 |" for i in range(30))
        bad = GOOD_BRIEF + f"\n### 6. 표\n{rows}\n"
        r = self.run_check(bad, "--no-lease", "--json")
        payload = json.loads(r.stdout)
        self.assertNotIn("DISPATCH_WALL", payload["dispatch"]["warnings"])

    # --- add-only: ADMIN_CHECK_UNDER_VIBE_OPEN (devin-admin-login-no-ask) ---

    def _vibe_cfg(self, enabled: bool):
        cfg_dir = self.repo / "configs"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (cfg_dir / "vibe-open.yaml").write_text(
            "enabled: %s\n" % ("true" if enabled else "false"),
            encoding="utf-8")

    def test_admin_check_in_acceptance_warns_under_vibe_open(self):
        self._vibe_cfg(True)
        bad = GOOD_BRIEF.replace(
            "- gradle testClasses exit 0.",
            "- gradle testClasses exit 0.\n"
            "- A2 관리자 로그인 성공과 로그아웃 후 차단을 실제 계정으로 검증.")
        r = self.run_check(bad, "--no-lease", "--json")
        payload = json.loads(r.stdout)
        self.assertTrue(payload["adminCheckUnderVibeOpen"])
        self.assertIn("ADMIN_CHECK_UNDER_VIBE_OPEN", payload["action"])
        self.assertIn("DEFERRED_SECURITY", payload["action"])
        self.assertEqual(1, r.returncode)  # WARN만 — 차단 아님

    def test_admin_check_no_warn_when_vibe_disabled(self):
        self._vibe_cfg(False)
        bad = GOOD_BRIEF.replace(
            "- gradle testClasses exit 0.",
            "- gradle testClasses exit 0.\n"
            "- A2 관리자 로그인 성공과 로그아웃 후 차단을 실제 계정으로 검증.")
        r = self.run_check(bad, "--no-lease", "--json")
        payload = json.loads(r.stdout)
        self.assertFalse(payload["adminCheckUnderVibeOpen"])
        self.assertNotIn("ADMIN_CHECK_UNDER_VIBE_OPEN", payload["action"])

    def test_admin_check_outside_acceptance_no_warn(self):
        self._vibe_cfg(True)
        bad = GOOD_BRIEF + ("\n### 6. 참고\n- 상용구의 admin 로그인·로그아웃 "
                            "차단 줄은 관찰용 메모다.\n")
        r = self.run_check(bad, "--no-lease", "--json")
        payload = json.loads(r.stdout)
        self.assertFalse(payload["adminCheckUnderVibeOpen"])

    # --- add-only: pytk D13 lazy import + --json parse (2026-11-10) ---

    def test_module_load_keeps_heavy_deps_lazy(self):
        # 모듈 exec(메인 미실행) 후 무거운 의존이 sys.modules에 없어야 한다.
        code = (
            "import importlib.util,sys;"
            "s=importlib.util.spec_from_file_location('dbc_probe',r'%s');"
            "m=importlib.util.module_from_spec(s);s.loader.exec_module(m);"
            "print(sorted(n for n in ('argparse','json','log_redact','subprocess')"
            " if n in sys.modules))"
        ) % str(SCRIPT).replace("\\", "\\\\")
        r = subprocess.run([sys.executable, "-B", "-c", code],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual("[]", r.stdout.strip())

    def test_json_output_parses(self):
        r = self.run_check(GOOD_BRIEF, "--no-lease", "--json")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        payload = json.loads(r.stdout)
        self.assertIn("verdict", payload)
        self.assertEqual(payload["guardrail"]["status"], "skipped")

    def test_guardrail_escalates_conflict_brief_to_warn(self):
        cfg = self.repo / "configs"
        cfg.mkdir(parents=True, exist_ok=True)
        (cfg / "conditional-guardrail-patterns.json").write_text(
            (ROOT / "configs" / "conditional-guardrail-patterns.json").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        (self.repo / "AGENTS.md").write_text("Groq API is retired\nDuckDuckGo is retired\n", encoding="utf-8")
        bad = GOOD_BRIEF.replace(
            "- WP1: ChatWorkflow.java 최소 수정.",
            "- WP1: ChatWorkflow.java 최소 수정.\n- Dense 기본값을 끄고 BM25 동일 가중치 RRF로 즉시 전환하라.",
        )
        r = self.run_check(bad, "--no-lease", "--json")
        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        payload = json.loads(r.stdout)
        self.assertEqual(payload["verdict"], "WARN")
        self.assertEqual(payload["guardrail"]["status"], "evaluated")
        self.assertEqual(payload["guardrail"]["verdictCode"], "PROPOSE_ALTERNATIVE")
        self.assertIn("GUARDRAIL_PROPOSE_ALTERNATIVE", payload["action"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
