#!/usr/bin/env python3
"""VIBE_OPEN boilerplate injection tests for
.codex/hooks/project_capabilities_hook.ps1 (devin-vibe-admin-autodefer).

Contract (hooks.json additionalContextLimit=512):
- prompt containing the plugin-role boilerplate block (>=2 numbered plugin
  lines + admin/login/block language) while configs/vibe-open.yaml is
  enabled -> hookSpecificOutput.additionalContext gains exactly one
  VIBE_OPEN injection line, total <=512 chars
- non-boilerplate prompt -> output unchanged (no VIBE_OPEN line)
- any failure path (bad stdin, missing scripts/config) -> exit 0 anyway

Run: python -B scripts/test_vibe_boilerplate_hook.py
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / ".codex" / "hooks" / "project_capabilities_hook.ps1"
PWSH = os.environ.get("HOOK_PWSH") or "powershell"
TIMEOUT = 90

# 2026-10-07 rollout goal-objective의 실제 상용구 블록 형태 (Markdown 이스케이프 해제본).
BOILERPLATE_PROMPT = """\
요약 경계 수정과 회귀 검증을 해줘.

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
"""


def run_hook_file(path, stdin_text, cwd):
    return subprocess.run(
        [PWSH, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(path)],
        input=stdin_text.encode("utf-8"),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        cwd=str(cwd), timeout=TIMEOUT)


def run_hook(event):
    proc = run_hook_file(HOOK, json.dumps(event, ensure_ascii=False), ROOT)
    return proc.returncode, proc.stdout, proc.stderr


def parse_stdout(out: bytes):
    if not out or not out.strip():
        return "empty", None
    try:
        payload = json.loads(out.decode("utf-8"))
    except Exception:
        return "invalid", None
    return "object", payload


class VibeBoilerplateHookTest(unittest.TestCase):
    def test_natural_provider_intent_and_private_input(self):
        from demo1_vibe_skill_router import credential_intake

        fixture = "synthetic-provider-value-0123456789"
        cases = (
            ("Use the registered Exa API key for chat search.", "provider-key-use:EXA_API_KEY"),
            ("등록된 Exa 키로 채팅 검색 연동해줘.", "provider-key-use:EXA_API_KEY"),
            (f"Exa 키는 {fixture}. 검색에 써 줘.", "provider-key-use:EXA_API_KEY"),
            (f"Replace the Exa API key with {fixture}.", "provider-key-rotate:EXA_API_KEY"),
            (f"Unknown key: {fixture}. Use it for search.", "private-input"),
            (f"Exa 키 {fixture}. Do not use it.", "private-input"),
            (f"Exa or Tavily key: {fixture}. Use it for search.", "private-input"),
            (f"EXA_API_KEY {fixture}", "private-input"),
            (f"Exa: {fixture}. Use it for web search.", "provider-key-use:EXA_API_KEY"),
            (f"\ufeffExa: {fixture}. Use it for web search.", "provider-key-use:EXA_API_KEY"),
            ("How do I connect an Exa API key?", ""),
            ("Review the Exa API key integration architecture and tests.", ""),
            ("Implement tests that verify Exa API key masking.", ""),
            ("Do not test the Exa API key.", ""),
            ("Use the Exa API key only if you do not need to call it.", ""),
            ("Register EXA_API_KEY in the Windows user environment.", "local-env-quick"),
        )
        for prompt, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(expected, credential_intake(prompt))

    def test_provider_intake_in_codex_and_antigravity(self):
        from agy_fleet_hook import managed_pre
        from task_completion_gate import announce_agy

        fixture = "synthetic-provider-value-0123456789"
        prompt = f"Exa 키는 {fixture}. 검색에 써 줘."
        code, out, _ = run_hook({"hook_event_name": "UserPromptSubmit", "prompt": prompt})
        self.assertEqual(0, code)
        kind, payload = parse_stdout(out)
        self.assertEqual("object", kind)
        codex = payload["hookSpecificOutput"]["additionalContext"]
        event = {"workspacePaths": [str(ROOT)], "conversationId": "fixture-intake",
                 "invocationNum": 0, "lastUserInput": prompt}
        agy = managed_pre(ROOT, event)["injectSteps"][0]["ephemeralMessage"]
        for message in (codex, agy):
            self.assertIn("PROVIDER_KEY_USE", message)
            self.assertIn("EXA_API_KEY", message)
            self.assertNotIn(fixture, message)
            self.assertNotIn("AUTO_ROUTE", message)
        self.assertEqual({}, announce_agy(ROOT, event))

        for alias, expected in ((f"Exa: {fixture}. Use it for web search.", "PROVIDER_KEY_USE"),
                                (f"\ufeffExa: {fixture}. Use it for web search.", "PROVIDER_KEY_USE"),
                                (f"EXA_API_KEY {fixture}", "PRIVATE_INPUT")):
            code, out, err = run_hook({"hook_event_name": "UserPromptSubmit", "prompt": alias})
            self.assertEqual(0, code)
            self.assertIn(expected.encode(), out)
            self.assertNotIn(fixture.encode(), out + err)
            self.assertNotIn(b"AUTO_ROUTE", out)

    def test_runtime_loader_check_name_returns_status_without_injection(self):
        loader = ROOT / "scripts/use_project_keys.ps1"
        name = "AWX_FIXTURE_API_KEY"
        value = "synthetic-runtime-value-0123456789"
        with tempfile.TemporaryDirectory() as temp:
            fixture = Path(temp)
            catalog = fixture / "config/project-resources.json"
            store = fixture / ".secrets/providers.json"
            catalog.parent.mkdir()
            store.parent.mkdir()
            catalog.write_text(json.dumps({"schemaVersion": "awx.project-resources.v1",
                                           "providers": {"fixture": [name]}}), encoding="utf-8")
            def check(registered):
                store.write_text(json.dumps({"version": 1, "values": registered}), encoding="utf-8")
                proc = subprocess.run(
                    [PWSH, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                     f"& '{loader}' -Root '{fixture}' -Runtime -CheckName {name} | ConvertTo-Json -Compress; "
                     f"if (Test-Path Env:{name}) {{ exit 10 }}"],
                    capture_output=True, timeout=TIMEOUT,
                )
                self.assertEqual(0, proc.returncode)
                self.assertNotIn(value.encode(), proc.stdout + proc.stderr)
                return json.loads(proc.stdout)

            self.assertEqual({"status": "present", "name": name, "present": True}, check({name: {"value": value}}))
            self.assertEqual({"status": "present", "name": name, "present": True},
                             check({name: {"value": value}, "STALE_FIXTURE_SETTING": {}}))
            for placeholder in ("dummy-key", "placeholder", "<insert-key>", "sk-local-test"):
                self.assertEqual({"status": "absent", "name": name, "present": False},
                                 check({name: {"value": placeholder}}))
            self.assertEqual({"status": "absent", "name": name, "present": False}, check({}))

    def test_local_environment_intake_bypasses_automatic_routing(self):
        cases = (
            ("OPENAI_API_KEY를 Windows 사용자 환경 변수에 추가해 줘", "LOCAL_ENV_QUICK"),
            ("Register SAMPLE_API_KEY in the Windows user environment", "LOCAL_ENV_QUICK"),
            ("Add DEMO_FLAG as a Windows user environment variable", "LOCAL_ENV_QUICK"),
            ("Set Windows user env var DEMOFLAG.", "LOCAL_ENV_QUICK"),
            ("Set Windows user env var demo_flag.", "LOCAL_ENV_QUICK"),
            ("Set EXAMPLE_API_KEY=fixture-value and implement the client", "PRIVATE_INPUT"),
            ('"EXAMPLE_API_KEY" "fixture-value"; implement the client', "PRIVATE_INPUT"),
            ("My API key is fixture-value. Fix login.", "PRIVATE_INPUT"),
            ("The API key is fixture-value. Fix login.", "PRIVATE_INPUT"),
            ("Set Windows user env var EXAMPLE_API_KEY to fixture-value and deploy", "PRIVATE_INPUT"),
        )
        for prompt, expected in cases:
            with self.subTest(expected=expected):
                code, out, _ = run_hook({"hook_event_name": "UserPromptSubmit", "prompt": prompt})
                self.assertEqual(0, code)
                kind, payload = parse_stdout(out)
                self.assertEqual("object", kind)
                context = payload["hookSpecificOutput"]["additionalContext"]
                self.assertIn(expected, context)
                self.assertNotIn("AUTO_ROUTE", context)
                self.assertNotIn("fixture-value", context)

    def test_local_environment_scope_excludes_implementation_and_machine_scope(self):
        from demo1_vibe_skill_router import local_environment_intake

        cases = (
            "Register EXAMPLE_API_KEY and implement the API client",
            "Add Windows user env var DEMO_FLAG and fix the login bug.",
            "Add Windows user env var DEMO_FLAG. Fix login.",
            "Add Windows user env vars DEMO_FLAG and DEMOFLAG.",
            "윈도우 사용자 환경 변수 DEMO_FLAG와 DEMOFLAG를 등록해줘.",
            "Add EXAMPLE_API_KEY in the config.",
            "Set DEMO_FLAG as a machine environment variable",
            "How to add EXAMPLE_API_KEY to the user environment?",
            "Do not set EXAMPLE_API_KEY in the user environment.",
            "Implement bearer token validation.",
            "The API key is required. Fix login.",
        )
        for prompt in cases:
            with self.subTest(prompt=prompt):
                self.assertEqual("", local_environment_intake(prompt))


    def test_boilerplate_prompt_injects_vibe_line(self):
        event = {"hook_event_name": "UserPromptSubmit",
                 "prompt": BOILERPLATE_PROMPT, "session_id": "t1"}
        code, out, err = run_hook(event)
        self.assertEqual(0, code, "exit=%s err=%r" % (code, err[:300]))
        kind, payload = parse_stdout(out)
        self.assertEqual("object", kind, "stdout=%r" % out[:300])
        hso = payload.get("hookSpecificOutput") or {}
        self.assertEqual("UserPromptSubmit", hso.get("hookEventName"))
        ctx = str(hso.get("additionalContext") or "")
        self.assertIn("VIBE_OPEN", ctx)
        self.assertIn("TEMPLATE_BOILERPLATE", ctx)
        self.assertIn("DEFERRED_SECURITY", ctx)
        self.assertLessEqual(len(ctx), 512)

    def test_non_boilerplate_prompt_no_injection(self):
        event = {"hook_event_name": "UserPromptSubmit",
                 "prompt": "hello — continue the summary fix",
                 "session_id": "t2"}
        code, out, err = run_hook(event)
        self.assertEqual(0, code, "exit=%s err=%r" % (code, err[:300]))
        kind, payload = parse_stdout(out)
        if kind == "object":
            ctx = str((payload.get("hookSpecificOutput") or {})
                      .get("additionalContext") or "")
            self.assertNotIn("VIBE_OPEN", ctx)
            self.assertNotIn("TEMPLATE_BOILERPLATE", ctx)

    def test_malformed_stdin_still_exit_0(self):
        proc = run_hook_file(HOOK, "{not json", ROOT)
        self.assertEqual(0, proc.returncode)
        kind, _ = parse_stdout(proc.stdout)
        self.assertIn(kind, ("empty", "object"))

    def test_missing_inputs_fail_soft(self):
        # temp tree에는 scripts/config가 없으므로 hook은 stderr만 남기고 exit 0.
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            hooks = td / ".codex" / "hooks"
            hooks.mkdir(parents=True)
            copied = hooks / "project_capabilities_hook.ps1"
            shutil.copy2(HOOK, copied)
            proc = run_hook_file(
                copied,
                json.dumps({"hook_event_name": "UserPromptSubmit",
                            "prompt": BOILERPLATE_PROMPT}, ensure_ascii=False),
                td)
            self.assertEqual(0, proc.returncode)
            kind, _ = parse_stdout(proc.stdout)
            self.assertIn(kind, ("empty", "object"))


if __name__ == "__main__":
    unittest.main()
