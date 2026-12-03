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

    def test_set_instruction(self):
        with tempfile.TemporaryDirectory() as td:
            home = make_home(Path(td))
            self.assertEqual(cdv.main(["set-instruction", "--codex-home", str(home),
                                       "--text", "항상 한국어로 답한다"]), 0)
            ci = (home / "custom_instructions.md").read_text(encoding="utf-8")
            self.assertIn("항상 한국어로 답한다", ci)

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
