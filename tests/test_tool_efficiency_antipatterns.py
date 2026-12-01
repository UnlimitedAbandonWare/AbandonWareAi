"""Phase B contracts on isolated Windows fixtures (V01 through V09)."""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import ctypes
from ctypes import wintypes
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import time
from unittest.mock import patch

import pytest

from scripts import build_codex_context_pack as packs
from scripts import codex_batch_exec as batch
from scripts import codex_efficiency_audit as audit
from scripts import codex_git_inspect as git_inspect
from scripts import codex_session_friction as friction
from scripts import codex_turn_start_cli as turn_start
from scripts import devin_sol_evidence_packet as evidence_packet

ROOT = Path(__file__).resolve().parents[1]
PS = "powershell.exe"
PY = sys.executable
PS_NAMES = ("agent_context_preamble", "agent_work_guard", "agent_scope_lease",
            "agent_port_lease", "agent_api_spend_guard")
PY_LAUNCHERS = {
    "Run-Dot-Session-Manager.bat": "dot_devin_session_manager",
    "Start-GrokBot-Memory.bat": "grokbot_memory_primer",
    "agy-devin.cmd": "agy_devin",
    "vibe_away_orchestrator.cmd": "vibe_autonomous_away_orchestrator",
    "Verify-Codex-Hotspots.bat": "verify_codex_recent_hotspots",
    "Doctor-Scripts.bat": "script_doctor",
    "Signal-Digest.bat": "agent_signal_digest",
}


def run(argv, **kwargs):
    return subprocess.run(argv, capture_output=True, timeout=30, **kwargs)


def ps(script, *, host=PS, **kwargs):
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    return run([host, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                "-EncodedCommand", encoded], **kwargs)


def literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def test_literal_argv_and_powershell_ast(tmp_path):
    paths = ",".join(literal(ROOT / "scripts" / (name + ".ps1")) for name in PS_NAMES)
    parsed = ps(f"""
$failed = 0
foreach ($p in @({paths})) {{
    $tokens = $null; $errors = $null
    [void][System.Management.Automation.Language.Parser]::ParseFile($p, [ref]$tokens, [ref]$errors)
    [Console]::WriteLine(([IO.Path]::GetFileName($p)) + ' errors=' + $errors.Count)
    $failed += $errors.Count
}}
exit $failed
""")
    assert parsed.returncode == 0, parsed.stderr
    assert parsed.stdout.decode().splitlines() == [name + ".ps1 errors=0" for name in PS_NAMES]

    child = tmp_path / "argv.py"
    child.write_text("import hashlib,json,sys\n"
                     "print(hashlib.sha256(json.dumps(sys.argv[1:], ensure_ascii=False).encode()).hexdigest())\n",
                     encoding="utf-8")
    args = ["", "한글 space", "it's literal", 'double "quote"', 'backslash\\"quote', "&|<>^!$()"]
    arg_expr = ",".join(map(literal, [child, *args]))
    verified = ps(f"""
. {literal(ROOT / 'scripts/common_powershell_guard.ps1')}
$r = Invoke-VerifiedNativeCommand -FilePath {literal(PY)} -ArgumentList @({arg_expr})
[Console]::Write($r.stdout)
exit $r.exitCode
""")
    expected = hashlib.sha256(json.dumps(args, ensure_ascii=False).encode()).hexdigest()
    assert (verified.returncode, verified.stdout.decode().strip()) == (0, expected)
    broken = ps("Write-Output 'unterminated")
    assert broken.returncode != 0
    assert b"ParserError" in broken.stderr or b"TerminatorExpected" in broken.stderr


def copy_script(directory, name):
    src = ROOT / "scripts" / name
    (directory / name).write_bytes(src.read_bytes())


def test_windows_unicode_path_and_hook_input(tmp_path):
    root = tmp_path / "한글 [space] o'neil"
    scripts = root / "scripts"
    scripts.mkdir(parents=True)
    for name in ("agent_work_guard.ps1", "common_powershell_guard.ps1"):
        copy_script(scripts, name)
    (scripts / "agent_work_guard.py").write_text(
        "import json,sys\nprint(json.dumps([sys.argv[1:], json.load(sys.stdin)], ensure_ascii=False))\n"
        "sys.exit(23)\n", encoding="utf-8")
    doc = {"payload": "한글 spaces ' \" & | !", "empty": ""}
    env = dict(os.environ, DEVIN_PROJECT_DIR=str(root), AWX_WORK_GUARD_QUIET="1")
    proc = run([PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                str(scripts / "agent_work_guard.ps1")], cwd=tmp_path,
               input=json.dumps(doc, ensure_ascii=False).encode(), env=env)
    assert proc.returncode == 23, proc.stderr
    assert json.loads(proc.stdout) == [["hook", "--root", str(root)], doc]
    assert b"\xef\xbf\xbd" not in proc.stdout


def run_wrapper(tmp_path, name, *, code=23, extra="", sync=0, tls=0, automation=True, direct=False):
    root = tmp_path / ("한글 space o'neil!" if direct else "한글 space o'neil")
    scripts = root / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    wrapper = root / name
    wrapper.write_bytes((ROOT / name).read_bytes())
    if name in PY_LAUNCHERS:
        stub = ("import json,os,sys\nfrom pathlib import Path\n"
                "print(json.dumps({'root': str(Path(__file__).parents[1]), 'argv': sys.argv[1:], "
                "'utf8': os.environ['PYTHONUTF8']}, ensure_ascii=False))\n"
                "sys.exit(int(os.environ['SOL1_CHILD_EXIT']))\n")
        (scripts / (PY_LAUNCHERS[name] + ".py")).write_text(stub, encoding="utf-8")
        if name == "Start-GrokBot-Memory.bat":
            (scripts / "grok_to_agy_memory_bridge.py").write_text(
                "import os,sys\nsys.exit(int(os.environ['SOL1_SYNC_EXIT']))\n", encoding="utf-8")
    elif name == "Verify-Chat-Fast.bat":
        test_file = root / "src/test/js/chat-stream-boundaries.test.cjs"
        test_file.parent.mkdir(parents=True, exist_ok=True)
        test_file.write_text("require('node:test')('fixture', () => { throw Error('test fixture'); });\n",
                             encoding="utf-8")
        (scripts / "bat_run_hook.cmd").write_text("@exit /b 0\n", encoding="ascii")
    elif name == "Status-RAG.bat":
        (scripts / "debug_rag_stack.ps1").write_text(
            "Write-Output '{\"stage\":\"rag\"}'\nexit ([int]$env:SOL1_CHILD_EXIT)\n", encoding="ascii")
        (scripts / "domain_optional_https.ps1").write_text(
            "Write-Output 'fixture tls'\nexit ([int]$env:SOL1_TLS_EXIT)\n", encoding="ascii")
    driver = tmp_path / "driver.cmd"
    driver.write_text('@echo off\ncall "%SOL1_WRAPPER%" ' + extra + '\n'
                      'set "SOL1_RC=%ERRORLEVEL%"\n'
                      'if not "%PYTHONUTF8%"=="0" exit /b 87\n'
                      'exit /b %SOL1_RC%\n', encoding="ascii")
    env = dict(os.environ, SOL1_WRAPPER=str(wrapper), SOL1_CHILD_EXIT=str(code),
               SOL1_SYNC_EXIT=str(sync), SOL1_TLS_EXIT=str(tls), PYTHONUTF8="0")
    for flag in ("AWX_RAG_NO_PAUSE", "AWX_NO_PAUSE", "AWX_NONINTERACTIVE", "CI",
                 "DEVIN", "AGENT_SESSION", "AWX_AGENT_WORKER", "CONTINUOUS_INTEGRATION"):
        if automation:
            env[flag] = "1"
        else:
            env.pop(flag, None)
    command = f'""{wrapper}" {extra}"' if direct else f'""{driver}""'
    result = run(f"cmd.exe /d /v:off /c {command}", cwd=tmp_path, env=env, input=b"")
    return root, result


@pytest.mark.parametrize("name", [*PY_LAUNCHERS, "Verify-Chat-Fast.bat", "Status-RAG.bat"])
def test_native_exit_contract_wrappers(tmp_path, name):
    code = 1 if name == "Verify-Chat-Fast.bat" else 23
    root, result = run_wrapper(tmp_path, name, code=code, tls=17)
    assert result.returncode == code, (result.stdout, result.stderr)
    if name in PY_LAUNCHERS:
        receipt = next(json.loads(line) for line in result.stdout.decode("utf-8").splitlines()
                       if line.startswith("{"))
        assert receipt["root"] == str(root)
        assert receipt["utf8"] == "1"
        if name == "vibe_away_orchestrator.cmd":
            assert receipt["argv"] == ["status"]
    if name == "Status-RAG.bat":
        assert json.loads(result.stdout) == {"stage": "rag"}
        assert b"optional TLS status exit code: 17" in result.stderr


def test_native_exit_contract_caller_and_last_good(tmp_path):
    for code in (0, 1, 23, 124, 127):
        _, result = run_wrapper(tmp_path, "agy-devin.cmd", code=code, extra='"blank space" "&|!" ""')
        assert result.returncode == code, result.stderr
        assert json.loads(result.stdout)["argv"] == ["blank space", "&|!", ""]
    _, last_good = run_wrapper(tmp_path, "Start-GrokBot-Memory.bat", code=0, sync=23)
    assert last_good.returncode == 0
    assert b"DEGRADED fallback=last-good syncExit=23 primerExit=0" in last_good.stdout

    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in ("agent_scope_lease", "agent_port_lease"):
        copy_script(scripts, name + ".ps1")
        (scripts / (name + ".py")).write_text("import sys\nprint('fixture')\nsys.exit(124)\n", encoding="ascii")
        cmd = f"& {literal(scripts / (name + '.ps1'))} status; exit $LASTEXITCODE"
        result = ps(cmd)
        assert (result.returncode, result.stdout.strip()) == (124, b"fixture")
    invalid = ps(f"& {literal(scripts / 'agent_port_lease.ps1')} acquire; exit $LASTEXITCODE")
    assert invalid.returncode == 2


TREE_FIXTURE = """
import os, subprocess, sys, time
from pathlib import Path
root = Path(__file__).parent
level = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 0
(root / f'level-{level}.pid').write_text(str(os.getpid()), encoding='ascii')
if level < 2:
    subprocess.Popen([sys.executable, '-B', __file__, str(level + 1)])
print('owned fixture output', flush=True)
time.sleep(45)
"""


@pytest.mark.parametrize("surface", ["git", "batch", "turn-start"])
def test_owned_timeout_descendants(tmp_path, monkeypatch, surface):
    assert os.name == "nt"
    tree = tmp_path / "tree.py"
    tree.write_text(TREE_FIXTURE, encoding="utf-8")
    exe = shutil.which("git")
    assert exe
    timeout = 3
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    roots = []
    real_launch = git_inspect.Job.launch

    def record_job_launch(job, *args, **kwargs):
        process = real_launch(job, *args, **kwargs)
        roots.append(process)
        return process

    monkeypatch.setattr(git_inspect.Job, "launch", record_job_launch)
    if surface == "git":
        alias = f'alias.timeoutfixture=!"{Path(PY).as_posix()}" -B "{tree.as_posix()}"'
        invoke = lambda: git_inspect.run_git(tmp_path, ["-c", alias, "timeoutfixture"], exe, timeout)
    elif surface == "batch":
        monkeypatch.setattr(batch, "TOOL_FALLBACK_TIMEOUT_SEC", timeout)
        invoke = lambda: batch._run_tool_subprocess(tree, [], tmp_path)
    else:
        scripts = tmp_path / "scripts"
        scripts.mkdir()
        tree = scripts / "checkpoint_doctor.py"
        tree.write_text(TREE_FIXTURE, encoding="utf-8")
        invoke = lambda: turn_start.check_checkpoint(tmp_path, True, timeout)

    unrelated = subprocess.Popen([PY, "-B", "-c", "import time; time.sleep(45)"],
                                 creationflags=subprocess.CREATE_NO_WINDOW)
    handles = {}
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            start = time.monotonic()
            pending = pool.submit(invoke)
            for level in range(3):
                pid_file = tree.parent / f"level-{level}.pid"
                while not pid_file.exists() or not pid_file.stat().st_size:
                    assert not pending.done(), pending.result()
                    assert time.monotonic() - start < timeout
                    time.sleep(0.02)
                pid = int(pid_file.read_text(encoding="ascii"))
                handle = kernel.OpenProcess(0x100001, False, pid)
                assert handle and kernel.WaitForSingleObject(handle, 0) == 258
                handles[pid] = handle
            assert len(handles) == 3 and len(roots) == 1
            result = pending.result(timeout=timeout + 5)
            if surface == "git":
                assert (result.returncode, result.stderr) == (124, b"git-timeout")
            elif surface == "batch":
                assert result["errorMessage"] == "timeout-3s"
            else:
                assert result == {"status": "warn", "reason": "timeout-3s"}
            assert time.monotonic() - start < timeout + 5
            assert roots[0].poll() is not None
            assert all(kernel.WaitForSingleObject(handle, 1000) == 0 for handle in handles.values())
            assert unrelated.poll() is None
    finally:
        for handle in handles.values():
            if kernel.WaitForSingleObject(handle, 0) == 258:
                kernel.TerminateProcess(handle, 1)
            kernel.CloseHandle(handle)
        unrelated.kill()
        unrelated.wait(timeout=5)


def test_audit_tail_bound(tmp_path):
    today = date.today().isoformat()
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    record = json.dumps({"type": "response_item", "payload": {"type": "function_call",
                        "name": "mcp__fixture__wait", "arguments": '{"cell_id":"x"}'}}).encode() + b"\n"
    rollouts = [sessions / f"rollout-{today}T00-00-{i:02d}-fixture.jsonl" for i in range(24)]
    for path in rollouts:
        path.write_bytes(record)
    single = audit.collect_single_pass(sessions, 3, 12, tail_kib=0)
    multi = audit.collect_multi_pass(sessions, 3, 12)
    for result in (single, multi):
        result["out"].pop("generatedAtUtc")
        result["stats"]["window"].pop("since_utc")
    assert all(single[k] == multi[k] for k in ("out", "stats", "uaw", "wait"))
    with rollouts[-1].open("wb") as stream:
        stream.write(b'{"broken":"' + b"x" * (35 * 1024 * 1024) + b"\n" + record)
    for days, limit, seconds in ((3, 12, 10), (7, 24, 15)):
        timings = []
        for _ in range(3):
            started = time.monotonic()
            proc = run([PY, "-B", str(ROOT / "scripts/codex_efficiency_audit.py"), "--json",
                        "--sessions-dir", str(sessions), "--days", str(days), "--max-files", str(limit)])
            timings.append(time.monotonic() - started)
            assert proc.returncode == 0, proc.stderr
            report = json.loads(proc.stdout)
            assert report["coverage"]["tail_kib"] == 1024
            assert report["coverage"]["clipped_files"] == 1
            assert report["window"]["filesSelected"] == limit
            assert report["scanProfile"]["linesScanned"] == report["coverage"]["observed_files"]
        assert statistics.median(timings) <= seconds, timings


def test_git_bounded_output(tmp_path):
    exe = git_inspect.gate.git_exe()
    assert run([exe, "init", "-q", str(tmp_path)]).returncode == 0
    assert run([exe, "-C", str(tmp_path), "config", "--local", "demo1.gittest", "fixture"]).returncode == 0
    tree = run([exe, "-C", str(tmp_path), "mktree"], input=b"")
    assert tree.returncode == 0
    base = tree.stdout.decode().strip()
    head = (tmp_path / ".git/HEAD").read_bytes()
    names = [f"{i:05d} 한글 with spaces.txt" for i in range(20000)]
    for name in names:
        (tmp_path / name).touch()
    argv = [PY, "-B", str(ROOT / "scripts/codex_git_inspect.py"), "diff-names",
            "--root", str(tmp_path), "--base", base, "--untracked"]
    for options in (["--compact"], ["--limit", "14", "--json"],
                    ["--compact", "--json"], ["--limit", "20000", "--json"]):
        proc = run([*argv, *options])
        assert proc.returncode == 0, proc.stderr
        assert len(proc.stdout) <= 8192
        lines = proc.stdout.decode("utf-8").splitlines()
        assert len(lines) <= 30
        if "--json" in options:
            body = json.loads(proc.stdout)
            assert body["files"] == names[:len(body["files"])]
            assert body["count"] == 20000 and body["truncated"]
            assert body["omitted"] == 20000 - len(body["files"])
            if "14" in options:
                assert len(body["files"]) == 14
        else:
            assert "count=20000" in lines[0] and "truncated=true" in lines[0]
            assert lines[1:] == names[:len(lines) - 1]
    assert (tmp_path / ".git/HEAD").read_bytes() == head
    assert not (tmp_path / ".git/index").exists()


def test_rg_stage_status(tmp_path):
    rg = shutil.which("rg")
    assert rg
    source = tmp_path / "fixture.txt"
    source.write_text("fixture match\n", encoding="utf-8")
    out = audit._fresh_accumulator()
    sess = audit._friction_session("fixture.jsonl")
    for pattern, path, expected in (("match", source, 0), ("missing", source, 1),
                                    ("[", source, 2), ("match", tmp_path / "missing.txt", 2)):
        cmd = [rg, "--no-config", pattern, str(path)]
        result = run(cmd)
        assert result.returncode == expected
        item = {"command": cmd, "status": "failed" if expected else "completed",
                "exit_code": expected, "stdout": result.stdout.decode(), "stderr": result.stderr.decode(errors="replace")}
        friction.record_command_exec({}, item, out, sess)
    assert out["counters"]["no_match"] == 1
    assert out["script_calls"]["failed"] == 2
    friction.record_command_exec({}, {"command": ["cmd.exe", "/c", "rg missing x | more"],
                                     "status": "failed", "exit_code": 1}, out, sess)
    assert out["counters"]["no_match"] == 1
    assert out["script_calls"]["failed"] == 3


@pytest.mark.parametrize("host", [h for h in (PS, shutil.which("pwsh.exe")) if h])
@pytest.mark.parametrize("name", ["agent_scope_lease", "agent_port_lease"])
def test_lease_wrapper_preserves_native_argv_and_streams(tmp_path, host, name):
    assert shutil.which(host), f"{host} is required"
    scripts = tmp_path / "한글 space o'neil" / "scripts"
    scripts.mkdir(parents=True)
    copy_script(scripts, name + ".ps1")
    (scripts / (name + ".py")).write_text(
        "import json,sys\nprint(json.dumps([sys.argv[1:], json.load(sys.stdin)]))\n"
        "print('child stderr', file=sys.stderr)\nsys.exit(7)\n", encoding="ascii")
    values = ["", 'inside "quote"', 'backslash\\"quote', "end space\\", "&|<>^!$()", ""]
    forwarded = ",".join(map(literal, values))
    wrapper = literal(scripts / (name + ".ps1"))
    if name == "agent_scope_lease":
        invoke = f"& {wrapper} -Rest @('status',{forwarded})"
        expected = ["--root", str(scripts.parent), "status", *values]
    else:
        owner = 'fixture "owner"'
        invoke = (f"& {wrapper} start -Owner {literal(owner)} -Session fixture "
                  f"-ServerArg @({forwarded})")
        expected = ["start", "--owner", owner, "--session", "fixture",
                    "--health-timeout", "5", "--", *values]
    result = ps("$ProgressPreference = 'SilentlyContinue'; " + invoke + "; exit $LASTEXITCODE",
                host=host, input=b'{"stdin":true}')
    assert result.returncode == 7
    assert result.stderr.strip() == b"child stderr"
    assert json.loads(result.stdout) == [expected, {"stdin": True}]

    if name == "agent_scope_lease":
        invoke, expected = f"& {wrapper}", expected[:2]
    else:
        invoke = f"& {wrapper} start -Owner fixture -Session fixture -ServerArg @('')"
        expected = ["start", "--owner", "fixture", "--session", "fixture",
                    "--health-timeout", "5", "--", ""]
    result = ps("$ProgressPreference = 'SilentlyContinue'; " + invoke + "; exit $LASTEXITCODE",
                host=host, input=b'{}')
    assert result.returncode == 7
    assert json.loads(result.stdout) == [expected, {}]


@pytest.mark.parametrize("flag", ["--no-pause", "-NoPause"])
def test_signal_digest_forwards_quoted_arguments(tmp_path, flag):
    _, result = run_wrapper(
        tmp_path, "Signal-Digest.bat", automation=False, direct=True,
        extra=f'"two words" {flag} "&|<>^!()" ""')
    assert result.returncode == 23, (result.stdout, result.stderr)
    lines = result.stdout.decode("utf-8").splitlines()
    receipt = next(json.loads(line) for line in lines if line.startswith("{"))
    assert receipt["argv"][2:] == ["two words", "&|<>^!()", ""]
    assert [line for line in lines if line and not line.startswith("{")] == [
        "[RESULT] agent_signal_digest exit code: 23",
    ]
    _, path_result = run_wrapper(
        tmp_path, "Signal-Digest.bat", automation=False, direct=True,
        extra=f'{flag} --root "C:\\synthetic\\folder{flag} end"')
    assert path_result.returncode == 23, (path_result.stdout, path_result.stderr)
    path_lines = path_result.stdout.decode("utf-8").splitlines()
    path_receipt = next(json.loads(line) for line in path_lines if line.startswith("{"))
    assert path_receipt["argv"][2:] == ["--root", f"C:\\synthetic\\folder{flag} end"]


def test_rg_silent_shell_error_and_uncertain_native_exit(tmp_path, monkeypatch):
    rg = shutil.which("rg")
    assert rg
    config = tmp_path / "rg.conf"
    config.write_text("--no-messages\n", encoding="ascii")
    source = tmp_path / "source.txt"
    source.write_text("synthetic fixture\n", encoding="ascii")
    missing = tmp_path / "missing.txt"
    monkeypatch.setenv("RIPGREP_CONFIG_PATH", str(config))
    shell_text = f"& {literal(rg)} needle {literal(missing)}"
    result = ps(shell_text)
    assert (result.returncode, result.stdout, result.stderr) == (1, b"", b"")
    cases = [
        ([PS, "-Command", shell_text], {}, 0, 1, 0),
        ([rg, "--no-messages", "needle", str(missing)], {}, 0, 1, 0),
        ([rg, "--quiet", "needle", str(source)], {}, 0, 0, 1),
        ([rg, "-nq", "needle", str(source)], {}, 0, 0, 1),
        ([rg, "needle", str(source)], {"env": {"RIPGREP_CONFIG_PATH": str(config)}}, 0, 1, 0),
        ([rg, "--", "--no-config", str(source)], {"env": {"RIPGREP_CONFIG_PATH": str(config)}}, 0, 1, 0),
        ([rg, "needle", str(source)], {}, 0, 1, 0),
        ([rg, "--", "--no-config", str(source)], {}, 0, 1, 0),
        ([rg, "needle", str(missing)], {}, 0, 1, 0),
        ([rg, "needle"], {}, 0, 1, 0),
        ([rg, "--no-config", "needle", str(source)], {}, 1, 0, 0),
        ([rg, "--no-config", "--", "--no-config", str(source)], {}, 1, 0, 0),
    ]
    for index, (command, context, exp_no_match, exp_unverified, exp_failed) in enumerate(cases):
        if index == 6:
            monkeypatch.delenv("RIPGREP_CONFIG_PATH")
        out = audit._fresh_accumulator()
        session = audit._friction_session("fixture.jsonl")
        event = {"command": command, "status": "failed", "exit_code": 1,
                 "stdout": "", "stderr": "", **context}
        friction.record_command_exec({}, event, out, session)
        assert out["counters"]["no_match"] == exp_no_match
        assert out["counters"]["rg_exit1_unverified"] == exp_unverified
        assert out["script_calls"]["failed"] == exp_failed
        assert session["exec_failed"] == exp_failed


@pytest.mark.parametrize("accepted,sha_matches", [(False, True), (True, False)])
def test_packet_redacts_and_blocks_failed_acceptance(tmp_path, accepted, sha_matches):
    source = tmp_path / "source.txt"
    source.write_text("ghp_fixtureExcerptToken1234567890abcd\n", encoding="ascii")
    result = {
        "status": "DONE", "accepted": accepted, "changedFiles": [source.name],
        "sha256": hashlib.sha256(source.read_bytes()).hexdigest() if sha_matches else "f" * 64,
        "summary": 'ghp_fixturePatToken1234567890abcd Bearer fixture-summary-bearer==',
        "acceptance": [{
            "check": "api_key=fixture-check-marker", "result": "sk-fixture-result-marker",
            "evidence": "github_pat_11fixture_token1234567890",
        }],
        "evidence": ["exit 0 ghp_fixtureCommandToken1234567890"],
    }
    (tmp_path / "result.json").write_text(json.dumps(result), encoding="ascii")
    packet = evidence_packet.build_packet(tmp_path, tmp_path)
    for rendered in (json.dumps(packet), evidence_packet.render_md(packet)):
        assert "fixture" not in rendered
        assert "ghp_" not in rendered
        assert "github_pat_" not in rendered
        assert "[REDACTED]" in rendered
        assert "blocked" in rendered
    assert packet["status"] == "DONE"
    assert packet["verification"]["filesOk"] is True
    assert packet["verification"]["declaredSha256Match"] is sha_matches
    assert packet["verification"]["acceptanceBlocked"] is True
    assert packet["verification"]["verificationStatus"] == "blocked"
    tight_packet = evidence_packet.build_packet(tmp_path, tmp_path, cap=420)
    assert tight_packet["verification"]["acceptanceBlocked"] is True


@pytest.mark.parametrize(("stdout", "exit_code", "reason"), [
    ("bad output", 0, "non-json-output"),
    ("bad output", 9, "non-json-output"),
    ("[1, 2]", 0, "invalid-checkpoint-shape"),
])
def test_checkpoint_malformed_stdout_is_error(tmp_path, stdout, exit_code, reason):
    script = tmp_path / "scripts" / "checkpoint_doctor.py"
    script.parent.mkdir()
    script.write_text(f"print({stdout!r})\nraise SystemExit({exit_code})\n", encoding="ascii")
    row = turn_start.check_checkpoint(tmp_path, enabled=True, timeout=5)
    assert (row["status"], row["reason"], row["exit"]) == ("error", reason, exit_code)


def test_batch_process_reuse(tmp_path, capsys):
    path = tmp_path / "한글.txt"
    argv = ["--root", str(tmp_path), "--exists", path.name, ".env.fixture",
            "--hashes", path.name, "--slice", f"{path.name}:1"]
    with patch.object(batch, "run_owned_capture", side_effect=AssertionError("spawned a child")):
        for phrase in ("첫 내용", "새 내용"):
            path.write_text(phrase + "\n", encoding="utf-8-sig")
            assert batch.main(argv) == 0
            result = json.loads(capsys.readouterr().out)
            assert result["slices"][0]["lines"] == [f"    1| {phrase}"]
            assert result["hashes"][0]["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
            assert result["exists"][0]["exists"]
            assert result["exists"][1]["error"] == "blocked-secret-path"


def test_artifact_invalidation(tmp_path):
    root = tmp_path / "repository"
    skills = root / ".agents/skills"
    skills.mkdir(parents=True)
    (root / "docs").mkdir()
    (root / "docs/PROJECT_STATUS.md").write_text("# status\n", encoding="utf-8")
    agents = root / "AGENTS.md"
    agents.write_text("# rule A\n", encoding="utf-8")
    out = tmp_path / "context.md"
    initial = packs.refresh_pack(root, skills, out)
    assert initial["written"]
    with patch.object(packs, "_atomic_write_bytes", side_effect=AssertionError("fresh pack rewritten")):
        assert packs.refresh_pack(root, skills, out)["action"] == "unchanged"
        assert packs.startup_digest(root, skills, out)["check"] == "FRESH"
    before = agents.stat()
    agents.write_text("# rule B\n", encoding="utf-8")
    os.utime(agents, ns=(before.st_atime_ns, before.st_mtime_ns))
    frozen = out.read_bytes(), out.stat().st_mtime_ns
    assert packs.startup_digest(root, skills, out)["check"] == "STALE"
    assert (out.read_bytes(), out.stat().st_mtime_ns) == frozen
    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = list(pool.map(lambda _: packs.refresh_pack(root, skills, out), range(2)))
    assert {a["action"], b["action"]} == {"written", "unchanged"}
    changed = packs.startup_digest(root, skills, out)
    assert changed["generationSha256"] != initial["generationSha256"]
    out.write_bytes(out.read_bytes().replace(b"rule B", b"rule X", 1))
    assert packs.startup_digest(root, skills, out)["stale"] == ["pack body hash differs"]
