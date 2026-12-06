#!/usr/bin/env python3
"""Hook stdout/stderr/exit contract tests (DEMO1-HOOKS-HYGIENE-20260928-R1).

Runs each wired hook entrypoint from .codex/hooks.json and .devin/hooks.v1.json
with synthetic stdin events, then asserts the host-visible contract:

- exit code is 0 unless the hook is making a real policy deny (exit 2)
- stdout is empty or exactly one JSON object whose fields are supported by the
  target host (Codex strict-parses PreToolUse output; decision:"allow" /
  "approve" marks the run failed even on exit 0)
- stderr/trace stays out of stdout; no BOM, traceback, or second JSON object
- $-interpolating -Command payloads are forbidden in commandWindows (the outer
  shell eats the variables and the hook executes mangled text)

Run: python -B scripts/test_hooks_contract.py   (Windows host shell: powershell)
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PWSH = os.environ.get("HOOK_PWSH") or "powershell"
TIMEOUT = 60

CODEX_PRE_ALLOWED = {"decision", "reason", "hookSpecificOutput",
                     "systemMessage", "continue", "suppressOutput"}
CODEX_PRE_VALUES = {"block"}
DEVIN_PRE_VALUES = {"approve", "block"}


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def iter_hooks(cfg):
    for event, groups in (cfg.get("hooks") or cfg or {}).items():
        for gi, group in enumerate(groups or []):
            for hi, hook in enumerate(group.get("hooks") or []):
                yield event, gi, hi, hook


def command_for(hook):
    return hook.get("commandWindows") or hook.get("command")


def run_hook(command, stdin_text, timeout=TIMEOUT):
    proc = subprocess.run(
        ["cmd", "/c", command], input=stdin_text.encode("utf-8"),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        cwd=str(ROOT), timeout=timeout)
    return proc.returncode, proc.stdout, proc.stderr


def parse_stdout(out: bytes):
    """Return (kind, payload): kind in empty|object|invalid."""
    if not out or not out.strip():
        return "empty", None
    if out.startswith(b"\xef\xbb\xbf"):
        return "invalid", "bom-prefix"
    try:
        text = out.decode("utf-8")
    except UnicodeDecodeError:
        return "invalid", "not-utf8"
    try:
        payload = json.loads(text)
    except ValueError:
        return "invalid", "not-json"
    if not isinstance(payload, dict):
        return "invalid", "not-object"
    stripped = text.strip()
    if not (stripped.startswith("{") and stripped.endswith("}")):
        return "invalid", "extra-text"
    return "object", payload


class WorkGuardWrapperFixtures(unittest.TestCase):
    """Process branches of the wrapper, isolated from project policy."""
    def fixture(self):
        import tempfile
        temp = tempfile.TemporaryDirectory(prefix='guard wrapper spaces ')
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / 'scripts').mkdir()
        return root

    def run_wrapper(self, root, source, *, spawn_failure=False, stdin=b'{}'):
        import shutil, time
        wrapper = ROOT / 'scripts/agent_work_guard.ps1'
        powershell = shutil.which(PWSH)
        self.assertIsNotNone(powershell, 'required PowerShell fixture runtime unavailable')
        (root / 'scripts/agent_work_guard.py').write_text(source, encoding='utf-8')
        env = {**os.environ, 'DEVIN_PROJECT_DIR': str(root), 'AWX_WORK_GUARD_QUIET': '0'}
        env.pop('PSModulePath', None)
        if spawn_failure:
            env['PATH'] = str(root)
        started = time.perf_counter()
        proc = subprocess.run([powershell, '-NoProfile', '-NonInteractive', '-ExecutionPolicy',
            'Bypass', '-File', str(wrapper)], input=stdin, capture_output=True, env=env,
            cwd=str(root), timeout=20)
        rows=[]
        trace=root / 'var/agent-work-guard/hook-trace.jsonl'
        if trace.exists():
            rows=[json.loads(line) for line in trace.read_text(encoding='utf-8-sig').splitlines()]
        return proc, rows, time.perf_counter()-started

    def test_large_valid_event_reaches_real_guard(self):
        root = self.fixture()
        (root / 'scripts/awx_paths.py').write_bytes((ROOT / 'scripts/awx_paths.py').read_bytes())
        source = (ROOT / 'scripts/agent_work_guard.py').read_text(encoding='utf-8')
        event = {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_use_id": "large-fixture",
                 "tool_input": {"command": "python -V"}, "tool_response": {"output": "x" * 66000}}
        for encoding in ("utf-8", "utf-8-sig"):
            with self.subTest(encoding=encoding):
                encoded = json.dumps(event).encode(encoding)
                proc, rows, _ = self.run_wrapper(root, source, stdin=encoded)
                self.assertEqual(0, proc.returncode)
                self.assertEqual(b'', proc.stderr)
                self.assertTrue(any(r.get('toolUseId') == 'large-fixture' and
                                    r.get('declaredCommandFamily') == 'python' for r in rows))

    def test_wrapper_drains_both_pipes_before_child_exit(self):
        source = ("import sys\nsys.stdin.read()\n"
                  "sys.stderr.write('x' * 70000)\nsys.stdout.write('y' * 70000)\n")
        proc, rows, _ = self.run_wrapper(self.fixture(), source)
        self.assertEqual(0, proc.returncode)
        self.assertEqual(b'x' * 70000, proc.stderr)
        self.assertEqual(b'y' * 70000, proc.stdout)
        self.assertEqual(['enter', 'exit'], [r['phase'] for r in rows])

    def test_wrapper_rejects_over_limit_with_a_trace_without_starting_child(self):
        root = self.fixture()
        source = "raise AssertionError('child must not run')"
        proc, rows, _ = self.run_wrapper(root, source, stdin=b'x' * (1024 * 1024 + 1))
        self.assertEqual(0, proc.returncode)
        self.assertEqual(b'work-guard: hook-input-oversize', proc.stderr)
        self.assertEqual(['enter', 'oversize'], [r['phase'] for r in rows])

    def test_wrapper_forwards_exit_stdout_stderr_without_trace_leak(self):
        for code in (0, 1, 2):
            with self.subTest(code=code):
                root=self.fixture()
                payload=b'{"decision":"block","reason":"synthetic"}' if code==2 else b''
                source="import sys\nsys.stdin.read()\nsys.stdout.write("+repr(payload.decode())+")\nsys.stderr.write('synthetic-diagnostic')\nsys.exit("+str(code)+")\n"
                proc,rows,_=self.run_wrapper(root,source)
                self.assertEqual(code,proc.returncode)
                self.assertEqual(payload,proc.stdout)
                self.assertEqual(b'synthetic-diagnostic',proc.stderr)
                self.assertEqual(['enter','exit'],[r['phase'] for r in rows])
                self.assertEqual(code,rows[-1]['exit'])
                self.assertTrue(all(set(r)<={'at','phase','wrapper','exit','elapsedMs'} for r in rows))

    def test_spawn_failure_preserves_fail_open_exit_and_trace(self):
        proc,rows,_=self.run_wrapper(self.fixture(),'raise AssertionError("must not run")',spawn_failure=True)
        self.assertEqual(1,proc.returncode)
        self.assertEqual(b'',proc.stdout)
        self.assertIn(b'work-guard-error:',proc.stderr)
        self.assertEqual(['enter','exit'],[r['phase'] for r in rows])
        self.assertEqual(1,rows[-1]['exit'])

    def test_trace_io_failure_does_not_change_policy_result(self):
        root=self.fixture();(root/'var').mkdir();(root/'var/agent-work-guard').write_bytes(b'blocked trace directory')
        proc,rows,_=self.run_wrapper(root,'import sys\nsys.exit(2)\n')
        self.assertEqual(2,proc.returncode)
        self.assertEqual(b'',proc.stdout)
        self.assertEqual([],rows)

    def test_timeout_kills_only_fixture_child_and_reports_elapsed_boundary(self):
        import ctypes
        self.assertEqual('nt', os.name, 'fixture requires the project Windows host')
        root=self.fixture()
        source="import os,time\nfrom pathlib import Path\nPath(__file__).with_suffix('.pid').write_text(str(os.getpid()))\ntime.sleep(30)\n"
        proc,rows,elapsed=self.run_wrapper(root,source)
        self.assertEqual(1,proc.returncode)
        self.assertEqual(b'',proc.stdout)
        self.assertIn(b'work-guard-timeout:',proc.stderr)
        self.assertEqual(['enter','timeout'],[r['phase'] for r in rows])
        self.assertGreaterEqual(rows[-1]['elapsedMs'],12000)
        self.assertLessEqual(rows[-1]['elapsedMs'],elapsed*1000)
        pid=int((root/'scripts/agent_work_guard.pid').read_text())
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.OpenProcess.restype=ctypes.c_void_p
        kernel.GetExitCodeProcess.argtypes=[ctypes.c_void_p,ctypes.POINTER(ctypes.c_ulong)]
        kernel.CloseHandle.argtypes=[ctypes.c_void_p]
        handle=kernel.OpenProcess(0x1000,False,pid)
        if handle:
            try:
                code=ctypes.c_ulong()
                self.assertTrue(kernel.GetExitCodeProcess(handle,ctypes.byref(code)))
                self.assertNotEqual(259,code.value,'fixture child remained alive after timeout')
            finally: kernel.CloseHandle(handle)


class CommandShape(unittest.TestCase):
    def test_no_dollar_interpolation_in_command_windows(self):
        # powershell -Command strings are re-interpolated by the host's outer
        # command layer; any $var is eaten before the hook sees it.
        for cfg_path in (ROOT / ".codex" / "hooks.json",
                         ROOT / ".devin" / "hooks.v1.json"):
            cfg = load(cfg_path)
            for event, gi, hi, hook in iter_hooks(cfg):
                cmd = command_for(hook) or ""
                if "-Command" in cmd or "-c " in cmd.split("powershell")[-1]:
                    self.assertNotIn("$", cmd,
                                     "%s %s[%s][%s] interpolates away $vars"
                                     % (cfg_path.name, event, gi, hi))

    def test_codex_powershell_commands_hide_console(self):
        # w12: every remaining Windows powershell spawn in .codex/hooks.json
        # must hide its console and skip interactive/profile work so no window
        # flashes on each prompt or edit.
        cfg = load(ROOT / ".codex" / "hooks.json")
        required = ("-windowstyle hidden", "-nologo", "-noprofile",
                    "-noninteractive")
        for event, gi, hi, hook in iter_hooks(cfg):
            for field in ("command", "commandWindows"):
                cmd = hook.get(field) or ""
                if "powershell" not in cmd.lower():
                    continue
                lowered = cmd.lower()
                for flag in required:
                    self.assertIn(flag, lowered,
                                  "%s %s[%s][%s] %s lacks %s"
                                  % (cfg.get("description", "hooks.json"),
                                     event, gi, hi, field, flag))


class CodexContract(unittest.TestCase):
    """Each Codex-wired hook gets exit+stdout checked against the strict schema."""

    def setUp(self):
        self.cfg = load(ROOT / ".codex" / "hooks.json")
        self.by_msg = {}
        for event, gi, hi, hook in iter_hooks(self.cfg):
            self.by_msg[hook.get("statusMessage") or "%s:%s:%s"
                        % (event, gi, hi)] = (event, command_for(hook))

    def hook_run(self, msg, event):
        self.assertIn(msg, self.by_msg)
        return run_hook(self.by_msg[msg][1], json.dumps(event))

    def test_pre_allow_empty_stdout(self):
        event = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                 "tool_input": {"command": "Get-Content AGENTS.md"},
                 "tool_use_id": "ct-a", "session_id": "ct"}
        code, out, err = self.hook_run("Checking path/retry work guard", event)
        self.assertEqual(0, code)
        kind, payload = parse_stdout(out)
        self.assertEqual("empty", kind,
                         "codex allow must not print JSON: %r" % out[:200])

    def test_pre_block_documented_shape(self):
        event = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                 "tool_input": {"command": "Get-Content main/java/"
                                           "DefinitelyMissingZz.java"},
                 "tool_use_id": "ct-b", "session_id": "ct"}
        code, out, err = self.hook_run("Checking path/retry work guard", event)
        if code == 2:
            kind, payload = parse_stdout(out)
            self.assertEqual("object", kind)
            if "decision" in payload:
                self.assertIn(payload["decision"], CODEX_PRE_VALUES)
            if "hookSpecificOutput" in payload:
                self.assertEqual("deny", payload["hookSpecificOutput"]
                                 .get("permissionDecision"))
            self.assertTrue(err.strip(), "block should name a reason")
        else:
            # Path check may pass when the verifier root differs; then the
            # stdout must still be contract-clean (empty on allow).
            self.assertEqual(0, code)
            kind, _ = parse_stdout(out)
            self.assertEqual("empty", kind)

    def test_post_tool_use_silent(self):
        event = {"hook_event_name": "PostToolUse", "tool_name": "Bash",
                 "tool_input": {"command": "Get-Content AGENTS.md"},
                 "tool_response": {"success": True, "output": "ok"},
                 "tool_use_id": "ct-c", "session_id": "ct"}
        code, out, err = self.hook_run("Recording path/retry work guard", event)
        self.assertEqual(0, code)
        kind, _ = parse_stdout(out)
        self.assertEqual("empty", kind)

    def test_post_tool_use_registers_tool_recovery_next_to_work_guard(self):
        groups = [group for group in self.cfg["hooks"].get("PostToolUse", [])
                  if group.get("matcher") == "^Bash$"]
        self.assertEqual(1, len(groups))
        hooks = groups[0].get("hooks") or []
        self.assertTrue(any("agent_work_guard.py" in str(hook.get("commandWindows", ""))
                            for hook in hooks))
        recovery = [hook for hook in hooks
                    if "tool_recovery.py" in str(hook.get("commandWindows", ""))]
        self.assertEqual(1, len(recovery))
        hook = recovery[0]
        self.assertEqual("command", hook.get("type"))
        self.assertEqual("python3 -B .codex/hooks/tool_recovery.py", hook.get("command"))
        self.assertEqual(
            "python -B C:\\AbandonWare\\demo-1\\demo-1\\src\\.codex\\hooks\\tool_recovery.py",
            hook.get("commandWindows"))
        self.assertEqual(5, hook.get("timeout"))
        self.assertEqual("Suggesting tool recovery after shell friction",
                         hook.get("statusMessage"))
        self.assertGreaterEqual(hook.get("additionalContextLimit", 0), 256)
        messages = [wired.get("statusMessage") for _, _, _, wired in iter_hooks(self.cfg)
                    if wired.get("statusMessage")]
        self.assertEqual(len(messages), len(set(messages)))

    def test_post_tool_use_tool_recovery_hint_contract(self):
        event = {"hook_event_name": "PostToolUse", "tool_name": "Bash",
                 "tool_input": {"command": "rg -n pattern ."},
                 "tool_response": {"exit_code": 2, "stderr":
                                   "rg: .\\data\\queue: Access is denied. (os error 5)"},
                 "tool_use_id": "ct-recovery", "session_id": "ct"}
        code, out, err = self.hook_run(
            "Suggesting tool recovery after shell friction", event)
        self.assertEqual((0, b""), (code, err))
        kind, payload = parse_stdout(out)
        self.assertEqual("object", kind)
        self.assertEqual({"hookSpecificOutput"}, set(payload))
        context = payload["hookSpecificOutput"]
        self.assertEqual("PostToolUse", context["hookEventName"])
        self.assertIn("--glob '!data/**'", context["additionalContext"])

    def test_failed_search_offers_advice_without_replacing_output(self):
        event = {"hook_event_name": "PostToolUse", "tool_name": "Bash",
                 "tool_input": {"command": "rg --files scripts"},
                 "tool_response": {"exit_code": 127,
                                   "stderr": "bash: line 1: rg: command not found"}}
        code, out, err = self.hook_run("Recording path/retry work guard", event)
        self.assertEqual((0, b""), (code, err))
        kind, payload = parse_stdout(out)
        self.assertEqual("object", kind)
        self.assertEqual({"hookSpecificOutput"}, set(payload))
        context = payload["hookSpecificOutput"]
        self.assertEqual("PostToolUse", context["hookEventName"])
        self.assertIn("Get-ChildItem", context["additionalContext"])

    def test_compaction_recalls_tool_recipe(self):
        event = {"hook_event_name": "SessionStart", "source": "compact"}
        group, = [group for group in self.cfg["hooks"]["SessionStart"] if any(
            hook.get("statusMessage") == "Recalling tool recovery options" for hook in group["hooks"]
        )]
        self.assertEqual("^compact$", group["matcher"])
        code, out, err = self.hook_run("Recalling tool recovery options", event)
        self.assertEqual((0, b""), (code, err))
        kind, payload = parse_stdout(out)
        self.assertEqual("object", kind)
        self.assertEqual({"hookSpecificOutput"}, set(payload))
        context = payload["hookSpecificOutput"]
        self.assertEqual("SessionStart", context["hookEventName"])
        self.assertIn("scripts/dot_tool_pick.py --recipe", context["additionalContext"])
        self.assertIn("verify the original requirement", context["additionalContext"])

    def test_checkpoint_resume_hook_does_not_inject_unbound_context(self):
        group, = [group for group in self.cfg["hooks"]["SessionStart"] if any(
            hook.get("statusMessage") == "Recovering the active task checkpoint" for hook in group["hooks"]
        )]
        self.assertEqual("^(resume|compact)$", group["matcher"])
        event = {"hook_event_name": "SessionStart", "source": "resume",
                 "session_id": "unbound-test-session", "cwd": str(ROOT)}
        code, out, err = self.hook_run("Recovering the active task checkpoint", event)
        self.assertEqual((0, b""), (code, err))
        self.assertEqual(("object", {}), parse_stdout(out))

    def test_session_start_cockpit_hook_covers_startup_resume_compact(self):
        group, = [group for group in self.cfg["hooks"]["SessionStart"] if any(
            hook.get("statusMessage") == "Injecting fixed core and session cockpit" for hook in group["hooks"]
        )]
        self.assertEqual("^(startup|resume|compact)$", group["matcher"])
        event = {"hook_event_name": "SessionStart", "source": "startup",
                 "session_id": "ct-startup", "cwd": str(ROOT)}
        code, out, err = self.hook_run("Injecting fixed core and session cockpit", event)
        self.assertEqual((0, b""), (code, err))
        kind, payload = parse_stdout(out)
        self.assertEqual("object", kind)
        self.assertEqual({"hookSpecificOutput"}, set(payload))
        ctx = payload["hookSpecificOutput"]
        self.assertEqual("SessionStart", ctx["hookEventName"])
        self.assertIn("AWX fixed-core v1", json.dumps(ctx, ensure_ascii=False) if isinstance(ctx.get("additionalContext"), dict) else ctx["additionalContext"])
        self.assertLessEqual(len(ctx["additionalContext"].encode("utf-8")), 1200)

    def test_pre_edit_guard_matches_apply_patch_and_pascalcase_tools(self):
        import re
        group, = [group for group in self.cfg["hooks"]["PreToolUse"] if any(
            hook.get("statusMessage") == "Checking source-edit lease conflicts" for hook in group["hooks"]
        )]
        pat = re.compile(group["matcher"])
        for tool in ("apply_patch", "Edit", "Write", "edit", "write", "notebook_edit", "NotebookEdit", "MultiEdit"):
            self.assertRegex(tool, pat)

    def test_malformed_stdin_soft_fails(self):
        code, out, err = run_hook(
            self.by_msg["Checking path/retry work guard"][1], "{not json")
        self.assertEqual(0, code)
        kind, _ = parse_stdout(out)
        self.assertEqual("empty", kind)
        self.assertNotIn(b"Traceback", err)

    def test_user_prompt_capabilities(self):
        event = {"hook_event_name": "UserPromptSubmit",
                 "prompt": "hello", "session_id": "ct"}
        code, out, err = self.hook_run(
            "Checking project resource capabilities", event)
        self.assertEqual(0, code)
        kind, payload = parse_stdout(out)
        if kind == "object":
            hso = payload.get("hookSpecificOutput", {})
            self.assertEqual("UserPromptSubmit", hso.get("hookEventName"))

    def test_user_prompt_source_triage(self):
        for prompt in ("hello world", "please edit main/java/Foo.java"):
            event = {"hook_event_name": "UserPromptSubmit",
                     "prompt": prompt, "session_id": "ct"}
            code, out, err = self.hook_run(
                "Checking source-edit preflight", event)
            self.assertEqual(0, code, "%r: exit=%s err=%r" % (prompt, code, err))
            kind, payload = parse_stdout(out)
            if kind == "object":
                self.assertEqual("UserPromptSubmit", payload.get(
                    "hookSpecificOutput", {}).get("hookEventName"))

    def test_pre_edit_guard_clean_allow(self):
        event = {"hook_event_name": "PreToolUse", "tool_name": "write",
                 "tool_input": {"file_path": "docs/hooks-contract-test.md"},
                 "tool_use_id": "ct-d", "session_id": "ct"}
        code, out, err = self.hook_run(
            "Checking source-edit lease conflicts", event)
        self.assertIn(code, (0, 2))
        kind, payload = parse_stdout(out)
        if kind == "object":
            bad = set(payload) - CODEX_PRE_ALLOWED
            self.assertFalse(bad, "unsupported keys: %s" % bad)
            if "decision" in payload:
                self.assertIn(payload["decision"], CODEX_PRE_VALUES)


class DevinContract(unittest.TestCase):
    """Devin host: decision approve|block; allow never emitted as 'allow'."""

    def setUp(self):
        self.cfg = load(ROOT / ".devin" / "hooks.v1.json")

    def _cmd(self, matcher_event, matcher):
        for event, gi, hi, hook in iter_hooks(self.cfg):
            if event != matcher_event:
                continue
            if group_matcher := (self.cfg[matcher_event][gi].get("matcher")):
                if matcher not in group_matcher:
                    continue
            return command_for(hook)
        return None

    def test_exec_pre_allow_approve(self):
        cmd = self._cmd("PreToolUse", "exec")
        self.assertTrue(cmd)
        event = {"hook_event_name": "PreToolUse", "tool_name": "exec",
                 "tool_input": {"command": "Get-Content AGENTS.md"},
                 "session_id": "dt", "prompt_id": "pt"}
        code, out, err = run_hook(cmd, json.dumps(event))
        self.assertEqual(0, code)
        kind, payload = parse_stdout(out)
        if kind == "object":
            self.assertIn(payload.get("decision"), DEVIN_PRE_VALUES)

    def test_exec_pre_block(self):
        cmd = self._cmd("PreToolUse", "exec")
        event = {"hook_event_name": "PreToolUse", "tool_name": "exec",
                 "tool_input": {"command": "Get-Content main/java/"
                                           "DefinitelyMissingZz.java"},
                 "session_id": "dt", "prompt_id": "pt"}
        code, out, err = run_hook(cmd, json.dumps(event))
        self.assertIn(code, (0, 2))
        if code == 2:
            kind, payload = parse_stdout(out)
            self.assertEqual("object", kind)
            self.assertEqual("block", payload.get("decision"))


if __name__ == "__main__":
    unittest.main()
