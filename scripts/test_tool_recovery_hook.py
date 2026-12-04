"""Subprocess contract tests for .codex/hooks/tool_recovery.py.

Feeds stdin hook JSON payloads and asserts exit 0 (never blocking) plus the
hookSpecificOutput envelope shape. Run:
    python -B -m unittest scripts/test_tool_recovery_hook.py
"""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / ".codex" / "hooks" / "tool_recovery.py"


def run_hook(payload=None, raw=None):
    data = raw if raw is not None else json.dumps(payload or {})
    proc = subprocess.run(
        [sys.executable, "-B", str(HOOK)],
        input=data, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=10)
    return proc


def post(command, response, **overrides):
    return {"hook_event_name": "PostToolUse", "tool_name": "Bash",
            "tool_input": {"command": command}, "tool_use_id": "t1",
            "tool_response": response, **overrides}


def context_of(proc):
    proc.check_returncode()
    payload = json.loads(proc.stdout.strip())
    assert set(payload) == {"hookSpecificOutput"}, payload
    inner = payload["hookSpecificOutput"]
    assert set(inner) == {"hookEventName", "additionalContext"}, inner
    return inner["hookEventName"], inner["additionalContext"]


class SessionStartContract(unittest.TestCase):
    def test_empty_stdin_emits_legacy_session_context(self):
        name, ctx = context_of(run_hook(raw=""))
        self.assertEqual("SessionStart", name)
        self.assertIn("acceptance check", ctx)
        self.assertLessEqual(len(ctx.splitlines()), 3)

    def test_session_start_event_emits_context(self):
        name, _ = context_of(run_hook(
            {"hook_event_name": "SessionStart", "source": "compact"}))
        self.assertEqual("SessionStart", name)

    def test_malformed_and_other_events_print_nothing(self):
        for raw in ("not-json{", "[]", json.dumps(
                {"hook_event_name": "PreToolUse"})):
            proc = run_hook(raw=raw)
            self.assertEqual(0, proc.returncode, raw)
            self.assertEqual("", proc.stdout.strip(), raw)


class PostToolUseHints(unittest.TestCase):
    def hint(self, command, response, **overrides):
        proc = run_hook(post(command, response, **overrides))
        name, ctx = context_of(proc)
        self.assertEqual("PostToolUse", name)
        self.assertLessEqual(len(ctx.splitlines()), 3)
        return ctx

    def silent(self, command, response, **overrides):
        proc = run_hook(post(command, response, **overrides))
        self.assertEqual(0, proc.returncode)
        self.assertEqual("", proc.stdout.strip())

    def test_rg_os_error_5_suggests_exclusion_globs(self):
        ctx = self.hint(
            "rg -n pattern .",
            {"exit_code": 2, "stderr":
             "rg: .\\data\\queue: Access is denied. (os error 5)\n"
             "rg: .\\.awx-backups\\x: Access is denied. (os error 5)"})
        self.assertIn("--glob '!data/**'", ctx)
        self.assertIn("--glob '!.awx-backups/**'", ctx)

    def test_rg_main_path_suggests_main_java(self):
        ctx = self.hint(
            "rg -n class main/com/example/Foo.java",
            {"exit_code": 2, "stderr":
             "rg: main/com/example/Foo.java: No such file or directory "
             "(os error 2)"})
        self.assertIn("main/java", ctx)

    def test_build_gradle_suggests_kotlin_dsl(self):
        ctx = self.hint(
            "rg -n plugins build.gradle",
            {"exit_code": 2, "stderr":
             "rg: build.gradle: No such file or directory (os error 2)"})
        self.assertIn("build.gradle.kts", ctx)

    def test_rulecheck_mode_mix_suggests_files_form(self):
        ctx = self.hint(
            "python -B scripts/rulecheck/run.py --worktree --files a.py",
            {"exit_code": 2, "stderr":
             "run.py: error: argument --files: not allowed with argument "
             "--worktree"})
        self.assertIn("mutually exclusive", ctx)
        self.assertIn("--files <changed files>", ctx)

    def test_truncated_output_suggests_narrowing(self):
        ctx = self.hint(
            "rg -n token scripts",
            {"exit_code": 0, "output": "x\n[truncated output]"})
        self.assertIn("truncated", ctx.lower())
        self.assertIn("--max-count", ctx)

    def test_success_receipt_prints_nothing(self):
        self.silent("rg -n pattern .",
                    {"exit_code": 0, "output":
                     "rg: .\\data\\x: Access is denied. (os error 5)"})
        self.silent("rg -n pattern scripts",
                    {"exit_code": 0, "output": "scripts/a.py:1:pattern"})

    def test_unknown_status_prefixes_conditional_advice(self):
        ctx = self.hint(
            "rg -n pattern .",
            "rg: .\\.awx-backups\\x: Access is denied. (os error 5)")
        self.assertIn("Only if the original tool receipt confirms failure", ctx)
        self.assertIn("!.awx-backups/**", ctx)

    def test_clean_failure_without_signature_prints_nothing(self):
        self.silent("rg -n pattern scripts",
                    {"exit_code": 1, "output": ""})
        self.silent("python app.py",
                    {"exit_code": 2, "stderr": "some other error"})


class PostToolUseRegistration(unittest.TestCase):
    def test_codex_posttooluse_wires_recovery_once_with_unique_status(self):
        cfg = json.loads((ROOT / ".codex" / "hooks.json").read_text(
            encoding="utf-8-sig"))
        groups = [group for group in cfg["hooks"].get("PostToolUse", [])
                  if group.get("matcher") == "^Bash$"]
        self.assertEqual(1, len(groups))
        hooks = groups[0].get("hooks") or []
        self.assertTrue(any("agent_work_guard.py" in str(hook.get("commandWindows", ""))
                            for hook in hooks))
        recovery = [hook for hook in hooks
                    if "tool_recovery.py" in str(hook.get("commandWindows", ""))]
        self.assertEqual(1, len(recovery))
        hook = recovery[0]
        self.assertEqual("python3 -B .codex/hooks/tool_recovery.py",
                         hook.get("command"))
        command_windows = str(hook.get("commandWindows", ""))
        self.assertTrue(command_windows.startswith("python -B "))
        self.assertTrue(command_windows.endswith(".codex\\hooks\\tool_recovery.py"))
        self.assertEqual(5, hook.get("timeout"))
        self.assertGreaterEqual(hook.get("additionalContextLimit", 0), 256)
        statuses = []
        for groups_for_event in cfg["hooks"].values():
            for group in groups_for_event:
                for wired in group.get("hooks") or []:
                    if wired.get("statusMessage"):
                        statuses.append(wired["statusMessage"])
        self.assertEqual(1, statuses.count(hook.get("statusMessage")))


if __name__ == "__main__":
    unittest.main()
