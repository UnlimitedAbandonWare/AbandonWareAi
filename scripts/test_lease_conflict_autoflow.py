"""lease_conflict_autoflow fixture tests — every mutation inside a temp repo.

Real repo files are never touched: --root points at a fabricated checkout and
the source-edit session ps1 runs with -Root <fixture>. Powershell-dependent
cases are skipped where powershell is unavailable.
"""
import base64
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from datetime import datetime, timedelta, timezone

ROOT = Path(__file__).resolve().parents[1]
# [WHY 2026-10-25] `python -m unittest scripts/test_...py`로 실행하면 scripts/가
# sys.path에 없어 `import lease_conflict_autoflow`가 실패한다(직접 실행과
# 모듈 실행 양쪽을 지원하기 위해 스크립트 디렉터리를 선등록).
sys.path.insert(0, str(Path(__file__).resolve().parent))
TOOL = ROOT / "scripts" / "lease_conflict_autoflow.py"
SESSION = ROOT / "__patch_drop__" / "source_edit_session.ps1"
BASE = "data/agent-handoff/codex-autonomy"
NOW = datetime.now(timezone.utc)
# [WHY 2026-10-25] wave11: 49회의 `python -B` 스폰(개당 ~1.5s 인터프리터 기동)이
# 이 스위트 97s의 대부분이었다. test_agent_change_plane.py wave9 레시피와 같은
# 계약으로 flow.main(argv)을 같은 프로세스에서 호출한다. 모듈은 무상태라
# 호출 간 오염이 없고, 내부 pwsh 호출(source_edit_session.ps1)은 그대로 실제
# subprocess로 남아 세션 경로의 검증 강도는 변하지 않는다.
import lease_conflict_autoflow as flow

# [WHY 2026-10-26] wave21: instrumented run shows the residual wall is the
# real `pwsh -File <session>` spawn per scope.run_ps call inside the
# in-proc flow.main path (measured n=84, ~27.3s of 64.7s, ~42%). _run_ps
# keeps ONE pwsh host for the whole file and serves each action in a
# FRESH nested runspace — same recipe as test_agent_scope_lease.py
# (wave19): exit codes surface via $LASTEXITCODE, info-stream markers
# merge into stdout like a real spawn, per-call function/env state resets
# with the runspace. The 5 self.ps() `powershell -Command` probes stay
# real subprocesses on purpose.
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

_PWSH = (r"C:\Users\nninn\.cache\codex-runtimes\codex-primary-runtime"
         r"\dependencies\native\powershell\pwsh.exe")
_pwsh_host = None
_pwsh_lines = None
_pwsh_host_ps1 = None
_pwsh_lock = threading.Lock()


def _pwsh_host_path():
    global _pwsh_host_ps1
    if _pwsh_host_ps1 is None:
        fd, name = tempfile.mkstemp(prefix="awx-lca-host-", suffix=".ps1")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(_HOST_PS1)
        _pwsh_host_ps1 = Path(name)
    return _pwsh_host_ps1


def _drain_pwsh(proc, lines):
    for line in proc.stdout:
        lines.put(line)
    lines.put(None)


def _stop_pwsh_host():
    global _pwsh_host
    proc = _pwsh_host
    _pwsh_host = None
    if proc and proc.poll() is None:
        try:
            proc.stdin.close()
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


def _run_ps(root, action, topic=None, owner=None, manifest=None,
            fingerprint=None, ttl=None, task_id=None, want_json=False,
            timeout=75, recovery_lock=None):
    # In-proc twin of flow.scope.run_ps (same contract as the wave19
    # scope-lease twin): identical session-file/env/argv surface, but the
    # action runs in a nested runspace inside one shared pwsh host instead
    # of a fresh `pwsh -File` process per call.
    session = os.environ.get("AWX_SCOPE_SESSION_PS1") or str(flow.scope.SESSION_PS1)
    if not Path(session).is_file():
        raise flow.scope.ScopeError("source-edit-session-missing")
    cmd = [_PWSH, "-NoProfile", "-NonInteractive",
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
    global _pwsh_host, _pwsh_lines
    with _pwsh_lock:
        if _pwsh_host is None or _pwsh_host.poll() is not None:
            host_env = {key: value for key, value in os.environ.items()
                        if key.casefold() != "psmodulepath"}
            _pwsh_host = subprocess.Popen(
                [_PWSH, "-NoProfile", "-NonInteractive", "-File",
                 str(_pwsh_host_path())],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                errors="replace", env=host_env)
            _pwsh_lines = queue.Queue()
            threading.Thread(target=_drain_pwsh,
                             args=(_pwsh_host, _pwsh_lines),
                             daemon=True).start()
        req = {"file": base64.b64encode(session.encode("utf-8")).decode(),
               "args": [base64.b64encode(str(a).encode("utf-8")).decode()
                        for a in cmd[5:]]}
        line = base64.b64encode(
            json.dumps(req, ensure_ascii=True).encode("utf-8")).decode()
        try:
            _pwsh_host.stdin.write(line + "\n")
            _pwsh_host.stdin.flush()
            raw = _pwsh_lines.get(timeout=timeout)
        except (queue.Empty, BrokenPipeError, OSError):
            _stop_pwsh_host()
            raise flow.scope.ScopeError("session-timeout")
        if raw is None:
            _stop_pwsh_host()
            raise flow.scope.ScopeError("session-timeout")
    row = json.loads(raw)
    return SimpleNamespace(
        returncode=int(row.get("rc", 1)),
        stdout=base64.b64decode(row.get("stdout") or "").decode(
            "utf-8", errors="replace"),
        stderr=base64.b64decode(row.get("stderr") or "").decode(
            "utf-8", errors="replace"))


def sha(text):
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def iso(dt):
    return dt.isoformat()


def ps_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def run_tool(root, *args):
    # [WHY 2026-10-25] in-proc 호출: int return / SystemExit code가 예전 자식
    # returncode를 대신하고 redirect_*가 capture_output을 대신한다(stdout의
    # JSON 한 줄 계약은 동일). 자식과 같은 os.environ을 공유하므로 env 계약도
    # 동일하다.
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
            patch.object(flow.scope, "run_ps", _run_ps):
        try:
            rc = flow.main(["--root", str(root), *args])
        except SystemExit as exc:
            code = exc.code
            rc = code if isinstance(code, int) else (0 if code is None else 2)
    return SimpleNamespace(returncode=rc, stdout=out.getvalue(),
                           stderr=err.getvalue())


def run_tool_subprocess(root, *args):
    # [WHY 2026-10-25] 실제 CLI 진입 계약(python -B scripts/lease_conflict_autoflow.py
    # argv 파싱·파이프 stdout 형태)만 검증하는 스모크 경로. 나머지 호출은 전부
    # in-proc run_tool을 쓴다.
    return subprocess.run(
        [sys.executable, "-B", str(TOOL), "--root", str(root), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=90)


def last_json(proc):
    lines = [l for l in proc.stdout.splitlines() if l.strip().startswith("{")]
    return json.loads(lines[-1]) if lines else None


class Fixture:
    """Fabricated checkout: lock dir + owner journal + my journal."""

    def __init__(self, test):
        self.temp = tempfile.TemporaryDirectory(prefix="awx-autoflow-")
        test.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "__patch_drop__" / "source-edit-locks").mkdir(parents=True)
        (self.root / "target.txt").write_text("user preimage\n")
        (self.root / "other.txt").write_text("free target\n")

    def journal(self, task_id, status="in_progress", scope=None):
        directory = self.root / BASE / task_id
        directory.mkdir(parents=True, exist_ok=True)
        doc = {"schemaVersion": "awx.work_journal.v1", "taskId": task_id,
               "agent": "fixture-agent", "purpose": "fixture",
               "plannedScope": scope or [], "status": status, "result": None,
               "startedAtUtc": iso(NOW - timedelta(hours=1)),
               "updatedAtUtc": iso(NOW), "endedAtUtc": None, "events": []}
        (directory / "journal.json").write_text(json.dumps(doc), encoding="utf-8")
        return directory

    def claim(self, task_id, topic, lease_name, owner, fingerprint):
        directory = self.root / BASE / task_id
        directory.mkdir(parents=True, exist_ok=True)
        doc = {"schemaVersion": "awx.agent-scope-claim.v1", "taskId": task_id,
               "agent": "fixture-agent", "ownerId": owner, "topic": topic,
               "leaseName": lease_name, "fingerprint": fingerprint,
               "manifestHash": "0" * 64, "manifestPath": "",
               "targets": [], "reservePaths": [], "features": [], "regions": [],
               "purpose": "fixture", "ttlMinutes": 180,
               "claimedAtUtc": iso(NOW), "released": False,
               "releasedAtUtc": None, "releaseReason": None}
        (directory / f"scope-claim-{topic}.json").write_text(
            json.dumps(doc), encoding="utf-8")

    def lease(self, topic, targets, task_id, owner="fixture-owner",
              expired=False, heartbeat=False, heartbeat_expired=False,
              proven_dead=False):
        lease_id = hashlib.md5(("lease-" + topic).encode()).hexdigest()
        lock = self.root / "__patch_drop__" / "source-edit-locks" / f"{topic}.lock"
        lock.mkdir(parents=True, exist_ok=True)
        expiry = NOW - timedelta(hours=1) if expired else NOW + timedelta(hours=2)
        doc = {"schemaVersion": "awx.source_edit_session.lease.v1",
               "leaseId": lease_id, "taskIdHash": sha(task_id),
               "ownerHash": sha(owner), "ownerHostHash": sha("fixture-host"),
               "ownerProcessId": 0, "ownerProcessStartedAtUtc": "",
               "generatedAt": iso(NOW - timedelta(hours=2)),
               "startedAtUtc": iso(NOW - timedelta(hours=2)),
               "topic": topic, "role": "desktop", "ownerId": owner,
               "root": str(self.root), "expiresAtUtc": iso(expiry),
               "expiresAt": iso(expiry), "mutationAllowed": True,
               "targetCount": len(targets), "operation": "worktree-edit",
               "targetPaths": targets, "coordinationMode": "target-scoped"}
        if proven_dead:
            doc.update(ownerHostHash=sha(os.environ["COMPUTERNAME"].lower()),
                       ownerProcessId=2147483647,
                       ownerProcessStartedAtUtc=iso(NOW - timedelta(hours=2)))
        path = lock / "lease.json"
        path.write_text(json.dumps(doc), encoding="utf-8")
        fingerprint = hashlib.sha256(path.read_bytes()).hexdigest()
        if heartbeat or heartbeat_expired:
            # heartbeat_expired: 구조는 유효하지만 유효만료가 이미 지난 죽은 사이드카
            until = (NOW - timedelta(minutes=1) if heartbeat_expired
                     else NOW + timedelta(minutes=175))
            hb_dir = self.root / "__patch_drop__" / "source-edit-heartbeats"
            hb_dir.mkdir(parents=True, exist_ok=True)
            (hb_dir / f"{lease_id}.json").write_text(json.dumps({
                "leaseId": lease_id, "leaseFingerprint": fingerprint,
                "renewedAtUtc": iso(NOW - timedelta(minutes=5)),
                "expiresAtUtc": iso(until)}),
                encoding="utf-8")
        return path, fingerprint


class LeaseConflictAutoflowTests(unittest.TestCase):
    def setUp(self):
        self.fx = Fixture(self)
        self.owner_task = "exact-model-selection-9e8c3beb"
        self.my_task = "lease-autoflow-test-00000001"
        self.fx.journal(self.my_task)
        self.lease_path, _ = self.fx.lease(
            "exact-model-selection", ["main/java/x/llmrouteraspect.java"],
            self.owner_task)
        self.fx.journal(self.owner_task, status="in_progress")

    def test_scan_reports_overlap_owner_and_status(self):
        proc = run_tool(self.fx.root, "scan", "--targets",
                        "main/java/x/llmrouteraspect.java", "other.txt")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        row = last_json(proc)
        self.assertEqual(row["blockedTargets"], ["main/java/x/llmrouteraspect.java"])
        self.assertEqual(row["freeTargets"], ["other.txt"])
        lease = row["overlappingLeases"][0]
        self.assertEqual(lease["ownerTaskId"], self.owner_task)
        self.assertEqual(lease["status"], "active")
        self.assertIsNotNone(lease["ageSeconds"])

    def test_exact_owner_journal_outside_bounded_index(self):
        self.fx.journal(self.owner_task, status="closed")
        claim = {"leaseName": self.lease_path.parent.name, "taskId": self.owner_task}
        with patch.object(flow, "owner_index", return_value=([claim], {}, {})), \
                patch.object(flow, "session_status_rows", return_value=[]):
            rows, _, _ = flow.collect_leases(self.fx.root)
            self.assertEqual(rows[0]["ownerJournalStatus"], "closed")
            self.assertEqual(rows[0]["status"], "finishing")
            self.fx.journal(self.owner_task, status="in_progress")
            rows, _, _ = flow.collect_leases(self.fx.root)
            self.assertEqual(rows[0]["ownerJournalStatus"], "in_progress")
            # A different journal cannot turn this live owner into a finishing one.
            path = self.fx.root / BASE / self.owner_task / "journal.json"
            doc = json.loads(path.read_bytes())
            doc.update(taskId=self.my_task, status="closed")
            path.write_text(json.dumps(doc), encoding="utf-8")
            rows, _, _ = flow.collect_leases(self.fx.root)
            self.assertEqual(rows[0]["ownerJournalStatus"], "missing")

    def test_scan_overlaps_status_and_owner_index_without_changing_json(self):
        """Independent reads overlap while every fixture report field stays equal."""
        self.fx.lease("stale", ["target.txt"], "stale-owner", expired=True)
        self.fx.lease("heartbeat", ["other.txt"], "heartbeat-owner",
                      expired=True, heartbeat=True)
        orphan = self.fx.root / flow.LOCKS_DIR / "orphan.lock"
        orphan.mkdir()
        (orphan / "lease.json").write_text("invalid", encoding="utf-8")
        self.fx.claim(self.owner_task, "exact-model-selection",
                      self.lease_path.parent.name, "fixture-owner", "0" * 64)
        self.fx.journal(self.owner_task, status="closed")
        targets = ["main/java/x/llmrouteraspect.java", "target.txt", "other.txt"]
        with patch.object(flow, "utcnow", return_value=NOW), \
                patch.object(flow, "session_status_rows", return_value=[]):
            expected = flow.scan_report(self.fx.root, targets, self.my_task)
        self.assertEqual(expected["counts"]["lifecycle"],
                         {"live": 2, "orphan": 1, "stale": 1})
        self.assertEqual(expected["blockedTargets"], sorted(targets))

        index_started, status_started = threading.Event(), threading.Event()
        original_index = flow.owner_index

        def read_index(root):
            index_started.set()
            self.assertTrue(status_started.wait(3), "status must overlap index I/O")
            return original_index(root)

        def read_status(root):
            status_started.set()
            self.assertTrue(index_started.wait(3), "index must overlap status I/O")
            return []

        with patch.object(flow, "utcnow", return_value=NOW), \
                patch.object(flow, "owner_index", side_effect=read_index) as index, \
                patch.object(flow, "session_status_rows", side_effect=read_status) as status:
            actual = flow.scan_report(self.fx.root, targets, self.my_task)
        self.assertEqual(actual, expected)
        index.assert_called_once_with(self.fx.root)
        status.assert_called_once_with(self.fx.root)

    def test_scan_refreshes_status_and_owner_index_each_call(self):
        """No previous scan may hide a changed owner, journal, or heartbeat."""
        self.fx.lease("renewed", ["target.txt"], "renewed-owner", expired=True)
        targets = ["main/java/x/llmrouteraspect.java", "target.txt"]
        session = {"leaseId": json.loads(self.lease_path.read_bytes())["leaseId"],
                   "status": "expired", "ownerState": "unknown"}
        with patch.object(flow, "utcnow", return_value=NOW), \
                patch.object(flow, "owner_index", wraps=flow.owner_index) as index, \
                patch.object(flow, "session_status_rows",
                             side_effect=[[session], [{**session, "ownerState": "alive"}]]) as status:
            first = flow.scan_report(self.fx.root, targets)
            self.fx.journal(self.owner_task, status="closed")
            self.fx.lease("renewed", ["target.txt"], "renewed-owner",
                          expired=True, heartbeat=True)
            second = flow.scan_report(self.fx.root, targets)
        before = {r["topic"]: r for r in first["leases"]}
        after = {r["topic"]: r for r in second["leases"]}
        self.assertEqual(before["exact-model-selection"]["ownerState"], "unknown")
        self.assertEqual(after["exact-model-selection"]["ownerState"], "alive")
        self.assertEqual(after["exact-model-selection"]["status"], "finishing")
        self.assertEqual(before["renewed"]["lifecycle"], "stale")
        self.assertEqual(after["renewed"]["lifecycle"], "live")
        self.assertEqual(first["blockedTargets"], second["blockedTargets"])
        self.assertEqual(index.call_count, 2)
        self.assertEqual(status.call_count, 2)

    def test_scan_status_failure_keeps_unknown_owners_blocked(self):
        """A failed authoritative observer must retain conservative fallback."""
        with patch.object(flow.scope, "run_ps",
                          side_effect=flow.scope.ScopeError("session-timeout")):
            report = flow.scan_report(self.fx.root, ["main/java/x/llmrouteraspect.java"])
        self.assertFalse(report["sessionStatusObserved"])
        self.assertEqual(report["blockedTargets"], ["main/java/x/llmrouteraspect.java"])
        self.assertEqual(report["leases"][0]["ownerState"], "unknown")
        self.assertEqual(report["leases"][0]["recoveryReason"], "owner-evidence-needed")

    # [WHY 2026-10-25] --for-dot-compact: dot/Grok이 387KB scan JSON 대신
    # <=10줄 요약으로 claim/conflict를 확인하는 출력 경로를 고정한다.
    def test_scan_for_dot_compact_zero_claims(self):
        fx = Fixture(self)  # lease를 만들지 않은 새 fixture = 활성 claim 0
        proc = run_tool(fx.root, "scan", "--for-dot-compact")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = [l for l in proc.stdout.strip().splitlines() if l.strip()]
        self.assertLessEqual(len(lines), 10)
        self.assertTrue(lines[0].startswith("AWX_LEASE_COMPACT "))
        self.assertIn("ACTIVE_CLAIMS=0", lines[1])
        self.assertIn("CONFLICTS=0", lines[1])
        self.assertIn("STALE=0", lines[1])
        self.assertIn("FILES=[]", proc.stdout)

    def test_scan_for_dot_compact_active_claim(self):
        proc = run_tool(self.fx.root, "scan", "--for-dot-compact")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = proc.stdout.strip().splitlines()
        self.assertLessEqual(len(lines), 10)
        self.assertIn("ACTIVE_CLAIMS=1", proc.stdout)
        self.assertIn("CONFLICTS=0", proc.stdout)
        self.assertIn("main/java/x/llmrouteraspect.java", proc.stdout)
        self.assertIn("L exact-model-selection live", proc.stdout)

    def test_scan_for_dot_compact_conflict_lists_blocked_file(self):
        proc = run_tool(self.fx.root, "scan", "--for-dot-compact",
                        "--targets", "main/java/x/llmrouteraspect.java",
                        "other.txt")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = proc.stdout.strip().splitlines()
        self.assertLessEqual(len(lines), 10)
        self.assertIn("CONFLICTS=1", proc.stdout)
        self.assertIn("BLOCKED_TARGETS=1", proc.stdout)
        self.assertIn("blocked=main/java/x/llmrouteraspect.java", proc.stdout)

    def test_for_dot_compact_top_level_flag(self):
        proc = run_tool_subprocess(self.fx.root, "--for-dot-compact", "scan")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(proc.stdout.startswith("AWX_LEASE_COMPACT "))
        self.assertIn("ACTIVE_CLAIMS=1", proc.stdout)

    def test_scan_default_output_remains_single_line_json(self):
        proc = run_tool_subprocess(self.fx.root, "scan", "--targets", "other.txt")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len([l for l in proc.stdout.splitlines()
                              if l.strip()]), 1)
        self.assertEqual(last_json(proc)["action"], "scan")

    def test_expired_owner_with_closed_journal_is_finishing(self):
        self.fx.lease("done-task", ["done.txt"], "done-task-00000001",
                      expired=True)
        self.fx.journal("done-task-00000001", status="closed")
        proc = run_tool(self.fx.root, "scan", "--targets", "done.txt")
        row = last_json(proc)
        lease = next(r for r in row["overlappingLeases"] if r["topic"] == "done-task")
        self.assertEqual(lease["rawStatus"], "expired")
        self.assertEqual(lease["status"], "finishing")

    def test_plan_splits_and_prompts_once(self):
        args = ("plan", "--goal-files", "main/java/x/llmrouteraspect.java",
                "other.txt", "--task", self.my_task)
        first = last_json(run_tool(self.fx.root, *args))
        self.assertEqual(first["proceed_without"], ["other.txt"])
        self.assertEqual(first["blocked"], ["main/java/x/llmrouteraspect.java"])
        self.assertEqual(first["promptState"], "emitted")
        self.assertIn(self.owner_task, first["user_prompt"])
        # 사용자 중개 요청 문구 금지: 현황 보고 형식이다
        self.assertIn("live lease", first["user_prompt"])
        self.assertNotIn("전달해 주세요", first["user_prompt"])
        fp = first["conflictFingerprint"]
        marker = self.fx.root / "data/agent-handoff/lease-conflict-autoflow/prompted" / (fp + ".json")
        self.assertTrue(marker.is_file())
        second = last_json(run_tool(self.fx.root, *args))
        self.assertEqual(second["promptState"], "suppressed-already-emitted")
        self.assertIsNone(second["user_prompt"])
        # preview does not mark a fresh fingerprint (다른 소유자의 다른 충돌)
        self.fx.lease("other-owner", ["other2.txt"], "other-owner-task-0001")
        self.fx.journal("other-owner-task-0001", status="in_progress")
        preview = last_json(run_tool(
            self.fx.root, "plan", "--no-mark", "--goal-files",
            "other2.txt", "--task", self.my_task))
        self.assertEqual(preview["promptState"], "emitted")
        self.assertIsNotNone(preview["user_prompt"])
        self.assertFalse((self.fx.root / "data/agent-handoff/lease-conflict-autoflow/prompted"
                          / (preview["conflictFingerprint"] + ".json")).exists())

    def test_plan_execute_delivers_request_and_journal_and_preserves_lease(self):
        before = self.lease_path.read_bytes()
        proc = run_tool(self.fx.root, "plan", "--execute",
                        "--goal-files", "main/java/x/llmrouteraspect.java",
                        "other.txt", "--task", self.my_task)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        row = last_json(proc)
        request = self.fx.root / BASE / self.owner_task / "LEASE_RELEASE_REQUEST.md"
        self.assertTrue(request.is_file())
        text = request.read_text(encoding="utf-8")
        self.assertIn("forceRelease", text)
        self.assertIn(self.owner_task, text)
        releases = [a for a in row["auto_actions"] if a["action"] == "request-release"]
        self.assertEqual(len(releases), 1)
        self.assertTrue(releases[0]["written"])
        journal = json.loads((self.fx.root / BASE / self.my_task / "journal.json").read_text())
        conflicts = [e for e in journal["events"] if e["kind"] == "lease_conflict"]
        self.assertEqual(len(conflicts), 1)
        self.assertIn("continue_partial", conflicts[0]["text"])
        # expired/foreign lease는 절대 삭제되지 않는다
        self.assertEqual(self.lease_path.read_bytes(), before)

    def test_plan_all_blocked_exit_7(self):
        proc = run_tool(self.fx.root, "plan", "--goal-files",
                        "main/java/x/llmrouteraspect.java")
        self.assertEqual(proc.returncode, 7)
        self.assertEqual(last_json(proc)["nextAction"], "WAIT")

    def test_plan_blocked_emits_wait_command(self):
        # W3: blocked 입력 → nextAction WAIT + 정확한 lease-wait 명령
        proc = run_tool(self.fx.root, "plan", "--goal-files",
                        "main/java/x/llmrouteraspect.java", "other.txt",
                        "--task", self.my_task)
        row = last_json(proc)
        self.assertEqual(row["nextAction"], "WAIT")
        self.assertEqual(row["waitCommand"],
                         "python -B scripts/codex_auto_unblock.py lease-wait "
                         "--paths main/java/x/llmrouteraspect.java "
                         "--max-min auto --enqueue --task "
                         + self.my_task)

    def test_plan_waited_free_emits_resume_checks(self):
        # Free is an acquisition opportunity, never write authority.
        proc = run_tool(self.fx.root, "plan", "--waited", "--goal-files",
                        "other.txt", "--task", self.my_task)
        row = last_json(proc)
        self.assertEqual(row["nextAction"], "RESUME")
        checks = row["resumeChecks"]
        self.assertEqual(len(checks), 5)
        blob = " ".join(checks)
        self.assertIn("SHA256", blob)
        self.assertIn("RED", blob)
        self.assertIn("begin", blob)
        self.assertTrue(checks[0].startswith("acquire-fresh:"))
        self.assertTrue(checks[1].startswith("compare-baseline:"))
        self.assertFalse(row["resumeAllowed"])
        self.assertEqual("fresh-acquisition-required", row["resumeStage"])

    def test_plan_waited_live_keeps_waiting_resume_when(self):
        # Repeated live observation rounds stay WAITING.
        proc = run_tool(self.fx.root, "plan", "--waited", "--goal-files",
                        "main/java/x/llmrouteraspect.java",
                        "--task", self.my_task)
        self.assertEqual(proc.returncode, 7)
        row = last_json(proc)
        self.assertEqual(row["nextAction"], "WAITING")
        self.assertEqual(len(row["resumeWhen"]), 1)
        rw = row["resumeWhen"][0]
        self.assertEqual(rw["topic"], "exact-model-selection")
        self.assertTrue(rw["leaseId"])
        self.assertTrue(rw["expiresAtUtc"])

    def test_plan_no_waited_free_stays_proceed(self):
        proc = run_tool(self.fx.root, "plan", "--goal-files", "other.txt",
                        "--task", self.my_task)
        row = last_json(proc)
        self.assertEqual(row["nextAction"], "proceed")
        self.assertIsNone(row["waitCommand"])
        self.assertIsNone(row["resumeWhen"])

    def test_owned_lease_requires_fingerprint_and_task_identity(self):
        lease = json.loads(self.lease_path.read_bytes())
        path = "main/java/x/llmrouteraspect.java"
        exact = {"leaseName": self.lease_path.parent.name, "taskId": self.owner_task,
                 "topic": "exact-model-selection", "leaseId": lease["leaseId"],
                 "fingerprint": hashlib.sha256(self.lease_path.read_bytes()).hexdigest()}
        cases = [
            ("exact", exact, True),
            ("same ID different fingerprint", dict(exact, fingerprint="0" * 64), False),
            ("same topic without ID or fingerprint", dict(exact, leaseId=None, fingerprint=None), False),
            ("same topic wrong task", dict(exact, taskId=self.my_task, leaseId=None), False),
        ]
        for scenario, claim, own in cases:
            with self.subTest(scenario=scenario), \
                    patch.object(flow.scope, "task_claims", return_value=[claim]):
                report = flow.scan_report(self.fx.root, [path], my_task=claim["taskId"])
                self.assertEqual(report["leases"][0]["ownLease"], own)
                self.assertEqual(report["blockedTargets"], [] if own else [path])
        self.lease_path.write_text(json.dumps(dict(lease, taskIdHash="broken")), encoding="utf-8")
        with patch.object(flow.scope, "task_claims", return_value=[dict(
                exact, fingerprint=hashlib.sha256(self.lease_path.read_bytes()).hexdigest())]):
            report = flow.scan_report(self.fx.root, [path], my_task=self.owner_task)
        self.assertEqual(report["blockedTargets"], [path])
        self.assertIsNone(report["leases"][0]["ownerTaskId"])

    def test_513th_journal_requires_exact_direct_claim(self):
        fx = Fixture(self)
        owner = "zzz-confirmed-owner"
        path = "other.txt"
        for index in range(512):
            task = f"bounded-{index:04}"
            fx.journal(task)
            fx.claim(task, task, task + ".lock", "fixture-owner", "0" * 64)
        fx.journal(owner)
        live, fingerprint = fx.lease("distinct-topic", [path], owner)
        fx.claim(owner, "distinct-topic", live.parent.name, "fixture-owner", fingerprint)
        claim_path = fx.root / BASE / owner / "scope-claim-distinct-topic.json"
        claim = json.loads(claim_path.read_bytes())
        claim["leaseId"] = json.loads(live.read_bytes())["leaseId"]
        claim_path.write_text(json.dumps(claim), encoding="utf-8")
        _, journals, _ = flow.owner_index(fx.root)
        self.assertNotIn(owner, journals)
        anonymous = flow.scan_report(fx.root, [path])
        self.assertEqual(anonymous["blockedTargets"], [path])
        self.assertIsNone(anonymous["leases"][0]["ownerTaskId"])
        self.assertEqual(anonymous["leases"][0]["ownerTaskIdBasis"], "unresolved-bounded-index")
        directed = flow.scan_report(fx.root, [path], my_task=owner)
        self.assertEqual(directed["leases"][0]["ownerTaskId"], owner)
        self.assertEqual(directed["leases"][0]["ownerJournalStatus"], "in_progress")
        self.assertTrue(directed["leases"][0]["ownLease"])
        claim_path.unlink()
        unresolved = flow.scan_report(fx.root, [path], my_task=owner)
        self.assertEqual(unresolved["blockedTargets"], [path])
        self.assertIsNone(unresolved["leases"][0]["ownerTaskId"])


    def test_owner_requires_current_lease_identity(self):
        path = "main/java/x/llmrouteraspect.java"
        active_id = json.loads(self.lease_path.read_bytes())["leaseId"]
        common = {"topic": "exact-model-selection", "leaseName": self.lease_path.parent.name}
        old = dict(common, taskId=self.my_task, leaseId="e" * 32, released=True)
        current = dict(common, taskId=self.owner_task, leaseId=active_id)
        for candidates in ([old, current], [current, old]):
            with self.subTest(old_first=candidates[0] is old), \
                    patch.object(flow, "owner_index", return_value=(candidates, {}, {})), \
                    patch.object(flow.scope, "task_claims", return_value=[old]):
                report = flow.scan_report(self.fx.root, [path], my_task=self.my_task)
                self.assertEqual(report["blockedTargets"], [path])
                self.assertEqual(report["overlappingLeases"][0]["ownerTaskId"], self.owner_task)

    def test_release_request_retargets_new_lease_without_overwriting_prior(self):
        args = ("request-release", "--task", self.owner_task,
                "--files", "main/java/x/llmrouteraspect.java")
        lease = json.loads(self.lease_path.read_bytes())
        old_id = lease["leaseId"]
        first = last_json(run_tool(self.fx.root, *args))
        second = last_json(run_tool(self.fx.root, *args))
        lease["leaseId"] = "d" * 32
        self.lease_path.write_text(json.dumps(lease), encoding="utf-8")
        third = last_json(run_tool(self.fx.root, *args))
        self.assertEqual([first["written"], second["written"], third["written"]],
                         [True, False, True])
        doc = (self.fx.root / third["path"]).read_text(encoding="utf-8")
        self.assertIn("d" * 32, doc)
        self.assertIn("--topic exact-model-selection --lease-id " + "d" * 32, doc)
        self.assertIn(old_id, doc)

    def legacy_release_section(self, path, lease):
        text = flow.release_doc_text(self.owner_task, [path], self.my_task,
                                     "a" * 16, [lease])
        scoped = (f"--topic {lease['topic']} --lease-id {lease['leaseId']}")
        return text.replace("확인된 소유 세션에서 ", "").replace(
            f" {scoped}`", "` 또는 `legacy PowerShell hint`")

    def test_legacy_release_section_upgrades_in_place_without_emitting(self):
        path = "main/java/x/llmrouteraspect.java"
        lease = flow.scan_report(self.fx.root, [path])["overlappingLeases"][0]
        other = dict(lease, leaseId="b" * 32)
        doc = self.fx.root / BASE / self.owner_task / flow.RELEASE_DOC
        unrelated = flow.release_doc_text(self.owner_task, ["other.txt"], self.my_task,
                                          "c" * 16, [other]).partition("\n\n")[2]
        old_text = self.legacy_release_section(path, lease)
        doc.write_text(old_text.rstrip() + "\n\n---\n\n" + unrelated, encoding="utf-8")
        with patch.object(flow, "bus_event_ref") as bus:
            first = flow.request_release(self.fx.root, self.owner_task, [path], leases=[lease])
            upgraded = doc.read_text(encoding="utf-8")
            second = flow.request_release(self.fx.root, self.owner_task, [path], leases=[lease])
        sections = upgraded.split("\n\n---\n\n")
        self.assertEqual(len(sections), 2)
        first_section, second_section = sections
        self.assertEqual(second_section.rstrip(), unrelated.rstrip())
        self.assertNotIn(f"done --task {self.owner_task}`", first_section)
        self.assertIn(f"--topic {lease['topic']} --lease-id {lease['leaseId']}`",
                      first_section)
        self.assertIn(f"requestedBy: `{self.my_task}`", first_section)
        self.assertIn(f"fingerprint: `{'a' * 16}`", first_section)
        self.assertEqual(doc.read_text(encoding="utf-8"), upgraded)
        self.assertTrue(first["alreadyPresent"])
        self.assertTrue(second["alreadyPresent"])
        self.assertFalse(first["written"])
        bus.assert_not_called()

    def test_legacy_release_dedup_cannot_combine_different_sections(self):
        path = "main/java/x/llmrouteraspect.java"
        lease = flow.scan_report(self.fx.root, [path])["overlappingLeases"][0]
        other = dict(lease, leaseId="b" * 32)
        doc = self.fx.root / BASE / self.owner_task / flow.RELEASE_DOC
        old_sections = (self.legacy_release_section("other.txt", lease).rstrip()
                        + "\n\n---\n\n"
                        + self.legacy_release_section(path, other).partition("\n\n")[2])
        doc.write_text(old_sections, encoding="utf-8")
        with patch.object(flow, "bus_event_ref", return_value="event-1") as bus:
            result = flow.request_release(self.fx.root, self.owner_task, [path], leases=[lease])
        sections = doc.read_text(encoding="utf-8").split("\n\n---\n\n")
        self.assertEqual(len(sections), 3)
        self.assertEqual("\n\n---\n\n".join(sections[:2]).rstrip(), old_sections.rstrip())
        self.assertIn(f"--topic {lease['topic']} --lease-id {lease['leaseId']}`", sections[2])
        self.assertTrue(result["written"])
        self.assertFalse(result["alreadyPresent"])
        bus.assert_called_once()

    def test_request_release_rejects_ambiguous_topic_owner(self):
        path = "main/java/x/llmrouteraspect.java"
        lease = flow.scan_report(self.fx.root, [path])["overlappingLeases"][0]
        other = dict(lease, leaseId="b" * 32, ownerTaskId=self.my_task)
        args = flow.build_parser().parse_args(
            ["request-release", "--task", lease["topic"], "--files", path])
        with patch.object(flow, "scan_report",
                          return_value={"overlappingLeases": [lease, other]}), \
                patch.object(flow, "request_release") as request:
            with self.assertRaisesRegex(flow.AutoflowError, "matching-owner-lease-not-observed"):
                flow.cmd_request_release(self.fx.root, args)
        request.assert_not_called()

    def test_release_request_does_not_expand_to_another_owner(self):
        proc = run_tool(self.fx.root, "request-release", "--task", self.my_task,
                        "--files", "main/java/x/llmrouteraspect.java")
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse((self.fx.root / BASE / self.my_task / flow.RELEASE_DOC).exists())

    def test_ensure_requests_replacement_once_with_monotonic_budget(self):
        path = "main/java/x/llmrouteraspect.java"
        old_report = flow.scan_report(self.fx.root, [path])
        old = old_report["overlappingLeases"][0]
        new = dict(old, leaseId="e" * 32, ownerTaskId=self.my_task)
        new_report = dict(old_report, overlappingLeases=[new])
        args = flow.build_parser().parse_args(
            ["ensure", "--targets", path, "--wait-seconds", "3", "--poll-seconds", "1"])
        counter = iter((10, 10, 11, 12, 13, 13))
        with patch.object(flow, "scan_report", side_effect=[old_report, old_report,
                                                          new_report, new_report]), \
                patch.object(flow.time, "monotonic", side_effect=lambda: next(counter)), \
                patch.object(flow.time, "sleep") as sleep, \
                patch.object(flow, "request_release", return_value={"written": True}) as request, \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(flow.cmd_ensure(self.fx.root, args), 7)
        self.assertEqual([c.kwargs["leases"][0]["leaseId"] for c in request.call_args_list],
                         [old["leaseId"], new["leaseId"]])
        self.assertEqual(sleep.call_count, 3)
        self.assertEqual(json.loads(output.getvalue())["waitedSeconds"], 3)

    def test_release_request_two_concurrent_generations_survive(self):
        from concurrent.futures import ThreadPoolExecutor

        path = "main/java/x/llmrouteraspect.java"
        lease = flow.scan_report(self.fx.root, [path])["overlappingLeases"][0]
        next_lease = dict(lease, leaseId="f" * 32)
        with patch.object(flow, "bus_event_ref", return_value=None), \
                ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(flow.request_release, self.fx.root, self.owner_task,
                                [path], leases=[row]) for row in (lease, next_lease)]
            results = [job.result(timeout=5) for job in jobs]
        self.assertTrue(all(result["written"] for result in results))
        requests = (self.fx.root / results[0]["path"]).read_text(encoding="utf-8")
        self.assertIn(lease["leaseId"], requests)
        self.assertIn(next_lease["leaseId"], requests)

    def test_unresolved_fallback_observation_is_not_receipt(self):
        path = "main/java/x/llmrouteraspect.java"
        known = flow.scan_report(self.fx.root, [path])["overlappingLeases"][0]
        with patch.object(flow, "bus_event_ref", return_value="evt") as bus:
            pending = flow.request_release(self.fx.root, "topic:exact-model-selection",
                                           [path], leases=[known])
            bus.assert_not_called()
            ready = flow.request_release(self.fx.root, self.owner_task, [path], leases=[known])
            repeat = flow.request_release(self.fx.root, self.owner_task, [path], leases=[known])
            self.assertEqual(bus.call_count, 1)
        self.assertTrue(pending["written"])
        self.assertEqual(pending["requestLocation"], "fallback")
        self.assertFalse(pending["receiptObserved"])
        self.assertTrue(ready["written"])
        self.assertFalse(ready["receiptObserved"])
        self.assertFalse(ready["releaseObserved"])
        self.assertFalse(repeat["written"])

    def test_request_release_idempotent(self):
        args = ("request-release", "--task", self.owner_task,
                "--files", "main/java/x/llmrouteraspect.java")
        first = last_json(run_tool(self.fx.root, *args))
        self.assertTrue(first["written"])
        second = last_json(run_tool(self.fx.root, *args))
        self.assertTrue(second["alreadyPresent"])
        request = self.fx.root / BASE / self.owner_task / "LEASE_RELEASE_REQUEST.md"
        self.assertEqual(request.read_text(encoding="utf-8").count("LEASE_RELEASE_REQUEST"), 1)

    def test_bus_event_ref_hidden_spawn_and_bounded_trace(self):
        bus = self.fx.root / "awx_device_bus.py"
        bus.write_text("", encoding="utf-8")
        fake = SimpleNamespace(returncode=0,
                               stdout='{"status":"queued","eventRef":"evt-9"}',
                               stderr="")
        with patch.object(flow, "BUS_PY", bus), \
                patch.object(flow.subprocess, "run", return_value=fake) as run_mock:
            trace = {}
            ref = flow.bus_event_ref(self.fx.root, "fp-1", "doc.md", trace)
        self.assertEqual("evt-9", ref)
        self.assertEqual(0, trace["exitCode"])
        kwargs = run_mock.call_args.kwargs
        self.assertTrue(kwargs.get("creationflags", 0)
                        & getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def test_bus_event_ref_failure_trace_stays_bounded(self):
        bus = self.fx.root / "awx_device_bus.py"
        bus.write_text("", encoding="utf-8")
        fake = SimpleNamespace(returncode=2, stdout="", stderr="emit boom " * 300)
        with patch.object(flow, "BUS_PY", bus), \
                patch.object(flow.subprocess, "run", return_value=fake):
            trace = {}
            self.assertIsNone(flow.bus_event_ref(self.fx.root, "fp", "doc.md", trace))
        self.assertEqual(2, trace["exitCode"])
        self.assertIn("emit boom", trace["errorMessage"])
        self.assertLessEqual(len(trace["errorMessage"]), 200)

    def test_bus_event_ref_spawn_error_is_traced(self):
        bus = self.fx.root / "awx_device_bus.py"
        bus.write_text("", encoding="utf-8")
        with patch.object(flow, "BUS_PY", bus), \
                patch.object(flow.subprocess, "run", side_effect=OSError("no-spawn")):
            trace = {}
            self.assertIsNone(flow.bus_event_ref(self.fx.root, "fp", "doc.md", trace))
        self.assertIsNone(trace["exitCode"])
        self.assertEqual("OSError", trace["errorMessage"])

    def test_request_release_carries_bounded_bus_trace(self):
        bus = self.fx.root / "awx_device_bus.py"
        bus.write_text("", encoding="utf-8")
        fake = SimpleNamespace(returncode=0,
                               stdout='{"status":"queued","eventRef":"evt-1"}',
                               stderr="")
        with patch.object(flow, "BUS_PY", bus), \
                patch.object(flow.subprocess, "run", return_value=fake):
            outcome = flow.request_release(
                self.fx.root, self.owner_task,
                ["main/java/x/llmrouteraspect.java"], requester=self.my_task)
        self.assertTrue(outcome["written"])
        self.assertEqual("evt-1", outcome["busEventRef"])
        self.assertEqual({"exitCode": 0, "errorMessage": None},
                         outcome["busEventTrace"])

    def test_unknown_owner_falls_back_to_release_requests_dir(self):
        self.fx.lease("orphan", ["orphan.txt"], "0" * 64)  # 해석 불가 taskIdHash
        proc = run_tool(self.fx.root, "plan", "--execute",
                        "--goal-files", "orphan.txt")
        row = last_json(proc)
        release = next(a for a in row["auto_actions"] if a["action"] == "request-release")
        self.assertTrue(release["unresolvedOwnerDir"])
        self.assertTrue((self.fx.root / release["path"]).is_file())

    def test_stale_expired_lease_is_reclaimed_and_freed(self):
        # A 세션이 end 없이 끝나 TTL이 만료된 잔류 lease의 회수 시나리오.
        self.fx.lease("dead-session", ["stale.txt"], "dead-task-000001",
                      expired=True, proven_dead=True)
        proc = run_tool(self.fx.root, "reclaim", "--targets", "stale.txt",
                        "--task", self.my_task)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        row = last_json(proc)
        self.assertEqual(row["counts"]["reclaimed"], 1)
        rec = row["reclaimed"][0]
        self.assertEqual(rec["state"], "quarantined")
        self.assertEqual(rec["reason"], "owner-process-exited")
        receipt = self.fx.root / rec["receipt"]
        self.assertTrue(receipt.is_file())
        self.assertEqual(json.loads(receipt.read_text())["state"], "quarantined")
        lock = self.fx.root / "__patch_drop__/source-edit-locks/dead-session.lock"
        self.assertFalse(lock.exists())
        # stale-reclaim 이벤트가 leaseId jsonl에 남는다
        events = self.fx.root / "__patch_drop__/source-edit-events"
        blob = "".join(p.read_text() for p in events.glob("*.jsonl"))
        self.assertIn('"event":"recover"', blob)
        # 내 journal에 AUTO:lease-reclaimed=<owner|reason> 한 줄
        journal = json.loads(
            (self.fx.root / BASE / self.my_task / "journal.json").read_text())
        notes = [e["text"] for e in journal["events"]
                 if e["kind"] == "lease_reclaim"]
        self.assertTrue(any("AUTO:lease-reclaimed=" in t for t in notes))
        scan = last_json(run_tool(self.fx.root, "scan", "--targets", "stale.txt"))
        self.assertEqual(scan["freeTargets"], ["stale.txt"])
        self.assertEqual(scan["blockedTargets"], [])

    def test_unknown_expired_owner_is_preserved_in_preview_and_execution(self):
        path, _ = self.fx.lease("unknown-expired", ["target.txt"],
                                "unknown-task", expired=True)
        before = path.read_bytes()
        for options in (("--dry-run",), ()):
            with self.subTest(options=options):
                row = last_json(run_tool(self.fx.root, "reclaim", "--targets",
                                         "target.txt", *options))
                self.assertEqual(row["counts"]["reclaimed"], 0)
                self.assertEqual(path.read_bytes(), before)
                self.assertFalse((self.fx.root / "__patch_drop__"
                                  / "source-edit-quarantine").exists())
        scan = last_json(run_tool(self.fx.root, "scan", "--targets",
                                  "target.txt", "other.txt"))
        self.assertEqual(scan["blockedTargets"], ["target.txt"])
        self.assertEqual(scan["freeTargets"], ["other.txt"])

    def test_corrupt_owner_is_preserved_even_with_include_orphan(self):
        lock = self.fx.root / "__patch_drop__/source-edit-locks/corrupt.lock"
        lock.mkdir()
        path = lock / "lease.json"
        path.write_bytes(b"{ invalid-owner")
        row = last_json(run_tool(self.fx.root, "reclaim", "--include-orphan"))
        self.assertEqual(row["counts"]["reclaimed"], 0)
        self.assertEqual(path.read_bytes(), b"{ invalid-owner")

    def test_live_lease_is_never_reclaimed(self):
        proc = run_tool(self.fx.root, "reclaim", "--targets",
                        "main/java/x/llmrouteraspect.java")
        row = last_json(proc)
        self.assertEqual(row["counts"]["reclaimed"], 0)
        self.assertEqual(row["skipped"][0]["reason"], "live-lease")
        self.assertTrue(self.lease_path.is_file())

    def test_expired_lease_with_live_heartbeat_stays_live(self):
        self.fx.lease("hb-live", ["hb.txt"], "hb-task-00000001",
                      expired=True, heartbeat=True)
        scan = last_json(run_tool(self.fx.root, "scan", "--targets", "hb.txt"))
        lease = next(r for r in scan["overlappingLeases"]
                     if r["topic"] == "hb-live")
        self.assertEqual(lease["lifecycle"], "live")
        self.assertTrue(lease["liveHeartbeat"])
        row = last_json(run_tool(self.fx.root, "reclaim", "--targets", "hb.txt"))
        self.assertEqual(row["counts"]["reclaimed"], 0)
        self.assertTrue((self.fx.root / "__patch_drop__/source-edit-locks/"
                         "hb-live.lock").is_dir())

    def test_expired_lease_with_dead_heartbeat_is_stale(self):
        self.fx.lease("hb-dead", ["hbd.txt"], "hbd-task-0000001",
                      expired=True, heartbeat_expired=True)
        scan = last_json(run_tool(self.fx.root, "scan", "--targets", "hbd.txt"))
        lease = next(r for r in scan["overlappingLeases"]
                     if r["topic"] == "hb-dead")
        self.assertEqual(lease["lifecycle"], "stale")
        self.assertEqual(lease["staleReason"], "stale-heartbeat-expired")

    def test_reclaim_proven_dead_within_old_grace(self):
        path, _ = self.fx.lease("fresh-expired", ["fresh.txt"],
                                "fresh-task-000001", expired=True, proven_dead=True)
        doc = json.loads(path.read_text())
        doc["expiresAtUtc"] = iso(datetime.now(timezone.utc) - timedelta(seconds=30))
        doc["expiresAt"] = doc["expiresAtUtc"]
        path.write_text(json.dumps(doc), encoding="utf-8")
        row = last_json(run_tool(self.fx.root, "reclaim",
                                 "--targets", "fresh.txt"))
        self.assertEqual(row["counts"]["reclaimed"], 1)
        self.assertEqual(row["reclaimed"][0]["state"], "quarantined")
        self.assertFalse(path.is_file())

    def test_reclaim_dry_run_moves_nothing(self):
        self.fx.lease("dry", ["dry.txt"], "dry-task-00000001", expired=True,
                      proven_dead=True)
        row = last_json(run_tool(self.fx.root, "reclaim", "--targets", "dry.txt",
                                 "--dry-run"))
        self.assertEqual(row["counts"]["reclaimed"], 1)
        self.assertTrue(row["reclaimed"][0].get("pending"))
        self.assertTrue((self.fx.root / "__patch_drop__/source-edit-locks/"
                         "dry.lock").is_dir())

    def test_unbound_expiry_alone_preserves_lease_in_preview_and_execution(self):
        path, _ = self.fx.lease("ancient", ["ancient.txt"], "ancient-task-0001",
                                expired=True)
        doc = json.loads(path.read_text())
        doc["expiresAtUtc"] = doc["expiresAt"] = iso(NOW - timedelta(hours=48))
        path.write_text(json.dumps(doc), encoding="utf-8")
        before = path.read_bytes()
        scan = last_json(run_tool(self.fx.root, "scan", "--targets", "ancient.txt"))
        self.assertEqual(scan["overlappingLeases"][0]["lifecycle"], "stale")
        self.assertTrue(scan["overlappingLeases"][0]["ownerUnbound"])
        for opt in (("--dry-run",), ()):
            row = last_json(run_tool(self.fx.root, "reclaim", "--targets", "ancient.txt", *opt))
            self.assertEqual(row["counts"]["reclaimed"], 0)
            self.assertEqual(row["skipped"][0]["reason"], "owner-state-unverifiable")
            self.assertEqual(path.read_bytes(), before)
        self.assertFalse((self.fx.root / "__patch_drop__/source-edit-quarantine").exists())

    def test_unbound_expired_with_invalid_heartbeat_is_held(self):
        # A sidecar bound to different bytes is corrupt evidence, not expiry:
        # the unbound path holds instead of moving on a stale timestamp alone.
        path, _ = self.fx.lease("hb-forged", ["hbf.txt"], "hbf-task-000001",
                                expired=True, heartbeat=True)
        doc = json.loads(path.read_text())
        doc["expiresAtUtc"] = iso(NOW - timedelta(hours=48))
        doc["expiresAt"] = doc["expiresAtUtc"]
        # Rewriting the lease breaks the sidecar fingerprint binding.
        path.write_text(json.dumps(doc), encoding="utf-8")
        before = path.read_bytes()
        row = last_json(run_tool(self.fx.root, "reclaim", "--targets",
                                 "hbf.txt"))
        self.assertEqual(row["counts"]["reclaimed"], 0)
        self.assertEqual(row["skipped"][0]["reason"],
                         "heartbeat-evidence-changed")
        self.assertEqual(path.read_bytes(), before)

    def test_unbound_expired_with_live_heartbeat_stays_live(self):
        # A valid renewing heartbeat keeps even a pid0 lease live; the expiry
        # floor can never override a renewing owner.
        self.fx.lease("hb-unbound", ["hbu.txt"], "hbu-task-000001",
                      expired=True, heartbeat=True)
        scan = last_json(run_tool(self.fx.root, "scan", "--targets", "hbu.txt"))
        lease = next(r for r in scan["overlappingLeases"]
                     if r["topic"] == "hb-unbound")
        self.assertTrue(lease["ownerUnbound"])
        self.assertEqual(lease["lifecycle"], "live")
        row = last_json(run_tool(self.fx.root, "reclaim", "--targets",
                                 "hbu.txt"))
        self.assertEqual(row["counts"]["reclaimed"], 0)
        self.assertEqual(row["skipped"][0]["reason"], "live-lease")
        self.assertTrue((self.fx.root / "__patch_drop__/source-edit-locks/"
                         "hb-unbound.lock").is_dir())

    def test_unbound_lease_holds_only_overlapping_target(self):
        path, _ = self.fx.lease("old-blocker", ["old-target.txt"],
                                "old-task-0000001", expired=True)
        doc = json.loads(path.read_text())
        doc["expiresAtUtc"] = doc["expiresAt"] = iso(NOW - timedelta(days=7))
        path.write_text(json.dumps(doc), encoding="utf-8")
        before = path.read_bytes()
        row = last_json(run_tool(self.fx.root, "plan", "--execute",
                                 "--goal-files", "old-target.txt", "other.txt", "--task", self.my_task))
        self.assertEqual(row["proceed_without"], ["other.txt"])
        self.assertTrue(row["blocked"])
        self.assertEqual(path.read_bytes(), before)

    def test_orphan_lock_needs_include_flag(self):
        lock = self.fx.root / "__patch_drop__/source-edit-locks/orphan.lock"
        lock.mkdir(parents=True)
        (lock / "lease.json").write_text("{ not json", encoding="utf-8")
        scan = last_json(run_tool(self.fx.root, "scan"))
        orphan = next(r for r in scan["leases"] if r["lockDir"] == "orphan.lock")
        self.assertEqual(orphan["lifecycle"], "orphan")
        row = last_json(run_tool(self.fx.root, "reclaim"))
        self.assertEqual(row["counts"]["reclaimed"], 0)
        held = next(s for s in row["skipped"] if s["lockDir"] == "orphan.lock")
        self.assertEqual(held["reason"], "orphan-manual-review")
        self.assertTrue(lock.is_dir())
        row = last_json(run_tool(self.fx.root, "reclaim", "--include-orphan"))
        self.assertEqual(row["counts"]["reclaimed"], 0)
        self.assertTrue(lock.exists())
        self.assertEqual((lock / "lease.json").read_bytes(), b"{ not json")
        self.assertFalse((self.fx.root / "__patch_drop__/source-edit-quarantine").exists())

    def test_plan_execute_reclaims_stale_and_proceeds(self):
        self.fx.lease("stale-blocker", ["stale-target.txt"],
                      "stale-task-0000001", expired=True, proven_dead=True)
        row = last_json(run_tool(self.fx.root, "plan", "--execute",
                                 "--goal-files", "stale-target.txt",
                                 "other.txt", "--task", self.my_task))
        self.assertIn("stale-target.txt", row["proceed_without"])
        self.assertEqual(row["blocked"], [])
        self.assertEqual(row["nextAction"], "proceed")
        self.assertEqual(row["promptState"], "none-required")
        reclaims = [a for a in row["auto_actions"]
                    if a["action"] == "stale-reclaim"
                    and a.get("state") == "quarantined"]
        self.assertEqual(len(reclaims), 1)
        self.assertFalse((self.fx.root / BASE / "stale-task-0000001"
                          / "LEASE_RELEASE_REQUEST.md").exists())
        journal = json.loads(
            (self.fx.root / BASE / self.my_task / "journal.json").read_text())
        self.assertTrue(any("AUTO:lease-reclaimed=" in e["text"]
                            for e in journal["events"]))

    def test_native_quarantine_rejects_junction_destination(self):
        # A junction in the quarantine destination ancestry must be held as
        # reparse-traversal before receipt write or moving the lock outside root.
        path, _ = self.fx.lease("junc-stale", ["junc.txt"],
                                "junc-task-000001", expired=True, proven_dead=True)
        doc = json.loads(path.read_text())
        doc["expiresAtUtc"] = iso(NOW - timedelta(days=7))
        doc["expiresAt"] = doc["expiresAtUtc"]
        path.write_text(json.dumps(doc), encoding="utf-8")
        with tempfile.TemporaryDirectory() as escape_dir:
            q_parent = self.fx.root / "__patch_drop__" / "source-edit-quarantine"
            q_parent.parent.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                mk = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(q_parent), escape_dir],
                    capture_output=True, text=True)
                self.assertEqual(mk.returncode, 0, mk.stderr)
            else:
                os.symlink(escape_dir, q_parent)
            before = path.read_bytes()
            row = last_json(run_tool(self.fx.root, "reclaim",
                                     "--targets", "junc.txt",
                                     "--task", self.my_task))
            self.assertEqual(row["counts"]["reclaimed"], 0)
            self.assertEqual(row["skipped"][0]["reason"], "recovery-unavailable")
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(list(Path(escape_dir).iterdir()), [])

    def test_plan_preview_lists_stale_reclaim_candidates(self):
        self.fx.lease("stale-preview", ["pv.txt"], "pv-task-00000001",
                      expired=True, proven_dead=True)
        row = last_json(run_tool(self.fx.root, "plan", "--no-mark",
                                 "--goal-files", "pv.txt"))
        candidates = row["staleReclaim"]["reclaimed"]
        self.assertEqual(len(candidates), 1)
        self.assertTrue(candidates[0].get("pending"))
        # 미리보기는 실제로 옮기지 않는다
        self.assertTrue((self.fx.root / "__patch_drop__/source-edit-locks/"
                         "stale-preview.lock").is_dir())

    def test_ensure_free_targets_clear_exit0(self):
        proc = run_tool(self.fx.root, "ensure", "--targets", "other.txt",
                        "--task", self.my_task)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        row = last_json(proc)
        self.assertEqual(row["verdict"], "CLEAR")
        self.assertEqual(row["proceed"], ["other.txt"])
        self.assertEqual(row["blocked"], [])
        self.assertEqual(row["rounds"], 1)
        self.assertEqual(row["waitedSeconds"], row["waitedSeconds"])  # 존재 확인
        self.assertEqual(row["nextAction"], "proceed")

    def test_ensure_blocked_writes_request_and_exit7(self):
        proc = run_tool(self.fx.root, "ensure", "--targets",
                        "main/java/x/llmrouteraspect.java",
                        "--task", self.my_task)
        self.assertEqual(proc.returncode, 7)
        row = last_json(proc)
        self.assertEqual(row["verdict"], "BLOCKED")
        self.assertEqual(row["blocked"], ["main/java/x/llmrouteraspect.java"])
        self.assertEqual(row["nextAction"], "WAIT")
        request = (self.fx.root / BASE / self.owner_task
                   / "LEASE_RELEASE_REQUEST.md")
        self.assertTrue(request.is_file())
        # release 요청은 지문당 1회 — 두 번째 호출도 한 문서만 유지한다
        second = run_tool(self.fx.root, "ensure", "--targets",
                          "main/java/x/llmrouteraspect.java",
                          "--task", self.my_task)
        self.assertEqual(second.returncode, 7)
        self.assertEqual(
            request.read_text(encoding="utf-8").count("LEASE_RELEASE_REQUEST"), 1)

    def test_ensure_no_request_writes_nothing(self):
        proc = run_tool(self.fx.root, "ensure", "--no-request", "--targets",
                        "main/java/x/llmrouteraspect.java",
                        "--task", self.my_task)
        self.assertEqual(proc.returncode, 7)
        self.assertFalse((self.fx.root / BASE / self.owner_task
                          / "LEASE_RELEASE_REQUEST.md").exists())

    def test_ensure_partial_proceeds_exit0(self):
        proc = run_tool(self.fx.root, "ensure", "--targets",
                        "main/java/x/llmrouteraspect.java", "other.txt",
                        "--task", self.my_task)
        self.assertEqual(proc.returncode, 0)
        row = last_json(proc)
        self.assertEqual(row["verdict"], "PARTIAL")
        self.assertEqual(row["proceed"], ["other.txt"])
        self.assertEqual(row["blocked"], ["main/java/x/llmrouteraspect.java"])

    def test_ensure_reclaims_stale_then_clear(self):
        self.fx.lease("dead-ensure", ["stale-e.txt"], "dead-e-task-001",
                      expired=True, proven_dead=True)
        proc = run_tool(self.fx.root, "ensure", "--targets", "stale-e.txt",
                        "--task", self.my_task)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        row = last_json(proc)
        self.assertEqual(row["verdict"], "CLEAR")
        self.assertEqual(row["proceed"], ["stale-e.txt"])
        self.assertEqual(len(row["reclaimedStale"]), 1)
        self.assertFalse((self.fx.root / "__patch_drop__/source-edit-locks/"
                          "dead-ensure.lock").exists())

    def test_ensure_wait_times_out_bounded(self):
        proc = run_tool(self.fx.root, "ensure", "--wait-seconds", "2",
                        "--poll-seconds", "1", "--targets",
                        "main/java/x/llmrouteraspect.java",
                        "--task", self.my_task)
        self.assertEqual(proc.returncode, 7)
        row = last_json(proc)
        self.assertEqual(row["verdict"], "BLOCKED")
        self.assertEqual(row["nextAction"], "WAITING")
        self.assertTrue(row["waitEnabled"])
        self.assertGreaterEqual(row["waitedSeconds"], 1.0)
        self.assertGreaterEqual(row["rounds"], 1)

    def test_ensure_wait_clears_when_owner_releases(self):
        import threading
        lock = (self.fx.root / "__patch_drop__"
                / "source-edit-locks" / "exact-model-selection.lock")
        releaser = threading.Timer(
            1.0, lambda: shutil.rmtree(str(lock), ignore_errors=True))
        releaser.start()
        try:
            proc = run_tool(self.fx.root, "ensure", "--wait-seconds", "30",
                            "--poll-seconds", "1", "--targets",
                            "main/java/x/llmrouteraspect.java",
                            "--task", self.my_task)
        finally:
            releaser.cancel()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        row = last_json(proc)
        self.assertEqual(row["verdict"], "CLEAR")
        self.assertEqual(row["proceed"], ["main/java/x/llmrouteraspect.java"])


@unittest.skipUnless(shutil.which("powershell"), "powershell not installed")
class SessionBackedTests(unittest.TestCase):
    """Real source_edit_session.ps1 against the fixture root."""

    def setUp(self):
        self.fx = Fixture(self)
        self.my_task = "lease-autoflow-test-00000001"
        self.fx.journal(self.my_task)
        self.env = {**os.environ}
        self.env.pop("PSModulePath", None)
        self.env.pop("GIT_INDEX_FILE", None)

    def ps(self, code):
        bootstrap = ("$ErrorActionPreference='Stop'; "
                     "$ProgressPreference='SilentlyContinue'; "
                     "Import-Module (Join-Path $PSHOME 'Modules/Microsoft.PowerShell.Utility/Microsoft.PowerShell.Utility.psd1') -Force; "
                     "function Get-CimInstance { @() }; ")
        return subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
             "Bypass", "-Command", bootstrap + code],
            env=self.env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60)

    def test_expired_foreign_lease_keeps_nonoverlap_begin_free(self):
        self.fx.lease("foreign-expired", ["foreign.txt"], "foreign-task-x",
                      expired=True)
        manifest = self.fx.root / "mine.json"
        manifest.write_text(json.dumps({"targets": [{
            "path": "other.txt",
            "sha256": hashlib.sha256((self.fx.root / "other.txt").read_bytes()).hexdigest()}]}))
        result = self.ps(
            f"& {ps_quote(SESSION)} -Root {ps_quote(self.fx.root)} -Action begin "
            f"-Topic mine -OwnerId fixture-owner -TargetManifest {ps_quote(manifest)}; "
            "exit $LASTEXITCODE")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        # overlap target은 여전히 거부된다
        (self.fx.root / "foreign.txt").write_bytes(b"x\n")
        blocked = self.fx.root / "blocked.json"
        blocked.write_text(json.dumps({"targets": [{
            "path": "foreign.txt",
            "sha256": hashlib.sha256(b"x\n").hexdigest()}]}))
        result = self.ps(
            f"& {ps_quote(SESSION)} -Root {ps_quote(self.fx.root)} -Action begin "
            f"-Topic blocked -OwnerId fixture-owner -TargetManifest {ps_quote(blocked)}; "
            "exit $LASTEXITCODE")
        self.assertEqual(result.returncode, 7, result.stdout + result.stderr)
        # 만료 lease는 복구 없이 그대로 남는다
        self.assertTrue((self.fx.root / "__patch_drop__/source-edit-locks/"
                         "foreign-expired.lock/lease.json").is_file())

    def test_heartbeat_renews_own_claim(self):
        lease_path, fingerprint = self.fx.lease(
            "my-lane", ["myfile.txt"], self.my_task + "-owner",
            owner="fixture-owner")
        self.fx.claim(self.my_task, "my-lane", "my-lane.lock",
                      "fixture-owner", fingerprint)
        proc = run_tool(self.fx.root, "heartbeat", "--task", self.my_task)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        row = last_json(proc)
        self.assertTrue(row["renewed"])
        hb_dir = self.fx.root / "__patch_drop__" / "source-edit-heartbeats"
        self.assertTrue(any(hb_dir.glob("*.json")))

    def test_killed_owner_is_reclaimed_before_expiry_then_begin_succeeds(self):
        manifest = self.fx.root / "a-targets.json"
        manifest.write_text(json.dumps({"targets": [{
            "path": "other.txt",
            "sha256": hashlib.sha256(
                (self.fx.root / "other.txt").read_bytes()).hexdigest()}]}))
        command = ("$ProgressPreference='SilentlyContinue'; "
                   "Import-Module (Join-Path $PSHOME 'Modules/Microsoft.PowerShell.Utility/Microsoft.PowerShell.Utility.psd1'); "
                   "function Get-CimInstance { @() }; "
                   f"& {ps_quote(SESSION)} -Root {ps_quote(self.fx.root)} -Action begin "
                   f"-Topic lane-a -OwnerId owner-a -TargetManifest {ps_quote(manifest)} "
                   "-OwnerProcessId ")
        child_code = ("import os,subprocess,sys,json,time\n"
                      "p=subprocess.run(['powershell','-NoProfile','-NonInteractive',"
                      "'-ExecutionPolicy','Bypass','-Command',sys.argv[1]+str(os.getpid())],"
                      "capture_output=True,text=True)\n"
                      "print(json.dumps({'code':p.returncode,'output':p.stdout+p.stderr}),flush=True)\n"
                      "time.sleep(30)")
        with subprocess.Popen([sys.executable, "-B", "-c", child_code, command],
                              env=self.env, stdout=subprocess.PIPE, text=True) as child:
            try:
                acquired = json.loads(child.stdout.readline())
                self.assertEqual(acquired["code"], 0, acquired["output"])
                scan = last_json(run_tool(self.fx.root, "scan", "--targets", "other.txt"))
                self.assertEqual(scan["overlappingLeases"][0]["ownerState"], "alive")
            finally:
                child.kill()
                child.wait(timeout=10)
        lease_path = (self.fx.root / "__patch_drop__/source-edit-locks/"
                      "lane-a.lock/lease.json")
        doc = json.loads(lease_path.read_text())
        self.assertGreater(datetime.fromisoformat(doc["expiresAtUtc"]), datetime.now(timezone.utc))
        scan = last_json(run_tool(self.fx.root, "scan", "--targets", "other.txt"))
        self.assertEqual(scan["overlappingLeases"][0]["ownerState"], "dead")
        row = last_json(run_tool(self.fx.root, "reclaim", "--targets", "other.txt"))
        self.assertEqual(row["counts"]["reclaimed"], 1)
        result = self.ps(
            f"& {ps_quote(SESSION)} -Root {ps_quote(self.fx.root)} -Action begin "
            f"-Topic lane-b -OwnerId owner-b -TargetManifest {ps_quote(manifest)}; "
            "exit $LASTEXITCODE")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_targeted_recovery_preserves_other_dead_lease_and_new_generation(self):
        import lease_conflict_autoflow as flow
        first, _ = self.fx.lease("dead-first", ["target.txt"], "first",
                                  expired=True, proven_dead=True)
        other, _ = self.fx.lease("dead-other", ["other.txt"], "other",
                                  expired=True, proven_dead=True)
        other_before = other.read_bytes()
        row = last_json(run_tool(self.fx.root, "scan", "--targets", "target.txt"))
        candidate = row["overlappingLeases"][0]
        real_run = flow.scope.run_ps
        replacement = None

        def replace_then_recover(*args, **kwargs):
            nonlocal replacement
            doc = json.loads(first.read_bytes())
            doc["leaseId"] = "b" * 32
            first.write_text(json.dumps(doc), encoding="utf-8")
            replacement = first.read_bytes()
            return real_run(*args, **kwargs)

        with patch.object(flow.scope, "run_ps", side_effect=replace_then_recover):
            result = flow.quarantine_stale(self.fx.root, candidate, 120, NOW, True)
        self.assertEqual(result["state"], "hold")
        self.assertEqual(first.read_bytes(), replacement)
        self.assertEqual(other.read_bytes(), other_before)
        current = last_json(run_tool(self.fx.root, "reclaim", "--targets", "target.txt"))
        self.assertEqual(current["counts"]["reclaimed"], 1)
        self.assertFalse(first.exists())
        self.assertEqual(other.read_bytes(), other_before)

    def test_dead_owner_with_fresh_heartbeat_is_not_recovered(self):
        path, _ = self.fx.lease("dead-heartbeat", ["target.txt"], "dead-hb",
                                expired=True, proven_dead=True, heartbeat=True)
        before = path.read_bytes()
        result = self.ps(
            f"& {ps_quote(SESSION)} -Root {ps_quote(self.fx.root)} -Action recover -Json; "
            "exit $LASTEXITCODE")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["recoveredCount"], 0)
        self.assertEqual(path.read_bytes(), before)

    def test_returning_owner_cannot_verify_renew_or_end_same_topic_successor(self):
        path, old_fp = self.fx.lease("same-topic", ["target.txt"], "old-task",
                                     owner="same-name", proven_dead=True, expired=False)
        manifest = self.fx.root / "new-targets.json"
        target = self.fx.root / "target.txt"
        target.write_bytes(b"existing work\n")
        manifest.write_text(json.dumps({"targets": [{"path": "target.txt", "sha256": hashlib.sha256(target.read_bytes()).hexdigest()}]}))
        base = (f"& {ps_quote(SESSION)} -Root {ps_quote(self.fx.root)} -Topic same-topic "
                "-OwnerId same-name -Action ")
        begin = self.ps(base + f"begin -TargetManifest {ps_quote(manifest)} -OwnerProcessId {os.getpid()}; exit $LASTEXITCODE")
        self.assertEqual(begin.returncode, 0, begin.stdout + begin.stderr)
        new_bytes = path.read_bytes()
        new_fp = hashlib.sha256(new_bytes).hexdigest()
        self.assertNotEqual(new_fp, old_fp)
        for action in ("verify", "heartbeat", "end"):
            stale = self.ps(base + f"{action} -LeaseFingerprint {old_fp}; exit $LASTEXITCODE")
            self.assertNotEqual(stale.returncode, 0)
            self.assertIn("lease-identity-changed", stale.stdout)
            unfenced = self.ps(base + f"{action}; exit $LASTEXITCODE")
            self.assertNotEqual(unfenced.returncode, 0)
            self.assertEqual(new_bytes, path.read_bytes())
        end = self.ps(base + f"end -LeaseFingerprint {new_fp}; exit $LASTEXITCODE")
        self.assertEqual(end.returncode, 0, end.stdout + end.stderr)
        self.assertFalse(path.exists())
        self.assertEqual(target.read_bytes(), b"existing work\n")

    def test_heartbeat_refresh_after_receipt_preparation_prevents_move(self):
        path, fingerprint = self.fx.lease("race-heartbeat", ["target.txt"],
                                          "race-hb", expired=True, proven_dead=True)
        before = path.read_bytes()
        doc = json.loads(before)
        patch_drop = self.fx.root / "__patch_drop__"
        heartbeat = patch_drop / "source-edit-heartbeats" / (doc["leaseId"] + ".json")
        contract = ROOT / "__patch_drop__/source_edit_lease_contract.ps1"
        code = f". {ps_quote(contract)}; "
        code += "$originalWriter=${function:Write-AwxLeaseJsonAtomic}; "
        code += "function Write-AwxLeaseJsonAtomic { param([string]$Path,[object]$Value); "
        code += "& $originalWriter -Path $Path -Value $Value; if($Value.state -eq 'prepared') { "
        code += f"$hb=@{{leaseId='{doc['leaseId']}';leaseFingerprint='{fingerprint}';"
        code += "renewedAtUtc=[DateTimeOffset]::UtcNow.ToString('o');expiresAtUtc=[DateTimeOffset]::UtcNow.AddMinutes(30).ToString('o')}; "
        code += f"& $originalWriter -Path {ps_quote(heartbeat)} -Value $hb }} }}; "
        code += f"$handle=Open-AwxCoordinationHandle -Path {ps_quote(patch_drop / '.promotion.lock')}; "
        code += f"try {{ Invoke-AwxAbandonedLeaseRecovery -PatchDropDir {ps_quote(patch_drop)} | ConvertTo-Json -Depth 6 -Compress }} finally {{ $handle.Dispose() }}"
        result = self.ps(code)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        recovered = json.loads(result.stdout)
        self.assertEqual(recovered["recoveredCount"], 0)
        self.assertEqual(recovered["recoveries"][0]["state"], "hold")
        self.assertEqual(path.read_bytes(), before)
        self.assertTrue(heartbeat.exists())


    def test_native_recovery_after_process_killed_after_move_is_idempotent(self):
        path, fp = self.fx.lease("crash-recovery", ["target.txt"], "old-owner",
                                 proven_dead=True, expired=False)
        before = path.read_bytes()
        patch_drop = self.fx.root / "__patch_drop__"
        contract = ROOT / "__patch_drop__/source_edit_lease_contract.ps1"
        code = (
            f". {ps_quote(contract)}; "
            "function Complete-AwxLeaseRecoveryReceipt { Stop-Process -Id $PID -Force }; "
            f"$handle=Open-AwxCoordinationHandle -Path {ps_quote(patch_drop / '.promotion.lock')}; "
            f"try {{ Invoke-AwxAbandonedLeaseRecovery -PatchDropDir {ps_quote(patch_drop)} }} "
            "finally { $handle.Dispose() }"
        )
        killed = self.ps(code)
        self.assertNotEqual(killed.returncode, 0)
        self.assertFalse(path.exists())
        quarantine = patch_drop / "source-edit-quarantine" / fp
        receipt_path = quarantine / "receipt.json"
        self.assertEqual(json.loads(receipt_path.read_bytes())["state"], "prepared")
        self.assertEqual((quarantine / "lease/lease.json").read_bytes(), before)
        command = (f"& {ps_quote(SESSION)} -Root {ps_quote(self.fx.root)} -Action recover "
                   f"-RecoveryLockName crash-recovery.lock -LeaseFingerprint {fp} -Json; exit $LASTEXITCODE")
        first = self.ps(command)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        self.assertEqual(json.loads(first.stdout)["recoveries"][0]["state"], "quarantined")
        second = self.ps(command)
        self.assertEqual(json.loads(first.stdout), json.loads(second.stdout))
        self.assertEqual(json.loads(receipt_path.read_bytes())["state"], "quarantined")
        self.assertEqual([quarantine], list(quarantine.parent.iterdir()))

    def test_unbound_invalid_heartbeat_skipped_in_dry_run_and_execute(self):
        lock_path, _ = self.fx.lease("unbound-bad-hb", ["badhb.txt"],
                                     "owner-badhb", expired=True)
        doc = json.loads(lock_path.read_text(encoding="utf-8", errors="replace"))
        doc["expiresAtUtc"] = doc["expiresAt"] = iso(NOW - timedelta(hours=25))
        lock_path.write_text(json.dumps(doc), encoding="utf-8")
        hb_dir = self.fx.root / "__patch_drop__" / "source-edit-heartbeats"
        hb_dir.mkdir(parents=True, exist_ok=True)
        (hb_dir / f"{doc['leaseId']}.json").write_text("{corrupt", encoding="utf-8")
        for opt in (("--dry-run",), ()):
            res = last_json(run_tool(self.fx.root, "reclaim", "--targets",
                                     "badhb.txt", *opt))
            self.assertEqual(res["counts"]["reclaimed"], 0)
            self.assertEqual(res["skipped"][0]["reason"],
                             "heartbeat-evidence-changed")
            self.assertTrue(lock_path.is_file())


if __name__ == "__main__":
    unittest.main()
