"""Change-plane tests; every mutation happens inside a temporary root."""
import base64
import contextlib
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
TOOL = ROOT / "scripts" / "agent_change_plane.py"
LOCKS = Path("__patch_drop__") / "source-edit-locks"
STORE = Path("data") / "agent-handoff" / "change-plane"

sys.path.insert(0, str(ROOT / "scripts"))
# [WHY 2026-10-25] wave9: invoke the argparse tools in-process (one import +
# main(argv) under redirect_stdout/stderr, int exit) instead of spawning
# `python -B` per assertion (~95s suite -> dominated by interpreter startup).
# The pwsh facade stays real: run_ps inside agent_scope_lease still spawns
# source_edit_session.ps1 through the stub pointed at by AWX_SCOPE_SESSION_PS1.
import agent_change_plane as _change_plane
import agent_scope_lease as _scope
import work_journal as _work_journal

# [WHY 2026-10-26] wave29: residual wall after the wave9 in-proc
# conversion was the real `pwsh -File <session stub>` spawn per run_ps
# call. Verbatim lift of the proven test_agent_scope_lease recipe
# (persistent-host family f7bf0259/c1ec9f92/bed7b29d): one pwsh host
# per test serves each action in a FRESH nested runspace - exit codes
# surface via $LASTEXITCODE, Write-Host markers merge into the success
# stream like a real spawn's stdout, and stub-provided function
# overrides reset per call exactly as they do per process.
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


class AgentChangePlaneTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="awx-plane-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "__patch_drop__").mkdir()
        (self.root / "target.txt").write_text("user preimage\n")
        (self.root / "other.txt").write_text("other file\n")
        (self.root / "third.txt").write_text("third file\n")
        # Stub the process inventory like the lease tests do: an unrelated
        # live git.exe is otherwise a writer hazard for every root.
        stub = self.root / "session_stub.ps1"
        stub.write_text(
            "function Get-CimInstance { @() }\n"
            f"& '{ROOT / '__patch_drop__' / 'source_edit_session.ps1'}' @args\n"
            "exit $LASTEXITCODE\n",
            encoding="utf-8")
        self.env = {**os.environ, "AWX_SCOPE_SESSION_PS1": str(stub)}
        self.env.pop("PSModulePath", None)
        # wave29: one pwsh host per test, spawned lazily on the
        # first session action; same PSModulePath-free child env
        # as run_ps.
        self._host_ps1 = self.root / "pwsh_session_host.ps1"
        self._host_ps1.write_text(_HOST_PS1, encoding="utf-8")
        self._pwsh_host = None
        self._pwsh_lines = None
        self.addCleanup(self._stop_pwsh_host)
        # [WHY 2026-10-31] wave16 regen: run_journal children use the same
        # wave9 in-proc recipe as _invoke_tool - the real work_journal.main
        # still runs with identical argv/env, only without a python child
        # spawn. The pwsh run_ps path stays real through the wave29 host.
        patcher = mock.patch.object(_scope, "run_journal",
                                    self._run_journal_inproc)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _run_journal_inproc(self, root, *args, timeout=40):
        # Mirrors run_journal argv: [JOURNAL_PY, *args, --root, root].
        return self._invoke_tool(
            _work_journal.main, [*args, "--root", str(root)])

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
                timeout=75, recovery_lock=None):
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
        if manifest:
            cmd += ["-TargetManifest", str(manifest)]
        if fingerprint:
            cmd += ["-LeaseFingerprint", str(fingerprint)]
        if recovery_lock:
            cmd += ["-RecoveryLockName", str(recovery_lock)]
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

    def _invoke_tool(self, invoke, argv):
        # [WHY 2026-10-25] run a tool's argparse entry in this process:
        # patch.dict(clear=True) emulates the old env=self.env child env
        # (including the dropped PSModulePath), sys.argv is patched for tools
        # whose main() parses it, redirect_* captures stdout/stderr, and the
        # int return / SystemExit code stands in for the old returncode.
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch.object(sys, "argv", ["tool", *argv]), \
                mock.patch.object(_scope, "run_ps", self._run_ps), \
                contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            try:
                rc = invoke()
            except SystemExit as exc:
                code = exc.code
                rc = code if isinstance(code, int) else (0 if code is None else 2)
        return SimpleNamespace(
            returncode=rc, stdout=out.getvalue(), stderr=err.getvalue())

    def call(self, *args, expect=None):
        argv = ["--root", str(self.root), *args]
        proc = self._invoke_tool(lambda: _change_plane.main(argv), argv)
        if expect is not None:
            self.assertEqual(proc.returncode, expect,
                             f"{args}: rc={proc.returncode} out={proc.stdout} err={proc.stderr[-400:]}")
        return proc, json.loads(proc.stdout.strip().splitlines()[-1])

    def propose(self, agent="devin-a", task="task-a", path="target.txt", **kw):
        args = ["propose", "--agent", agent, "--task", task, "--path", path]
        for key, value in kw.items():
            flag = "--" + key.replace("_", "-")
            if isinstance(value, list):
                for item in value:
                    args += [flag, str(item)]
            else:
                args += [flag, str(value)]
        _, row = self.call(*args, expect=0)
        return row["intent"]

    def admit(self, intent_id, expect=0):
        return self.call("admit", "--intent", intent_id, expect=expect)[1]

    def lock_dirs(self):
        locks = self.root / LOCKS
        return {p.name for p in locks.glob("*.lock")} if locks.is_dir() else set()

    def events(self):
        return self.call("events", "--tail", "500", expect=0)[1]["events"]

    def intents_state(self):
        return json.loads(
            (self.root / STORE / "intents.json").read_text(encoding="utf-8"))

    def intent_row(self, intent_id):
        return [i for i in self.intents_state()["intents"]
                if i["intentId"] == intent_id][0]

    def journal(self, task, status="closed"):
        d = self.root / "data" / "agent-handoff" / "codex-autonomy" / task
        d.mkdir(parents=True, exist_ok=True)
        (d / "journal.json").write_text(json.dumps(
            {"schemaVersion": "awx.work_journal.v1", "taskId": task,
             "agent": "devin-a", "status": status, "events": []}),
            encoding="utf-8")

    def test_propose_admit_renew_seal_end_cycle(self):
        intent = self.propose()
        self.assertEqual(intent["state"], "proposed")
        self.assertIsNone(intent["fence"])
        admitted = self.admit(intent["intentId"])
        self.assertTrue(admitted["admitted"])
        self.assertEqual(admitted["fence"], "f-1")
        self.assertIn(intent["intentId"] + ".lock", self.lock_dirs())

        proc, _ = self.call("renew", "--intent", intent["intentId"],
                            "--fence", "f-999")
        self.assertEqual(proc.returncode, 3)
        _, renewed = self.call("renew", "--intent", intent["intentId"],
                               "--fence", "f-1", expect=0)
        self.assertTrue(renewed["renewed"])

        _, sealed = self.call("seal", "--intent", intent["intentId"],
                              "--fence", "f-1", expect=0)
        self.assertTrue(sealed["sealed"])
        _, released = self.call("end", "--intent", intent["intentId"],
                                "--fence", "f-1", expect=0)
        self.assertTrue(released["released"])
        self.assertNotIn(intent["intentId"] + ".lock", self.lock_dirs())
        kinds = [e["type"] for e in self.events()]
        self.assertEqual(kinds[0], "intent.proposed")
        self.assertIn("intent.admitted", kinds)
        self.assertIn("intent.renewed", kinds)
        self.assertIn("intent.sealed", kinds)
        self.assertIn("intent.released", kinds)

    def test_second_admit_same_path_blocked_without_begin(self):
        first = self.admit(self.propose(task="task-a")["intentId"])
        self.assertTrue(first["admitted"])
        second_intent = self.propose(agent="codex-b", task="task-b")
        proc, second = self.call("admit", "--intent", second_intent["intentId"])
        self.assertEqual(proc.returncode, 7)
        self.assertFalse(second["admitted"])
        # begin was never invoked for the blocked intent: no second lock dir
        self.assertNotIn(second_intent["intentId"] + ".lock", self.lock_dirs())
        self.assertEqual(len([d for d in self.lock_dirs()
                              if d.endswith(".lock")]), 1)
        types = [e["type"] for e in self.events()
                 if e.get("intentId") == second_intent["intentId"]]
        self.assertNotIn("intent.admitted", types)
        # one release_request event for this conflict fingerprint
        reqs = [e for e in self.events() if e["type"] == "release_request"]
        self.assertEqual(len(reqs), 1)
        self.assertEqual(reqs[0]["detail"]["fingerprint"],
                         second["conflictFingerprint"])

    def test_disjoint_paths_both_admit(self):
        first = self.admit(self.propose(task="task-a")["intentId"])
        second = self.admit(self.propose(agent="grok-b", task="task-b",
                                         path="other.txt")["intentId"])
        self.assertTrue(first["admitted"])
        self.assertTrue(second["admitted"])
        self.assertNotEqual(first["fence"], second["fence"])
        self.call("end", "--intent", first["intentId"], "--fence",
                  first["fence"], expect=0)
        self.call("end", "--intent", second["intentId"], "--fence",
                  second["fence"], expect=0)

    def test_expired_lease_still_blocks_and_never_unlocks(self):
        intent = self.propose(task="task-a")
        admitted = self.admit(intent["intentId"])
        self.assertTrue(admitted["admitted"])
        lease_name = admitted["lease"]["leaseName"]
        lease_path = self.root / LOCKS / lease_name / "lease.json"
        lease = json.loads(lease_path.read_text(encoding="utf-8"))
        past = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        lease["expiresAtUtc"] = past
        lease["expiresAt"] = past
        lease_path.write_text(json.dumps(lease), encoding="utf-8")

        _, status = self.call("status", expect=0)
        mine = [i for i in status["intents"]["items"]
                if i["intentId"] == intent["intentId"]]
        self.assertEqual(mine[0]["effectiveState"], "expired_lease")
        self.assertTrue((self.root / STORE / "LATEST.md").is_file())

        blocked_intent = self.propose(agent="cline-b", task="task-b")
        proc, blocked = self.call("admit", "--intent", blocked_intent["intentId"])
        self.assertEqual(proc.returncode, 7)
        self.assertFalse(blocked["admitted"])
        # expired lease is still on disk - the plane never force-unlocks
        self.assertTrue(lease_path.is_file())
        self.assertIn(lease_name, self.lock_dirs())

    def test_plan_emits_release_request_once_per_fingerprint(self):
        self.admit(self.propose(task="task-a")["intentId"])
        blocked = self.propose(agent="codex-b", task="task-b")
        proc, plan1 = self.call("plan")
        self.assertEqual(proc.returncode, 7)
        self.assertEqual(len(plan1["blocked"]), 1)
        fp = plan1["blocked"][0]["conflictFingerprint"]
        reqs = [e for e in self.events() if e["type"] == "release_request"]
        self.assertEqual(len(reqs), 1)
        proc, plan2 = self.call("plan")
        reqs = [e for e in self.events() if e["type"] == "release_request"]
        self.assertEqual(len(reqs), 1)
        self.assertEqual(reqs[0]["detail"]["fingerprint"], fp)

    def test_request_release_writes_owner_doc(self):
        owner_task = "owner-task-1"
        opened = self._invoke_tool(
            _work_journal.main,
            ["open", "--root", str(self.root), "--task-id", owner_task,
             "--agent", "codex-b", "--purpose", "owner task",
             "--scope", "target.txt"])
        self.assertEqual(opened.returncode, 0, opened.stdout + opened.stderr)
        self.admit(self.propose(task=owner_task)["intentId"])
        mine = self.propose(agent="devin-a", task="task-me")
        proc, out = self.call("request-release", "--intent", mine["intentId"],
                              expect=0)
        self.assertTrue(out["emitted"])
        doc = self.root / "data/agent-handoff/codex-autonomy" / owner_task / "LEASE_RELEASE_REQUEST.md"
        self.assertTrue(doc.is_file())
        proc, again = self.call("request-release", "--intent",
                                mine["intentId"], expect=0)
        self.assertFalse(again["emitted"])
        self.assertEqual(again.get("suppressed"), "already-requested")

    def test_surface_conflict_blocks_without_lease_write(self):
        first = self.propose(task="task-a", surface=["runtime"])
        self.admit(first["intentId"])
        second = self.propose(agent="codex-b", task="task-b",
                              path="other.txt", surface=["runtime"])
        proc, out = self.call("admit", "--intent", second["intentId"])
        self.assertEqual(proc.returncode, 7)
        self.assertEqual(out["reason"], "surface-conflict")
        self.assertNotIn(second["intentId"] + ".lock", self.lock_dirs())
        _, status = self.call("status", expect=0)
        self.assertEqual(status["owners"]["runtime"]["intentId"],
                         first["intentId"])
        self.assertIsNone(status["owners"]["build"])

    def test_preflight_field_projection(self):
        intent = self.propose(task="task-a", surface=["build"])
        self.admit(intent["intentId"])
        _, row = self.call("preflight", expect=0)
        plane = row["changePlane"]
        self.assertTrue(plane["present"])
        self.assertEqual(plane["activeIntents"], 1)
        self.assertEqual(plane["blockedCount"], 0)
        self.assertEqual(plane["buildOwner"]["intentId"], intent["intentId"])
        self.assertIsNone(plane["runtimeOwner"])
        self.assertGreaterEqual(plane["lastEventSeq"], 2)

    def test_reconcile_supersedes_ghost_after_owner_close(self):
        owner = self.admit(self.propose(task="task-a")["intentId"])
        ghost = self.propose(agent="codex-b", task="task-b")
        proc, _ = self.call("admit", "--intent", ghost["intentId"])
        self.assertEqual(proc.returncode, 7)
        self.call("end", "--intent", owner["intentId"], "--fence",
                  owner["fence"], expect=0)
        _, dry = self.call("reconcile", "--dry-run", expect=0)
        self.assertEqual(dry["blockedBefore"], 1)
        self.assertIn(ghost["intentId"],
                      [e["intentId"] for e in dry["superseded"]])
        # dry-run mutates nothing
        self.assertEqual(self.intent_row(ghost["intentId"])["state"],
                         "blocked")
        _, run = self.call("reconcile", expect=0)
        self.assertEqual(run["blockedAfter"], 0)
        self.assertIn(ghost["intentId"],
                      [e["intentId"] for e in run["superseded"]])
        self.assertEqual(self.intent_row(ghost["intentId"])["state"],
                         "superseded")
        kinds = [e["type"] for e in self.events()
                 if e.get("intentId") == ghost["intentId"]]
        self.assertIn("intent.superseded", kinds)
        receipts = list((self.root / STORE).glob("reconcile-receipt-*.json"))
        self.assertTrue(receipts)

    def test_reconcile_keeps_blocked_when_live_lock_remains(self):
        owner = self.admit(self.propose(task="task-a")["intentId"])
        ghost = self.propose(agent="codex-b", task="task-b")
        proc, _ = self.call("admit", "--intent", ghost["intentId"])
        self.assertEqual(proc.returncode, 7)
        _, dry = self.call("reconcile", "--dry-run", expect=0)
        self.assertIn(ghost["intentId"],
                      [e["intentId"] for e in dry["stillBlocked"]])
        _, run = self.call("reconcile", expect=0)
        self.assertEqual(run["blockedAfter"], 1)
        self.assertEqual(self.intent_row(ghost["intentId"])["state"],
                         "blocked")
        # the live lease is never touched
        self.assertIn(owner["lease"]["leaseName"], self.lock_dirs())
        kinds = [e["type"] for e in self.events()
                 if e.get("intentId") == ghost["intentId"]]
        self.assertNotIn("intent.superseded", kinds)

    def test_reconcile_revives_intent_with_open_owner_journal(self):
        owner = self.admit(self.propose(task="task-a")["intentId"])
        self.journal("task-b", status="in_progress")
        ghost = self.propose(agent="codex-b", task="task-b")
        proc, _ = self.call("admit", "--intent", ghost["intentId"])
        self.assertEqual(proc.returncode, 7)
        self.call("end", "--intent", owner["intentId"], "--fence",
                  owner["fence"], expect=0)
        _, run = self.call("reconcile", expect=0)
        self.assertIn(ghost["intentId"],
                      [e["intentId"] for e in run["revived"]])
        self.assertEqual(self.intent_row(ghost["intentId"])["state"],
                         "proposed")
        admitted = self.admit(ghost["intentId"])
        self.assertTrue(admitted["admitted"])

    def test_status_auto_reconciles_ghosts(self):
        owner = self.admit(self.propose(task="task-a")["intentId"])
        ghost = self.propose(agent="codex-b", task="task-b")
        self.call("admit", "--intent", ghost["intentId"])
        self.call("end", "--intent", owner["intentId"], "--fence",
                  owner["fence"], expect=0)
        _, status = self.call("status", expect=0)
        row = [i for i in status["intents"]["items"]
               if i["intentId"] == ghost["intentId"]][0]
        self.assertEqual(row["state"], "superseded")
        self.assertIn(ghost["intentId"],
                      [e["intentId"]
                       for e in status["reconcile"]["superseded"]])

    def test_end_rejects_replay_after_release(self):
        intent = self.propose(task="task-a")
        admitted = self.admit(intent["intentId"])
        self.call("end", "--intent", intent["intentId"], "--fence",
                  admitted["fence"], expect=0)
        proc, row = self.call("end", "--intent", intent["intentId"],
                              "--fence", admitted["fence"])
        self.assertEqual(proc.returncode, 3)
        self.assertIn("not-live", row["reason"])


if __name__ == "__main__":
    unittest.main()
