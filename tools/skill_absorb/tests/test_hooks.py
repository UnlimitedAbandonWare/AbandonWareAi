# -*- coding: utf-8 -*-
import json, os, subprocess, sys, tempfile, unittest
from unittest import mock
HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(HERE)
H = os.path.join(KIT, "hooks")
sys.path.insert(0, H)
import _common as HC
import post_edit_lint as pel


def run(script, ev, env=None, cwd=None):
    e = dict(os.environ); e.update(env or {})
    r = subprocess.run([sys.executable, "-B", os.path.join(H, script)], input=json.dumps(ev).encode("utf-8"), capture_output=True, env=e, cwd=cwd, timeout=60)
    return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")


def bash(cmd, cwd=None):
    return {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": cwd or KIT, "session_id": "t"}


class ReadGuard(unittest.TestCase):
    # 신정책(2026-11-25 w12 diet, skill_read_guard.py docstring): 검색·150행 이하 조각 허용, 무제한 덤프·150행 초과만 차단.
    def test_unbounded_dump_denied(self):
        for c in ("Get-Content .agents/skills/x/SKILL.md", "cat SKILL.md", "type AGENTS.md",
                  "Get-Content -Raw -Encoding UTF8 .agents/skills/x/SKILL.md", "Get-Content PASTE_DEVIN_x.txt",
                  "python -c \"print(open('AGENTS.md').read())\""):
            rc, out, err = run("skill_read_guard.py", bash(c))
            self.assertEqual(rc, 2, c)
            self.assertIn("skill-read-guard", err)

    def test_oversized_slice_denied(self):
        for c in ("Get-Content .agents/skills/x/SKILL.md -TotalCount 200", "head -n 200 SKILL.md",
                  "Get-Content AGENTS.md | Select-Object -First 200"):
            rc, out, err = run("skill_read_guard.py", bash(c))
            self.assertEqual(rc, 2, c)
            self.assertIn("skill-read-guard", err)

    def test_bounded_slice_search_and_meta_pass(self):
        for c in ("Get-Content .agents/skills/x/SKILL.md -TotalCount 40", "head -n 150 SKILL.md", "head SKILL.md",
                  "rg foo AGENTS.md", "Select-String -Path SKILL.md -Pattern x", "wc -l SKILL.md",
                  "Get-Item AGENTS.md", "Test-Path SKILL.md", "cat docs\\agents-rules\\A.md | select -first 5",
                  "Get-Content PASTE_DEVIN_x.txt | Select-Object -First 3", "Get-Content SKILL.md | Select-Object -First 40"):
            self.assertEqual(run("skill_read_guard.py", bash(c))[0], 0, c)

    def test_python_bounded_inline_allowed(self):
        # 경계 명확한 python -c 인라인(행수 집계·150행 이하 조각)은 허용 (2026-11-27 w10)
        for c in ("python -c \"print(open('AGENTS.md').read().splitlines()[:120])\"",
                  "python -c \"print(open('SKILL.md').read().splitlines()[:150])\"",
                  "python -c \"print(open('SKILL.md').readlines()[:40])\"",
                  "python -c \"print(''.join(open('SKILL.md').readlines()[10:60]))\"",
                  "python -c \"print(sum(1 for _ in open('AGENTS.md')))\"",
                  "python -c \"print(len(open('SKILL.md').readlines()))\"",
                  "python -c \"print(len(open('AGENTS.md').read().splitlines()))\"",
                  "python -c \"import itertools; print(list(itertools.islice(open('SKILL.md'), 40)))\"",
                  "python -c \"from itertools import islice; print(list(islice(open('AGENTS.md'), 150)))\"",
                  "python -c \"print(open('docs/agents-rules/X.md').read().splitlines()[:60])\"",
                  "python -c \"f = open('SKILL.md'); print(f.readline())\""):
            self.assertEqual(run("skill_read_guard.py", bash(c))[0], 0, c)

    def test_python_dump_ambiguous_or_oversized_denied(self):
        for c in ("python -c \"print(open('AGENTS.md').read())\"",
                  "python -c \"print(open('AGENTS.md').read().splitlines()[:151])\"",
                  "python -c \"print(open('SKILL.md').readlines()[:200])\"",
                  "python -c \"print(open('SKILL.md').readlines())\"",
                  "python -c \"print(open('AGENTS.md').read().splitlines())\"",
                  "python -c \"from itertools import islice; print(list(islice(open('SKILL.md'), 151)))\"",
                  "python -c \"for line in open('SKILL.md'): print(line)\"",
                  "python -c \"print(open('AGENTS.md').read().splitlines()[50:250])\"",
                  "python -c \"print(open('SKILL.md').read().splitlines()[:10])\" && cat AGENTS.md",
                  "python -c \"print(open('AGENTS.md').read())\" && python -c \"print(open('SKILL.md').readlines()[:5])\"",
                  "python -B -c \"print(open('AGENTS.md').read())\"",
                  "python -c print(open('AGENTS.md').read())"):
            rc, out, err = run("skill_read_guard.py", bash(c))
            self.assertEqual(rc, 2, c)
            self.assertIn("skill-read-guard", err)

    def test_big_file_exempt_and_modes(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "SKILL.md"), "w").write("x" * 250000)
            self.assertEqual(run("skill_read_guard.py", bash("head -n 5 SKILL.md", d))[0], 0)
        self.assertEqual(run("skill_read_guard.py", bash("cat SKILL.md"), {"SA_READ_GUARD_DISABLE": "1"})[0], 0)
        rc, out, _ = run("skill_read_guard.py", bash("Get-Content -Raw SKILL.md"), {"SA_READ_GUARD_MODE": "warn"})
        self.assertEqual(rc, 0); self.assertIn("additionalContext", out)

    def test_garbage_input_failopen(self):
        r = subprocess.run([sys.executable, "-B", os.path.join(H, "skill_read_guard.py")], input=b"not json", capture_output=True)
        self.assertEqual(r.returncode, 0)


class StructGuard(unittest.TestCase):
    def test_secret_read_denied(self):
        for c in ("cat .env", "Get-Content C:\\x\\.codex\\auth.json", "type .secrets\\k.txt", "cp .env.local /tmp/x"):
            self.assertEqual(run("structured_file_guard.py", bash(c))[0], 2, c)
        for c in ("cat .env.example", "git check-ignore .env", "Test-Path .env", "echo envfile", "rg token src"):
            self.assertEqual(run("structured_file_guard.py", bash(c))[0], 0, c)

    def test_config_raw_edit_denied_builder_allowed(self):
        patch = "*** Begin Patch\n*** Update File: .codex/hooks.json\n@@\n-a\n+b\n*** End Patch"
        ev = {"tool_name": "apply_patch", "tool_input": {"command": patch}, "cwd": KIT}
        self.assertEqual(run("structured_file_guard.py", ev)[0], 2)
        self.assertEqual(run("structured_file_guard.py", {"tool_name": "Write", "tool_input": {"file_path": "C:\\a\\dispatch.config.json"}})[0], 2)
        self.assertEqual(run("structured_file_guard.py", bash("Set-Content dispatch.config.json '{}'"))[0], 2)
        self.assertEqual(run("structured_file_guard.py", bash("python -B safe_edit.py set-json dispatch.config.json maxConcurrent 40"))[0], 0)
        self.assertEqual(run("structured_file_guard.py", bash("Get-Content dispatch.config.json"))[0], 0)  # 읽기는 자유
        self.assertEqual(run("structured_file_guard.py", bash("cp dispatch.config.json dispatch.config.json.bak-x"))[0], 0)  # 백업 복사 허용

    def test_channel(self):
        self.assertEqual(run("structured_file_guard.py", bash("Add-Content GROK_DOT_CHANNEL.md 'x'"))[0], 2)
        self.assertEqual(run("structured_file_guard.py", bash("python chan.py append GROK_DOT_CHANNEL.md x"))[0], 0)

    def test_disable_and_warn(self):
        self.assertEqual(run("structured_file_guard.py", bash("cat .env"), {"SA_STRUCTURED_GUARD_DISABLE": "1"})[0], 0)
        rc, out, _ = run("structured_file_guard.py", bash("cat .env"), {"SA_STRUCTURED_GUARD_MODE": "warn"})
        self.assertEqual(rc, 0); self.assertIn("additionalContext", out)


class PostLint(unittest.TestCase):
    def test_json_error_blocks(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.json"); open(p, "w").write("{bad")
            patch = "*** Begin Patch\n*** Update File: a.json\n*** End Patch"
            rc, out, _ = run("post_edit_lint.py", {"tool_name": "apply_patch", "tool_input": {"command": patch}, "cwd": d})
            self.assertEqual(rc, 0)
            o = json.loads(out); self.assertEqual(o["decision"], "block"); self.assertIn("a.json", o["reason"])

    def test_good_files_silent_and_py_toml(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "a.json"), "w").write('{"a":1}')
            open(os.path.join(d, "b.toml"), "w").write('a = 1\n')
            open(os.path.join(d, "c.py"), "w").write('x = (1\n')
            ev = lambda f: {"tool_name": "Write", "tool_input": {"file_path": os.path.join(d, f)}, "cwd": d}
            self.assertEqual(run("post_edit_lint.py", ev("a.json"))[1], "")
            self.assertEqual(run("post_edit_lint.py", ev("b.toml"))[1], "")
            self.assertIn("block", run("post_edit_lint.py", ev("c.py"))[1])

    def test_bash_recent_write(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "z.json"), "w").write("{")
            rc, out, _ = run("post_edit_lint.py", bash("Set-Content z.json '{'", d))
            self.assertIn("z.json", out)

    def test_java_balance_warn(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "A.java"), "w").write("class A { void f() { }")
            rc, out, _ = run("post_edit_lint.py", {"tool_name": "Write", "tool_input": {"file_path": os.path.join(d, "A.java")}, "cwd": d})
            o = json.loads(out); self.assertNotIn("decision", o)

    def test_readonly_bash_fastpath_no_lint(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "z.json"), "w").write("{")
            open(os.path.join(d, "a.ps1"), "w").write("$x = (1")
            for c in ("Get-Content z.json", "cat z.json", "rg foo z.json", "type a.ps1", "Get-Content a.ps1",
                      "git status", "git diff", "git log --oneline", "echo hi", "Get-ChildItem", "Test-Path z.json"):
                rc, out, _ = run("post_edit_lint.py", bash(c, d))
                self.assertEqual(rc, 0, c)
                self.assertEqual(out, "", c)  # 읽기 전용 → 린터 미기동, 출력 없음

    def test_writeish_bash_still_lints(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "z.json"), "w").write("{")
            for c in ("Set-Content z.json '{'", "echo '{' > z.json", "Add-Content z.json x",
                      "python -B w.py z.json", "cp a.json z.json", "git checkout -- z.json"):
                rc, out, _ = run("post_edit_lint.py", bash(c, d))
                self.assertEqual(rc, 0, c)
                self.assertIn("z.json", out, c)

    def test_candidate_paths_fastpath(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.ps1"); open(p, "w").write("$x = 1")
            self.assertEqual(pel.candidate_paths(bash("Get-Content a.ps1", d)), [])
            self.assertEqual(pel.candidate_paths(bash("Set-Content a.ps1 '$x=1'", d)), [os.path.normpath(p)])


class Logger(unittest.TestCase):
    def test_skill_and_mcp_log(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, ".git"))
            env = {"SA_ROOT": d}
            run("hook_log.py", {"tool_name": "Bash", "tool_input": {"command": "Get-Content .agents/skills/foo/SKILL.md | select -first 3"}, "cwd": d, "session_id": "abc"}, env)
            run("hook_log.py", {"tool_name": "mcp__srv__do", "tool_input": {"token": "SECRETVALUE", "q": 1}, "tool_response": {"isError": True}, "cwd": d}, env)
            L = os.path.join(d, "var", "skill_absorb", "logs")
            s = open(os.path.join(L, "skill.log"), encoding="utf-8").read(); m = open(os.path.join(L, "mcp.log"), encoding="utf-8").read()
            self.assertIn("foo", s); self.assertIn("partial=Y", s)
            self.assertIn("err=Y", m); self.assertNotIn("SECRETVALUE", m)
            self.assertIn("durationMs=", s); self.assertIn("exitCode=0", s); self.assertIn("errorSummary=-", s)
            self.assertIn("durationMs=", m)


class SafeEdit(unittest.TestCase):
    def test_json_set_backup_rollback(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "c.json"); open(p, "wb").write(b'{\r\n  "a": 1,\r\n  "n": {"x": 2}\r\n}\r\n')
            tool = os.path.join(KIT, "safe_edit.py")
            r = subprocess.run([sys.executable, "-B", tool, "set-json", p, "n.y", "3", "--tag", "t"], capture_output=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            raw = open(p, "rb").read()
            self.assertIn(b"\r\n", raw); self.assertEqual(json.loads(raw)["n"]["y"], 3)
            self.assertTrue(any(".bak-t-" in f for f in os.listdir(d)))
            open(p, "w").write("{broken")
            r = subprocess.run([sys.executable, "-B", tool, "set-json", p, "a", "1"], capture_output=True)
            self.assertEqual(r.returncode, 1); self.assertEqual(open(p).read(), "{broken")  # 깨진 원본은 건드리지 않음

    def test_toml_set(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "c.toml"); open(p, "w").write('a = 1\n[t]\nb = 2\n')
            tool = os.path.join(KIT, "safe_edit.py")
            self.assertEqual(subprocess.run([sys.executable, "-B", tool, "set-toml", p, "b", "5", "--table", "t"], capture_output=True).returncode, 0)
            self.assertEqual(subprocess.run([sys.executable, "-B", tool, "set-toml", p, "z", "7"], capture_output=True).returncode, 0)
            import tomllib; t = tomllib.load(open(p, "rb")); self.assertEqual(t["t"]["b"], 5); self.assertEqual(t["z"], 7)


class NoWindowAndTrace(unittest.TestCase):
    def test_windows_no_window_kwargs(self):
        kw = HC.windows_no_window_kwargs()
        if os.name == "nt":
            self.assertEqual(kw.get("creationflags"), 0x08000000)
        else:
            self.assertEqual(kw, {})

    def test_every_linter_spawn_flagged(self):
        src = open(os.path.join(H, "post_edit_lint.py"), encoding="utf-8").read()
        self.assertGreater(src.count("subprocess.run("), 0)
        self.assertEqual(src.count("subprocess.run("), src.count("**C.windows_no_window_kwargs()"))

    def test_lint_js_spawn_kwargs_and_trace(self):
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.dict(os.environ, {"SA_ROOT": d}), \
             mock.patch.object(pel.shutil, "which", return_value="node"), \
             mock.patch.object(pel.subprocess, "run") as m:
            m.return_value = subprocess.CompletedProcess(["node"], 0, b"", b"")
            self.assertIsNone(pel.lint_js("x.js", {"cwd": d, "session_id": "t"}))
            kw = m.call_args[1]
            self.assertTrue(kw.get("capture_output"))
            if os.name == "nt":
                self.assertEqual(kw.get("creationflags"), 0x08000000)
            s = open(os.path.join(d, "var", "skill_absorb", "logs", "post_lint.trace.log"), encoding="utf-8").read()
            self.assertIn("lint-spawn", s); self.assertIn("\tjs\t", s)
            self.assertIn("durationMs=", s); self.assertIn("exitCode=0", s); self.assertIn("errorSummary=-", s)

    def test_lint_ps1_spawn_kwargs_and_error_trace(self):
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.dict(os.environ, {"SA_ROOT": d}), \
             mock.patch.object(pel.shutil, "which", return_value="powershell"), \
             mock.patch.object(pel.subprocess, "run") as m:
            m.return_value = subprocess.CompletedProcess(["powershell"], 0, b"", b"")
            self.assertIsNone(pel.lint_ps1("x.ps1", {"cwd": d}))
            if os.name == "nt":
                self.assertEqual(m.call_args[1].get("creationflags"), 0x08000000)
            m.reset_mock()
            m.side_effect = subprocess.TimeoutExpired("powershell", 20)
            p = os.path.join(d, "x.ps1"); open(p, "w").write("$x = (1")
            r = pel.lint_file(p, {"cwd": d})  # lint_file 의 except 가 ("error", ...) 로 변환
            self.assertEqual("error", r[0])
            s = open(os.path.join(d, "var", "skill_absorb", "logs", "post_lint.trace.log"), encoding="utf-8").read()
            self.assertIn("errorSummary=spawn-timeout-or-error", s)

    def test_trace_fields_helper(self):
        s = HC.trace_fields(12, 0, None)
        self.assertIn("durationMs=12", s); self.assertIn("exitCode=0", s); self.assertIn("errorSummary=-", s)
        s2 = HC.trace_fields(5, 1, "boom\nsk-ABCDEFGHIJKLMNOP1234")
        self.assertIn("errorSummary=boom", s2); self.assertNotIn("\n", s2); self.assertIn("sk-***", s2)


class RectLint(unittest.TestCase):
    def test_rules(self):
        sys.path.insert(0, KIT); import rect_lint
        res = rect_lint.lint({"canvas": [600, 600], "reserved": [{"id": "r", "rect": [0, 0, 50, 50]}],
                              "nodes": [{"id": "a", "rect": [10, 10, 100, 100]}, {"id": "b", "rect": [550, 550, 700, 700]}, {"id": "c", "rect": [60, 60, 120, 120]}]})
        rules = {r[1] for r in res}
        self.assertTrue({"R001", "R004", "R003"} <= rules)


class SynergyHookRegressions(unittest.TestCase):
    def test_rg_quoted_pattern_does_not_trip_guards_or_shell_lint_block(self):
        rg_cmd = "rg -n 'reload type Get-Content python .env a|b' docs/agents-rules/DEMO1-TEST.md"
        self.assertEqual(run("skill_read_guard.py", bash(rg_cmd))[0], 0)
        self.assertEqual(run("structured_file_guard.py", bash(rg_cmd))[0], 0)
        with tempfile.TemporaryDirectory() as d:
            bad = os.path.join(d, "broken.ps1")
            with open(bad, "w", encoding="utf-8") as f:
                f.write("function x {")
            os.utime(bad, None)
            rc, out, _ = run("post_edit_lint.py", {
                "tool_name": "Bash",
                "tool_input": {"command": "rg -n 'python broken.ps1' docs/"},
                "cwd": d,
                "session_id": "synergy",
            }, env={"SA_POST_LINT_MODE": "deny"})
            self.assertEqual(rc, 0)
            self.assertNotIn('"decision": "block"', out)
            rc2, out2, _ = run("post_edit_lint.py", {
                "tool_name": "Bash",
                "tool_input": {"command": "echo edit > broken.ps1"},
                "cwd": d,
                "session_id": "synergy",
            }, env={"SA_POST_LINT_MODE": "deny"})
            self.assertEqual(rc2, 0)
            self.assertNotIn('"decision": "block"', out2)


if __name__ == "__main__":
    unittest.main()
