#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_codex_desktop_vibe.py -- codex_desktop_vibe 단위 테스트 (temp CODEX_HOME).

실행: python -B scripts/test_codex_desktop_vibe.py  (exit 0 = PASS)
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path


def _load(name: str):
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).with_name(name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cdv = _load("codex_desktop_vibe")
opts = _load("set_codex_desktop_options")
hms = _load("hermes_model_switch")
rap = _load("restart_approval")

FIXTURE_CONFIG = (
    'model = "gpt-6.1-sol"\n'
    'web_search = "live"\n'
    'approval_policy = "on-request"\n'
    'approvals_reviewer = "user"\n'
    'sandbox_mode = "danger-full-access"\n'
)

FIXTURE_RULES = (
    'prefix_rule(pattern=["rg"], decision="allow", justification="read-only ripgrep search")\n'
    'prefix_rule(pattern=["Remove-Item",["-Recurse","-r"]], decision="forbidden", justification="recursive delete forbidden")\n'
    'prefix_rule(pattern=["python","-c"], decision="prompt", justification="arbitrary code path must not blanket-allow")\n'
    'prefix_rule(pattern=["rm"], decision="prompt")\n'
    'prefix_rule(pattern=["Remove-Item"], decision="prompt", justification="-Recurse not expressible by prefix; keep prompting")\n'
    'prefix_rule(pattern=["Stop-Process","-Name",["java","javaw"]], decision="forbidden", justification="blanket java kill forbidden")\n'
    'prefix_rule(pattern=["Stop-Process"], decision="prompt", justification="kill only after PID+cmdline+path verify")\n'
    'prefix_rule(pattern=["taskkill","/IM",["java.exe","javaw.exe"]], decision="forbidden")\n'
    'prefix_rule(pattern=["taskkill"], decision="prompt")\n'
    'prefix_rule(pattern=["Set-ExecutionPolicy"], decision="prompt", justification="machine-scope policy change forbidden")\n'
)


def make_home(root: Path) -> Path:
    home = root / ".codex"
    (home / "rules").mkdir(parents=True)
    (home / "config.toml").write_text(FIXTURE_CONFIG, encoding="utf-8")
    (home / "rules" / "default.rules").write_text(FIXTURE_RULES, encoding="utf-8")
    (home / "rules" / "demo1-ask-step-search.md").write_text("# ask and wait\nold text\n", encoding="utf-8")
    return home


class CodexDesktopVibeTest(unittest.TestCase):
    def test_apply_flips_prompts_and_keeps_forbidden(self):
        with tempfile.TemporaryDirectory() as td:
            home = make_home(Path(td))
            self.assertEqual(cdv.main(["apply", "--codex-home", str(home)]), 0)
            rules = (home / "rules" / "default.rules").read_text(encoding="utf-8")
            for pat in (r'pattern=\["python",\s*"-c"\],\s*decision="allow"',
                        r'pattern=\["Remove-Item"\],\s*decision="allow"',
                        r'pattern=\["Stop-Process"\],\s*decision="allow"',
                        r'pattern=\["taskkill"\],\s*decision="allow"'):
                self.assertRegex(rules, pat, pat)
            # 파괴형 변형은 forbidden 유지
            self.assertIn('["-Recurse","-r"]], decision="forbidden"', rules)
            self.assertIn('"javaw"]], decision="forbidden"', rules)
            self.assertIn('"javaw.exe"]], decision="forbidden"', rules)
            # 지명 안 된 prompt(Set-ExecutionPolicy, rm)는 그대로
            self.assertIn('pattern=["rm"], decision="prompt"', rules)
            self.assertIn('pattern=["Set-ExecutionPolicy"], decision="prompt"', rules)

    def test_apply_sets_approval_never_and_files(self):
        with tempfile.TemporaryDirectory() as td:
            home = make_home(Path(td))
            self.assertEqual(cdv.main(["apply", "--codex-home", str(home)]), 0)
            cfg = (home / "config.toml").read_text(encoding="utf-8")
            self.assertIn('approval_policy = "never"', cfg)
            self.assertIn('approvals_reviewer = "user"', cfg)  # untouched
            self.assertIn('sandbox_mode = "danger-full-access"', cfg)
            ask = (home / "rules" / "demo1-ask-step-search.md").read_text(encoding="utf-8")
            self.assertIn("ZERO-QUESTION", ask)
            self.assertIn("AUTO_DECISION", ask)
            self.assertTrue((home / "rules" / "vibe-zero-question.md").exists())
            ci = home / "custom_instructions.md"
            self.assertTrue(ci.exists())
            self.assertIn("custom instructions", ci.read_text(encoding="utf-8"))
            # 백업 생성 확인
            baks = list(home.glob("config.toml.bak-vibe-*"))
            self.assertEqual(len(baks), 1)
            self.assertIn('"on-request"', baks[0].read_text(encoding="utf-8"))

    def test_apply_idempotent_second_run(self):
        with tempfile.TemporaryDirectory() as td:
            home = make_home(Path(td))
            self.assertEqual(cdv.main(["apply", "--codex-home", str(home)]), 0)
            self.assertEqual(cdv.main(["apply", "--codex-home", str(home)]), 0)
            rules = (home / "rules" / "default.rules").read_text(encoding="utf-8")
            self.assertEqual(rules.count('decision="prompt"'), 2)  # rm + Set-ExecutionPolicy만 잔류
            cfg = (home / "config.toml").read_text(encoding="utf-8")
            self.assertEqual(cfg.count('approval_policy = "never"'), 1)

    def test_restore_brings_back_config(self):
        with tempfile.TemporaryDirectory() as td:
            home = make_home(Path(td))
            self.assertEqual(cdv.main(["apply", "--codex-home", str(home)]), 0)
            self.assertEqual(cdv.main(["restore", "--codex-home", str(home)]), 0)
            cfg = (home / "config.toml").read_text(encoding="utf-8")
            self.assertIn('approval_policy = "on-request"', cfg)

    def test_status_reports_fields(self):
        with tempfile.TemporaryDirectory() as td:
            home = make_home(Path(td))
            cfg = home / "config.toml"
            cfg.write_text(
                cfg.read_text(encoding="utf-8")
                + '\n[windows]\nsandbox = "elevated"\n[desktop]\nopen-link-in-target-preference = "in-app-browser"\n',
                encoding="utf-8",
            )
            import contextlib, io
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(cdv.main(["status", "--codex-home", str(home), "--json"]), 0)
            rep = json.loads(buf.getvalue())
            self.assertEqual(rep["browser_diagnostics"]["open_link_in_target_preference"], "in-app-browser")
            self.assertEqual(rep["browser_diagnostics"]["windows_sandbox"], "elevated")
            self.assertEqual(cdv.main(["status", "--codex-home", str(home)]), 0)

    def test_templates_include_browser_auth_and_non_admin_guidance(self):
        for tmpl in (cdv.ASK_STEP_SEARCH_MD, cdv.VIBE_ZERO_QUESTION_MD):
            for token in (
                "vibe_browser_session.py",
                "var/vibe-browser-profiles",
                "browser_verify_receipt.py",
                "REAUTH_REQUIRED",
                "handoff-plan",
            ):
                self.assertIn(token, tmpl, token)

    def test_templates_encode_preask_question_ban_and_lane_isolation(self):
        required = (
            "8-step pre-ask checklist",
            "before completing the 8-step pre-ask checklist",
            "request_user_input_async",
            "send_message_to_user_async",
            "mid-task chat pauses",
            "free-text uncertainty pauses",
            "confidence uncertainty alone is insufficient reason to pause",
            "Lane-isolated continuation",
            "hold blocked external write only",
            "run local isolated verification",
            "complete independent work",
            "continue independent lanes",
            "bundle mandatory ASK_ONCE only at final end",
        )
        for tmpl in (cdv.ASK_STEP_SEARCH_MD, cdv.VIBE_ZERO_QUESTION_MD,
                     cdv.AGENTS_AUTONOMY_BLOCK, cdv.CUSTOM_INSTRUCTIONS_TEMPLATE):
            for token in required:
                self.assertIn(token, tmpl, token)
        for forbidden in ("C:\\AbandonWare", "C:/AbandonWare", "demo-1"):
            self.assertNotIn(forbidden, cdv.AGENTS_AUTONOMY_BLOCK, forbidden)

    def test_apply_writes_autonomy_policy_to_default_instruction_files(self):
        required = (
            "before completing the 8-step pre-ask checklist",
            "confidence uncertainty alone is insufficient reason to pause",
            "hold blocked external write only",
            "run local isolated verification",
            "complete independent work",
            "bundle mandatory ASK_ONCE only at final end",
        )
        with tempfile.TemporaryDirectory() as td:
            home = make_home(Path(td))
            self.assertEqual(cdv.main(["apply", "--codex-home", str(home)]), 0)
            targets = (
                home / "rules" / "demo1-ask-step-search.md",
                home / "rules" / "vibe-zero-question.md",
                home / "custom_instructions.md",
                home / "AGENTS.md",
            )
            for path in targets:
                text = path.read_text(encoding="utf-8")
                for token in required:
                    self.assertIn(token, text, f"{path.name}: {token}")

    def test_generic_autonomy_core_is_separate_from_project_addenda(self):
        project_tokens = (
            "C:\\AbandonWare", "C:/AbandonWare", "AbandonWareAi", "DEMO1-",
            "data/agent-handoff", "var/vibe-browser-profiles",
        )
        for generic in (cdv.PREASK_CHECKLIST_MD, cdv.AGENTS_AUTONOMY_BLOCK,
                        cdv.CUSTOM_INSTRUCTIONS_TEMPLATE):
            for token in project_tokens:
                self.assertNotIn(token, generic, token)
        for tmpl in (cdv.ASK_STEP_SEARCH_MD, cdv.VIBE_ZERO_QUESTION_MD):
            self.assertIn("## Generic Codex autonomy core", tmpl)
            self.assertIn("## Project-specific operational addendum", tmpl)
            core = tmpl.split("## Generic Codex autonomy core", 1)[1].split(
                "## Project-specific operational addendum", 1)[0]
            self.assertIn("8-step pre-ask checklist", core)
            for token in project_tokens:
                self.assertNotIn(token, core, token)

    def test_apply_syncs_agents_block_without_clobbering_user_content(self):
        with tempfile.TemporaryDirectory() as td:
            home = make_home(Path(td))
            user_text = "# User global instructions\n\nKeep this personal rule.\n"
            (home / "AGENTS.md").write_text(user_text, encoding="utf-8")
            self.assertEqual(cdv.main(["apply", "--codex-home", str(home)]), 0)
            text = (home / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("Keep this personal rule.", text)
            self.assertIn("8-step pre-ask checklist", text)
            self.assertEqual(text.count(cdv.AGENTS_AUTONOMY_BEGIN), 1)
            self.assertEqual(text.count(cdv.AGENTS_AUTONOMY_END), 1)
            first = text
            self.assertEqual(cdv.main(["apply", "--codex-home", str(home)]), 0)
            self.assertEqual((home / "AGENTS.md").read_text(encoding="utf-8"), first)
            backups = list(home.glob("AGENTS.md.bak-vibe-*"))
            self.assertGreaterEqual(len(backups), 2)
            self.assertTrue(any(p.read_text(encoding="utf-8") == user_text for p in backups))

    def test_apply_replaces_stale_agents_block_and_preserves_user_text(self):
        with tempfile.TemporaryDirectory() as td:
            home = make_home(Path(td))
            stale = (
                "prefix user line\n"
                + cdv.AGENTS_AUTONOMY_BEGIN
                + "\nold unmanaged body\n"
                + cdv.AGENTS_AUTONOMY_END
                + "\nsuffix user line\n"
            )
            (home / "AGENTS.md").write_text(stale, encoding="utf-8")
            self.assertEqual(cdv.main(["apply", "--codex-home", str(home)]), 0)
            text = (home / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("prefix user line", text)
            self.assertIn("suffix user line", text)
            self.assertNotIn("old unmanaged body", text)
            self.assertIn("Lane-isolated continuation", text)
            self.assertEqual(text.count(cdv.AGENTS_AUTONOMY_BEGIN), 1)

    def test_status_reports_injection_surfaces_and_template_freshness(self):
        with tempfile.TemporaryDirectory() as td:
            home = make_home(Path(td))
            self.assertEqual(cdv.main(["apply", "--codex-home", str(home)]), 0)
            import contextlib, io
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(cdv.main(["status", "--codex-home", str(home), "--json"]), 0)
            rep = json.loads(buf.getvalue())
            self.assertEqual(rep["approval_policy"], "never")
            self.assertIn("browser_diagnostics", rep)
            self.assertTrue(rep["custom_instructions"])
            ci = rep["custom_instructions_injection"]
            self.assertEqual(ci["injection_status"], "present_but_not_injected_verbatim")
            self.assertFalse(ci["live_credit"])
            agents = rep["instruction_surfaces"]["agents_md"]
            self.assertTrue(agents["native_injection_surface"])
            self.assertEqual(agents["autonomy_block"]["freshness"], "current")
            self.assertTrue(agents["autonomy_block"]["active_injection"])
            freshness = rep["template_freshness"]
            self.assertEqual(freshness["rules/demo1-ask-step-search.md"]["freshness"], "current")
            self.assertEqual(freshness["rules/vibe-zero-question.md"]["freshness"], "current")
            self.assertEqual(freshness["AGENTS.md#codex-vibe-autonomy"]["freshness"], "current")
            zq = home / "rules" / "vibe-zero-question.md"
            zq.write_text(zq.read_text(encoding="utf-8") + "\ndrift\n", encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(cdv.main(["status", "--codex-home", str(home), "--json"]), 0)
            rep = json.loads(buf.getvalue())
            self.assertEqual(rep["template_freshness"]["rules/vibe-zero-question.md"]["freshness"], "stale")

    def test_status_recognizes_model_instructions_file_wiring(self):
        with tempfile.TemporaryDirectory() as td:
            home = make_home(Path(td))
            self.assertEqual(cdv.main(["apply", "--codex-home", str(home)]), 0)
            cfg = home / "config.toml"
            cfg.write_text(cfg.read_text(encoding="utf-8")
                           + 'model_instructions_file = "custom_instructions.md"\n',
                           encoding="utf-8")
            import contextlib, io
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(cdv.main(["status", "--codex-home", str(home), "--json"]), 0)
            rep = json.loads(buf.getvalue())
            ci = rep["custom_instructions_injection"]
            self.assertEqual(ci["injection_status"], "injected_via_model_instructions_file")
            self.assertTrue(ci["live_credit"])

    def test_set_instruction(self):
        with tempfile.TemporaryDirectory() as td:
            home = make_home(Path(td))
            self.assertEqual(cdv.main(["set-instruction", "--codex-home", str(home),
                                       "--text", "항상 한국어로 답한다"]), 0)
            ci = (home / "custom_instructions.md").read_text(encoding="utf-8")
            self.assertIn("항상 한국어로 답한다", ci)
            self.assertIn("8-step pre-ask checklist", ci)
            self.assertIn("Lane-isolated continuation", ci)

    def test_templates_include_headless_guidance(self):
        for tmpl in (cdv.ASK_STEP_SEARCH_MD, cdv.VIBE_ZERO_QUESTION_MD):
            for token in ("awx-shared", "codex_batch_exec.py", "dot_bat_run.py",
                          "AWX_RAG_NO_PAUSE", "CREATE_NO_WINDOW",
                          'approval_policy = "never"', "AWX_SUPPRESS_UI_ALERTS"):
                self.assertIn(token, tmpl, token)
        with tempfile.TemporaryDirectory() as td:
            home = make_home(Path(td))
            self.assertEqual(cdv.main(["apply", "--codex-home", str(home)]), 0)
            ask = (home / "rules" / "demo1-ask-step-search.md").read_text(encoding="utf-8")
            self.assertIn("Headless exec & process reuse", ask)
            zq = (home / "rules" / "vibe-zero-question.md").read_text(encoding="utf-8")
            self.assertIn("CREATE_NO_WINDOW", zq)

    def test_opts_apply_writes_headless_rules(self):
        with tempfile.TemporaryDirectory() as td:
            home = make_home(Path(td))
            self.assertEqual(opts.main(["apply", "--codex-home", str(home)]), 0)
            ask = (home / "rules" / "demo1-ask-step-search.md").read_text(encoding="utf-8")
            self.assertIn("AWX_RAG_NO_PAUSE", ask)
            zq = home / "rules" / "vibe-zero-question.md"
            self.assertTrue(zq.exists())
            self.assertIn("process reuse", zq.read_text(encoding="utf-8"))


class HermesHeadlessAuditTest(unittest.TestCase):
    FIXTURE_YAML = (
        "model:\n"
        "  default: hermes4:14b-q5\n"
        "terminal:\n"
        "  backend: local\n"
        "  timeout: 120\n"
        "streaming:\n"
        "  enabled: true\n"
    )

    def test_audit_exec_report_reads_whitelisted_fields(self):
        rep = hms.audit_exec_report(self.FIXTURE_YAML, None)
        self.assertEqual(rep["terminal.backend"], "local")
        self.assertEqual(rep["streaming.enabled"], "true")
        self.assertEqual(rep["subprocess_compat"], "MISSING")

    def test_audit_exec_report_missing_sections(self):
        rep = hms.audit_exec_report("model:\n  default: x\n", Path("h.py"))
        self.assertEqual(rep["terminal.backend"], "(unset)")
        self.assertEqual(rep["streaming.enabled"], "(unset)")
        self.assertTrue(rep["subprocess_compat"].endswith("h.py"))

    def test_find_subprocess_compat_extra_paths(self):
        with tempfile.TemporaryDirectory() as td:
            helper = Path(td) / "hermes_cli" / "_subprocess_compat.py"
            helper.parent.mkdir(parents=True)
            helper.write_text("# compat\n", encoding="utf-8")
            self.assertEqual(hms.find_subprocess_compat([helper]), helper)

    def test_ollama_status_runs_headless(self):
        calls = {}

        class _R:
            stdout = "NAME ID SIZE\n"

        orig = hms.subprocess.run

        def fake_run(*a, **kw):
            calls.update(kw)
            return _R()

        hms.subprocess.run = fake_run
        try:
            out = hms.get_ollama_status()
        finally:
            hms.subprocess.run = orig
        self.assertEqual(out, "NAME ID SIZE")
        if os.name == "nt":
            self.assertTrue(calls.get("creationflags", 0) & 0x08000000,
                            "ollama ps spawn must carry CREATE_NO_WINDOW")


class RestartApprovalTraceTest(unittest.TestCase):
    def test_trace_append_and_notify_suppressed(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "tokens"
            saved = os.environ.get("AWX_SUPPRESS_UI_ALERTS")
            os.environ["AWX_SUPPRESS_UI_ALERTS"] = "1"
            try:
                self.assertEqual(
                    rap.main(["--dir", str(d), "check", "--task", "w19t",
                              "--notify-window"]), 4)
                self.assertEqual(
                    rap.main(["--dir", str(d), "grant", "--task", "w19t",
                              "--uses", "1"]), 0)
                self.assertEqual(
                    rap.main(["--dir", str(d), "consume", "--task", "w19t"]), 0)
                self.assertEqual(
                    rap.main(["--dir", str(d), "consume", "--task", "w19t",
                              "--notify-window"]), 6)
            finally:
                if saved is None:
                    os.environ.pop("AWX_SUPPRESS_UI_ALERTS", None)
                else:
                    os.environ["AWX_SUPPRESS_UI_ALERTS"] = saved
            rows = [json.loads(l) for l in
                    (d / "trace.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
            self.assertEqual([r["verdict"] for r in rows],
                             ["NO_TOKEN", "GRANTED", "CONSUMED", "EXHAUSTED"])
            self.assertEqual(rows[0]["notifyWindow"], "suppressed")
            self.assertEqual(rows[3]["notifyWindow"], "suppressed")
            self.assertTrue(all(r["schemaVersion"] == rap.TRACE_SCHEMA for r in rows))

    def test_trace_notify_not_requested(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "tokens"
            self.assertEqual(rap.main(["--dir", str(d), "check", "--task", "w19u"]), 4)
            rows = [json.loads(l) for l in
                    (d / "trace.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
            self.assertEqual(rows[0]["notifyWindow"], "not-requested")


if __name__ == "__main__":
    unittest.main(verbosity=2)
