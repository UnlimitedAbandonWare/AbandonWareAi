"""Scope coordinator tests; every mutation happens inside a temporary root."""
import base64
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock
from datetime import datetime, timedelta, timezone

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "scripts" / "agent_scope_lease.py"

sys.path.insert(0, str(ROOT / "scripts"))
# [WHY 2026-10-25] wave11: invoke the tool's argparse main(argv) in-process
# (one import + redirect_stdout/stderr + int exit) instead of spawning
# `python -B agent_scope_lease.py` per call (~100 spawns, wave10 diag rank 1).
# Same recipe as test_agent_change_plane.py wave9; the pwsh/journal children
# inside the tool stay real so session/journal semantics are unchanged.
import agent_scope_lease as _scope
# [WHY 2026-10-26] wave18: wave11 already removed the per-call
# `python -B agent_scope_lease.py` spawns; the remaining Python-child cost
# is the tool's own `python -B work_journal.py` / `lease_conflict_autoflow.py`
# spawns (probe: 7.7s of 27.5s over 6 tests). Both expose main() entries, so
# _invoke_tool swaps _scope.run_journal/_scope.autoflow_plan for in-proc
# calls with the same argv/env/stdout contract. The pwsh session stub stays
# a real child (session semantics unchanged); a swapped JOURNAL_PY
# (journal-close-failure fixture) still spawns as a real child too.
import work_journal as _journal
import lease_conflict_autoflow as _autoflow

# [WHY 2026-10-26] wave19: after wave18 the residual wall is the real
# `pwsh -File <session stub>` spawn per run_ps call (measured n=77,
# 70.3s of 74.3s, avg 913ms). The stub still delegates to the real
# source_edit_session.ps1 — the cost is process startup, not script work.
# _run_ps below keeps one pwsh host per test and serves each action in a
# FRESH nested runspace: exit codes surface via $LASTEXITCODE, the info
# stream (Write-Host markers) merges into success like a real spawn's
# stdout, and stub-provided function overrides (Get-CimInstance) reset
# per call exactly as they do per process. Product code untouched.
_HOST_PS1 = r"""
$ErrorActionPreference = 'Continue'
while ($null -ne ($line = [Console]::In.ReadLine())) {
    $rc = 1; $stdout = ''; $stderr = ''
    try {
        $req = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($line)) | ConvertFrom-Json
        $file = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($req.file))
        [object[]]$argv = @($req.args | ForEach-Object { [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($_)) })
        $named = @{}
        for ($i = 0; $i -lt $argv.Count; $i++) {
            $tok = [string]$argv[$i]
            if ($tok.StartsWith('-')) {
                $key = $tok.Substring(1)
                if ($i + 1 -lt $argv.Count -and -not ([string]$argv[$i + 1]).StartsWith('-')) { $named[$key] = [string]$argv[++$i] }
                else { $named[$key] = $true }
            }
        }
        $ps = [powershell]::Create()
        try {
            [void]$ps.AddScript('param($f, [hashtable]$h) $o = & $f @h 3>&1 4>&1 5>&1 6>&1; [pscustomobject]@{ lines = @($o | ForEach-Object { [string]$_ }); code = $LASTEXITCODE }').AddArgument($file).AddArgument($named)
            $res = @($ps.Invoke())[0]
            if ($null -ne $res) {
                $stdout = [string]::Join("`n", @($res.lines))
                if ($null -ne $res.code) { $rc = [int]$res.code }
                elseif ($ps.HadErrors) { $rc = 1 } else { $rc = 0 }
            } elseif ($ps.HadErrors) { $rc = 1 } else { $rc = 0 }
            if ($ps.Streams.Error.Count -gt 0) {
                $stderr = [string]::Join("`n", @($ps.Streams.Error | ForEach-Object { [string]$_ }))
            }
            if ($ps.InvocationStateInfo.State -eq 'Failed' -and $null -ne $ps.InvocationStateInfo.Reason) { $rc = 1 }
        } finally { $ps.Dispose() }
    } catch { $stderr = [string]$_; $rc = 1 }
    [Console]::Out.WriteLine((@{ rc = $rc; stdout = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($stdout)); stderr = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($stderr)) } | ConvertTo-Json -Compress))
    [Console]::Out.Flush()
}
"""


class AgentScopeLeaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="awx-scope-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "__patch_drop__").mkdir()
        (self.root / "target.txt").write_text("user preimage\n")
        (self.root / "other.txt").write_text("other file\n")
        (self.root / "data").mkdir()
        # Stub the process inventory like the lease tests do: an unrelated
        # live git.exe is otherwise a writer hazard for every root.
        stub = self.root / "session_stub.ps1"
        stub.write_text(
            "param([switch]$Json)\n"
            "function Get-CimInstance { @() }\n"
            f"& '{ROOT / '__patch_drop__' / 'source_edit_session.ps1'}' @args -Json:$Json\n"
            "exit $LASTEXITCODE\n",
            encoding="utf-8")
        self.env = {**os.environ, "AWX_SCOPE_SESSION_PS1": str(stub)}
        self.env.pop("PSModulePath", None)
        # wave19: one pwsh host per test, spawned lazily on the first
        # session action; same PSModulePath-free child env as run_ps.
        self._host_ps1 = self.root / "pwsh_session_host.ps1"
        self._host_ps1.write_text(_HOST_PS1, encoding="utf-8")
        self._pwsh_host = None
        self._pwsh_lines = None
        self.addCleanup(self._stop_pwsh_host)

    def _drain_pwsh(self, proc, lines):
        for line in proc.stdout:
            lines.put(line)
        lines.put(None)

    def _stop_pwsh_host(self):
        proc = self._pwsh_host
        self._pwsh_host = None
        if proc and proc.poll() is None:
            try:
                proc.stdin.close()
                proc.wait(timeout=5)
            except Exception:
                proc.kill()
        if proc:
            for stream in (proc.stdin, proc.stdout):
                try:
                    if stream and not stream.closed:
                        stream.close()
                except Exception:
                    pass

    def _run_ps(self, root, action, topic=None, owner=None, manifest=None,
                fingerprint=None, ttl=None, task_id=None, want_json=False,
                timeout=75, recovery_lock=None, acquisition_id=None, release_disposition=None,
                owner_process_id=None):
        # In-proc twin of _scope.run_ps: identical session-file/env/argv
        # contract, but the action runs in a nested runspace inside one
        # per-test pwsh host instead of a fresh `pwsh -File` process.
        session = os.environ.get("AWX_SCOPE_SESSION_PS1") or str(_scope.SESSION_PS1)
        if not Path(session).is_file():
            raise _scope.ScopeError("source-edit-session-missing")
        pwsh = (r"C:\Users\nninn\.cache\codex-runtimes\codex-primary-runtime"
                r"\dependencies\native\powershell\pwsh.exe")
        cmd = [pwsh, "-NoProfile", "-NonInteractive",
               "-File", session, "-Action", action, "-Root", str(root)]
        if topic:
            cmd += ["-Topic", str(topic)]
        if owner:
            cmd += ["-OwnerId", str(owner)]
        if owner_process_id is not None:
            cmd += ["-OwnerProcessId", str(owner_process_id)]
        if manifest:
            cmd += ["-TargetManifest", str(manifest)]
        if fingerprint:
            cmd += ["-LeaseFingerprint", str(fingerprint)]
        if recovery_lock:
            cmd += ["-RecoveryLockName", str(recovery_lock)]
        if acquisition_id:
            cmd += ["-GuardedAcquisitionId", str(acquisition_id)]
        if release_disposition:
            cmd += ["-ReleaseDisposition", release_disposition]
        if ttl:
            cmd += ["-TtlMinutes", str(int(ttl))]
        if task_id:
            cmd += ["-TaskId", str(task_id)]
        if want_json:
            cmd += ["-Json"]
        host_env = {key: value for key, value in os.environ.items()
                    if key.casefold() != "psmodulepath"}
        if self._pwsh_host is None or self._pwsh_host.poll() is not None:
            self._pwsh_host = subprocess.Popen(
                [pwsh, "-NoProfile", "-NonInteractive", "-File",
                 str(self._host_ps1)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                errors="replace", env=host_env)
            self._pwsh_lines = queue.Queue()
            threading.Thread(target=self._drain_pwsh,
                             args=(self._pwsh_host, self._pwsh_lines),
                             daemon=True).start()
        req = {"file": base64.b64encode(session.encode("utf-8")).decode(),
               "args": [base64.b64encode(str(a).encode("utf-8")).decode()
                        for a in cmd[5:]]}
        line = base64.b64encode(
            json.dumps(req, ensure_ascii=True).encode("utf-8")).decode()
        try:
            self._pwsh_host.stdin.write(line + "\n")
            self._pwsh_host.stdin.flush()
            raw = self._pwsh_lines.get(timeout=timeout)
        except (queue.Empty, BrokenPipeError, OSError):
            self._stop_pwsh_host()
            raise _scope.ScopeError("session-timeout")
        if raw is None:
            self._stop_pwsh_host()
            raise _scope.ScopeError("session-timeout")
        row = json.loads(raw)
        return SimpleNamespace(
            returncode=int(row.get("rc", 1)),
            stdout=base64.b64decode(row.get("stdout") or "").decode(
                "utf-8", errors="replace"),
            stderr=base64.b64decode(row.get("stderr") or "").decode(
                "utf-8", errors="replace"))

    def _invoke_tool(self, invoke, env):
        # [WHY 2026-10-25] run the tool's argparse entry in this process:
        # patch.dict(clear=True) emulates the old env= child env (including
        # the dropped PSModulePath), redirect_* captures stdout/stderr, and
        # the int return / SystemExit code stands in for the old returncode.
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), \
                contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err), \
                mock.patch.object(_scope, "run_journal", self._run_journal), \
                mock.patch.object(_scope, "autoflow_plan", self._autoflow_plan), \
                mock.patch.object(_scope, "run_ps", self._run_ps):
            try:
                rc = invoke()
            except SystemExit as exc:
                code = exc.code
                rc = code if isinstance(code, int) else (0 if code is None else 2)
        return SimpleNamespace(
            returncode=rc, stdout=out.getvalue(), stderr=err.getvalue())

    def _run_py_inproc(self, main, argv, takes_argv=True):
        # Same contract as a subprocess.run child: int returncode plus
        # captured stdout/stderr; env comes from the caller's patch.dict.
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            try:
                if takes_argv:
                    rc = main(list(argv))
                else:
                    with mock.patch.object(
                            sys, "argv", ["child.py", *argv]):
                        rc = main()
            except SystemExit as exc:
                code = exc.code
                rc = code if isinstance(code, int) else (
                    0 if code is None else 2)
        return SimpleNamespace(
            returncode=rc, stdout=out.getvalue(), stderr=err.getvalue())

    def _run_journal(self, root, *args, timeout=40):
        # In-proc twin of _scope.run_journal (same argv build). A swapped
        # JOURNAL_PY (journal_close_failure fixture) still spawns for real.
        journal_py = Path(_scope.JOURNAL_PY)
        if not journal_py.is_file():
            raise _scope.ScopeError("work-journal-missing")
        argv = [*args, "--root", str(root)]
        if journal_py.resolve() != (
                ROOT / "scripts" / "work_journal.py").resolve():
            return subprocess.run(
                [sys.executable, "-B", str(journal_py), *argv],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=timeout)
        return self._run_py_inproc(_journal.main, argv, takes_argv=False)

    def _autoflow_plan(self, root, goal_paths, task_id=None, execute=False,
                       mark=True):
        # In-proc twin of _scope.autoflow_plan: identical argv, JSON-line
        # parsing and error rows; only the 90s child wall-clock is dropped.
        autoflow_py = Path(_scope.AUTOFLOW_PY)
        if not autoflow_py.is_file():
            return {"status": "unavailable",
                    "reason": "autoflow-tool-missing"}
        argv = ["--root", str(root), "plan", "--goal-files", *goal_paths]
        if task_id:
            argv += ["--task", task_id]
        if execute:
            argv += ["--execute"]
        if not mark:
            argv += ["--no-mark"]
        if autoflow_py.resolve() != (
                ROOT / "scripts" / "lease_conflict_autoflow.py").resolve():
            try:
                proc = subprocess.run(
                    [sys.executable, "-B", str(autoflow_py), *argv],
                    capture_output=True, text=True, encoding="utf-8",
                    errors="replace", timeout=90)
            except (OSError, subprocess.TimeoutExpired):
                return {"status": "unavailable",
                        "reason": "autoflow-call-failed"}
        else:
            try:
                proc = self._run_py_inproc(_autoflow.main, argv)
            except (OSError, _scope.ScopeError):
                return {"status": "unavailable",
                        "reason": "autoflow-call-failed"}
        row = _scope.parse_json_lines(proc.stdout)
        if not isinstance(row, dict):
            return {"status": "error", "reason": "autoflow-json-missing",
                    "exitCode": proc.returncode}
        return row

    def call(self, *args, expect=None, env=None):
        argv = ["--root", str(self.root), *args]
        proc = self._invoke_tool(lambda: _scope.main(argv), env or self.env)
        if expect is not None:
            self.assertEqual(proc.returncode, expect,
                             f"{args}: rc={proc.returncode} out={proc.stdout} err={proc.stderr[-400:]}")
        return proc, json.loads(proc.stdout.strip().splitlines()[-1])

    def claim(self, agent="devin", task=None, extra=()):
        args = ["claim", "--agent", agent, "--path", "target.txt",
                "--purpose", "synthetic claim"]
        if task:
            args += ["--task", task]
        return self.call(*(args + list(extra)), expect=0)[1]

    def foreign_lease(self, topic, targets, expired=True, proven_dead=False):
        # 다른 세션이 end 없이 남긴 잔류 lease 픽스처.
        now = datetime.now(timezone.utc)
        lease_id = hashlib.md5(("lease-" + topic).encode()).hexdigest()
        lock = (self.root / "__patch_drop__" / "source-edit-locks"
                / f"{topic}.lock")
        lock.mkdir(parents=True, exist_ok=True)
        expiry = (now - timedelta(hours=1) if expired
                  else now + timedelta(hours=2))
        doc = {"schemaVersion": "awx.source_edit_session.lease.v1",
               "leaseId": lease_id,
               "taskIdHash": hashlib.sha256(topic.encode()).hexdigest(),
               "ownerHash": hashlib.sha256(b"foreign-owner").hexdigest(),
               "ownerProcessId": 0, "ownerProcessStartedAtUtc": "",
               "startedAtUtc": (now - timedelta(hours=2)).isoformat(),
               "topic": topic, "role": "desktop", "ownerId": "foreign-owner",
               "root": str(self.root), "expiresAtUtc": expiry.isoformat(),
               "expiresAt": expiry.isoformat(), "mutationAllowed": True,
               "operation": "worktree-edit", "targetPaths": targets,
               "coordinationMode": "target-scoped"}
        if proven_dead:
            doc.update(ownerHostHash=hashlib.sha256(
                os.environ["COMPUTERNAME"].lower().encode()).hexdigest(),
                ownerProcessId=2147483647,
                ownerProcessStartedAtUtc=(now - timedelta(hours=2)).isoformat())
        path = lock / "lease.json"
        path.write_text(json.dumps(doc), encoding="utf-8")
        return path

    def stub_env(self, prologue):
        """커스텀 session stub: prologue가 매칭 시 먼저 실행되고, 아니면 실제
        source_edit_session.ps1로 위임한다."""
        stub = self.root / "session_stub_custom.ps1"
        stub.write_text(
            prologue +
            "function Get-CimInstance { @() }\n"
            f"& '{ROOT / '__patch_drop__' / 'source_edit_session.ps1'}' @args\n"
            "exit $LASTEXITCODE\n",
            encoding="utf-8")
        env = {**os.environ, "AWX_SCOPE_SESSION_PS1": str(stub)}
        env.pop("PSModulePath", None)
        return env

    def fail_once_env(self, reason):
        """첫 begin만 [source-edit-session][<reason>] + exit 6으로 실패."""
        marker = (self.root / f"stub-fired-{reason}.txt").as_posix()
        return self.stub_env(
            f"$m = '{marker}'\n"
            "if ($args -contains 'begin' -and "
            "-not (Test-Path -LiteralPath $m)) {\n"
            "  [IO.File]::WriteAllText($m, 'fired')\n"
            f"  Write-Host '[source-edit-session][{reason}] "
            "topic=x repositoryWideHold=false'\n"
            "  exit 6\n"
            "}\n")

    def test_check_rebuilds_native_module_path_without_session_wrapper(self):
        from shutil import which
        pwsh = which("pwsh")
        if not pwsh:
            self.skipTest("PowerShell 7 is required for the inherited-module-path fixture")
        env = {key: value for key, value in os.environ.items()
               if key.casefold() not in ("psmodulepath", "awx_scope_session_ps1")}
        env["PSMODULEPATH"] = str(Path(pwsh).resolve().parent / "Modules")
        _, row = self.call("check", "--path", "target.txt", expect=0, env=env)
        self.assertTrue(row["allowed"])
        self.assertEqual(row["leaseConflict"]["conflictingLeaseCount"], 0)

    def test_check_free_path_is_allowed(self):
        proc, row = self.call("check", "--path", "target.txt", expect=0)
        self.assertTrue(row["allowed"])
        self.assertEqual(row["leaseConflict"]["conflictingLeaseCount"], 0)

    def test_claim_who_done_cycle(self):
        claimed = self.claim(extra=["--feature", "nova-focus"])
        self.assertTrue(claimed["acquired"])
        task_id = claimed["taskId"]
        _, who = self.call("who", expect=0)
        mine = [c for c in who["claims"] if c["taskId"] == task_id]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["features"], ["nova-focus"])
        self.assertFalse(mine[0]["released"])
        proc, blocked = self.call("check", "--path", "target.txt")
        self.assertEqual(proc.returncode, 7)
        self.assertFalse(blocked["allowed"])
        self.assertIn("target.txt", blocked["leaseConflict"]["conflictingPaths"])
        proc, done = self.call("done", "--task", task_id, expect=0)
        self.assertTrue(done["released"])
        _, after = self.call("check", "--path", "target.txt", expect=0)
        self.assertTrue(after["allowed"])

    def test_claim_with_missing_acquisition_receipt_releases_its_native_lock(self):
        actual_run = self._run_ps

        def drop_receipt(root, action, *args, **kwargs):
            completed = actual_run(root, action, *args, **kwargs)
            if action == "begin" and completed.returncode == 0:
                completed.stdout = ""
            return completed

        with mock.patch.object(self, "_run_ps", side_effect=drop_receipt):
            self.call("claim", "--agent", "devin", "--topic", "lost-receipt", "--path", "target.txt", expect=6)
        self.assertFalse((self.root / "__patch_drop__/source-edit-locks/lost-receipt.lock").exists())

    def test_claim_with_failed_claim_save_releases_its_native_lock(self):
        with mock.patch.object(_scope, "save_claim", side_effect=OSError("fixture save failure")):
            self.call("claim", "--agent", "devin", "--topic", "lost-save", "--path", "target.txt", expect=6)
        self.assertFalse((self.root / "__patch_drop__/source-edit-locks/lost-save.lock").exists())

    def test_claim_with_abnormal_native_exit_releases_its_published_lock(self):
        native = self._run_ps

        def terminate_after_publication(root, action, **kwargs):
            completed = native(root, action, **kwargs)
            if action == "begin" and completed.returncode == 0:
                completed.returncode = 9
                completed.stdout = ""
            return completed

        with mock.patch.object(self, "_run_ps", side_effect=terminate_after_publication):
            self.call("claim", "--agent", "devin", "--topic", "lost-child", "--path", "target.txt", expect=9)
        self.assertFalse((self.root / "__patch_drop__/source-edit-locks/lost-child.lock").exists())

    def test_second_writer_claim_on_same_path_is_rejected(self):
        self.claim(agent="codex")
        proc, row = self.call("claim", "--agent", "devin", "--path", "target.txt")
        self.assertEqual(proc.returncode, 7)
        self.assertFalse(row["acquired"])

    def test_disjoint_claims_coexist(self):
        first = self.claim(agent="codex")
        second = self.call("claim", "--agent", "devin", "--path", "other.txt",
                          "--purpose", "disjoint claim", expect=0)[1]
        self.assertTrue(second["acquired"])
        self.assertNotEqual(first["taskId"], second["taskId"])
        self.call("done", "--task", first["taskId"], expect=0)
        self.call("done", "--task", second["taskId"], expect=0)

    def test_feature_overlap_is_advisory_not_block(self):
        self.claim(agent="codex", extra=["--feature", "hint-paging"])
        proc, row = self.call("check", "--path", "other.txt",
                             "--feature", "hint-paging", expect=0)
        self.assertTrue(row["allowed"])
        kinds = {a["kind"] for a in row["advisories"]}
        self.assertIn("claim-overlap", kinds)
        hits = [a for a in row["advisories"] if a["kind"] == "claim-overlap"]
        self.assertEqual(hits[0]["features"], ["hint-paging"])

    def test_verify_detects_foreign_drift(self):
        claimed = self.claim()
        (self.root / "target.txt").write_text("foreign change\n")
        proc, row = self.call("verify", "--task", claimed["taskId"])
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse(row["verified"])
        self.assertEqual(row["reason"], "preimage-changed")
        self.call("abort", "--task", claimed["taskId"], expect=0)

    def test_abort_releases_and_marks_claim(self):
        claimed = self.claim()
        proc, row = self.call("abort", "--task", claimed["taskId"], expect=0)
        self.assertTrue(row["released"])
        _, shown = self.call("show", "--task", claimed["taskId"], expect=0)
        self.assertTrue(shown["claims"][0]["claim"]["released"])
        self.assertEqual(shown["claims"][0]["claim"]["releaseReason"], "abort")

    def test_heartbeat_renews(self):
        claimed = self.claim()
        proc, row = self.call("heartbeat", "--task", claimed["taskId"], expect=0)
        self.assertTrue(row["renewed"])
        self.call("done", "--task", claimed["taskId"], expect=0)

    def test_who_reports_lease_lifecycle(self):
        claimed = self.claim()
        _, who = self.call("who", expect=0)
        lease = next(l for l in who["leases"]
                     if l["topic"] == claimed["topic"])
        self.assertEqual(lease["lifecycle"], "live")
        mine = next(c for c in who["claims"] if c["taskId"] == claimed["taskId"])
        self.assertEqual(mine["leaseLifecycle"], "live")
        self.call("done", "--task", claimed["taskId"], expect=0)

    @staticmethod
    def _dotnet_ticks_iso(ticks):
        whole, remainder = divmod(int(ticks), 10**7)
        moment = datetime(1, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=whole)
        return moment.strftime("%Y-%m-%dT%H:%M:%S") + f".{remainder:07d}+00:00"

    def _bind_lease_owner(self, path, pid, ticks):
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc.update(ownerHostHash=hashlib.sha256(
            os.environ["COMPUTERNAME"].lower().encode()).hexdigest(),
            ownerProcessId=pid,
            ownerProcessStartedAtUtc=self._dotnet_ticks_iso(ticks))
        path.write_text(json.dumps(doc), encoding="utf-8")

    @unittest.skipUnless(os.name == "nt", "process probe is Windows-only")
    def test_process_start_ticks_marks_exited_process(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait(timeout=15)
        self.assertEqual(_scope._process_start_ticks(proc.pid), "exited")

    @unittest.skipUnless(os.name == "nt", "process probe is Windows-only")
    def test_expired_lease_with_live_owner_remains_live(self):
        ticks = _scope._process_start_ticks(os.getpid())
        self.assertIsInstance(ticks, int)
        path = self.foreign_lease("expired-live-owner", ["target.txt"], expired=True)
        self._bind_lease_owner(path, os.getpid(), ticks)
        _, who = self.call("who", "--all", "--no-cache", expect=0)
        row = next(l for l in who["leases"] if l["topic"] == "expired-live-owner")
        self.assertEqual(row["status"], "expired")
        self.assertEqual(row["ownerState"], "alive")
        self.assertEqual(row["lifecycle"], "live")

    @unittest.skipUnless(os.name == "nt", "process probe is Windows-only")
    def test_expired_lease_with_exited_owner_is_not_live(self):
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            ticks = _scope._process_start_ticks(proc.pid)
            self.assertIsInstance(ticks, int)
        finally:
            proc.terminate()
            proc.wait(timeout=15)
        path = self.foreign_lease("expired-exited-owner", ["target.txt"], expired=True)
        self._bind_lease_owner(path, proc.pid, ticks)
        _, who = self.call("who", "--all", "--no-cache", expect=0)
        row = next(l for l in who["leases"] if l["topic"] == "expired-exited-owner")
        self.assertEqual(row["status"], "expired")
        self.assertEqual(row["ownerState"], "dead")
        self.assertEqual(row["lifecycle"], "stale")

    def test_who_compact_folds_stale_leases_and_released_claims(self):
        # 기본 who는 compact: stale lease/released claim은 row 대신 개수로 접힌다.
        for i in range(30):
            self.foreign_lease(f"stale-{i:02d}", [f"stale/{i}.txt"])
        claimed = self.claim()
        _, who = self.call("who", expect=0)
        self.assertEqual(who["view"], "compact")
        self.assertEqual(who["leaseLifecycleCounts"]["stale"], 30)
        self.assertEqual(who["leaseLifecycleCounts"]["live"], 1)
        self.assertEqual([l["topic"] for l in who["leases"]], [claimed["topic"]])
        self.assertEqual(who["leasesOmitted"], 30)
        self.assertEqual(who["claimCounts"], {"open": 1, "released": 0, "total": 1})
        self.assertEqual(who["claimsOmitted"], 0)
        self.call("done", "--task", claimed["taskId"], expect=0)
        _, who = self.call("who", expect=0)
        self.assertEqual(who["claims"], [])
        self.assertEqual(who["claimsOmitted"], 1)
        self.assertEqual(who["claimCounts"], {"open": 0, "released": 1, "total": 1})
        self.assertEqual(who["leasesOmitted"], 30)

    def test_who_all_emits_every_row(self):
        for i in range(30):
            self.foreign_lease(f"stale-{i:02d}", [f"stale/{i}.txt"])
        claimed = self.claim()
        _, who = self.call("who", "--all", expect=0)
        self.assertEqual(who["view"], "all")
        self.assertEqual(len(who["leases"]), 31)
        self.assertEqual(who["leasesOmitted"], 0)
        self.assertEqual(sum(1 for l in who["leases"]
                             if l["lifecycle"] == "stale"), 30)
        self.call("done", "--task", claimed["taskId"], expect=0)

    def test_who_limit_caps_compact_rows(self):
        for i in range(5):
            self.foreign_lease(f"fresh-{i}", [f"fresh/{i}.txt"], expired=False)
        for i in range(30):
            self.foreign_lease(f"stale-{i:02d}", [f"stale/{i}.txt"])
        _, who = self.call("who", "--limit", "3", expect=0)
        self.assertEqual(len(who["leases"]), 3)
        self.assertTrue(all(l["lifecycle"] != "stale" for l in who["leases"]))
        self.assertEqual(who["leasesOmitted"], 32)
        self.assertEqual(who["limit"], 3)
        _, who = self.call("who", "--limit", "0", expect=0)
        self.assertEqual(who["leases"], [])
        self.assertEqual(who["leaseLifecycleCounts"]["stale"], 30)

    def test_usage_error_prints_examples_and_keeps_stdout_clean(self):
        proc = self._invoke_tool(
            lambda: _scope.main(["--root", str(self.root), "verify"]), self.env)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertIn("error: the following arguments are required", proc.stderr)
        self.assertIn("examples:", proc.stderr)
        self.assertIn("agent_scope_lease.py done --task", proc.stderr)
        self.assertLess(len(proc.stderr.splitlines()), 15)
        proc = self._invoke_tool(
            lambda: _scope.main(["--root", str(self.root), "who",
                                 "--limit", "abc"]), self.env)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertIn("invalid int value", proc.stderr)
        self.assertIn("examples:", proc.stderr)

    def test_claim_recovers_stale_lease_and_acquires(self):
        # A 세션이 end 없이 끝나 만료된 잔류 lease -> claim이 회수 후 begin 재시도.
        self.foreign_lease("dead-session", ["target.txt"], proven_dead=True)
        claimed = self.claim()
        self.assertTrue(claimed["acquired"])
        lock = (self.root / "__patch_drop__" / "source-edit-locks"
                / "dead-session.lock")
        self.assertFalse(lock.exists())
        quarantined = list((self.root / "__patch_drop__"
                            / "source-edit-quarantine").glob("*/lease/lease.json"))
        self.assertEqual(len(quarantined), 1)
        self.call("done", "--task", claimed["taskId"], expect=0)

    def test_claim_preserves_unknown_expired_owner_and_allows_nonoverlap(self):
        path = self.foreign_lease("unknown-session", ["target.txt"])
        before = path.read_bytes()
        proc, row = self.call("claim", "--agent", "devin", "--path", "target.txt")
        self.assertEqual(proc.returncode, 7)
        self.assertFalse(row["acquired"])
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse((self.root / "__patch_drop__" / "source-edit-quarantine").exists())
        _, other = self.call("claim", "--agent", "codex", "--path", "other.txt", expect=0)
        self.assertTrue(other["acquired"])
        self.assertEqual(path.read_bytes(), before)
        self.call("done", "--task", other["taskId"], expect=0)

    def test_claim_blocked_by_live_lease_does_not_reclaim(self):
        self.foreign_lease("live-session", ["target.txt"], expired=False)
        proc, row = self.call("claim", "--agent", "devin",
                              "--path", "target.txt")
        self.assertEqual(proc.returncode, 7)
        self.assertFalse(row["acquired"])
        # live lease는 회수되지 않고 release 요청만 남는다
        lock = (self.root / "__patch_drop__" / "source-edit-locks"
                / "live-session.lock")
        self.assertTrue(lock.is_dir())
        flow = row["leaseConflictAutoflow"]
        self.assertEqual(flow["staleReclaim"]["reclaimed"], [])

    def test_check_markdown_only_path_adds_guidance(self):
        (self.root / "docs").mkdir(exist_ok=True)
        (self.root / "docs" / "note.md").write_text("# note\n")
        proc, row = self.call("check", "--path", "docs/note.md", expect=0)
        self.assertTrue(row["allowed"])
        self.assertIn("journal+checkpoint", row["markdownGuidance"])

    def test_check_mixed_paths_skip_markdown_guidance(self):
        (self.root / "docs").mkdir(exist_ok=True)
        (self.root / "docs" / "note.md").write_text("# note\n")
        proc, row = self.call("check", "--path", "docs/note.md",
                              "--path", "target.txt", expect=0)
        self.assertNotIn("markdownGuidance", row)

    def test_claim_markdown_acquires_with_guidance(self):
        (self.root / "docs").mkdir(exist_ok=True)
        (self.root / "docs" / "note.md").write_text("# note\n")
        proc, row = self.call("claim", "--agent", "devin",
                              "--path", "docs/note.md", expect=0)
        self.assertTrue(row["acquired"])
        self.assertIn("journal+checkpoint", row["markdownGuidance"])
        self.call("done", "--task", row["taskId"], expect=0)

    def test_attach_to_existing_task_releases_all_claims(self):
        first = self.claim(agent="codex")
        proc, second = self.call("claim", "--agent", "devin",
                                "--task", first["taskId"], "--topic", "second-scope",
                                "--path", "other.txt", expect=0)
        self.assertTrue(second["acquired"])
        self.assertEqual(second["taskId"], first["taskId"])
        _, shown = self.call("show", "--task", first["taskId"], expect=0)
        self.assertEqual(len(shown["claims"]), 2)
        proc, aborted = self.call("abort", "--task", first["taskId"], expect=0)
        self.assertEqual(sorted(aborted["topics"]), sorted([first["topic"], "second-scope"]))
        _, shown = self.call("show", "--task", first["taskId"], expect=0)
        self.assertTrue(all(c["claim"]["released"] for c in shown["claims"]))

    def test_claim_failure_surfaces_ps1_reason(self):
        # exit 6 침묵 회귀 방지: 실패 마커 사유가 JSON과 journal에 남아야 한다.
        env = self.stub_env(
            "if ($args -contains 'begin') {\n"
            "  Write-Host '[source-edit-session][git-operation-active] "
            "topic=x repositoryWideHold=false'\n"
            "  exit 6\n"
            "}\n")
        proc, row = self.call("claim", "--agent", "devin", "--path", "target.txt",
                              "--purpose", "synthetic claim", env=env)
        self.assertEqual(proc.returncode, 6)
        self.assertFalse(row["acquired"])
        self.assertEqual(row["reason"], "git-operation-active")
        journal = json.loads(
            (self.root / "data" / "agent-handoff" / "codex-autonomy"
             / row["taskId"] / "journal.json").read_bytes())
        notes = [str(e.get("text", "")) for e in journal.get("events", [])]
        self.assertTrue(any("reason=git-operation-active" in t for t in notes),
                        notes)

    def test_claim_new_file_absent_target_then_verify(self):
        # sha256 null(생성 예정) claim → 세션 내 생성 후 verify가
        # preimage-changed로 오탐 기각하지 않아야 한다.
        proc, row = self.call("claim", "--agent", "devin",
                              "--path", "new_thing.py", expect=0)
        self.assertTrue(row["acquired"])
        target = next(t for t in row["targets"] if t["path"] == "new_thing.py")
        self.assertIsNone(target["sha256"])
        (self.root / "new_thing.py").write_text("# created inside session\n")
        proc, ver = self.call("verify", "--task", row["taskId"], expect=0)
        self.assertTrue(ver["verified"])
        self.call("done", "--task", row["taskId"], expect=0)

    def test_claim_exit6_overlap_reason_triggers_autoflow_and_retry(self):
        # exit 6 + source-target-overlap 사유도 autoflow 평가 → stale 회수 후
        # begin 재시도로 claim 완료. 회수는 quarantine+journal 증거로 판정한다.
        self.foreign_lease("dead-six", ["target.txt"], proven_dead=True)
        env = self.fail_once_env("source-target-overlap")
        proc, row = self.call("claim", "--agent", "devin", "--path", "target.txt",
                              "--purpose", "synthetic claim", env=env, expect=0)
        self.assertTrue(row["acquired"])
        self.assertFalse((self.root / "__patch_drop__" / "source-edit-locks"
                          / "dead-six.lock").exists())
        quarantined = list((self.root / "__patch_drop__"
                            / "source-edit-quarantine").glob("*/lease/lease.json"))
        self.assertEqual(len(quarantined), 1)
        journal = json.loads(
            (self.root / "data" / "agent-handoff" / "codex-autonomy"
             / row["taskId"] / "journal.json").read_bytes())
        notes = [str(e.get("text", "")) for e in journal.get("events", [])]
        self.assertTrue(any("lease-reclaimed" in t for t in notes), notes)
        self.call("done", "--task", row["taskId"], expect=0)

    def test_claim_exit6_preimage_changed_retries_with_fresh_manifest(self):
        # manifest 작성~begin 사이 대상 변동(preimage-changed)은 현재 바이트로
        # manifest를 다시 선언해 begin을 한 번 재시도한다.
        env = self.fail_once_env("preimage-changed")
        proc, row = self.call("claim", "--agent", "devin", "--path", "target.txt",
                              "--purpose", "synthetic claim", env=env, expect=0)
        self.assertTrue(row["acquired"])
        self.call("done", "--task", row["taskId"], expect=0)

    def test_done_missing_claim_cannot_report_release_or_close(self):
        claimed = self.claim()
        task_dir = self.root / _scope.BASE / claimed["taskId"]
        claim = _scope.claim_file(self.root, claimed["taskId"], claimed["topic"])
        claim.unlink()
        proc, row = self.call("done", "--task", claimed["taskId"],
                              "--close-result", "verified")
        self.assertEqual(proc.returncode, 6)
        self.assertFalse(row["released"])
        self.assertFalse(row["journalClose"]["closed"])
        self.assertEqual(json.loads((task_dir / "journal.json").read_bytes())["status"],
                         "in_progress")

    def test_done_expected_lease_id_limits_same_task_topic_replacement(self):
        claimed = self.claim()
        claim_file = _scope.claim_file(self.root, claimed["taskId"], claimed["topic"])
        old_id = json.loads(claim_file.read_bytes())["leaseId"]
        self.call("done", "--task", claimed["taskId"], expect=0)
        self.call("claim", "--agent", "devin", "--task", claimed["taskId"],
                  "--topic", claimed["topic"], "--path", "target.txt", expect=0)
        lease_file = self.root / "__patch_drop__/source-edit-locks" / (claimed["topic"] + ".lock") / "lease.json"
        before = lease_file.read_bytes()
        proc, row = self.call("done", "--task", claimed["taskId"], "--topic", claimed["topic"],
                              "--lease-id", old_id)
        self.assertEqual(proc.returncode, 6)
        self.assertFalse(row["released"])
        self.assertEqual(lease_file.read_bytes(), before)

    def test_done_exit_zero_with_live_lease_preserves_claim_and_journal(self):
        claimed = self.claim()
        path = _scope.claim_file(self.root, claimed["taskId"], claimed["topic"])
        before = path.read_bytes()
        fake = SimpleNamespace(returncode=0, stdout="", stderr="")
        original = self._run_ps

        def exit_zero(root, action, **kwargs):
            return fake if action == "end" else original(root, action, **kwargs)

        with mock.patch.object(self, "_run_ps", exit_zero):
            proc, row = self.call("done", "--task", claimed["taskId"],
                                  "--close-result", "verified")
        self.assertEqual(proc.returncode, 6)
        self.assertFalse(row["released"])
        self.assertFalse(row["journalClose"]["closed"])
        self.assertEqual(path.read_bytes(), before)

    def test_done_cannot_assume_release_on_incomplete_inventory(self):
        claimed = self.claim()
        path = _scope.claim_file(self.root, claimed["taskId"], claimed["topic"])
        path.unlink()
        with mock.patch.object(_scope, "lease_summary", return_value={"sourceLeases": []}):
            proc, receipt = self.call("done", "--task", claimed["taskId"],
                                      "--close-result", "verified")
        self.assertEqual(proc.returncode, 6)
        self.assertFalse(receipt["released"])
        self.assertNotIn("alreadyReleased", receipt)
        self.assertFalse(receipt["journalClose"]["closed"])


    def test_done_corrupt_claim_cannot_close(self):
        claimed = self.claim()
        path = _scope.claim_file(self.root, claimed["taskId"], claimed["topic"])
        path.write_text("corrupt claim", encoding="utf-8")
        proc, row = self.call("done", "--task", claimed["taskId"],
                              "--close-result", "verified")
        self.assertEqual(proc.returncode, 6)
        self.assertFalse(row["released"])
        self.assertFalse(row["journalClose"]["closed"])

    def test_release_does_not_renew_or_end_successor_and_keeps_third_lease(self):
        first = self.claim()
        first_claim = _scope.claim_file(self.root, first["taskId"], first["topic"])
        first_record = json.loads(first_claim.read_bytes())
        other = self.foreign_lease("unrelated", ["other.txt"], expired=False)
        other_bytes = other.read_bytes()
        self.call("check", "--path", "target.txt", expect=7)
        _, blocked = self.call("claim", "--agent", "sol", "--topic", first["topic"],
                               "--path", "target.txt", expect=7)
        self.assertFalse(blocked["acquired"])
        self.call("done", "--task", first["taskId"], "--topic", first["topic"], expect=0)
        _, successor = self.call("claim", "--agent", "sol", "--task", blocked["taskId"],
                                 "--topic", first["topic"],
                                 "--path", "target.txt", expect=0)
        live = self.root / "__patch_drop__/source-edit-locks" / (first["topic"] + ".lock") / "lease.json"
        live_bytes = live.read_bytes()
        self.assertNotEqual(first_record["leaseId"], json.loads(live_bytes)["leaseId"])
        proc = self._run_ps(self.root, "heartbeat", topic=first["topic"],
                            owner=first_record["ownerId"], fingerprint=first["fingerprint"])
        self.assertEqual(proc.returncode, 3)
        proc = self._run_ps(self.root, "end", topic=first["topic"],
                            owner=first_record["ownerId"], fingerprint=first["fingerprint"])
        self.assertEqual(proc.returncode, 3)
        self.assertEqual(live.read_bytes(), live_bytes)
        self.call("verify", "--task", successor["taskId"], expect=0)
        (self.root / "target.txt").write_text("fixture successor edit\n", encoding="utf-8")
        self.call("done", "--task", successor["taskId"], "--topic", first["topic"], expect=0)
        self.call("check", "--path", "target.txt", expect=0)
        self.assertEqual(other.read_bytes(), other_bytes)


    def test_done_retries_journal_close_after_release_only(self):
        claimed = self.claim()
        journal_path = (self.root / "data" / "agent-handoff" / "codex-autonomy"
                        / claimed["taskId"] / "journal.json")
        self.call("done", "--task", claimed["taskId"], expect=0)
        self.assertEqual(json.loads(journal_path.read_bytes())["status"], "in_progress")

        _, row = self.call("done", "--task", claimed["taskId"],
                           "--close-result", "verified", expect=0)
        journal = json.loads(journal_path.read_bytes())
        self.assertEqual(journal["status"], "closed")
        self.assertEqual(journal["result"], "verified")
        self.assertTrue(row["released"])
        self.assertTrue(row["alreadyReleased"])
        self.assertTrue(row["journalClose"]["closed"])
        self.assertEqual(row["journalClose"]["exitCode"], 0)
        self.assertEqual(row["journalClose"]["requestedResult"], "verified")

    def test_done_reports_journal_close_failure_after_own_release(self):
        claimed = self.claim()
        foreign_path = self.foreign_lease("foreign-close-failure", ["other.txt"],
                                          expired=False)
        foreign_bytes = foreign_path.read_bytes()
        failure_tool = self.root / "journal_close_failure.py"
        failure_tool.write_text(
            "import json, runpy, sys\n"
            "if 'close' in sys.argv:\n"
            "    print(json.dumps({'status': 'error', 'reason': 'synthetic-close-denied'}))\n"
            "    sys.exit(9)\n"
            f"sys.path.insert(0, {str(ROOT / 'scripts')!r})\n"
            f"runpy.run_path({str(ROOT / 'scripts' / 'work_journal.py')!r}, run_name='__main__')\n",
            encoding="utf-8")
        # [WHY 2026-10-25] same JOURNAL_PY swap the old `-c` launcher did, but
        # in-process; run_journal still spawns failure_tool as a real child.
        with mock.patch.object(_scope, "JOURNAL_PY", failure_tool):
            proc = self._invoke_tool(
                lambda: _scope.main(["--root", str(self.root), "done", "--task",
                                     claimed["taskId"], "--close-result", "verified"]),
                self.env)
        self.assertEqual(proc.returncode, 6, proc.stdout + proc.stderr)
        row = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertTrue(row["released"])
        self.assertFalse(row["journalClose"]["closed"])
        self.assertEqual(row["journalClose"]["exitCode"], 9)
        self.assertEqual(row["journalClose"]["reason"], "synthetic-close-denied")
        _, shown = self.call("show", "--task", claimed["taskId"], expect=0)
        self.assertTrue(shown["claims"][0]["claim"]["released"])
        self.assertFalse((self.root / "__patch_drop__" / "source-edit-locks"
                          / f"{claimed['topic']}.lock").exists())
        self.assertEqual(foreign_path.read_bytes(), foreign_bytes)
        journal_path = (self.root / "data" / "agent-handoff" / "codex-autonomy"
                        / claimed["taskId"] / "journal.json")
        self.assertEqual(json.loads(journal_path.read_bytes())["status"], "in_progress")

    def test_done_matching_closed_result_leaves_journal_bytes_unchanged(self):
        claimed = self.claim()
        self.call("done", "--task", claimed["taskId"],
                  "--close-result", "verified", expect=0)
        journal_path = (self.root / "data" / "agent-handoff" / "codex-autonomy"
                        / claimed["taskId"] / "journal.json")
        before = journal_path.read_bytes()
        _, row = self.call("done", "--task", claimed["taskId"],
                           "--close-result", "verified", expect=0)
        self.assertTrue(row.get("journalClose", {}).get("closed"))
        self.assertTrue(row["journalClose"]["alreadyClosed"])
        self.assertEqual(row["journalClose"]["requestedResult"], "verified")
        self.assertEqual(journal_path.read_bytes(), before)

    def test_done_topic_close_waits_for_all_own_leases(self):
        # Check both a release+close and a close retry after a default topic release.
        for release_first in (False, True):
            claimed = self.claim()
            _, remaining = self.call("claim", "--agent", "devin",
                                     "--task", claimed["taskId"], "--topic", "remaining-scope",
                                     "--path", "other.txt", expect=0)
            journal_path = (self.root / "data" / "agent-handoff" / "codex-autonomy"
                            / claimed["taskId"] / "journal.json")
            remaining_lease = (self.root / "__patch_drop__" / "source-edit-locks"
                               / "remaining-scope.lock" / "lease.json")
            remaining_claim = journal_path.with_name("scope-claim-remaining-scope.json")
            lease_bytes, claim_bytes = remaining_lease.read_bytes(), remaining_claim.read_bytes()
            if release_first:
                _, released = self.call("done", "--task", claimed["taskId"],
                                        "--topic", claimed["topic"], expect=0)
                self.assertTrue(released["released"])
                self.assertEqual(json.loads(journal_path.read_bytes())["status"], "in_progress")
                self.assertFalse(json.loads(remaining_claim.read_bytes())["released"])
            for topic in (claimed["topic"], "unknown-topic"):
                with self.subTest(releaseFirst=release_first, topic=topic):
                    proc, row = self.call("done", "--task", claimed["taskId"],
                                          "--topic", topic, "--close-result", "verified")
                    self.assertEqual(proc.returncode, 6)
                    self.assertTrue(row["released"])
                    self.assertFalse(row["journalClose"]["closed"])
                    self.assertEqual(row["journalClose"]["reason"], "own-leases-remain")
                    self.assertIsNone(row["journalClose"]["exitCode"])
                    self.assertEqual(json.loads(journal_path.read_bytes())["status"], "in_progress")
            self.assertEqual(remaining_lease.read_bytes(), lease_bytes)
            self.assertEqual(remaining_claim.read_bytes(), claim_bytes)
            _, closed = self.call("done", "--task", claimed["taskId"],
                                  "--topic", remaining["topic"], "--close-result", "verified",
                                  expect=0)
            self.assertTrue(closed["journalClose"]["closed"])
            self.assertEqual(json.loads(journal_path.read_bytes())["status"], "closed")
            self.assertFalse(remaining_lease.exists())

    def test_done_journal_close_has_guard_sized_subprocess_deadline(self):
        import importlib.util
        from types import SimpleNamespace
        from unittest.mock import patch

        claimed = self.claim()
        self.call("done", "--task", claimed["taskId"], expect=0)
        spec = importlib.util.spec_from_file_location("scope_deadline", TOOL)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        real_run = subprocess.run
        close_timeouts = []

        def guard_sized_run(command, **kwargs):
            if "close" in command:
                close_timeouts.append(kwargs["timeout"])
                if kwargs["timeout"] < 120:
                    raise subprocess.TimeoutExpired(command, kwargs["timeout"])
            return real_run(command, **kwargs)

        args = SimpleNamespace(task=claimed["taskId"], close_result="verified",
                               summary=None, check_evidence=False)
        with patch.object(module.subprocess, "run", side_effect=guard_sized_run):
            receipt = module.release_journal_close(self.root, args, False, "done")
        self.assertTrue(receipt["closed"])
        self.assertEqual(close_timeouts, [120])
        journal_path = (self.root / "data" / "agent-handoff" / "codex-autonomy"
                        / claimed["taskId"] / "journal.json")
        self.assertEqual(json.loads(journal_path.read_bytes())["status"], "closed")

    def test_help_cp949_does_not_crash(self):
        env = os.environ.copy()
        env['PYTHONIOENCODING'] = 'cp949'
        env.pop('PYTHONUTF8', None)
        proc = subprocess.run(
            [sys.executable, '-B', str(TOOL), '--help'],
            env=env, capture_output=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn(b'UnicodeEncodeError', proc.stderr)
        self.assertNotIn(b'UnicodeEncodeError', proc.stdout)



    def test_reclaim_targets_append_nargs_groups_are_flattened(self):
        # --targets is action=append + nargs=+ -> list of lists; forwarding to
        # autoflow must flatten or subprocess.run raises TypeError (exit 6).
        self.foreign_lease("stale-targets", ["target.txt"])
        proc, row = self.call("reclaim", "--targets", "target.txt", "other.txt",
                              "--targets", "sub/dir", "--dry-run")
        self.assertEqual(proc.returncode, 0,
                         f"rc={proc.returncode} out={proc.stdout} err={proc.stderr[-400:]}")
        self.assertEqual(row["action"], "reclaim")
        self.assertEqual(sorted(row["targets"]),
                         ["other.txt", "sub/dir", "target.txt"])
        skipped = {s["topic"]: s["reason"] for s in row["skipped"]}
        # An unbound PID never proves the owner has exited, regardless of lease age.
        self.assertEqual(skipped.get("stale-targets"),
                         "owner-state-unverifiable")
        self.assertTrue((self.root / "__patch_drop__/source-edit-locks/stale-targets.lock/lease.json").is_file())

    def test_run_ps_hides_console_window_and_devnull_stdin(self):
        # W14: every helper child (pwsh/python) must not pop a console window
        # and must not inherit the caller's stdin on Windows.
        captured = {}

        def spy(cmd, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch.object(_scope.subprocess, "run", side_effect=spy):
            _scope.run_ps(self.root, "status", want_json=True)
        if os.name == "nt":
            self.assertEqual(captured.get("creationflags"),
                             _scope.subprocess.CREATE_NO_WINDOW)
            self.assertEqual(captured.get("stdin"), _scope.subprocess.DEVNULL)
        else:
            self.assertNotIn("creationflags", captured)

    def test_run_journal_also_hides_console_window(self):
        captured = {}

        def spy(cmd, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(returncode=0, stdout="{}", stderr="")

        with mock.patch.object(_scope.subprocess, "run", side_effect=spy):
            _scope.run_journal(self.root, "list")
        if os.name == "nt":
            self.assertEqual(captured.get("creationflags"),
                             _scope.subprocess.CREATE_NO_WINDOW)
            self.assertEqual(captured.get("stdin"), _scope.subprocess.DEVNULL)

    def _counting_summary_rows(self):
        calls = []
        real = _scope._summary_rows

        def counting(root):
            calls.append(1)
            return real(root)

        return calls, counting

    def test_who_serves_second_call_from_snapshot(self):
        # W14: unchanged lockDir fingerprint -> second who reuses the snapshot
        # (no _summary_rows rescan) and emits identical rows.
        self.foreign_lease("snap-stale", ["stale/x.txt"])
        _, first = self.call("who", "--all", expect=0)
        calls, counting = self._counting_summary_rows()
        with mock.patch.object(_scope, "_summary_rows", side_effect=counting):
            _, second = self.call("who", "--all", expect=0)
        self.assertEqual(calls, [])
        self.assertEqual(first, second)

    def test_snapshot_invalidates_when_lockdir_changes(self):
        self.call("who", expect=0)  # writes the empty snapshot
        self.foreign_lease("snap-new", ["fresh/y.txt"])
        calls, counting = self._counting_summary_rows()
        with mock.patch.object(_scope, "_summary_rows", side_effect=counting):
            _, who = self.call("who", "--all", expect=0)
        self.assertTrue(calls)  # new lock dir -> fingerprint mismatch -> rescan
        self.assertIn("snap-new", [l["topic"] for l in who["leases"]])

    def test_who_no_cache_bypasses_snapshot(self):
        self.call("who", expect=0)
        calls, counting = self._counting_summary_rows()
        with mock.patch.object(_scope, "_summary_rows", side_effect=counting):
            self.call("who", "--no-cache", expect=0)
        self.assertTrue(calls)

    def test_check_conflict_verdict_served_from_snapshot(self):
        self.foreign_lease("live-block", ["target.txt"], expired=False)
        self.call("who", expect=0)  # warms the snapshot with the live lease
        calls, counting = self._counting_summary_rows()
        with mock.patch.object(_scope, "_summary_rows", side_effect=counting):
            proc, row = self.call("check", "--path", "target.txt")
        self.assertEqual(proc.returncode, 7)
        self.assertFalse(row["allowed"])
        self.assertEqual(calls, [])

    def test_snapshot_refresh_recomputes_time_varying_fields(self):
        llt = _scope._lease_lifetime_mod()
        if llt is None:
            self.skipTest("lease_lifetime module required")
        now = datetime.now(timezone.utc)
        past = (now - timedelta(minutes=5)).isoformat()
        future = (now + timedelta(minutes=5)).isoformat()
        rows = _scope._snapshot_refresh_rows(
            [{"topic": "t", "status": "active", "expiresAtUtc": past}],
            None, now, llt)
        self.assertEqual(rows[0]["status"], "expired")
        rows = _scope._snapshot_refresh_rows(
            [{"topic": "t", "status": "expired", "expiresAtUtc": future}],
            None, now, llt)
        self.assertEqual(rows[0]["status"], "active")

    def test_snapshot_refresh_reprobes_alive_owner(self):
        if os.name != "nt":
            self.skipTest("process probe is Windows-only")
        llt = _scope._lease_lifetime_mod()
        if llt is None:
            self.skipTest("lease_lifetime module required")
        now = datetime.now(timezone.utc)
        # live pid + fake 2000 start ticks -> same verdict _owner_lifetime_fields
        # would give on a fresh scan (owner-pid-reused).
        rows = _scope._snapshot_refresh_rows(
            [{"topic": "t", "status": "active",
              "expiresAtUtc": (now + timedelta(hours=1)).isoformat(),
              "ownerState": "alive", "recoveryReason": "owner-alive",
              "ownerProcessId": os.getpid(),
              "ownerProcessStartedAtUtc": "2000-01-01T00:00:00+00:00"}],
            None, now, llt)
        self.assertEqual(rows[0]["ownerState"], "dead")
        self.assertEqual(rows[0]["recoveryReason"], "owner-pid-reused")
        # provably absent pid -> owner-process-exited.
        rows = _scope._snapshot_refresh_rows(
            [{"topic": "t", "status": "active",
              "expiresAtUtc": (now + timedelta(hours=1)).isoformat(),
              "ownerState": "alive", "recoveryReason": "owner-alive",
              "ownerProcessId": 2147483647,
              "ownerProcessStartedAtUtc": "2000-01-01T00:00:00+00:00"}],
            None, now, llt)
        self.assertEqual(rows[0]["ownerState"], "dead")
        self.assertEqual(rows[0]["recoveryReason"], "owner-process-exited")

    def test_trace_rotation_does_not_truncate_on_replace_failure(self):
        trace = self.root / _scope._TRACE_REL
        trace.parent.mkdir(parents=True, exist_ok=True)
        before = '{"seq":1}\n{"seq":2}\n'
        trace.write_text(before, encoding="utf-8")
        replace = os.replace
        def fail_rotation(source, target):
            if Path(target) == trace:
                raise PermissionError("busy")
            return replace(source, target)
        with mock.patch.object(_scope, "_TRACE_MAX_BYTES", 1), \
                mock.patch.object(_scope, "_TRACE_KEEP_LINES", 1), \
                mock.patch.object(_scope.os, "replace", side_effect=fail_rotation):
            _scope._trace(self.root, "rotation")
        lines = trace.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[:2], before.splitlines())
        self.assertEqual(json.loads(lines[2])["action"], "rotation")
        self.assertEqual(list(trace.parent.glob("*.tmp")), [])

    def test_trace_jsonl_records_call_and_keeps_stdout_json(self):
        self.call("who", expect=0)
        trace_path = self.root / "var" / "agent-leases" / "trace.jsonl"
        self.assertTrue(trace_path.is_file())
        rows = [json.loads(line) for line in
                trace_path.read_text(encoding="utf-8").splitlines()
                if line.strip()]
        calls = [r for r in rows
                 if r.get("event") == "call" and r.get("action") == "who"]
        self.assertTrue(calls)
        last = calls[-1]
        self.assertEqual(last["exitCode"], 0)
        self.assertIsInstance(last["durationMs"], int)
        self.assertIn("ts", last)
        # stdout stayed pure JSON: self.call already json-parsed it.

    def test_trace_records_nonzero_exit_and_error(self):
        self.foreign_lease("trace-live", ["target.txt"], expired=False)
        proc, _ = self.call("check", "--path", "target.txt")
        self.assertEqual(proc.returncode, 7)
        rows = [json.loads(line) for line in
                (self.root / "var" / "agent-leases" / "trace.jsonl")
                .read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertTrue(any(
            r.get("event") == "call" and r.get("action") == "check"
            and r.get("exitCode") == 7 for r in rows), rows)
        proc = self._invoke_tool(
            lambda: _scope.main(["--root", str(self.root), "show",
                                 "--task", "missing-task"]), self.env)
        self.assertEqual(proc.returncode, 6)
        rows = [json.loads(line) for line in
                (self.root / "var" / "agent-leases" / "trace.jsonl")
                .read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertTrue(any(
            r.get("event") == "call" and r.get("action") == "show"
            and r.get("exitCode") == 6 for r in rows), rows)


class AgentScopeLeaseStartupTests(unittest.TestCase):
    def test_native_transport_forwards_only_an_explicit_owner_pid(self):
        with mock.patch.object(subprocess, "run") as native:
            _scope.run_ps(ROOT, "begin", owner_process_id=12345)
            argv = native.call_args.args[0]
            self.assertEqual(argv[argv.index("-OwnerProcessId") + 1], "12345")
            _scope.run_ps(ROOT, "begin")
            self.assertNotIn("-OwnerProcessId", native.call_args.args[0])

    def test_import_keeps_path_setup_lexical(self):
        probe = (
            "import importlib.util,json,pathlib,sys\n"
            "def unexpected_path_io(*args, **kwargs):\n"
            "    raise AssertionError('filesystem path lookup during import')\n"
            "pathlib.Path.resolve = unexpected_path_io\n"
            "pathlib.Path.stat = unexpected_path_io\n"
            "pathlib.Path.lstat = unexpected_path_io\n"
            "spec=importlib.util.spec_from_file_location('scope_probe',sys.argv[1])\n"
            "module=importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(module)\n"
            "print(json.dumps([str(module.DEFAULT_ROOT),str(module.SESSION_PS1),"
            "str(module.JOURNAL_PY),str(module.AUTOFLOW_PY)]))"
        )
        proc = subprocess.run([sys.executable, "-B", "-c", probe, str(TOOL)],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout),
                         [str(ROOT), str(ROOT / "__patch_drop__" / "source_edit_session.ps1"),
                          str(ROOT / "scripts" / "work_journal.py"),
                          str(ROOT / "scripts" / "lease_conflict_autoflow.py")])

    def test_import_defers_command_specific_modules(self):
        probe = (
            "import importlib.util,json,sys; "
            "before=set(sys.modules); "
            "spec=importlib.util.spec_from_file_location('scope_probe',sys.argv[1]); "
            "module=importlib.util.module_from_spec(spec); "
            "spec.loader.exec_module(module); "
            "print(json.dumps(sorted((set(sys.modules)-before) & "
            "{'argparse','hashlib','tempfile','datetime'})))"
        )
        proc = subprocess.run([sys.executable, "-B", "-c", probe, str(TOOL)],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), [])

    def test_help_does_not_load_hashing_or_tempfile(self):
        probe = (
            "import importlib.util,sys; "
            "spec=importlib.util.spec_from_file_location('scope_probe',sys.argv[1]); "
            "module=importlib.util.module_from_spec(spec); "
            "spec.loader.exec_module(module); "
            "module.main(['--help'])"
        )
        proc = subprocess.run([sys.executable, "-B", "-X", "importtime", "-c",
                               probe, str(TOOL)], capture_output=True,
                              text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        imported = {line.rsplit("|", 1)[-1].strip()
                    for line in proc.stderr.splitlines() if "|" in line}
        self.assertTrue({"hashlib", "tempfile", "datetime"}.isdisjoint(imported), imported)

    def test_read_commands_json_flag_preserves_output_and_exit(self):
        journal = {"taskId": "sample", "status": "open", "events": []}
        with tempfile.TemporaryDirectory(prefix="awx-scope-json-") as folder, \
                contextlib.ExitStack() as stack:
            for name, value in (("lease_summary", {}), ("iter_claims", []),
                                ("iter_journals", []), ("task_claims", []),
                                ("iter_task_docs", [journal]), ("advisories_for", [])):
                stack.enter_context(mock.patch.object(_scope, name, return_value=value))
            stack.enter_context(mock.patch.object(
                subprocess, "run", side_effect=AssertionError("unexpected child")))
            stack.enter_context(mock.patch.object(
                Path, "write_text", side_effect=AssertionError("unexpected write")))
            for command in (["who"], ["check", "--feature", "sample"],
                            ["show", "--task", "sample"],
                            ["check"], ["show", "--task", "missing"]):
                results = []
                for args in (command, ["--json", *command], [*command, "--json"]):
                    stdout = io.StringIO()
                    with contextlib.redirect_stdout(stdout):
                        rc = _scope.main(["--root", folder, *args])
                    payload = json.loads(stdout.getvalue())
                    self.assertEqual(payload["schemaVersion"], _scope.SCHEMA)
                    results.append((rc, payload))
                self.assertEqual(results[0], results[1], command)
                self.assertEqual(results[0], results[2], command)


if __name__ == "__main__":
    unittest.main()
