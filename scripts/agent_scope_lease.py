"""Agent work-scope coordinator for parallel agents on this checkout.

One entry point answers "is anyone already editing these paths / features?"
and reserves ownership per work unit, so Codex, Devin, Grok and Notebook
agents do not collide on the same files or logic. It composes existing
machinery instead of replacing it:

  - __patch_drop__/source_edit_session.ps1: target-scoped source-edit lease
    (real enforcement; expired leases still block overlapping targets until
    recover/reclaim proves a same-host dead owner, never expiry alone).
  - scripts/work_journal.py: per-task journal with declared plannedScope
    (visibility, not a lock).
  - data/agent-handoff/codex-autonomy/<taskId>/scope-claim.json: this tool's
    claim record (agent, ownerId, topic, fingerprint, targets, feature and
    region labels, released state).

Git is never required. Path overlap is exact or prefix either direction.
Feature/region labels are advisory only - enforcement stays at path level.
Lease lifecycle is one cycle: claim/begin -> heartbeat while working ->
done/abort on every exit path (complete, blocked-defer, idle, cancel).
A foreign live lease never gets forced; a stale lease (TTL/heartbeat expired,
owner not proven alive) is quarantined via `reclaim` without user relay.
All output is JSON on stdout. Exit codes: 0 ok, 2 usage, 3 owner/identity,
6 evidence or session error, 7 scope conflict. `who` defaults to a compact
view that folds stale leases and released claims into counts (`--all` =
full dump, `--limit` = per-section row cap); usage errors print terse
copy-paste examples instead of a full flag listing.
Read actions reuse a lockDir-fingerprint snapshot
(var/agent-leases/status-snapshot.json; --no-cache or AWX_SCOPE_SNAPSHOT=0
opts out) and append one structured call row to var/agent-leases/trace.jsonl;
neither ever writes to stdout/stderr. Helper children spawn with
CREATE_NO_WINDOW + stdin DEVNULL on Windows so pwsh never pops a console.
"""
from __future__ import annotations

from contextvars import ContextVar
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from uuid import uuid4

SCHEMA = "awx.agent-scope-lease.v1"
CLAIM_SCHEMA = "awx.agent-scope-claim.v1"
BASE = "data/agent-handoff/codex-autonomy"
# Python supplies an absolute module filename; resolve the selected root in main.
SCRIPT_DIR = Path(__file__).parent
DEFAULT_ROOT = SCRIPT_DIR.parent
SESSION_PS1 = DEFAULT_ROOT / "__patch_drop__" / "source_edit_session.ps1"
JOURNAL_PY = SCRIPT_DIR / "work_journal.py"
AUTOFLOW_PY = SCRIPT_DIR / "lease_conflict_autoflow.py"
MAX_ITEMS = 64
MAX_TEXT = 400
MARKDOWN_GUIDE = ("Markdown 문서는 독점 lease 없이 journal+checkpoint 권장"
                  "(DEMO1-WORK-LEDGER §2)")
WHO_ROW_LIMIT = 32
WHO_FOLD_HINT = ("stale leases and released claims fold into counts; "
                 "pass --all for the full dump or reclaim --dry-run to "
                 "list reclaimable stale leases")
_CLI_USAGE_EXAMPLES = """examples:
  agent_scope_lease.py who                        compact status (--all = full dump, --limit N = row cap)
  agent_scope_lease.py check --path <file>        may I touch this path? (exit 7 = conflict)
  agent_scope_lease.py claim --agent <name> --path <file> [--task <id>] [--ttl 180]
  agent_scope_lease.py verify --task <id>         re-check claimed targets before editing
  agent_scope_lease.py done --task <id>           release lease(s) + journal note on completion
hint: 'agent_scope_lease.py <action> --help' lists every flag.
"""

_BAD_CHARS = re.compile(r'[:<>"|?*\x00-\x1f]')
_RESERVED_NAME = re.compile(r'(?i)^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\.|$)')
_SAFE_NAME = re.compile(r'^[A-Za-z0-9_.-]{1,120}$')
_PS_REASON_RE = re.compile(r"\[source-edit-session\]\[([^\]]+)\]")
_PS_BLOCK_RULE_RE = re.compile(r'"firstBlockingRule"\s*:\s*"([^"]+)"')
# exit 6이어도 lease 겹침 계열 사유면 autoflow 평가 가치가 있다
_RECOVERABLE_EXIT6_REASONS = frozenset(
    {"source-target-overlap", "preimage-changed", "index-lock-conflict"})
_TRACE_REL = "var/agent-leases/trace.jsonl"
_NO_TRACE = ContextVar("no_trace", default=False)
_SNAPSHOT_REL = "var/agent-leases/status-snapshot.json"
_SNAPSHOT_SCHEMA = "awx.agent-scope-lease.snapshot.v1"
_WHO_ACTIVITY_REL = "var/agent-leases/who-activity-snapshot.json"
_WHO_ACTIVITY_SCHEMA = "awx.agent-scope-lease.who-activity.v1"
_TRACE_MAX_BYTES = 512 * 1024
_TRACE_KEEP_LINES = 1000


class ScopeError(Exception):
    pass


def utcnow() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def canon(path_text: str) -> str:
    """Mirror ConvertTo-AwxCanonicalTargetPath: relative, lowercase, '/'-joined."""
    text = str(path_text or "").strip()
    if not text or os.path.isabs(text) or _BAD_CHARS.search(text):
        raise ScopeError("target-path-invalid")
    parts = [part for part in text.replace("\\", "/").split("/") if part != "."]
    if not parts:
        raise ScopeError("target-path-invalid")
    for part in parts:
        if not part or part in ("..", ".git") or part[-1] in ". " or _RESERVED_NAME.match(part):
            raise ScopeError("target-path-invalid")
    return "/".join(parts).lower()


def canon_or_none(path_text):
    try:
        return canon(path_text)
    except ScopeError:
        return None


def overlap(a: str, b: str) -> bool:
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def build_manifest(root: Path, paths, reserve_paths, require_file=True) -> dict:
    import hashlib

    targets, reserves, seen = [], [], set()
    for raw in list(paths or []):
        c = canon(raw)
        if c in seen:
            raise ScopeError("target-path-invalid")
        seen.add(c)
        full = root / c
        if full.is_dir():
            reserves.append(c)  # directories are prefix reservations, not files
            continue
        sha = hashlib.sha256(full.read_bytes()).hexdigest() if full.is_file() else None
        targets.append({"path": c, "sha256": sha})
    for raw in list(reserve_paths or []):
        c = canon(raw)
        if c in seen:
            raise ScopeError("target-path-invalid")
        seen.add(c)
        reserves.append(c)
    if require_file and not targets:
        # The lease contract needs >=1 file target; directories can only be
        # prefix-reserved alongside real files.
        raise ScopeError("claim-needs-file-target")
    doc = {"targets": targets}
    if reserves:
        doc["reservePaths"] = reserves
    return doc


def parse_json_lines(text: str):
    for line in str(text or "").splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                continue
    return None


def extract_ps_reason(proc, receipt=None) -> str:
    """run_ps 실패 출력에서 실패 사유를 꺼낸다 (exit 6 침묵 방지).
    우선순위: JSON 구조 증거(firstBlockingRule/reason) > 마지막
    [source-edit-session][<reason>] 마커 > 원문의 firstBlockingRule."""
    text = f"{proc.stdout or ''}\n{proc.stderr or ''}"
    for source in (receipt, parse_json_lines(text)):
        if isinstance(source, dict):
            for key in ("firstBlockingRule", "reason"):
                value = source.get(key)
                if value:
                    return str(value)
    markers = _PS_REASON_RE.findall(text)
    if markers:
        return markers[-1]
    rules = _PS_BLOCK_RULE_RE.findall(text)
    return rules[-1] if rules else ""


def _hidden_console_kwargs() -> dict:
    """Windows: helper children (pwsh/python) must not pop a console window or
    inherit the caller's stdin -- CREATE_NO_WINDOW + DEVNULL. Non-Windows
    platforms get no extra kwargs (CREATE_NO_WINDOW does not exist there)."""
    if os.name != "nt":
        return {}
    return {"creationflags": subprocess.CREATE_NO_WINDOW,
            "stdin": subprocess.DEVNULL}


def _trace(root: Path, action: str, **fields) -> None:
    """Append one structured row to var/agent-leases/trace.jsonl. Never
    raises and never touches stdout/stderr -- stdout stays pure JSON."""
    if _NO_TRACE.get() or os.environ.get("AWX_LEASE_NO_TRACE") == "1":
        return
    try:
        path = Path(root) / _TRACE_REL
        path.parent.mkdir(parents=True, exist_ok=True)
        row = {"ts": utcnow(), "action": action, "pid": os.getpid()}
        row.update({key: value for key, value in fields.items()
                    if value is not None})
        line = json.dumps(row, ensure_ascii=True)
        from owned_file_lock import owned_file_lock
        # Keep append and rotation under the same guard. Otherwise a concurrent
        # append between tail selection and replace can disappear.
        with owned_file_lock(path.with_suffix(".jsonl.lock"), timeout=1, poll=0.01):
            try:
                if path.stat().st_size > _TRACE_MAX_BYTES:
                    kept = path.read_text(
                        encoding="utf-8", errors="replace"
                    ).splitlines()[-_TRACE_KEEP_LINES:]
                    tmp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
                    try:
                        tmp.write_text("\n".join(kept) + "\n", encoding="utf-8")
                        os.replace(tmp, path)
                    finally:
                        tmp.unlink(missing_ok=True)
            except OSError:
                pass
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
    except Exception:
        pass


def _trace_call(root: Path, action: str, exit_code: int, started: float,
                error=None) -> None:
    import time
    _trace(root, action, event="call", exitCode=exit_code,
           durationMs=max(0, int((time.perf_counter() - started) * 1000)),
           error=error)


def run_ps(root: Path, action: str, topic=None, owner=None, manifest=None,
           fingerprint=None, ttl=None, task_id=None, want_json=False, timeout=75,
           recovery_lock=None, acquisition_id=None, release_disposition=None,
           owner_process_id=None):
    session = os.environ.get("AWX_SCOPE_SESSION_PS1") or str(SESSION_PS1)
    if not Path(session).is_file():
        raise ScopeError("source-edit-session-missing")
    cmd = [r"C:\Users\nninn\.cache\codex-runtimes\codex-primary-runtime\dependencies\native\powershell\pwsh.exe", "-NoProfile", "-NonInteractive",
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
        cmd += ["-GuardedAcquisitionId", acquisition_id]
    if release_disposition:
        cmd += ["-ReleaseDisposition", release_disposition]
    if ttl:
        cmd += ["-TtlMinutes", str(int(ttl))]
    if task_id:
        cmd += ["-TaskId", str(task_id)]
    if want_json:
        cmd += ["-Json"]
    # Windows PowerShell needs its native modules rather than inherited
    # PowerShell 7 paths; Windows environment keys may be uppercase.
    child_env = {key: value for key, value in os.environ.items()
                 if key.casefold() != "psmodulepath"}
    try:
        return subprocess.run(cmd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout,
                              env=child_env, **_hidden_console_kwargs())
    except subprocess.TimeoutExpired:
        raise ScopeError("session-timeout")


# Sentinel for "the ps1 transport is still this module's own run_ps". A swapped
# run_ps (test seam) keeps full control of session observation; only the
# original transport is bypassed by the pure-Python status reader below.
_REAL_RUN_PS = run_ps

# --- fast read-only lease status -------------------------------------------
# who/check/show/status are read-only observations. Every row the ps1 'status'
# action emits is derived from __patch_drop__/source-edit-locks/*.lock/
# lease.json plus heartbeat sidecars and bound scope manifests -- the same
# bytes source_edit_session.ps1 reads. This section ports
# Get-AwxSourceEditLeaseSummary, Get-AwxLeaseLifetime, Test-AwxTargetManifest
# and Get-AwxSourceEditConflictDecision
# (__patch_drop__/source_edit_lease_contract.ps1) so a read call no longer
# spawns pwsh (~1-3 s saved per call). Write actions (begin/end/verify/
# heartbeat/recover/bind-scope) still go through run_ps unchanged. Any
# unexpected fast-reader failure falls back to the ps1 path.
_LEASE_LOCKS_REL = "__patch_drop__/source-edit-locks"
_LEASE_SCOPES_REL = "__patch_drop__/source-edit-scopes"
_LEASE_HEARTBEATS_REL = "__patch_drop__/source-edit-heartbeats"
_LEASE_ID_HEX32 = re.compile(r"[a-fA-F0-9]{32}\Z")  # PS -match is case-insensitive
_HASH_HEX64 = re.compile(r"[a-fA-F0-9]{64}\Z")
_LEASE_ROLE_OK = re.compile(
    r"(?:desktop|desktop-consumer|macmini|notebook|producer)\Z")
_SECRET_PREFIX_TOPIC = re.compile(r"(?i)(?:sk-|AIza|gsk_|pcsk_)")
_FILETIME_TICKS_OFFSET = 116444736000000000  # FILETIME(1601) -> .NET ticks(0001)
_PROC_QUERY_LIMITED_INFORMATION = 0x1000
_PROC_SYNCHRONIZE = 0x100000
_ERROR_INVALID_PARAMETER = 87
_STATUS_PROJECTION = ("topic", "role", "status", "reason", "expiresAtUtc",
                      "targetPaths", "leaseId", "taskIdHash", "ownerHash",
                      "ownerProcessId", "ownerProcessStartedAtUtc",
                      "ownerState", "recoveryReason", "heartbeatState",
                      "heartbeatAgeSeconds")

_LIFETIME_STATE = {"tried": False, "mod": None}
_MACHINE_HASH_STATE = {"value": None}


def _lease_lifetime_mod():
    # Lazy import: keeps `main --help` free of datetime/hashlib module loads
    # (test_help_does_not_load_hashing_or_tempfile).
    if not _LIFETIME_STATE["tried"]:
        _LIFETIME_STATE["tried"] = True
        try:
            import lease_lifetime as mod
        except ImportError:
            mod = None
        _LIFETIME_STATE["mod"] = mod
    return _LIFETIME_STATE["mod"]


def _fast_status_enabled() -> bool:
    flag = os.environ.get("AWX_SCOPE_FAST_STATUS", "1").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return False
    return _lease_lifetime_mod() is not None


def _sha256_text(text) -> str:
    import hashlib
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def _sha256_bytes(data: bytes) -> str:
    import hashlib
    return hashlib.sha256(data).hexdigest()


def _machine_owner_hash() -> str:
    # Get-AwxLeaseTextHash([Environment]::MachineName.ToLowerInvariant())
    if _MACHINE_HASH_STATE["value"] is None:
        name = os.environ.get("COMPUTERNAME")
        if not name:
            import platform
            name = platform.node() or ""
        _MACHINE_HASH_STATE["value"] = _sha256_text(name.lower())
    return _MACHINE_HASH_STATE["value"]


def _safe_lease_topic(text) -> str:
    # ConvertTo-AwxSafeSourceLeaseTopic port.
    raw = str(text or "")
    if _SECRET_PREFIX_TOPIC.match(raw):
        return "redacted-topic"
    safe = re.sub(r"[^A-Za-z0-9_.-]", "-", raw).strip("-")
    if not safe:
        return "default"
    return safe[:96]


def _iso_to_ticks(text):
    """ISO text -> .NET ticks (exact 7-digit fraction, aware offset math)."""
    match = re.match(
        r"^\s*(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})"
        r"(?:\.(\d+))?(Z|[+-]\d{2}:?\d{2})?\s*$", str(text))
    if not match:
        return None
    try:
        from datetime import datetime, timedelta, timezone
        year, month, day, hour, minute, second = (
            int(match.group(i)) for i in range(1, 7))
        frac_ticks = int(((match.group(7) or "") + "0000000")[:7])
        zone = match.group(8)
        if zone and zone != "Z":
            sign = 1 if zone[0] == "+" else -1
            digits = zone[1:].replace(":", "")
            tzinfo = timezone(sign * timedelta(hours=int(digits[:2]),
                                               minutes=int(digits[2:4] or 0)))
        else:
            tzinfo = timezone.utc
        moment = datetime(year, month, day, hour, minute, second,
                          tzinfo=tzinfo)
        epoch = datetime(1, 1, 1, tzinfo=timezone.utc)
        whole = int((moment.astimezone(timezone.utc) - epoch).total_seconds())
        return whole * 10**7 + frac_ticks
    except (ValueError, OverflowError):
        return None


def _process_start_ticks(pid: int):
    """Creation ticks of a live pid; 'exited' when the pid is gone and
    'unknown' when unverifiable (unknown is never proof of death -- mirrors
    the GetProcessById catch in Get-AwxLeaseLifetime)."""
    if os.name != "nt":
        return "unknown"
    import ctypes
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.OpenProcess.argtypes = [
            ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel32.GetProcessTimes.restype = ctypes.c_int
        kernel32.GetProcessTimes.argtypes = [ctypes.c_void_p] * 5
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    except (AttributeError, OSError):
        return "unknown"
    handle = kernel32.OpenProcess(
        _PROC_QUERY_LIMITED_INFORMATION | _PROC_SYNCHRONIZE, False, int(pid))
    if not handle:
        error = ctypes.get_last_error()
        return "exited" if error == _ERROR_INVALID_PARAMETER else "unknown"
    try:
        kernel32.WaitForSingleObject.restype = ctypes.c_uint32
        kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        wait = kernel32.WaitForSingleObject(handle, 0)
        if wait == 0:  # WAIT_OBJECT_0: process object is signaled == exited
            return "exited"
        if wait != 0x102:  # WAIT_TIMEOUT: still running
            return "unknown"
        times = (ctypes.c_uint64 * 4)()
        if not kernel32.GetProcessTimes(
                handle, ctypes.byref(times, 0), ctypes.byref(times, 8),
                ctypes.byref(times, 16), ctypes.byref(times, 24)):
            return "unknown"
        return int(times[0]) + _FILETIME_TICKS_OFFSET
    finally:
        kernel32.CloseHandle(handle)


def _owner_lifetime_fields(lease: dict) -> dict:
    # Get-AwxLeaseLifetime owner block (contract lines 371-388).
    out = {"ownerProcessId": 0, "ownerProcessStartedAtUtc": "",
           "ownerState": "unknown", "recoveryReason": "owner-evidence-needed"}
    if (lease.get("ownerProcessId") is None
            or lease.get("ownerHostHash") is None
            or lease.get("ownerProcessStartedAtUtc") is None):
        return out
    try:
        pid = int(str(lease.get("ownerProcessId")).strip())
    except (TypeError, ValueError):
        return out
    ticks = _iso_to_ticks(lease.get("ownerProcessStartedAtUtc"))
    if pid <= 0 or ticks is None:
        return out
    out["ownerProcessId"] = pid
    llt = _lease_lifetime_mod()
    parsed = llt.parse_time(lease.get("ownerProcessStartedAtUtc"))
    out["ownerProcessStartedAtUtc"] = (
        llt.iso(parsed) if parsed else str(lease.get("ownerProcessStartedAtUtc")))
    if str(lease.get("ownerHostHash")) != _machine_owner_hash():  # -ceq
        out["recoveryReason"] = "remote-owner-evidence-needed"
        return out
    probe = _process_start_ticks(pid)
    if probe == "exited":
        out.update(ownerState="dead", recoveryReason="owner-process-exited")
    elif isinstance(probe, int):
        if probe == ticks:
            out.update(ownerState="alive", recoveryReason="owner-alive")
        else:
            out.update(ownerState="dead", recoveryReason="owner-pid-reused")
    return out


def _is_reparse_attr(path) -> bool:
    # Own-attribute check (Get-Item).Attributes -band ReparsePoint.
    import stat
    info = os.lstat(path)
    return (stat.S_ISLNK(info.st_mode)
            or bool(getattr(info, "st_file_attributes", 0) & 0x400))


def _unsafe_ancestor(path) -> bool:
    # Assert-AwxLeaseSafePath port: any existing symlink/reparse ancestor (or
    # an unreadable one) makes the path unsafe to trust.
    import stat
    ancestor = Path(os.path.abspath(path))
    while True:
        try:
            if os.path.lexists(ancestor):
                info = ancestor.lstat()
                if stat.S_ISLNK(info.st_mode) or (
                        getattr(info, "st_file_attributes", 0) & 0x400):
                    return True
        except OSError:
            return True
        parent = ancestor.parent
        if parent == ancestor:
            return False
        ancestor = parent


def _bound_scope_targets(patch_drop: Path, manifest_hash: str):
    # Read-AwxBoundTargetScope port (summary calls it only for hex64 hashes).
    scope_path = (patch_drop / _LEASE_SCOPES_REL.split("/", 1)[1]
                  / (manifest_hash.lower() + ".json"))
    if not scope_path.is_file():
        return None
    if _unsafe_ancestor(scope_path):
        raise ScopeError("reparse-traversal")
    raw = scope_path.read_bytes()
    if _sha256_bytes(raw) != manifest_hash.lower():
        raise ScopeError("target-manifest-changed")
    try:
        manifest = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError):
        raise ScopeError("target-scope-unproven")
    targets, seen = [], set()
    items = manifest.get("targets") if isinstance(manifest, dict) else None
    for target in items or []:
        if (not isinstance(target, dict) or "path" not in target
                or "sha256" not in target
                or not isinstance(target["path"], str)):
            raise ScopeError("target-scope-unproven")
        sha = target.get("sha256")
        if sha is not None and not _HASH_HEX64.fullmatch(str(sha)):
            raise ScopeError("target-scope-unproven")
        canonical = canon(target["path"])
        if canonical in seen:
            raise ScopeError("target-path-invalid")
        seen.add(canonical)
        targets.append(canonical)
    if not targets:
        raise ScopeError("target-scope-unproven")
    reserves = manifest.get("reservePaths") if isinstance(manifest, dict) else None
    for reservation in reserves or []:
        if not isinstance(reservation, str):
            raise ScopeError("target-scope-unproven")
        targets.append(canon(reservation))
    return targets


def _lease_lifetime_fields(patch_drop, lease_path, lease, raw_bytes, now):
    # Get-AwxLeaseLifetime port (owner block + heartbeat expiry extension).
    llt = _lease_lifetime_mod()
    result = {"leaseId": "", "taskIdHash": "", "ownerHash": "",
              "ownerProcessId": 0, "ownerProcessStartedAtUtc": "",
              "ownerState": "unknown", "recoveryReason": "owner-evidence-needed",
              "heartbeatState": "absent", "heartbeatAgeSeconds": None,
              "effectiveExpiresAtUtc": ""}
    expiry = llt.parse_time(lease.get("expiresAtUtc") or lease.get("expiresAt"))
    if expiry is not None:
        result["effectiveExpiresAtUtc"] = llt.iso(expiry)
    if "ownerId" in lease:
        result["ownerHash"] = _sha256_text(lease.get("ownerId"))
    lease_id = str(lease.get("leaseId") or "")
    if not _LEASE_ID_HEX32.fullmatch(lease_id):
        return result
    result["leaseId"] = lease_id
    task_hash = str(lease.get("taskIdHash") or "")
    if _HASH_HEX64.fullmatch(task_hash):
        result["taskIdHash"] = task_hash
    result.update(_owner_lifetime_fields(lease))
    heartbeat = llt.read_heartbeat(
        patch_drop / _LEASE_HEARTBEATS_REL.split("/", 1)[1],
        lease, raw_bytes, now)
    result["heartbeatState"] = heartbeat.get("state") or "absent"
    result["heartbeatAgeSeconds"] = heartbeat.get("ageSeconds")
    until = (llt.parse_time(heartbeat.get("expiresAtUtc"))
             if heartbeat.get("state") == "valid" else None)
    if until is not None and (expiry is None or until > expiry):
        result["effectiveExpiresAtUtc"] = llt.iso(until)
    return result


def _corrupt_status_row(topic, reason, lock_path):
    return {"topic": topic, "role": "", "status": "corrupt", "reason": reason,
            "expiryField": "", "expiresAtUtc": "", "lockPath": str(lock_path),
            "targetPaths": [], "hasTargetPaths": False, "leaseId": "",
            "taskIdHash": "", "ownerHash": "", "ownerProcessId": 0,
            "ownerProcessStartedAtUtc": "", "ownerState": "unknown",
            "recoveryReason": "owner-evidence-needed",
            "heartbeatState": "absent", "heartbeatAgeSeconds": None}


def _summary_from_rows(rows, dir_present: bool) -> dict:
    """Counts/topics dict shared by _summary_rows and the snapshot cache-hit
    path (sourceLeases stays empty; fast_lease_summary adds the projection)."""
    active = [r["topic"] for r in rows if r["status"] == "active"]
    expired = [r["topic"] for r in rows if r["status"] == "expired"]
    corrupt = [r["topic"] for r in rows if r["status"] == "corrupt"]
    return {"sourceLeaseDirPresent": dir_present,
            "sourceLeaseActiveCount": len(active),
            "sourceLeaseCorruptCount": len(corrupt),
            "sourceLeaseExpiredCount": len(expired),
            "sourceLeaseBlockingCount": len(rows),
            "sourceLeaseActiveTopics": active,
            "sourceLeaseCorruptTopics": corrupt,
            "sourceLeaseExpiredTopics": expired,
            "sourceLeases": []}


def _summary_rows(root: Path):
    """Get-AwxSourceEditLeaseSummary port -> (summary dict, full rows).

    Full rows keep lockPath/expiryField/hasTargetPaths which the ps1 -Json
    projection drops; fast_lease_summary applies the same projection."""
    llt = _lease_lifetime_mod()
    if llt is None:
        raise ScopeError("fast-status-unavailable")
    from datetime import datetime, timezone

    patch_drop = Path(root) / "__patch_drop__"
    locks = patch_drop / _LEASE_LOCKS_REL.split("/", 1)[1]
    now = datetime.now(timezone.utc)
    rows = []
    if not locks.exists():
        return _summary_from_rows(rows, False), rows
    if not locks.is_dir() or _is_reparse_attr(locks):
        rows.append(_corrupt_status_row("source-edit-locks",
                                        "lock-root-not-directory", locks))
        return _summary_from_rows(rows, True), rows
    try:
        lock_dirs = sorted(locks.glob("*.lock"), key=lambda p: p.name.lower())
    except OSError:
        rows.append(_corrupt_status_row("source-edit-locks",
                                        "lock-enumeration-failed", locks))
        return _summary_from_rows(rows, True), rows

    for lock_dir in lock_dirs:
        name = lock_dir.name
        base = name[:-5] if name.lower().endswith(".lock") else name
        row = _corrupt_status_row(_safe_lease_topic(base),
                                  "lease-json-missing", lock_dir)
        if not lock_dir.is_dir() or _is_reparse_attr(lock_dir):
            row["reason"] = "lock-not-directory"
            rows.append(row)
            continue
        # Rows built inside the ps1 loop always carry the targetPaths property
        # (possibly empty); only the early-corrupt literals lack it. The
        # conflict decision treats missing/empty/unknown scope identically.
        row["hasTargetPaths"] = True
        lease_path = lock_dir / "lease.json"
        if lease_path.is_file():
            try:
                if _is_reparse_attr(lease_path):
                    raise ScopeError("lease-reparse-point")
                raw = lease_path.read_bytes()
                lease = json.loads(raw)
                if lease is None:
                    raise ScopeError("lease-json-null")
                if not isinstance(lease, dict):
                    lease = {}
                targets = []
                if "targetPaths" in lease:
                    raw_targets = lease.get("targetPaths") or []
                    if not raw_targets:
                        raise ScopeError("lease-targets-empty")
                    if any(not isinstance(p, str) for p in raw_targets):
                        raise ScopeError("lease-targets-invalid")
                    targets = sorted({canon(p) for p in raw_targets})
                else:
                    manifest_hash = str(lease.get("targetManifestHash") or "")
                    if _HASH_HEX64.fullmatch(manifest_hash):
                        bound = _bound_scope_targets(patch_drop, manifest_hash)
                        if bound is not None:
                            targets = list(bound)
                row["targetPaths"] = targets
                if "role" in lease:
                    candidate = str(lease.get("role") or "")
                    row["role"] = (candidate
                                   if _LEASE_ROLE_OK.fullmatch(candidate)
                                   else "unknown")
                expiry_text, expiry_field = "", ""
                canonical_expiry = lease.get("expiresAtUtc")
                legacy_expiry = lease.get("expiresAt")
                if (canonical_expiry is not None
                        and str(canonical_expiry).strip()):
                    expiry_text = str(canonical_expiry)
                    expiry_field = "expiresAtUtc"
                elif (legacy_expiry is not None
                        and str(legacy_expiry).strip()):
                    expiry_text = str(legacy_expiry)
                    expiry_field = "expiresAt"
                row["expiryField"] = expiry_field
                if not expiry_text.strip():
                    row["reason"] = "expiry-missing"
                else:
                    expires = llt.parse_time(expiry_text)
                    if expires is None:
                        row["reason"] = "expiry-invalid"
                    else:
                        lt = _lease_lifetime_fields(
                            patch_drop, lease_path, lease, raw, now)
                        if lt["heartbeatState"] == "valid":
                            effective = llt.parse_time(
                                lt["effectiveExpiresAtUtc"])
                            if effective is not None:
                                expires = effective
                        row["expiresAtUtc"] = llt.iso(expires)
                        for key in ("leaseId", "taskIdHash", "ownerHash",
                                    "ownerProcessId",
                                    "ownerProcessStartedAtUtc", "ownerState",
                                    "recoveryReason", "heartbeatState",
                                    "heartbeatAgeSeconds"):
                            row[key] = lt[key]
                        row["status"] = ("expired" if expires <= now
                                         else "active")
                        row["reason"] = ""
            except (ScopeError, ValueError, OSError, TypeError):
                if row["reason"] == "lease-json-missing":
                    row["reason"] = "lease-json-invalid"
        rows.append(row)

    return _summary_from_rows(rows, True), rows


# --- lockDir-fingerprint snapshot cache ------------------------------------
# who/check (and every fast_lease_summary/fast_conflict_decision consumer)
# recompute the same rows from the same bytes on every call. The snapshot at
# var/agent-leases/status-snapshot.json stores full rows keyed by a stat-only
# fingerprint of source-edit-locks/-heartbeats/-scopes. A fingerprint hit
# refreshes only the fields that move without a lock-dir write (status vs now,
# alive ownerState re-probe, heartbeat age) and returns identical rows; any
# mismatch or error falls back to the real scan. --no-cache or
# AWX_SCOPE_SNAPSHOT=0 bypasses it entirely.


def _snapshot_cache_enabled() -> bool:
    flag = os.environ.get("AWX_SCOPE_SNAPSHOT", "1").strip().lower()
    return flag not in ("0", "false", "no", "off")


def _snapshot_path(root: Path) -> Path:
    return Path(root) / _SNAPSHOT_REL


def _leases_state_fingerprint(root: Path):
    """Stat-only fingerprint of the dirs feeding _summary_rows (locks,
    heartbeats, bound scopes): [relpath, mtime_ns, size, isdir] per entry.
    Any add/remove/rewrite changes it; reparse points are recorded but never
    descended into (os.walk keeps followlinks=False)."""
    import stat
    patch_drop = Path(root) / "__patch_drop__"
    fp = []
    for rel in (_LEASE_LOCKS_REL, _LEASE_HEARTBEATS_REL, _LEASE_SCOPES_REL):
        folder = patch_drop / rel.split("/", 1)[1]
        try:
            info = os.lstat(folder)
        except OSError:
            fp.append([rel, -1, 0, 0])
            continue
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & 0x400):
            fp.append([rel, -4, 0, 0])  # reparse: the scan flags it; never follow
            continue
        if not stat.S_ISDIR(info.st_mode):
            fp.append([rel, -2, info.st_size, 0])
            continue
        for base, dirs, files in os.walk(folder):
            for name in dirs + files:
                path = os.path.join(base, name)
                entry = [os.path.relpath(path, patch_drop)
                         .replace(os.sep, "/").lower(), -3, 0, 0]
                try:
                    st = os.lstat(path)
                    entry[1:] = [st.st_mtime_ns, st.st_size,
                                 1 if stat.S_ISDIR(st.st_mode) else 0]
                except OSError:
                    pass
                fp.append(entry)
    fp.sort()
    return fp


def _snapshot_store_rows(rows):
    return [dict(row) for row in rows]


def _snapshot_refresh_rows(cached_rows, snap_created, now, llt):
    """Rebuild rows from a fingerprint-matched snapshot: every field that can
    move without a lock-dir write is recomputed -- status from the row's
    effective expiry vs now (same formula as _summary_rows), a cached 'alive'
    ownerState is re-probed against the live pid exactly like
    _owner_lifetime_fields, and heartbeat age advances by the elapsed time."""
    snap_now = llt.parse_time(snap_created) if snap_created else None
    rows = []
    for src in cached_rows:
        row = dict(src)
        if row.get("status") in ("active", "expired"):
            expiry = llt.parse_time(row.get("expiresAtUtc"))
            if expiry is not None:
                row["status"] = "expired" if expiry <= now else "active"
        if row.get("ownerState") == "alive":
            # host hash was proven at scan time; only the pid can have died.
            ticks = _iso_to_ticks(row.get("ownerProcessStartedAtUtc"))
            pid = row.get("ownerProcessId") or 0
            probe = (_process_start_ticks(pid)
                     if pid and ticks is not None else "unknown")
            if probe == "exited":
                row.update(ownerState="dead",
                           recoveryReason="owner-process-exited")
            elif isinstance(probe, int) and probe != ticks:
                row.update(ownerState="dead",
                           recoveryReason="owner-pid-reused")
            elif probe == "unknown":
                row.update(ownerState="unknown",
                           recoveryReason="owner-evidence-needed")
            # probe == ticks -> still alive; nothing to rewrite
        age = row.get("heartbeatAgeSeconds")
        if (row.get("heartbeatState") == "valid" and age is not None
                and snap_now is not None):
            row["heartbeatAgeSeconds"] = max(
                0, int(age) + int((now - snap_now).total_seconds()))
        rows.append(row)
    return rows


def _write_snapshot(root: Path, fp, summary, rows, now) -> None:
    try:
        path = _snapshot_path(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        doc = {"schemaVersion": _SNAPSHOT_SCHEMA,
               "createdAtUtc": now.isoformat(),
               "dirPresent": bool(summary.get("sourceLeaseDirPresent")),
               "fingerprint": fp,
               "rows": _snapshot_store_rows(rows)}
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=True), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        pass  # cache is an optimization; never fail a call on it


def _summary_rows_cached(root: Path, use_cache=True):
    """_summary_rows behind the var/agent-leases snapshot. A fingerprint hit
    returns refreshed identical rows; a miss scans once and rewrites the
    snapshot. Any cache error falls back to a plain _summary_rows."""
    llt = _lease_lifetime_mod()
    if llt is None or not use_cache or not _snapshot_cache_enabled():
        return _summary_rows(root)
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    try:
        fp = _leases_state_fingerprint(root)
    except Exception:
        fp = None
    if fp is not None:
        try:
            doc = json.loads(_snapshot_path(root).read_bytes())
            if (isinstance(doc, dict)
                    and doc.get("schemaVersion") == _SNAPSHOT_SCHEMA
                    and doc.get("fingerprint") == fp
                    and isinstance(doc.get("rows"), list)):
                rows = _snapshot_refresh_rows(
                    doc["rows"], doc.get("createdAtUtc"), now, llt)
                _trace(root, "snapshot", event="cache", result="hit",
                       rowCount=len(rows))
                return _summary_from_rows(
                    rows, bool(doc.get("dirPresent"))), rows
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            pass
        _trace(root, "snapshot", event="cache", result="miss")
    summary, rows = _summary_rows(root)
    if fp is not None:
        _write_snapshot(root, fp, summary, rows, now)
    return summary, rows


def fast_lease_summary(root: Path, use_cache=True) -> dict:
    """Pure-Python twin of `status -Json`: identical rows/counts, no pwsh."""
    summary, rows = _summary_rows_cached(root, use_cache=use_cache)
    summary["sourceLeases"] = [
        {key: row.get(key) for key in _STATUS_PROJECTION} for row in rows]
    return summary


def fast_conflict_decision(root: Path, targets, exclude_lock=None,
                           use_cache=True) -> dict:
    """Get-AwxSourceEditConflictDecision port over _summary_rows."""
    _summary, rows = _summary_rows_cached(root, use_cache=use_cache)
    wanted = [canon(t) for t in (targets or [])]
    excluded = (os.path.normcase(os.path.normpath(str(exclude_lock)))
                if exclude_lock else None)
    conflicts = unrelated = unknown = 0
    for row in rows:
        if excluded and os.path.normcase(
                os.path.normpath(row["lockPath"])) == excluded:
            continue
        owned = row.get("targetPaths") or []
        if (row["status"] == "corrupt" or not row.get("hasTargetPaths")
                or not owned or not wanted):
            # Expiry is not proof a writer stopped; corrupt/unknown-scope
            # leases keep blocking every overlapping target until recovery.
            unknown += 1
            conflicts += 1
            continue
        if any(overlap(t, o) for t in wanted for o in owned):
            conflicts += 1
        else:
            unrelated += 1
    conflicting = sorted(
        t for t in wanted
        if any(row.get("hasTargetPaths")
               and (not excluded
                    or os.path.normcase(os.path.normpath(row["lockPath"]))
                    != excluded)
               and any(overlap(t, o) for o in (row.get("targetPaths") or []))
               for row in rows))
    return {"allowed": conflicts == 0,
            "conflictingLeaseCount": conflicts,
            "unrelatedLeaseCount": unrelated,
            "unknownScopeCount": unknown,
            "conflictingPaths": conflicting,
            "reason": ("source-lease-blocked" if unknown else
                       "source-target-overlap" if conflicts else ""),
            "repositoryWideHold": False}


def _verify_manifest_doc(root: Path, doc: dict) -> dict:
    """Test-AwxTargetManifest port for the in-memory check manifest."""
    result = {"verified": False, "reason": "target-scope-unproven",
              "targetCount": 0, "manifestHash": "", "targetPaths": [],
              "writePaths": []}
    targets = doc.get("targets") or []
    if not targets:
        return result
    root_p = os.path.abspath(str(root)).rstrip("\\/")
    seen = set()
    for target in targets:
        if (not isinstance(target, dict) or "path" not in target
                or "sha256" not in target):
            return result
        relative = str(target.get("path") or "")
        try:
            canonical = canon(relative)
        except ScopeError:
            result["reason"] = "target-path-invalid"
            return result
        if canonical in seen:
            result["reason"] = "target-path-invalid"
            return result
        seen.add(canonical)
        full = os.path.abspath(os.path.join(root_p, relative))
        if not full.lower().startswith(root_p.lower() + os.sep):
            result["reason"] = "target-path-invalid"
            return result
        ancestor = full
        while len(ancestor) >= len(root_p):
            try:
                if os.path.lexists(ancestor) and _is_reparse_attr(ancestor):
                    result["reason"] = "reparse-traversal"
                    return result
            except OSError:
                result["reason"] = "reparse-traversal"
                return result
            if ancestor == root_p:
                break
            ancestor = os.path.dirname(ancestor)
        expected = target.get("sha256")
        if expected is None:
            if os.path.exists(full):
                result["reason"] = "preimage-changed"
                return result
        else:
            mismatch = not _HASH_HEX64.fullmatch(str(expected))
            actual = None
            if not mismatch and os.path.isfile(full):
                try:
                    actual = _sha256_bytes(Path(full).read_bytes())
                except OSError:
                    result["reason"] = "target-evidence-unavailable"
                    return result
            if actual is None or actual != str(expected).lower():
                result["reason"] = "preimage-changed"
                return result
    result["targetCount"] = len(seen)
    result["writePaths"] = [t.get("path") for t in targets]
    for reservation in doc.get("reservePaths") or []:
        if not isinstance(reservation, str):
            result["reason"] = "target-evidence-unavailable"
            return result
        try:
            canonical = canon(reservation)
        except ScopeError:
            result["reason"] = "target-evidence-unavailable"
            return result
        if _unsafe_ancestor(os.path.join(root_p, *canonical.split("/"))):
            result["reason"] = "target-evidence-unavailable"
            return result
        seen.add(canonical)
    result["targetPaths"] = sorted(seen)
    result["verified"] = True
    result["reason"] = ""
    return result


def _status_conflict_ps(root: Path, doc: dict) -> dict:
    """ps1 `status -TargetManifest` fallback for when the fast reader is
    unavailable (AWX_SCOPE_FAST_STATUS=0 or missing lease_lifetime)."""
    import tempfile

    fd, manifest_path = tempfile.mkstemp(suffix=".json",
                                         prefix="awx-scope-check-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(doc, handle)
        # Windows temp paths must reach ps1 in POSIX form (backslash paths
        # trigger target-evidence-unavailable inside status -TargetManifest).
        manifest_posix = Path(manifest_path).resolve().as_posix()
        proc = run_ps(root, "status", manifest=manifest_posix,
                      want_json=True)
    finally:
        try:
            os.unlink(manifest_path)
        except OSError:
            pass
    summary = parse_json_lines(proc.stdout)
    if summary is None:
        raise ScopeError("check-evidence-unavailable:" +
                         (extract_ps_reason(proc) or "session-json-missing"))
    conflict = summary.get("targetConflict") or {}
    if proc.returncode != 0 and proc.returncode != 7:
        raise ScopeError("check-evidence-unavailable:" +
                         str(summary.get("reason") or
                             extract_ps_reason(proc) or proc.returncode))
    return {"allowed": conflict.get("allowed", True),
            "conflictingPaths": conflict.get("conflictingPaths") or [],
            "conflictingLeaseCount": conflict.get("conflictingLeaseCount"),
            "unrelatedLeaseCount": conflict.get("unrelatedLeaseCount"),
            "reason": conflict.get("reason") or ""}


def _check_target_conflict(root: Path, doc: dict, use_cache=True) -> dict:
    """check --path lease verdict: fast local verify+overlap, ps1 fallback."""
    if _fast_status_enabled():
        check = _verify_manifest_doc(root, doc)
        if not check["verified"]:
            raise ScopeError("check-evidence-unavailable:" +
                             str(check["reason"]))
        try:
            return fast_conflict_decision(root, check["targetPaths"],
                                          use_cache=use_cache)
        except Exception:
            pass  # unexpected fast-reader failure -> ps1 observer fallback
    return _status_conflict_ps(root, doc)


def _autoflow_inproc(argv):
    """lease_conflict_autoflow.main in-proc (same argv/stdout contract as the
    `python -B` child). None only when the module cannot be imported; a
    mid-run exception maps to the same nonzero-exit row a crashed child gives."""
    try:
        import contextlib
        import importlib
        import io
        flow = importlib.import_module("lease_conflict_autoflow")
    except Exception:
        return None
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            rc = flow.main(list(argv))
        except SystemExit as exc:
            code = exc.code
            rc = code if isinstance(code, int) else (0 if code is None else 2)
        except Exception as exc:
            err.write(f"{type(exc).__name__}: {exc}")
            rc = 6
    return subprocess.CompletedProcess(argv, rc, out.getvalue(),
                                       err.getvalue())


def run_journal(root: Path, *args, timeout=40):
    if not JOURNAL_PY.is_file():
        raise ScopeError("work-journal-missing")
    cmd = [sys.executable, "-B", str(JOURNAL_PY), *args, "--root", str(root)]
    return subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout,
                          **_hidden_console_kwargs())


def journal_note(root: Path, task_id: str, kind: str, text: str, refs=()):
    args = ["note", "--task", task_id, "--kind", kind, "--text", text[:MAX_TEXT]]
    for ref in refs:
        args += ["--ref", ref]
    proc = run_journal(root, *args)
    return proc.returncode == 0


def autoflow_plan(root: Path, goal_paths, task_id=None, execute=False, mark=True):
    """lease 겹침 감지 시 자동 분기 호출 ($demo1-lease-conflict-autoflow).
    execute=False/mark=False이면 순수 읽기 전용 프리뷰다."""
    if not AUTOFLOW_PY.is_file():
        return {"status": "unavailable", "reason": "autoflow-tool-missing"}
    argv = ["--root", str(root), "plan", "--goal-files", *goal_paths]
    if task_id:
        argv += ["--task", task_id]
    if execute:
        argv += ["--execute"]
    if not mark:
        argv += ["--no-mark"]
    # In-proc first: same main(argv)/JSON-line contract without a ~1 s Python
    # child spawn. The subprocess stays as fallback when import fails.
    proc = _autoflow_inproc(argv)
    if proc is None:
        try:
            proc = subprocess.run(
                [sys.executable, "-B", str(AUTOFLOW_PY), *argv],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=90, **_hidden_console_kwargs())
        except (OSError, subprocess.TimeoutExpired):
            return {"status": "unavailable", "reason": "autoflow-call-failed"}
    row = parse_json_lines(proc.stdout)
    if not isinstance(row, dict):
        return {"status": "error", "reason": "autoflow-json-missing",
                "exitCode": proc.returncode}
    return row


def claim_file(root: Path, task_id: str, topic: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "-", str(topic)).strip("-") or "default"
    return root / BASE / task_id / f"scope-claim-{safe}.json"


def claim_ref(task_id: str, topic: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "-", str(topic)).strip("-") or "default"
    return f"{BASE}/{task_id}/scope-claim-{safe}.json"


def load_claim(root: Path, task_id: str, topic: str) -> dict:
    path = claim_file(root, task_id, topic)
    if not path.is_file():
        raise ScopeError("scope-claim-missing")
    try:
        claim = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raise ScopeError("scope-claim-invalid")
    if claim.get("schemaVersion") != CLAIM_SCHEMA or claim.get("taskId") != task_id:
        raise ScopeError("scope-claim-invalid")
    return claim


def task_claims(root: Path, task_id: str, *, strict=False, topic=None) -> list:
    folder = root / BASE / task_id
    if strict and _unsafe_ancestor(folder):
        raise ScopeError("scope-claim-path-unsafe")
    out = []
    try:
        paths = ([claim_file(root, task_id, topic)] if topic else
                 sorted(p for p in folder.iterdir() if p.match("scope-claim-*.json")))
    except FileNotFoundError:
        return out
    except OSError:
        if strict:
            raise ScopeError("scope-claim-unavailable")
        return out
    for path in paths:
        try:
            if strict and _unsafe_ancestor(path):
                raise ScopeError("scope-claim-path-unsafe")
            doc = json.loads(path.read_bytes())
        except FileNotFoundError:
            if strict and not topic:
                raise ScopeError("scope-claim-unavailable")
            continue
        except (OSError, ValueError, RecursionError):
            if strict:
                raise ScopeError("scope-claim-unavailable")
            continue
        if (isinstance(doc, dict) and doc.get("schemaVersion") == CLAIM_SCHEMA
                and doc.get("taskId") == task_id
                and (not topic or doc.get("topic") == topic)):
            out.append(doc)
        elif strict:
            raise ScopeError("scope-claim-invalid")
    return out

def pick_claim(root: Path, task_id: str, topic=None) -> dict:
    claims = [c for c in task_claims(root, task_id) if not c.get("released")]
    if not claims:
        raise ScopeError("scope-claim-missing")
    if topic:
        for claim in claims:
            if claim.get("topic") == topic:
                return claim
        raise ScopeError("scope-claim-missing")
    if len(claims) > 1:
        raise ScopeError("claim-topic-required:" +
                         ",".join(str(c.get("topic")) for c in claims))
    return claims[0]


def save_claim(root: Path, claim: dict, *, expected=None) -> None:
    from owned_file_lock import OwnerLockBusy, owned_file_lock

    path = claim_file(root, claim["taskId"], claim["topic"])
    if _unsafe_ancestor(path):
        raise ScopeError("scope-claim-path-unsafe")
    try:
        with owned_file_lock(path.with_suffix(".write.lock"), timeout=2):
            if expected is not None and load_claim(root, claim["taskId"], claim["topic"]) != expected:
                raise ScopeError("scope-claim-generation-changed")
            tmp = path.with_name(path.name + "." + uuid4().hex + ".tmp")
            try:
                tmp.write_text(json.dumps(claim, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
                os.replace(tmp, path)
            finally:
                tmp.unlink(missing_ok=True)
    except OwnerLockBusy as error:
        raise ScopeError("scope-claim-write-busy") from error


_NAME_SORT_KEY = str.lower if os.name == "nt" else (lambda text: text)


def _task_dir_names(base: Path):
    try:
        with os.scandir(base) as entries:
            names = []
            for entry in entries:
                try:
                    if entry.is_dir():
                        names.append(entry.name)
                except OSError:
                    continue
    except OSError:
        return []
    names.sort(key=_NAME_SORT_KEY)
    return names


def _iter_task_file_paths(root: Path, name: str, limit: int = 512):
    """First `limit` task-file paths in the same case-insensitive sorted
    order as the former pathlib glob, without descending into every task."""
    base = Path(root) / BASE
    count = 0
    for dirname in _task_dir_names(base):
        if count >= limit:
            return
        candidate = base / dirname / name
        try:
            exists = os.path.lexists(candidate)
        except OSError:
            exists = False
        if exists:
            count += 1
            yield candidate


def _glob_name_matcher(pattern: str):
    import fnmatch

    flags = re.IGNORECASE if os.path.normcase("Aa") != "Aa" else 0
    return re.compile(fnmatch.translate(pattern), flags).match


def _iter_task_pattern_paths(root: Path, pattern: str, limit: int = 512):
    base = Path(root) / BASE
    count = 0
    matches = _glob_name_matcher(pattern)
    for dirname in _task_dir_names(base):
        if count >= limit:
            return
        task_path = base / dirname
        try:
            with os.scandir(task_path) as entries:
                names = [entry.name for entry in entries if matches(entry.name)]
        except OSError:
            continue
        names.sort(key=_NAME_SORT_KEY)
        for filename in names:
            count += 1
            yield task_path / filename
            if count >= limit:
                return


def _who_activity_entry_fingerprint(entry, rel_key: str):
    try:
        info = entry.stat(follow_symlinks=True)
        values = [info.st_mtime_ns, info.st_size, info.st_mode,
                  getattr(info, "st_ctime_ns", 0)]
    except OSError:
        values = [-1, 0, 0, 0]
    return [rel_key, *values]


def _who_activity_scan(root: Path, limit: int = 512):
    """Union scan for cmd_who: the same first-`limit` claim/journal path
    sets the separate bounded iterators return, with one pass over the task
    directories instead of two. Each item carries a stat fingerprint."""
    base = Path(root) / BASE
    claim_items, journal_items = [], []
    claim_match = _glob_name_matcher("scope-claim-*.json")
    journal_match = _glob_name_matcher("journal.json")
    for dirname in _task_dir_names(base):
        if len(claim_items) >= limit and len(journal_items) >= limit:
            break
        task_path = base / dirname
        try:
            with os.scandir(task_path) as entries:
                entry_list = list(entries)
        except OSError:
            continue
        by_name = {}
        journals, claims = [], []
        for entry in entry_list:
            by_name[entry.name] = entry
            if journal_match(entry.name):
                journals.append(entry.name)
            if claim_match(entry.name):
                claims.append(entry.name)
        journals.sort(key=_NAME_SORT_KEY)
        claims.sort(key=_NAME_SORT_KEY)
        if len(journal_items) < limit:
            for filename in journals:
                path = task_path / filename
                rel_key = f"{BASE}/{dirname}/{filename}"
                journal_items.append((path, _who_activity_entry_fingerprint(
                    by_name[filename], rel_key)))
                if len(journal_items) >= limit:
                    break
        if len(claim_items) < limit:
            for filename in claims:
                path = task_path / filename
                rel_key = f"{BASE}/{dirname}/{filename}"
                claim_items.append((path, _who_activity_entry_fingerprint(
                    by_name[filename], rel_key)))
                if len(claim_items) >= limit:
                    break
    return claim_items, journal_items


def _who_activity_fingerprint(claim_items, journal_items) -> dict:
    return {"claims": [item[1] for item in claim_items],
            "journals": [item[1] for item in journal_items]}


def _who_activity_cache_path(root: Path) -> Path:
    return Path(root) / _WHO_ACTIVITY_REL


def _read_who_activity_cache(root: Path, fingerprint: dict):
    try:
        doc = json.loads(_who_activity_cache_path(root).read_bytes())
        claims = doc.get("claims") if isinstance(doc, dict) else None
        journals = doc.get("journals") if isinstance(doc, dict) else None
        if (doc.get("schemaVersion") == _WHO_ACTIVITY_SCHEMA
                and doc.get("fingerprint") == fingerprint
                and isinstance(claims, list) and isinstance(journals, list)
                and all(isinstance(row, dict) for row in claims)
                and all(isinstance(row, dict) for row in journals)):
            _trace(root, "who-activity", event="cache", result="hit",
                   claimCount=len(claims), journalCount=len(journals))
            return claims, journals
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    _trace(root, "who-activity", event="cache", result="miss")
    return None


def _write_who_activity_cache(root: Path, fingerprint: dict, claims, journals) -> None:
    try:
        path = _who_activity_cache_path(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        doc = {"schemaVersion": _WHO_ACTIVITY_SCHEMA,
               "createdAtUtc": utcnow(), "fingerprint": fingerprint,
               "claims": claims, "journals": journals}
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=True, separators=(",", ":")),
                       encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        pass  # cache is an optimization; never fail a call on it


def _read_json_paths(paths):
    for path in paths:
        try:
            yield json.loads(path.read_bytes())
        except (OSError, ValueError):
            continue


def _who_activity_docs(root: Path, use_cache=True):
    claim_items, journal_items = _who_activity_scan(root)
    fingerprint = _who_activity_fingerprint(claim_items, journal_items)
    cache_allowed = use_cache and _snapshot_cache_enabled()
    if cache_allowed:
        cached = _read_who_activity_cache(root, fingerprint)
        if cached is not None:
            return cached
    claims = [doc for doc in _read_json_paths(path for path, _ in claim_items)
              if isinstance(doc, dict) and doc.get("schemaVersion") == CLAIM_SCHEMA]
    journals = [doc for doc in _read_json_paths(path for path, _ in journal_items)
                if isinstance(doc, dict) and doc.get("status") == "in_progress"]
    if cache_allowed:
        _write_who_activity_cache(root, fingerprint, claims, journals)
    return claims, journals


def iter_task_docs(root: Path, name: str):
    for path in _iter_task_file_paths(root, name):
        try:
            yield json.loads(path.read_bytes())
        except (OSError, ValueError):
            continue


def iter_journals(root: Path):
    for doc in iter_task_docs(root, "journal.json"):
        if isinstance(doc, dict) and doc.get("status") == "in_progress":
            yield doc


def iter_claims(root: Path):
    for path in _iter_task_pattern_paths(root, "scope-claim-*.json"):
        try:
            doc = json.loads(path.read_bytes())
        except (OSError, ValueError):
            continue
        if isinstance(doc, dict) and doc.get("schemaVersion") == CLAIM_SCHEMA:
            yield doc


STALE_JOURNAL_STRICT_HOURS = 24.0


def _journal_age_hours(journal: dict) -> float | None:
    from datetime import datetime, timezone

    raw = str(journal.get("updatedAtUtc") or journal.get("startedAtUtc") or "").strip()
    if not raw:
        return None
    try:
        stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return max(0.0, (datetime.now(timezone.utc) - stamp).total_seconds() / 3600.0)
    except ValueError:
        return None


def advisories_for(root: Path, paths, features, exclude_task=None):
    candidates = []
    for raw in paths or []:
        c = canon_or_none(raw)
        if c:
            candidates.append(c)
    feats = {str(f).strip().casefold() for f in (features or []) if str(f).strip()}
    out = []
    open_claim_tasks = set()
    for claim in iter_claims(root):
        if claim.get("released"):
            continue
        if claim.get("taskId"):
            open_claim_tasks.add(claim.get("taskId"))
        if claim.get("taskId") == exclude_task:
            continue
        owned = [t.get("path") for t in claim.get("targets", []) if isinstance(t, dict)]
        owned += list(claim.get("reservePaths") or [])
        hits = sorted({x for x in candidates for y in owned if x and y and overlap(x, y)})
        hit_feats = sorted(feats & {str(f).casefold() for f in claim.get("features", [])})
        regions = [r for r in claim.get("regions", [])
                   if isinstance(r, dict) and r.get("path") in candidates]
        if hits or hit_feats or regions:
            out.append({"kind": "claim-overlap", "taskId": claim.get("taskId"),
                        "agent": claim.get("agent"), "topic": claim.get("topic"),
                        "ownerId": claim.get("ownerId"), "paths": hits,
                        "features": hit_feats, "regions": regions,
                        "purpose": claim.get("purpose"), "blockingStrict": True})
    for journal in iter_journals(root):
        j_task = journal.get("taskId")
        if j_task == exclude_task:
            continue
        scope = [canon_or_none(s) for s in journal.get("plannedScope", [])]
        hits = sorted({x for x in candidates for y in scope if x and y and overlap(x, y)})
        if hits:
            age_h = _journal_age_hours(journal)
            has_claim = bool(j_task and j_task in open_claim_tasks)
            is_stale_unclaimed = (age_h is not None and age_h > STALE_JOURNAL_STRICT_HOURS and not has_claim)
            entry = {
                "kind": "stale-journal-scope-overlap" if is_stale_unclaimed else "journal-scope-overlap",
                "taskId": j_task,
                "agent": journal.get("agent"),
                "paths": hits,
                "purpose": str(journal.get("purpose"))[:200],
                "blockingStrict": not is_stale_unclaimed,
            }
            if age_h is not None:
                entry["ageHours"] = round(age_h, 1)
            if is_stale_unclaimed:
                entry["staleCandidate"] = True
            out.append(entry)
    return out


def lease_lifecycle(row) -> str:
    """live|stale|orphan from a ps1 status row (heartbeat already folded into
    the row's effective expiry). live는 강제 해제 금지, stale만 회수 대상."""
    status = str((row or {}).get("status") or "")
    if status == "corrupt":
        return "orphan"
    if status == "active" or (row or {}).get("ownerState") == "alive":
        return "live"
    if status == "expired":
        return "stale"
    return "unknown"


def lease_summary(root: Path, use_cache=True) -> dict:
    if _fast_status_enabled():
        try:
            return fast_lease_summary(root, use_cache=use_cache)
        except Exception:
            pass  # unexpected fast-reader failure -> keep the ps1 observer
    proc = run_ps(root, "status", want_json=True)
    summary = parse_json_lines(proc.stdout)
    if proc.returncode != 0 or not isinstance(summary, dict):
        raise ScopeError("lease-evidence-unavailable")
    return summary


def cmd_who(root: Path, args) -> int:
    summary = lease_summary(
        root, use_cache=not getattr(args, "no_cache", False))
    leases = summary.get("sourceLeases") or []
    for lease in leases:
        lease["lifecycle"] = lease_lifecycle(lease)
    claim_docs, journal_docs = _who_activity_docs(
        root, use_cache=not getattr(args, "no_cache", False))
    claims = []
    for claim in claim_docs:
        row = next((l for l in leases if l.get("topic") == claim.get("topic")), None)
        claims.append({
            "taskId": claim.get("taskId"), "agent": claim.get("agent"),
            "ownerId": claim.get("ownerId"), "topic": claim.get("topic"),
            "targets": [t.get("path") for t in claim.get("targets", [])],
            "reservePaths": claim.get("reservePaths") or [],
            "features": claim.get("features") or [],
            "regions": claim.get("regions") or [],
            "released": bool(claim.get("released")),
            "claimedAtUtc": claim.get("claimedAtUtc"),
            "releasedAtUtc": claim.get("releasedAtUtc"),
            "releaseReason": claim.get("releaseReason"),
            "leaseStatus": (row or {}).get("status") or "absent",
            "leaseLifecycle": lease_lifecycle(row) if row else "absent",
            "leaseExpiresAtUtc": (row or {}).get("expiresAtUtc"),
        })
    journals = [{"taskId": j.get("taskId"), "agent": j.get("agent"),
                 "purpose": j.get("purpose"), "plannedScope": j.get("plannedScope"),
                 "updatedAtUtc": j.get("updatedAtUtc")} for j in journal_docs]
    lifecycle_counts = {}
    for lease in leases:
        key = lease["lifecycle"]
        lifecycle_counts[key] = lifecycle_counts.get(key, 0) + 1
    limit = max(0, int(getattr(args, "limit", WHO_ROW_LIMIT)))
    if getattr(args, "all", False):
        view, shown_leases, shown_claims = "all", leases, claims
    else:
        view = "compact"
        shown_leases = [l for l in leases if l["lifecycle"] != "stale"][:limit]
        shown_claims = [c for c in claims if not c["released"]][:limit]
    print(json.dumps({"schemaVersion": SCHEMA, "action": "who", "view": view,
                      "leaseCounts": {"active": summary.get("sourceLeaseActiveCount"),
                                      "expired": summary.get("sourceLeaseExpiredCount"),
                                      "corrupt": summary.get("sourceLeaseCorruptCount"),
                                      "blocking": summary.get("sourceLeaseBlockingCount")},
                      "leaseLifecycleCounts": lifecycle_counts,
                      "leases": shown_leases,
                      "leasesOmitted": len(leases) - len(shown_leases),
                      "claims": shown_claims,
                      "claimsOmitted": len(claims) - len(shown_claims),
                      "claimCounts": {"open": sum(1 for c in claims if not c["released"]),
                                      "released": sum(1 for c in claims if c["released"]),
                                      "total": len(claims)},
                      "activeJournals": journals,
                      "activeJournalCount": len(journals),
                      "limit": limit, "hint": WHO_FOLD_HINT},
                     ensure_ascii=True))
    return 0


def markdown_only(doc: dict) -> bool:
    return (bool(doc.get("targets")) and not doc.get("reservePaths")
            and all(str(t.get("path", "")).endswith(".md")
                    for t in doc["targets"]))


def cmd_check(root: Path, args) -> int:
    if not args.path and not args.reserve_path and not args.feature:
        raise ScopeError("check-needs-path-or-feature")
    use_cache = not getattr(args, "no_cache", False)
    result = {"schemaVersion": SCHEMA, "action": "check", "allowed": True,
              "leaseConflict": None, "advisories": []}
    exit_code = 0
    goal_paths = []
    if args.path or args.reserve_path:
        doc = build_manifest(root, args.path or [], args.reserve_path or [],
                             require_file=False)
        if markdown_only(doc):
            result["markdownGuidance"] = MARKDOWN_GUIDE
        goal_paths = [t["path"] for t in doc["targets"]] + list(doc.get("reservePaths") or [])
        if doc["targets"]:
            conflict = _check_target_conflict(root, doc, use_cache=use_cache)
            if not conflict["allowed"]:
                result["allowed"] = False
                exit_code = 7
            result["leaseConflict"] = {
                "allowed": conflict.get("allowed", True),
                "conflictingPaths": conflict.get("conflictingPaths") or [],
                "conflictingLeaseCount": conflict.get("conflictingLeaseCount"),
                "unrelatedLeaseCount": conflict.get("unrelatedLeaseCount"),
                "reason": conflict.get("reason") or "",
            }
        else:
            # Reserve-only scope: the contract needs a file target in the
            # manifest, so compute the same exact/prefix overlap locally.
            reserves = doc.get("reservePaths") or []
            summary = lease_summary(root, use_cache=use_cache)
            leases = summary.get("sourceLeases") or []
            hits = sorted({r for r in reserves for row in leases
                           for t in (row.get("targetPaths") or [])
                           if overlap(r, t)})
            blocked = sum(1 for row in leases
                          if any(overlap(r, t) for r in reserves
                                 for t in (row.get("targetPaths") or []))
                          or row.get("status") == "corrupt")
            if blocked:
                result["allowed"] = False
                exit_code = 7
            result["leaseConflict"] = {
                "allowed": not blocked, "conflictingPaths": hits,
                "conflictingLeaseCount": blocked,
                "unrelatedLeaseCount": len(leases) - blocked,
                "reason": "source-target-overlap" if hits else "",
                "mode": "local-reserve-overlap",
            }
    result["advisories"] = advisories_for(root, args.path or [], args.feature or [],
                                         exclude_task=args.task)
    strict_blocking = [
        adv for adv in result["advisories"]
        if adv.get("blockingStrict", adv.get("kind") != "stale-journal-scope-overlap")
    ]
    if strict_blocking and args.strict:
        result["allowed"] = False
        exit_code = 7
    if exit_code == 7 and goal_paths:
        # 읽기 전용 프리뷰: 마커/요청 문서는 남기지 않는다
        result["leaseConflictAutoflow"] = autoflow_plan(
            root, goal_paths, task_id=args.task, execute=False, mark=False)
    print(json.dumps(result, ensure_ascii=True))
    return exit_code


def parse_regions(values):
    regions = []
    for raw in values or []:
        text = str(raw)
        path_text, _, note = text.partition(":")
        regions.append({"path": canon(path_text), "note": note.strip()[:200]})
    return regions


def cmd_claim(root: Path, args) -> int:
    agent = str(args.agent or "").strip()
    if not agent or not _SAFE_NAME.match(agent):
        raise ScopeError("agent-required")
    if not args.path and not args.reserve_path:
        raise ScopeError("claim-needs-targets")
    if not 1 <= int(args.ttl) <= 540:
        raise ScopeError("ttl-out-of-range")
    if args.owner_process_id is not None and not 0 < args.owner_process_id <= 2147483647:
        raise ScopeError("owner-process-id-invalid")
    doc = build_manifest(root, args.path or [], args.reserve_path or [])
    if len(doc["targets"]) + len(doc.get("reservePaths", [])) > MAX_ITEMS:
        raise ScopeError("claim-too-many-targets")
    markdown_note = MARKDOWN_GUIDE if markdown_only(doc) else None
    regions = parse_regions(args.region)
    features = [str(f).strip()[:80] for f in (args.feature or []) if str(f).strip()]

    task_id = args.task
    opened = {}
    if task_id:
        if not (root / BASE / task_id / "journal.json").is_file():
            raise ScopeError("task-journal-missing")
    else:
        slug = args.slug or re.sub(r"[^a-z0-9-]+", "-", (args.topic or agent).lower()).strip("-") or "scope"
        scope_args = []
        for t in doc["targets"]:
            scope_args += ["--scope", t["path"]]
        for r in doc.get("reservePaths", []):
            scope_args += ["--scope", r]
        purpose = args.purpose or f"scope claim by {agent} on {len(doc['targets'])} target(s)"
        proc = run_journal(root, "open", "--task", slug, "--agent", agent,
                           "--purpose", purpose[:400], *scope_args)
        opened = parse_json_lines(proc.stdout) or {}
        task_id = opened.get("taskId")
        if proc.returncode != 0 or not task_id:
            raise ScopeError("journal-open-failed:" + str(opened.get("reason") or proc.returncode))

    topic = re.sub(r"[^A-Za-z0-9_.-]", "-", str(args.topic or task_id)).strip("-") or "default"
    manifest_rel = f"{BASE}/{task_id}/scope-targets-{topic}.json"
    manifest_path = root / manifest_rel
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(doc, ensure_ascii=True), encoding="utf-8")

    owner = str(args.owner or f"{agent}-{task_id}")
    goal_paths = ([t["path"] for t in doc["targets"]] +
                  list(doc.get("reservePaths") or []))
    acquisition_id = None

    def release_unpublished():
        try:
            return run_ps(root, "end", topic=topic, owner=owner, task_id=task_id,
                          acquisition_id=acquisition_id, release_disposition="abort").returncode == 0
        except (ScopeError, OSError):
            return False

    def acquire_once():
        nonlocal acquisition_id
        acquisition_id = uuid4().hex
        process_proof = ({"owner_process_id": args.owner_process_id}
                         if args.owner_process_id is not None else {})
        try:
            result = run_ps(root, "begin", topic=topic, owner=owner, manifest=manifest_path,
                            ttl=args.ttl, task_id=task_id, want_json=True, acquisition_id=acquisition_id,
                            **process_proof)
        except ScopeError as error:
            if str(error) == "session-timeout" and not release_unpublished():
                raise ScopeError("session-timeout:cleanup-unconfirmed") from error
            raise
        proof = parse_json_lines(result.stdout) or {}
        reason = extract_ps_reason(result, proof)
        if result.returncode != 0:
            cleaned = release_unpublished()
            if not reason:
                reason = "acquisition-exit-unproven"
            if not cleaned and (result.returncode not in (2, 3, 5, 6, 7) or reason == "acquisition-exit-unproven"):
                reason += ":cleanup-unconfirmed"
            return result, proof, reason
        if not (
            proof.get("schema") == "awx.source-edit-acquired.v1"
            and proof.get("acquired") is True and proof.get("taskId") == task_id
            and proof.get("topic") == topic
            and os.path.normcase(os.path.normpath(str(proof.get("root", "")))) == os.path.normcase(str(root))
            and re.fullmatch(r"[0-9a-f]{32}", str(proof.get("leaseId", "")))
            and re.fullmatch(r"[0-9a-f]{64}", str(proof.get("fingerprint", "")))
            and re.fullmatch(r"[0-9a-f]{64}", str(proof.get("manifestHash", "")))
        ):
            cleanup = release_unpublished()
            cause = "acquisition-receipt-unproven" if cleanup else "acquisition-receipt-unproven:cleanup-unconfirmed"
            return result, {}, cause
        return result, proof, reason

    proc, receipt, reason = acquire_once()
    flow = None
    if proc.returncode == 7 or (proc.returncode == 6
                              and reason in _RECOVERABLE_EXIT6_REASONS):
        # 충돌 자동 처리: stale lease는 사용자 중개 없이 회수,
        # live 소유자에게만 1회 해제 요청. exit 6의 겹침 계열 사유도 동일 평가.
        flow = autoflow_plan(root, goal_paths, task_id=task_id, execute=True)
        if (isinstance(flow, dict) and flow.get("blocked") == []
                and (flow.get("staleReclaim") or {}).get("reclaimed")):
            # stale 회수로 겹침이 모두 해소됐으면 begin을 한 번만 재시도한다.
            proc, receipt, reason = acquire_once()
    if proc.returncode == 6 and reason == "preimage-changed":
        # manifest 작성~begin 사이에 대상이 생성/변경된 경우(세션 내 신규 파일
        # 포함): 현재 바이트를 preimage로 다시 선언해 begin을 한 번만 재시도한다.
        try:
            doc = build_manifest(root, args.path or [], args.reserve_path or [])
            manifest_path.write_text(json.dumps(doc, ensure_ascii=True),
                                     encoding="utf-8")
        except ScopeError:
            pass
        else:
            proc, receipt, reason = acquire_once()
    if proc.returncode != 0 or receipt.get("acquired") is not True:
        journal_note(root, task_id, "hold",
                     f"scope claim blocked: topic={topic} "
                     f"reason={reason or 'unknown'} exit={proc.returncode}")
        print(json.dumps({"schemaVersion": SCHEMA, "action": "claim", "acquired": False,
                          "taskId": task_id, "topic": topic, "exitCode": proc.returncode,
                          "reason": reason,
                          "leaseConflictAutoflow": flow,
                          "detail": (proc.stdout + proc.stderr).strip()[-MAX_TEXT:]},
                         ensure_ascii=True))
        return proc.returncode if proc.returncode else 6

    claim = {
        "schemaVersion": CLAIM_SCHEMA, "taskId": task_id, "agent": agent,
        "ownerId": owner, "topic": topic,
        "leaseId": receipt["leaseId"],
        "leaseName": receipt.get("leaseName"),
        "fingerprint": receipt.get("fingerprint"),
        "manifestHash": receipt.get("manifestHash"),
        "manifestPath": manifest_rel,
        "targets": doc["targets"], "reservePaths": doc.get("reservePaths", []),
        "features": features, "regions": regions,
        "purpose": args.purpose or "", "ttlMinutes": args.ttl,
        "claimedAtUtc": utcnow(), "released": False,
        "releasedAtUtc": None, "releaseReason": None,
    }
    try:
        save_claim(root, claim)
    except (OSError, ScopeError, ValueError, TypeError) as error:
        if not release_unpublished():
            raise ScopeError("claim-save-failed:cleanup-unconfirmed") from error
        raise
    journal_note(root, task_id, "plan",
                 f"claimed scope lease topic={topic} targets={len(doc['targets'])} "
                 f"features={','.join(features) or '-'}", [claim_ref(task_id, topic)])
    print(json.dumps({"schemaVersion": SCHEMA, "action": "claim", "acquired": True,
                      "taskId": task_id, "topic": topic,
                      **({"localMemoryContext": opened["localMemoryContext"]} if opened.get("localMemoryContext") else {}),
                      "leaseName": receipt.get("leaseName"),
                      "fingerprint": receipt.get("fingerprint"),
                      "manifestHash": receipt.get("manifestHash"),
                      "targets": doc["targets"],
                      "reservePaths": doc.get("reservePaths", []),
                      "features": features, "regions": regions,
                      "markdownGuidance": markdown_note,
                      "ttlMinutes": args.ttl}, ensure_ascii=True))
    return 0


def cmd_verify(root: Path, args) -> int:
    claim = pick_claim(root, args.task, getattr(args, "topic", None))
    if claim.get("released"):
        raise ScopeError("scope-already-released")
    proc = run_ps(root, "verify", topic=claim["topic"], owner=claim["ownerId"],
                  manifest=root / claim["manifestPath"],
                  fingerprint=claim["fingerprint"])
    print(json.dumps({"schemaVersion": SCHEMA, "action": "verify", "taskId": args.task,
                      "topic": claim["topic"], "verified": proc.returncode == 0,
                      "exitCode": proc.returncode,
                      "reason": extract_ps_reason(proc),
                      "detail": (proc.stdout + proc.stderr).strip()[-MAX_TEXT:]},
                     ensure_ascii=True))
    return proc.returncode


def cmd_heartbeat(root: Path, args) -> int:
    claim = pick_claim(root, args.task, getattr(args, "topic", None))
    if claim.get("released"):
        raise ScopeError("scope-already-released")
    proc = run_ps(root, "heartbeat", topic=claim["topic"], owner=claim["ownerId"],
                  fingerprint=claim["fingerprint"], ttl=args.ttl or claim.get("ttlMinutes"))
    row = parse_json_lines(proc.stdout)
    print(json.dumps({"schemaVersion": SCHEMA, "action": "heartbeat", "taskId": args.task,
                      "topic": claim["topic"], "renewed": proc.returncode == 0,
                      "exitCode": proc.returncode, "heartbeat": row}, ensure_ascii=True))
    return proc.returncode


def release_journal_close(root: Path, args, lease_failed: bool, reason: str,
                          own_leases_remain: bool = False):
    requested = args.close_result
    result = {"closed": False, "exitCode": None,
              "reason": "not-requested", "requestedResult": requested}
    if not requested:
        return result
    if lease_failed:
        result["reason"] = "lease-release-failed"
        return result
    if own_leases_remain:
        result["reason"] = "own-leases-remain"
        return result
    close_args = ["close", "--task", args.task, "--result", requested,
                  "--summary", (args.summary or f"scope {reason}")[:400],
                  "--idempotent"]
    if getattr(args, "check_evidence", False):
        close_args.append("--check-evidence")
    try:
        proc = run_journal(root, *close_args, timeout=120)
    except (ScopeError, OSError, subprocess.TimeoutExpired):
        result["reason"] = "journal-close-unavailable"
        return result
    receipt = parse_json_lines(proc.stdout)
    result["exitCode"] = proc.returncode
    if (proc.returncode == 0 and isinstance(receipt, dict)
            and receipt.get("status") == "closed"
            and receipt.get("result") == requested):
        result["closed"] = True
        result["reason"] = "closed"
        if receipt.get("alreadyClosed") is True:
            result["alreadyClosed"] = True
        return result
    result["reason"] = ("journal-close-failed" if proc.returncode
                        else "journal-close-receipt-mismatch")
    if isinstance(receipt, dict):
        for key in ("reason", "errorId"):
            if isinstance(receipt.get(key), str) and receipt[key]:
                result["reason"] = receipt[key][:160]
                break
    return result


def release_inventory(root: Path) -> list:
    """Observe the native ledger without a status cache."""
    summary = lease_summary(root, use_cache=False)
    rows = summary.get("sourceLeases") if isinstance(summary, dict) else None
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ScopeError("lease-evidence-unavailable")
    # Path.glob() in the fast reader can suppress traversal errors. Supplement
    # the status count with a strict enumeration before accepting absence.
    locks = root / _LEASE_LOCKS_REL
    if _unsafe_ancestor(locks):
        raise ScopeError("lease-evidence-unavailable")
    try:
        with os.scandir(locks) as entries:
            count = sum(entry.name.lower().endswith(".lock") for entry in entries)
    except FileNotFoundError:
        count = 0
    if count != len(rows):
        raise ScopeError("lease-evidence-unavailable")
    return rows


def cmd_release(root: Path, args, reason: str) -> int:
    wanted = getattr(args, "topic", None)
    expected_id = getattr(args, "lease_id", None)
    task_hash = _sha256_text(args.task)
    results, released_topics = [], []
    completed = []
    blocked_reason = None
    own_leases_remain = False
    claims = []
    try:
        if expected_id and (not wanted or not _LEASE_ID_HEX32.fullmatch(expected_id)):
            raise ScopeError("lease-id-requires-topic")
        records = task_claims(root, args.task, strict=True, topic=wanted)
        claims = [c for c in records if not c.get("released")]
        if expected_id and not any(c.get("leaseId") == expected_id for c in records):
            raise ScopeError("lease-identity-changed")
        for claim in claims:
            if not (_HASH_HEX64.fullmatch(str(claim.get("fingerprint") or ""))
                    and claim.get("topic") and claim.get("ownerId")):
                raise ScopeError("scope-claim-identity-unavailable")
            proc = run_ps(root, "end", topic=claim["topic"], owner=claim["ownerId"],
                          fingerprint=claim["fingerprint"],
                          release_disposition="abort" if reason == "abort" else None)
            result = {"topic": claim["topic"], "released": False,
                      "exitCode": proc.returncode,
                      "detail": (proc.stdout + proc.stderr).strip()[-200:]}
            results.append(result)
            if proc.returncode == 0:
                completed.append((claim, result))

        after = release_inventory(root)
        for claim, result in completed:
            if any((claim.get("leaseId") and row.get("leaseId") == claim["leaseId"]) or
                   (row.get("topic") == claim["topic"] and
                    (row.get("taskIdHash") == task_hash or row.get("status") == "corrupt"))
                   for row in after):
                result["reason"] = "lease-still-present-or-unverified"
                continue
            save_claim(root, dict(claim, released=True, releasedAtUtc=utcnow(), releaseReason=reason),
                       expected=claim)
            result["released"] = True
            released_topics.append(claim["topic"])

        remaining = [row for row in after
                     if row.get("taskIdHash") == task_hash or row.get("status") == "corrupt"]
        lease_ids = {c["leaseId"] for c in records if c.get("leaseId")}
        if any((not wanted or row.get("topic") == wanted or row.get("topic") == "source-edit-locks")
               for row in remaining) or any(row.get("leaseId") in lease_ids for row in after):
            blocked_reason = "lease-still-present-or-unverified"
        own_leases_remain = bool(args.close_result) and (
            bool(remaining) or any(not c.get("released")
                                   for c in task_claims(root, args.task, strict=True)))
    except (ScopeError, OSError, ValueError) as error:
        blocked_reason = str(error) if isinstance(error, ScopeError) else "lease-evidence-unavailable"

    if released_topics:
        kind = "hold" if reason == "abort" else "change"
        note = args.note or f"scope lease(s) released ({reason}): {','.join(released_topics)}"
        journal_note(root, args.task, kind, note,
                     [claim_ref(args.task, t) for t in released_topics])
    failed = bool(blocked_reason or any(not r["released"] for r in results))
    journal_close = release_journal_close(root, args, failed, reason,
                                          own_leases_remain=own_leases_remain)
    receipt = {"schemaVersion": SCHEMA, "action": reason, "taskId": args.task,
               "released": not failed, "topics": released_topics, "results": results,
               "journalClose": journal_close}
    if blocked_reason:
        receipt["reason"] = blocked_reason
    if not claims and not failed:
        receipt["alreadyReleased"] = True
    print(json.dumps(receipt, ensure_ascii=True))
    close_failed = bool(args.close_result) and not journal_close["closed"]
    return 6 if failed or close_failed else 0

def cmd_recover(root: Path, args) -> int:
    proc = run_ps(root, "recover")
    row = parse_json_lines(proc.stdout) or {}
    print(json.dumps({"schemaVersion": SCHEMA, "action": "recover",
                      "exitCode": proc.returncode, "result": row}, ensure_ascii=True))
    return proc.returncode


def cmd_stale_reclaim(root: Path, args) -> int:
    # stale(TTL/heartbeat 만료 + owner 생존 증거 없음) lease만 quarantine 회수.
    # live lease는 절대 건드리지 않는다. 구현은 lease_conflict_autoflow reclaim.
    if not AUTOFLOW_PY.is_file():
        raise ScopeError("autoflow-tool-missing")
    cmd = [sys.executable, "-B", str(AUTOFLOW_PY), "--root", str(root), "reclaim"]
    combined_targets = list(args.targets or []) + [[p] for p in (getattr(args, "path", None) or [])]
    for group in combined_targets:
        for target in (group if isinstance(group, list) else [group]):
            cmd += ["--targets", target]
    if args.task:
        cmd += ["--task", args.task]
    if args.stale_grace is not None:
        cmd += ["--stale-grace-seconds", str(args.stale_grace)]
    if args.include_orphan:
        cmd += ["--include-orphan"]
    if args.dry_run:
        cmd += ["--dry-run"]
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120,
                          **_hidden_console_kwargs())
    if proc.stdout.strip():
        print(proc.stdout.strip().splitlines()[-1])
    elif proc.returncode != 0:
        print(json.dumps({"schemaVersion": SCHEMA, "status": "error",
                          "reason": f"reclaim-failed:{proc.returncode}",
                          "detail": proc.stderr.strip()[-MAX_TEXT:]},
                         ensure_ascii=True))
    return proc.returncode


def cmd_show(root: Path, args) -> int:
    summary = lease_summary(root)
    leases = summary.get("sourceLeases") or []
    claims = []
    for claim in task_claims(root, args.task):
        row = next((l for l in leases if l.get("topic") == claim.get("topic")), None)
        claims.append({"claim": claim, "leaseStatus": (row or {}).get("status") or "absent",
                       "leaseExpiresAtUtc": (row or {}).get("expiresAtUtc")})
    journal = next((j for j in iter_task_docs(root, "journal.json")
                    if isinstance(j, dict) and j.get("taskId") == args.task), None)
    print(json.dumps({"schemaVersion": SCHEMA, "action": "show", "taskId": args.task,
                      "claims": claims,
                      "journal": None if journal is None else {
                          "status": journal.get("status"), "result": journal.get("result"),
                          "agent": journal.get("agent"),
                          "eventCount": len(journal.get("events", []))}},
                     ensure_ascii=True))
    return 0 if claims or journal else 6


def build_parser() -> argparse.ArgumentParser:
    import argparse

    class ScopeParser(argparse.ArgumentParser):
        """Terse usage errors: one usage line + the error + copy-paste
        examples; the full flag listing stays under `<action> --help`.
        Subparsers inherit this class via add_subparsers' parser_class."""

        def error(self, message):
            self.exit(2, self.format_usage() + f"error: {message}\n"
                      + _CLI_USAGE_EXAMPLES)

    parser = ScopeParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", default=str(DEFAULT_ROOT),
                        help="repo root (default: this checkout)")
    parser.add_argument("--json", action="store_true",
                        help="explicit JSON output (already the default)")
    parser.add_argument("--no-cache", dest="no_cache", action="store_true",
                        help="bypass the var/agent-leases lease snapshot")
    parser.add_argument("--no-trace", dest="no_trace", action="store_true",
                        help="skip lease trace writes")
    sub = parser.add_subparsers(dest="action", required=True)

    p = sub.add_parser("who", help="merged view: leases + claims + active journals")
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                   help="explicit JSON output (already the default)")
    view = p.add_mutually_exclusive_group()
    view.add_argument("--compact", action="store_true",
                      help="fold stale leases + released claims into counts (default)")
    view.add_argument("--all", action="store_true",
                      help="emit every lease and claim row (full dump)")
    p.add_argument("--limit", type=int, default=WHO_ROW_LIMIT, metavar="N",
                   help="compact-mode row cap per section (default %(default)s; 0 = counts only)")
    p.add_argument("--no-cache", dest="no_cache", action="store_true",
                   default=argparse.SUPPRESS,
                   help="bypass the var/agent-leases lease snapshot for this call")
    p.add_argument("--no-trace", action="store_true",
                   default=argparse.SUPPRESS,
                   help="skip lease trace writes for this call")
    p.set_defaults(func=cmd_who)

    p = sub.add_parser("check", help="may I touch these paths/features? exit 7 on conflict")
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                   help="explicit JSON output (already the default)")
    p.add_argument("--no-cache", dest="no_cache", action="store_true",
                   default=argparse.SUPPRESS,
                   help="bypass the var/agent-leases lease snapshot for this call")
    p.add_argument("--no-trace", action="store_true",
                   default=argparse.SUPPRESS,
                   help="skip lease trace writes for this call")
    p.add_argument("--path", action="append", default=[])
    p.add_argument("--reserve-path", action="append", default=[])
    p.add_argument("--feature", action="append", default=[])
    p.add_argument("--task", help="exclude this task's own claim from advisories")
    p.add_argument("--strict", action="store_true",
                   help="treat journal/feature advisories as conflicts")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("claim", help="open/attach journal + begin source lease + record claim")
    p.add_argument("--agent", required=True, help="agent name, e.g. devin, codex, grok")
    p.add_argument("--task", help="existing journal taskId to attach (else opens one)")
    p.add_argument("--slug", help="journal slug when opening a new task")
    p.add_argument("--topic", help="lease topic (default: taskId)")
    p.add_argument("--owner", help="lease ownerId (default: <agent>-<taskId>)")
    p.add_argument("--owner-process-id", type=int,
                   help="task-lifetime supervising ancestor PID, validated by the native lease guard")
    p.add_argument("--path", action="append", default=[])
    p.add_argument("--reserve-path", action="append", default=[],
                   help="directory prefix reservation (blocks children, not siblings)")
    p.add_argument("--feature", action="append", default=[],
                   help="advisory feature/logic label other agents can match")
    p.add_argument("--region", action="append", default=[],
                   help="'path:note' sub-file region hint (advisory)")
    p.add_argument("--purpose")
    p.add_argument("--ttl", type=int, default=180, help="lease TTL minutes (1-540)")
    p.set_defaults(func=cmd_claim)

    p = sub.add_parser("verify", help="re-validate claimed targets before editing")
    p.add_argument("--task", required=True)
    p.add_argument("--topic", help="which claim when the task holds several")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("heartbeat", help="renew the claimed lease TTL")
    p.add_argument("--task", required=True)
    p.add_argument("--topic", help="which claim when the task holds several")
    p.add_argument("--ttl", type=int)
    p.set_defaults(func=cmd_heartbeat)

    p = sub.add_parser("done", help="release lease(s) on completion (+journal note)")
    p.add_argument("--task", required=True)
    p.add_argument("--topic", help="release only this claim (default: all unreleased)")
    p.add_argument("--lease-id", help="release only this acquisition; requires --topic")
    p.add_argument("--note")
    p.add_argument("--close-result", choices=("verified", "partial", "blocked", "superseded"))
    p.add_argument("--summary")
    p.add_argument("--check-evidence", action="store_true",
                   help="validate journal evidence before closing")
    p.set_defaults(func=lambda r, a: cmd_release(r, a, "done"))

    p = sub.add_parser("abort", help="release lease(s) on abandon (+journal hold note)")
    p.add_argument("--task", required=True)
    p.add_argument("--topic", help="release only this claim (default: all unreleased)")
    p.add_argument("--lease-id", help="release only this acquisition; requires --topic")
    p.add_argument("--note")
    p.add_argument("--close-result", choices=("abandoned", "blocked", "partial"))
    p.add_argument("--summary")
    p.add_argument("--check-evidence", action="store_true",
                   help="validate journal evidence before closing")
    p.set_defaults(func=lambda r, a: cmd_release(r, a, "abort"))

    p = sub.add_parser("recover", help="reclaim leases with proven-dead owners only")
    p.set_defaults(func=cmd_recover)

    p = sub.add_parser("reclaim",
                       help="quarantine stale (TTL/heartbeat-expired) foreign leases; live never touched")
    p.add_argument("--targets", action="append", nargs="+", default=[],
                   help="limit reclaim to leases overlapping these paths")
    p.add_argument("--path", action="append", default=[],
                   help="alias for --targets (single path per flag)")
    p.add_argument("--task", help="my taskId (journal AUTO:lease-reclaimed)")
    p.add_argument("--stale-grace", dest="stale_grace", type=int, default=None,
                   help="min seconds past effective expiry (default 120)")
    p.add_argument("--include-orphan", action="store_true",
                   help="legacy option retained for compatibility")
    p.add_argument("--dry-run", action="store_true",
                   help="report candidates without moving anything")
    p.add_argument("--no-cache", dest="no_cache", action="store_true",
                   default=argparse.SUPPRESS, help="bypass lease snapshot")
    p.add_argument("--no-trace", dest="no_trace", action="store_true",
                   default=argparse.SUPPRESS, help="skip lease trace writes")
    p.set_defaults(func=cmd_stale_reclaim)

    p = sub.add_parser("gc",
                       help="quarantine expired leases with confirmed dead owners")
    p.add_argument("--targets", action="append", nargs="+", default=[],
                   help="limit reclaim to leases overlapping these paths")
    p.add_argument("--path", action="append", default=[],
                   help="alias for --targets (single path per flag)")
    p.add_argument("--task", help="my taskId (journal AUTO:lease-reclaimed)")
    p.add_argument("--stale-grace", dest="stale_grace", type=int, default=None,
                   help="min seconds past effective expiry (default 120)")
    p.add_argument("--include-orphan", action="store_true", default=True,
                   help="legacy option retained for compatibility")
    p.add_argument("--dry-run", action="store_true",
                   help="report candidates without moving anything")
    p.add_argument("--no-cache", dest="no_cache", action="store_true",
                   default=argparse.SUPPRESS, help="bypass lease snapshot")
    p.add_argument("--no-trace", dest="no_trace", action="store_true",
                   default=argparse.SUPPRESS, help="skip lease trace writes")
    p.set_defaults(func=cmd_stale_reclaim)

    p = sub.add_parser("show", help="claim + lease + journal state for one taskId")
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                   help="explicit JSON output (already the default)")
    p.add_argument("--no-cache", dest="no_cache", action="store_true",
                   default=argparse.SUPPRESS, help="bypass lease snapshot")
    p.add_argument("--no-trace", dest="no_trace", action="store_true",
                   default=argparse.SUPPRESS, help="skip lease trace writes")
    p.add_argument("--task", required=True)
    p.set_defaults(func=cmd_show)
    return parser


def _stdio_replace_errors():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, 'reconfigure', None)
        if not callable(reconfigure):
            continue
        try:
            reconfigure(errors='replace')
        except (OSError, ValueError):
            pass


def main(argv=None) -> int:
    _stdio_replace_errors()
    parser = build_parser()
    args = parser.parse_args(argv)  # --help/usage errors exit here, untraced
    root = Path(args.root).resolve()
    import time
    started = time.perf_counter()
    action = getattr(args, "action", "?")
    trace_token = _NO_TRACE.set(getattr(args, "no_trace", False))
    try:
        rc = args.func(root, args)
        _trace_call(root, action, rc, started)
        return rc
    except ScopeError as error:
        print(json.dumps({"schemaVersion": SCHEMA, "status": "error",
                          "reason": str(error)}, ensure_ascii=True))
        reason = str(error)
        if "owner" in reason or "released" in reason:
            rc = 3
        elif "conflict" in reason:
            rc = 7
        else:
            rc = 6
        _trace_call(root, action, rc, started, error=reason)
        return rc
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(json.dumps({"schemaVersion": SCHEMA, "status": "error",
                          "reason": f"scope-io-or-evidence-error:{error}"},
                         ensure_ascii=True))
        _trace_call(root, action, 6, started, error=str(error))
        return 6
    finally:
        _NO_TRACE.reset(trace_token)


if __name__ == "__main__":
    sys.exit(main())
