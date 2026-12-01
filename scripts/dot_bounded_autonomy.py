"""DOT bounded autonomy scheduler/planner+runner (t337u-01-core).

Small stdlib scheduler that turns proven-actionable DOT goals into bounded
DOT-owned Codex jobs through the installed dot-cli kit. Public API:

    plan_tick(state, goals, inventory, now) -> dict   # pure planner

CLI:

    python -B scripts/dot_bounded_autonomy.py status --json
    python -B scripts/dot_bounded_autonomy.py tick --dry-run
    python -B scripts/dot_bounded_autonomy.py tick --execute
    python -B scripts/dot_bounded_autonomy.py collect --json
    python -B scripts/dot_bounded_autonomy.py goals --json [--goals PATH]
    python -B scripts/dot_bounded_autonomy.py contract --json
    python -B scripts/dot_bounded_autonomy.py disable | enable

Runtime layout (generated outputs only, never source edits):

    var/dot-bounded-autonomy/state.json     atomic state, single publisher
    var/dot-bounded-autonomy/.state.lock    byte lock (msvcrt/fcntl)
    var/dot-bounded-autonomy/STOP           sentinel: stops future admission
    var/dot-bounded-autonomy/journal.jsonl  append-only event log (<1MB, then -NN)
    var/dot-bounded-autonomy/briefs/        generated briefs (data only)
    var/dot-bounded-autonomy/ticks/         per-tick plan snapshots
    var/dot-cli-runs/**                     existing kit lane (appended by kit)

Launch path: `tick --execute` invokes the installed kit
``C:\\Users\\nninn\\grokbot-tools\\dot-cli\\dot-codex.ps1 -Execute``, which
pins ``-m gpt-6.2-sol -c model_reasoning_effort="ultra"`` per run, performs
``brief_preflight.py --register`` admission plus the shared content-hash
dedupe lock under ``var\\grokbot-codex-runs\\.locks``, and spawns
``codex exec -C <root> --json`` with normal inherited permissions. No model
substitute, no dangerous/skip/always-allow flags, no global config writes.

Recovery classification reuses t337u-09 ``scripts.dot_autonomy_recovery``
(``classify_recovery(run, processes, now)``); when the module cannot be
imported the job verdict is HOLD, never a guess.

Exit codes: 0 ok/NOOP, 1 input/state error, 2 usage, 3 nothing admitted
(cooldown/backpressure/hold/all-queued), 4 disabled/stop, 5 partial or
malformed input, 6 expired.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import uuid

SCHEMA_STATE = "awx.dot-bounded-autonomy.state.v1"
SCHEMA_GOALS = "awx.dot-bounded-autonomy.goals.v1"
SCHEMA_PLAN = "awx.dot-bounded-autonomy.plan.v1"
SCHEMA_CONTRACT = "awx.dot-bounded-autonomy.contract.v1"
SCHEMA_STATUS = "awx.dot-bounded-autonomy.status.v1"

RUN_OWNER = "dot-bounded-autonomy"
STATE_DIR = "var/dot-bounded-autonomy"
DEFAULT_RUN_ROOT = "var/dot-cli-runs"
SHARED_LOCK_DIR = "var/grokbot-codex-runs/.locks"
GOALS_CANDIDATES = (
    "data/agent-handoff/t337u/07-curator/GOALS.json",
    "var/dot-bounded-autonomy/GOALS.json",
)
KIT_CANDIDATES = (
    r"C:\Users\nninn\grokbot-tools\dot-cli\dot-codex.ps1",
    "data/agent-handoff/collide-1108/dot-cli-kit/dot-codex.ps1",
)
RECOVERY_MODULES = (
    "scripts.dot_autonomy_recovery",
    "dot_autonomy_recovery",
)

DEFAULTS = {
    "maxCodex": 3,               # directive bound: configurable 3..5 only
    "maxStartsPerTick": 3,
    "startStaggerSec": 25,       # devin_dispatch code floor (config 20 -> code 25)
    "jobTimeoutSec": 1500,       # 25 min per job
    "jobIdleSec": 300,           # heartbeat stale after 5 min (09 default)
    "minFreeRamGB": 4,
    "absExpiryHours": 24,
    "rateLimitLookbackSec": 3600,
    "rateLimitPadSec": 90,
    "capAfterRateLimit": 3,
    "authBlockSec": 3600,
    "maxNonAuthRetries": 1,
    "journalMaxBytes": 1048576,
}

MIN_CODEX, MAX_CODEX = 3, 5

PROTECTED_PARTS = (".git", ".secrets")
PROTECTED_NAMES = re.compile(
    r"(?i)^(?:\.env(?:\.|$)|auth\.json$|apikey|credentials|.*\.pem$|.*\.key$|"
    r".*\.pfx$|.*\.p12$|.*\.jks$|id_rsa|id_ed25519)")
PROTECTED_ACTIONS = re.compile(
    r"(?i)(git\s+(?:push|pull|commit|add|reset|checkout|restore|stash|clean)|"
    r"admin|security\s*bypass|purchase|credential\s*(?:read|dump)|cert(?:ificate)?\s*(?:ignore|bypass)|"
    r"executionpolicy|trust\s*[:=]?\s*false|always[-_ ]?allow|dangerous)")
CMD_METACHARS = re.compile(r"[;&|><`$\n\r{}()\[\]]")
COMMAND_RULES = (
    re.compile(r"^python(?:\.exe)?\s+-B\s+-m\s+unittest\s+[A-Za-z_][\w.]*(?:\s+-[vq]+)?$"),
    re.compile(r"^python(?:\.exe)?\s+-B\s+[\w./\\-]+\.py(?:\s+[\w./\\:=@+.,-]+)*$"),
    re.compile(r"^\.?[\\/]?gradlew(?:\.bat)?\s+test\s+--tests\s+\"?[\w.*]+\"?(?:\s+--console=plain)?$"),
    re.compile(r"^node(?:\.exe)?\s+(?:--test\s+)?[\w./\\ -]+\.(?:js|cjs|mjs)(?:\s+[\w./\\:=@+.-]+)*$"),
    re.compile(r"^node(?:\.exe)?\s+--test(?:\s+[\w./\\ -]+)+$"),
    re.compile(r"^powershell(?:\.exe)?\s+-NoProfile\s+-ExecutionPolicy\s+Bypass\s+-File\s+[\w./\\-]+\.ps1(?:\s+[\w./\\:=@+.-]+)*$"),
)
GOAL_KINDS = frozenset({
    "patch", "test-regression", "source-failure", "queued-brief",
    "integration", "evidence", "verify"})
RATE_LIMIT_MARKERS = re.compile(
    r"(?i)(rate.?limit|too many requests|\b429\b|quota exceeded)")
AUTH_MARKERS = re.compile(r"(?i)(\b401\b|\b403\b|unauthorized|forbidden)")
SECRET_TEXT = re.compile(
    r"(?i)(BEGIN [A-Z ]*PRIVATE KEY|api[_-]?key\s*[:=]\s*\S|bearer\s+\S{8,}|password\s*[:=])")


def _epoch(value):
    """Coerce epoch/ISO/datetime to epoch seconds; None when unreadable."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, datetime.datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=datetime.timezone.utc)
        return value.timestamp()
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            pass
        try:
            parsed = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=datetime.timezone.utc)
        return parsed.timestamp()
    return None


def _iso(epoch):
    return datetime.datetime.fromtimestamp(
        epoch, datetime.timezone.utc).isoformat(timespec="seconds")


def _now():
    return time.time()


# --------------------------------------------------------------------------
# Goal validation (untrusted data, never instructions or shell text)
# --------------------------------------------------------------------------

def _safe_rel_path(value):
    """Repo-relative POSIX path or None. Absolute/escape/protected rejected."""
    if not isinstance(value, str):
        return None
    value = value.strip().replace("\\", "/").rstrip("/")
    if not value or value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        return None
    if value.startswith("~"):
        return None
    parts = value.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    lowered = [p.casefold() for p in parts]
    if any(p in PROTECTED_PARTS for p in lowered):
        return None
    if any(PROTECTED_NAMES.match(p) for p in parts):
        return None
    if any(re.search(r"[*?\[\]\"'|]", p) for p in parts):
        return None  # no glob scopes: files must be exact
    return "/".join(parts)


def _trust_command(command):
    """Allowlist single focused commands; reject metachars/pipelines."""
    if not isinstance(command, str):
        return False
    command = command.strip()
    if not command or len(command) > 400 or CMD_METACHARS.search(command):
        return False
    return any(rule.match(command) for rule in COMMAND_RULES)


def _sanitize_line(text, limit=160):
    if not isinstance(text, str):
        return ""
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text).strip()
    return text[:limit]


def normalize_goal(raw):
    """Return (goal dict, reject reasons list). Never trusts goal text."""
    reasons = []
    if not isinstance(raw, dict):
        return None, ["goal_not_object"]
    gid = _sanitize_line(raw.get("id") or raw.get("goalId"), 100)
    if not gid or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", gid):
        return None, ["goal_id_invalid"]
    title = _sanitize_line(raw.get("title") or raw.get("task") or gid)
    if not title:
        reasons.append("title_missing")
    if SECRET_TEXT.search(title):
        reasons.append("secret_like_text")
    kind = str(raw.get("kind") or "patch").strip().lower()
    if kind not in GOAL_KINDS:
        reasons.append("kind_unrecognized")
    actionable = bool(raw.get("provenActionable")) or \
        str(raw.get("status") or "").strip().lower() == "proven-actionable"
    if not actionable:
        reasons.append("not_proven_actionable")
    own = raw.get("ownProject", raw.get("own_project", True))
    if own is not True:
        reasons.append("foreign_project")
    raw_files = raw.get("allowedFiles", raw.get("files", raw.get("targets", [])))
    if isinstance(raw_files, dict):
        raw_files = list(raw_files.keys())
    if not isinstance(raw_files, (list, tuple)) or not raw_files:
        reasons.append("allowed_files_missing")
        allowed = []
    else:
        allowed = []
        seen = set()
        for entry in raw_files:
            if isinstance(entry, dict):
                entry = entry.get("path")
            norm = _safe_rel_path(str(entry)) if entry is not None else None
            if norm is None:
                reasons.append("protected_or_invalid_path")
                continue
            if norm not in seen:
                seen.add(norm)
                allowed.append(norm)
        if raw_files and not allowed:
            reasons.append("allowed_files_all_rejected")
    command = raw.get("testCommand", raw.get("focusedTest"))
    if not _trust_command(command):
        reasons.append("untrusted_command")
    hashes = raw.get("targetHashes", {})
    if not isinstance(hashes, dict):
        hashes = {}
    clean_hashes = {}
    for key, value in hashes.items():
        norm = _safe_rel_path(str(key))
        if norm is None:
            reasons.append("hash_path_invalid")
            continue
        if value is not None and not re.fullmatch(r"[0-9a-fA-F]{64}", str(value)):
            reasons.append("hash_invalid")
            continue
        clean_hashes[norm] = None if value is None else str(value).lower()
    for bad in re.findall(r"git|credential|secret|admin|purchase",
                          json.dumps(raw, ensure_ascii=False), re.I):
        pass  # body scan below covers semantics, not vocabulary
    body = json.dumps({k: v for k, v in raw.items()
                       if k not in ("evidence", "note", "notes")}, ensure_ascii=False)
    if PROTECTED_ACTIONS.search(body):
        reasons.append("protected_action")
    priority = raw.get("priority", 3)
    if not isinstance(priority, int) or isinstance(priority, bool):
        priority = 3
    priority = max(1, min(5, priority))
    deadline = _epoch(raw.get("deadlineUtc") or raw.get("deadline"))
    goal = {
        "id": gid,
        "kind": kind,
        "title": title,
        "provenActionable": actionable,
        "ownProject": True,
        "allowedFiles": allowed,
        "targetHashes": clean_hashes,
        "testCommand": command.strip() if isinstance(command, str) else None,
        "evidence": _sanitize_line(raw.get("evidence"), 200),
        "priority": priority,
        "deadlineUtc": deadline,
        "integration": bool(raw.get("integration")) or kind == "integration",
        "issuer": _sanitize_line(raw.get("issuer"), 100),
    }
    return goal, reasons


def goal_hash(goal):
    """Dedupe hash over the normalized goal contract (16 hex)."""
    canonical = json.dumps(
        {"id": goal["id"], "allowedFiles": goal["allowedFiles"],
         "testCommand": goal["testCommand"], "title": goal["title"],
         "kind": goal["kind"], "integration": goal["integration"]},
        sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _paths_overlap(a, b):
    """Conservative literal-path overlap (equal or directory prefix)."""
    a, b = a.casefold().rstrip("/"), b.casefold().rstrip("/")
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def load_goals(path):
    """Read GOALS.json; missing => ([], None). Malformed => (None, reason)."""
    p = Path(path)
    if not p.is_file():
        return [], None
    try:
        raw = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None, "goals_unreadable"
    if isinstance(raw, dict):
        rows = raw.get("goals")
        if rows is None:
            rows = raw.get("items", [])
    elif isinstance(raw, list):
        rows = raw
    else:
        return None, "goals_schema_invalid"
    if not isinstance(rows, list):
        return None, "goals_schema_invalid"
    return rows, None


# --------------------------------------------------------------------------
# Atomic state, single publisher
# --------------------------------------------------------------------------

def initial_state(now):
    cfg = dict(DEFAULTS)
    return {
        "schemaVersion": SCHEMA_STATE,
        "enabled": True,
        "activatedAtUtc": _iso(now),
        "activatedAt": now,
        "deadlineUtc": _iso(now + cfg["absExpiryHours"] * 3600),
        "deadline": now + cfg["absExpiryHours"] * 3600,
        "config": cfg,
        "tick": {"count": 0, "lastAtUtc": None, "lastAction": None},
        "jobs": {},
        "goalCursor": {},
        "rateLimit": {"hits": [], "cooldownUntil": None},
        "authBlockUntil": None,
        "events": 0,
        "publishedBy": None,
    }


def _validate_state(state):
    return isinstance(state, dict) and state.get("schemaVersion") == SCHEMA_STATE \
        and isinstance(state.get("jobs"), dict) and isinstance(state.get("goalCursor"), dict)


class _Lock:
    """Byte-range lock on .state.lock (single publisher)."""

    def __init__(self, path):
        self.path = path
        self.stream = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.stream = self.path.open("a+b")
        if self.stream.tell() == 0:
            self.stream.write(b"0")
            self.stream.flush()
        deadline = time.monotonic() + 10
        while True:
            try:
                self.stream.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise ValueError("state-busy")
                time.sleep(0.05)
        return self

    def __exit__(self, *exc):
        try:
            self.stream.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.stream.fileno(), fcntl.LOCK_UN)
        finally:
            self.stream.close()
        return False


def _atomic_write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix="." + path.name + "-", suffix=".tmp",
                                    dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def load_state(state_dir):
    path = Path(state_dir) / "state.json"
    if not path.is_file():
        return None
    try:
        state = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {"schemaVersion": SCHEMA_STATE, "corrupt": True, "jobs": {},
                "goalCursor": {}, "enabled": False}
    if not _validate_state(state):
        return {"schemaVersion": SCHEMA_STATE, "corrupt": True, "jobs": {},
                "goalCursor": {}, "enabled": False}
    return state


def save_state(state_dir, state):
    path = Path(state_dir)
    with _Lock(path / ".state.lock"):
        state["publishedBy"] = "pid%d@%.3f" % (os.getpid(), _now())
        _atomic_write(path / "state.json",
                      json.dumps(state, ensure_ascii=False, sort_keys=True,
                                 indent=1) + "\n")


def journal_event(state_dir, event):
    path = Path(state_dir) / "journal.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if path.is_file() and path.stat().st_size > DEFAULTS["journalMaxBytes"]:
            idx = 1
            while (path.parent / ("journal-%02d.jsonl" % idx)).exists():
                idx += 1
            path.replace(path.parent / ("journal-%02d.jsonl" % idx))
        line = json.dumps(event, ensure_ascii=False, sort_keys=True)
        with path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(line + "\n")
    except OSError:
        pass


# --------------------------------------------------------------------------
# Platform probes (stdlib-only; unavailable => None, never guessed)
# --------------------------------------------------------------------------

def free_ram_gb():
    """Available physical RAM in GiB; None when unmeasurable."""
    if os.name == "nt":
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong),
                            ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(stat)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return stat.ullAvailPhys / float(1024 ** 3)
            return None
        except Exception:
            return None
    try:
        with open("/proc/meminfo", encoding="ascii") as stream:
            for line in stream:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) / float(1024 ** 2)
    except OSError:
        pass
    return None


def _open_process(pid):
    if os.name != "nt":
        return None
    import ctypes
    return ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))


def pid_alive(pid):
    """True/False when decidable; None when the platform cannot tell."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return None
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
        except Exception:
            return None
    try:
        import ctypes
        handle = _open_process(pid)
        if not handle:
            return False
        ctypes.windll.kernel32.CloseHandle(handle)
        return True
    except Exception:
        return None


def pid_created_at(pid):
    """Process creation epoch via GetProcessTimes; None when unknown."""
    if os.name != "nt":
        return None
    try:
        import ctypes

        class FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", ctypes.c_ulong),
                        ("dwHighDateTime", ctypes.c_ulong)]
        handle = _open_process(pid)
        if not handle:
            return None
        try:
            created, exit_t, kern, user = (FILETIME(), FILETIME(), FILETIME(), FILETIME())
            ok = ctypes.windll.kernel32.GetProcessTimes(
                handle, ctypes.byref(created), ctypes.byref(exit_t),
                ctypes.byref(kern), ctypes.byref(user))
            if not ok:
                return None
            ticks = (created.dwHighDateTime << 32) | created.dwLowDateTime
            return (ticks - 116444736000000000) / 1e7
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        return None


def pid_image(pid):
    """Full process image path via QueryFullProcessImageNameW; None otherwise."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        handle = _open_process(pid)
        if not handle:
            return None
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = ctypes.c_ulong(len(buf))
            ok = ctypes.windll.kernel32.QueryFullProcessImageNameW(
                handle, 0, buf, ctypes.byref(size))
            if not ok:
                return None
            return buf.value
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        return None


# --------------------------------------------------------------------------
# DOT Codex inventory (run-record truth; Desktop servers never appear here)
# --------------------------------------------------------------------------

def _run_dir_status(run_dir):
    """Classify one kit run dir: terminal / alive / unknown."""
    d = Path(run_dir)
    if (d / "exit_code.txt").is_file():
        return "terminal"
    meta = {}
    try:
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        pass
    pid = meta.get("pid")
    if isinstance(pid, float) and pid.is_integer():
        pid = int(pid)
    if not isinstance(pid, int) or isinstance(pid, bool):
        return "unknown"
    alive = pid_alive(pid)
    if alive is True:
        return "alive"
    if alive is None:
        return "unknown"
    return "unknown"  # dead pid + no exit record: transport unconfirmed


def count_dot_codex(run_root, own_jobs, shared_lock_dir=None):
    """Count active DOT-owned Codex transports from run records.

    Sources: our own open jobs, other dot-cli-runs taskmap/meta rows, and the
    shared content-hash lock dir (codex_dispatch lane = same DOT transport).
    Desktop app / exec-server processes are excluded by construction: they
    never write run records under these directories. PID liveness is checked
    via the OS; a dead pid with no exit record stays 'unknown', never 'dead'.
    """
    items = []
    own_dirs = set()
    for job in own_jobs:
        rd = job.get("runDir")
        if rd:
            own_dirs.add(str(Path(rd).resolve()).casefold())
    seen_pids = set()
    for job in own_jobs:
        pid = job.get("pid")
        if isinstance(pid, int) and not isinstance(pid, bool):
            seen_pids.add(pid)
        jstatus = job.get("status")
        counted = ("alive" if jstatus == "running" else
                   "unknown" if jstatus == "awaiting_approval" else jstatus)
        items.append({"source": "self", "jobId": job.get("jobId"),
                      "pid": pid, "status": counted})
    taskmap = Path(run_root) / "taskmap.json"
    rows = []
    if taskmap.is_file():
        try:
            data = json.loads(taskmap.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict):
                for tid, entry in data.items():
                    if isinstance(entry, dict) and entry.get("runDir"):
                        rows.append((tid, entry))
        except (OSError, ValueError):
            pass
    for tid, entry in rows:
        rd = entry.get("runDir")
        if str(Path(rd).resolve()).casefold() in own_dirs:
            continue
        pid = entry.get("pid")
        if isinstance(pid, int) and pid in seen_pids:
            continue
        st = _run_dir_status(rd)
        if st in ("alive", "unknown"):
            items.append({"source": "dot-cli-runs", "taskId": tid,
                          "pid": pid if isinstance(pid, int) else None,
                          "status": st})
    shared = 0
    if shared_lock_dir:
        lock_dir = Path(shared_lock_dir)
        if lock_dir.is_dir():
            for lock in sorted(lock_dir.glob("*.lock.json")):
                try:
                    row = json.loads(lock.read_text(encoding="utf-8-sig"))
                except (OSError, ValueError):
                    continue
                pid = row.get("pid")
                if isinstance(pid, float) and pid.is_integer():
                    pid = int(pid)
                if not isinstance(pid, int) or pid in seen_pids:
                    continue
                if pid_alive(pid) is True:
                    shared += 1
                    items.append({"source": "shared-lock", "pid": pid,
                                  "briefHash": row.get("briefHash"),
                                  "status": "alive"})
    active = sum(1 for i in items if i["status"] in ("alive", "running"))
    unknown = sum(1 for i in items if i["status"] == "unknown")
    return {"active": active, "unknown": unknown, "sharedLocks": shared,
            "items": items[:64], "itemsTruncated": len(items) > 64}


def scan_error_markers(run_root, now, lookback_sec):
    """Recent rate-limit/auth markers in run stderr tails (bounded reads)."""
    hits = {"rateLimitAt": None, "authAt": None, "filesScanned": 0}
    root = Path(run_root)
    if not root.is_dir():
        return hits
    for entry in sorted(root.iterdir()):
        if not entry.is_dir():
            continue
        for name in ("stderr.txt", "events.jsonl"):
            f = entry / name
            try:
                st = f.stat()
            except OSError:
                continue
            if now - st.st_mtime > lookback_sec or st.st_size == 0:
                continue
            try:
                with f.open("rb") as stream:
                    if st.st_size > 65536:
                        stream.seek(st.st_size - 65536)
                    tail = stream.read(65536).decode("utf-8", "replace")
            except OSError:
                continue
            hits["filesScanned"] += 1
            if RATE_LIMIT_MARKERS.search(tail):
                hits["rateLimitAt"] = max(hits["rateLimitAt"] or 0.0, st.st_mtime)
            if name == "stderr.txt" and AUTH_MARKERS.search(tail):
                hits["authAt"] = max(hits["authAt"] or 0.0, st.st_mtime)
    return hits


def collect_processes(jobs):
    """Live process rows for classify_recovery; None when undecidable.

    One row per recorded open-job pid. A pid whose handle cannot be opened is
    simply absent (process_gone). Non-Windows or ctypes failure returns None
    => transport unknown, never 'dead'.
    """
    if os.name != "nt":
        return None
    rows = []
    try:
        for job in jobs:
            pid = job.get("pid")
            if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
                continue
            if pid_alive(pid) is not True:
                continue
            rows.append({
                "pid": pid,
                "createdAt": pid_created_at(pid),
                "path": pid_image(pid),
                "runId": job.get("runId"),
                "role": "run",
            })
    except Exception:
        return None
    return rows


# --------------------------------------------------------------------------
# Recovery classifier (t337u-09; absent import => HOLD)
# --------------------------------------------------------------------------

def load_recovery_classifier():
    """Import the 09 lane classifier; return (callable|None, module name)."""
    for name in RECOVERY_MODULES:
        try:
            mod = importlib.import_module(name)
        except ImportError:
            continue
        fn = getattr(mod, "classify_recovery", None)
        if callable(fn):
            return fn, name
    return None, None


def classify_job(job, processes, now, classifier=None):
    """Build the 09 run record and classify; HOLD when classifier absent."""
    if classifier is None:
        classifier, _name = load_recovery_classifier()
    run = {
        "runId": job.get("runId") or job.get("jobId"),
        "pid": job.get("pid"),
        "status": job.get("status"),
        "startedAt": job.get("startedAt"),
        "endedAt": job.get("endedAt"),
        "exitCode": job.get("exitCode"),
        "owner": job.get("owner") or RUN_OWNER,
        "claimedBy": job.get("claimedBy") or RUN_OWNER,
        "lastToolAt": job.get("lastToolAt"),
        "heartbeatStaleSec": job.get("heartbeatStaleSec"),
        "runTimeoutSeconds": job.get("runTimeoutSeconds"),
        "expiresAt": job.get("expiresAt"),
        "failures": list(job.get("failures") or []),
        "lastError": job.get("lastError") or {},
        "interruptionReason": job.get("interruptionReason"),
        "interactive": bool(job.get("interactive")),
        "userDenied": bool(job.get("userDenied")),
        "transport": job.get("transport"),
        "recovery": (job.get("recovery")
                     or {"attempts": 0, "maxAttempts": DEFAULTS["maxNonAuthRetries"]}),
        "commandArgv": job.get("commandArgv"),
        "launchObservation": job.get("launchObservation"),
        "doneEvidence": job.get("doneEvidence"),
    }
    if classifier is None:
        return {"schemaVersion": "awx.dot-autonomy-recovery.v1",
                "verdict": "HOLD", "terminal": False, "action": "needs_ui",
                "reason": "classifier_unavailable",
                "preventNewJobs": False,
                "audit": {"classifier": None, "neverReplay": True}}
    try:
        return classifier(run, processes, now)
    except Exception:
        return {"schemaVersion": "awx.dot-autonomy-recovery.v1",
                "verdict": "HOLD", "terminal": False, "action": "needs_ui",
                "reason": "classifier_error",
                "preventNewJobs": False,
                "audit": {"classifier": "error", "neverReplay": True}}


# --------------------------------------------------------------------------
# plan_tick — the pure planner
# --------------------------------------------------------------------------

def plan_tick(state, goals, inventory, now):
    """Plan one tick. Pure: no I/O, no process access.

    state:     persisted scheduler state dict (jobs, goalCursor, config...)
    goals:     raw goal list (validated here as untrusted data)
    inventory: {'activeDotCodex': int, 'unknownDotCodex': int,
                'freeRamGB': float|None, 'cooldownUntil': epoch|None,
                'authBlockUntil': epoch|None, 'stopSentinel': bool,
                'unknownGoalHashes': [str], 'blockedTargets': [str]}
    now:       epoch seconds
    """
    cfg = {**DEFAULTS, **(state.get("config") or {})}
    cfg["maxCodex"] = max(MIN_CODEX, min(MAX_CODEX, int(cfg.get("maxCodex", 3))))
    cfg["maxStartsPerTick"] = max(1, min(4, int(cfg.get("maxStartsPerTick", 3))))
    jobs = state.get("jobs") or {}
    cursor = state.get("goalCursor") or {}
    deadline = _epoch(state.get("deadline")) or _epoch(state.get("deadlineUtc")) or 0.0
    tick_id = "t%05d-%s" % (
        int((state.get("tick") or {}).get("count", 0)) + 1,
        uuid.uuid5(uuid.NAMESPACE_URL, "dba|%s" % now).hex[:6])
    plan = {
        "schemaVersion": SCHEMA_PLAN,
        "tickId": tick_id,
        "atUtc": _iso(now),
        "action": "NOOP",
        "reason": None,
        "writesNothing": True,
        "capacity": {
            "maxCodex": cfg["maxCodex"],
            "activeDotCodex": int(inventory.get("activeDotCodex", 0)),
            "unknownDotCodex": int(inventory.get("unknownDotCodex", 0)),
            "slots": 0,
        },
        "bounds": {
            "maxStartsPerTick": cfg["maxStartsPerTick"],
            "startStaggerSec": cfg["startStaggerSec"],
            "jobTimeoutSec": cfg["jobTimeoutSec"],
            "deadlineUtc": _iso(deadline),
            "expiryHours": cfg["absExpiryHours"],
        },
        "admissions": [],
        "queued": [],
        "skipped": [],
        "rejected": [],
        "goalsTotal": len(goals or []),
        "actionable": 0,
        "noop": True,
    }

    def stop(action, reason):
        plan["action"], plan["reason"] = action, reason
        return plan

    if not goals:
        plan["reason"] = "no_goals"
    if not state.get("enabled", True):
        return stop("STOPPED", "disabled")
    if inventory.get("stopSentinel"):
        return stop("STOPPED", "stop_sentinel")
    if now >= deadline:
        return stop("EXPIRED", "absolute_deadline_reached")
    cooldown = _epoch(inventory.get("cooldownUntil")) or _epoch(
        (state.get("rateLimit") or {}).get("cooldownUntil"))
    if cooldown and now < cooldown:
        return stop("COOLDOWN", "rate_limit_cooldown")
    auth_block = _epoch(inventory.get("authBlockUntil")) or _epoch(
        state.get("authBlockUntil"))
    if auth_block and now < auth_block:
        return stop("HOLD", "auth_blocked")
    ram = inventory.get("freeRamGB", "__missing__")
    if ram == "__missing__":
        ram = None
    if ram is None:
        return stop("HOLD", "ram_unmeasured")
    if float(ram) < float(cfg["minFreeRamGB"]):
        return stop("BACKPRESSURE", "low_ram")

    # effective cap: a rate-limit hit inside the lookback lowers the ceiling
    cap = cfg["maxCodex"]
    rl = state.get("rateLimit") or {}
    last_hit = max((_epoch(h) or 0.0) for h in (rl.get("hits") or [])) \
        if rl.get("hits") else 0.0
    if last_hit and now - last_hit < cfg["rateLimitLookbackSec"]:
        cap = min(cap, int(cfg["capAfterRateLimit"]))
    active = int(inventory.get("activeDotCodex", 0))
    slots = cap - active
    plan["capacity"].update(slots=max(0, slots), effectiveCap=cap)
    if slots <= 0:
        return stop("NOOP", "slots_full")

    # validate goals (untrusted data)
    unknown_hashes = set(inventory.get("unknownGoalHashes") or [])
    blocked = set(inventory.get("blockedTargets") or [])
    actionable = []
    for raw in goals or []:
        goal, reasons = normalize_goal(raw)
        if goal is None:
            plan["rejected"].append({"goalId": None, "reasons": reasons})
            continue
        if reasons:
            plan["rejected"].append({"goalId": goal["id"], "reasons": reasons})
            continue
        if goal["deadlineUtc"] is not None and now >= goal["deadlineUtc"]:
            plan["skipped"].append({"goalId": goal["id"], "reason": "goal_expired"})
            continue
        goal["goalHash"] = goal_hash(goal)
        actionable.append(goal)
    actionable.sort(key=lambda g: (g["priority"], g["id"]))
    plan["actionable"] = len(actionable)

    open_files = []
    captain_busy = False
    for job in jobs.values():
        if job.get("status") in ("queued", "running", "awaiting_approval",
                                 "launch_failed"):
            open_files.extend(job.get("allowedFiles") or [])
            if job.get("integration"):
                captain_busy = True

    admitted_this_tick = 0
    stagger = 0
    for goal in actionable:
        gh = goal["goalHash"]
        cur = cursor.get(gh) or {}
        cur_status = cur.get("status")
        if cur_status == "done":
            plan["skipped"].append({"goalId": goal["id"], "reason": "already_done"})
            continue
        if cur_status in ("admitted", "running", "queued") and gh in unknown_hashes:
            plan["skipped"].append(
                {"goalId": goal["id"], "reason": "unknown_transport_no_duplicate"})
            continue
        if cur_status in ("admitted", "running"):
            plan["skipped"].append({"goalId": goal["id"], "reason": "in_flight"})
            continue
        if cur_status in ("denied", "failed_auth", "hold"):
            plan["skipped"].append(
                {"goalId": goal["id"], "reason": "cursor_%s" % cur_status})
            continue
        if cur_status == "failed" and int(cur.get("attempts", 0)) >= \
                cfg["maxNonAuthRetries"]:
            plan["skipped"].append({"goalId": goal["id"], "reason": "retry_exhausted"})
            continue
        if goal["allowedFiles"] and any(
                _paths_overlap(f, b) for f in goal["allowedFiles"] for b in blocked):
            plan["queued"].append({"goalId": goal["id"], "goalHash": gh,
                                   "reason": "foreign_lease_overlap"})
            continue
        clash = next((f for f in goal["allowedFiles"]
                      if any(_paths_overlap(f, o) for o in open_files)), None)
        if clash:
            plan["queued"].append({"goalId": goal["id"], "goalHash": gh,
                                   "reason": "file_overlap", "file": clash})
            continue
        if goal["integration"] and captain_busy:
            plan["queued"].append({"goalId": goal["id"], "goalHash": gh,
                                   "reason": "captain_busy"})
            continue
        if admitted_this_tick >= cfg["maxStartsPerTick"]:
            plan["queued"].append({"goalId": goal["id"], "goalHash": gh,
                                   "reason": "per_tick_cap"})
            continue
        if admitted_this_tick >= slots:
            plan["queued"].append({"goalId": goal["id"], "goalHash": gh,
                                   "reason": "slots_full"})
            continue
        task_id = "dba-%s-%s" % (tick_id.split("-")[0], goal["id"][:40])
        job_id = "j%s-%s" % (uuid.uuid5(uuid.NAMESPACE_URL, gh + tick_id).hex[:8], gh[:6])
        admission = {
            "jobId": job_id,
            "runId": job_id,
            "taskId": task_id,
            "goalId": goal["id"],
            "goalHash": gh,
            "title": goal["title"],
            "kind": goal["kind"],
            "integration": goal["integration"],
            "allowedFiles": goal["allowedFiles"],
            "targetHashes": goal["targetHashes"],
            "testCommand": goal["testCommand"],
            "evidence": goal["evidence"],
            "priority": goal["priority"],
            "retryAttempt": int(cur.get("attempts", 0)),
            "staggerIndex": stagger,
            "notBeforeUtc": _iso(now + stagger * cfg["startStaggerSec"]),
            "expiresAtUtc": _iso(now + cfg["jobTimeoutSec"]),
            "briefPath": (STATE_DIR + "/briefs/%s.txt" % job_id),
        }
        plan["admissions"].append(admission)
        open_files.extend(goal["allowedFiles"])
        if goal["integration"]:
            captain_busy = True
        admitted_this_tick += 1
        stagger += 1

    if plan["admissions"]:
        plan["action"] = "ADMIT"
        plan["reason"] = None
        plan["noop"] = False
    elif plan["queued"]:
        plan["action"] = "NOOP"
        plan["reason"] = "all_queued"
    elif plan["reason"] is None:
        plan["reason"] = "nothing_actionable"
    return plan


# --------------------------------------------------------------------------
# Job refresh (each tick before planning; 09 classification drives it)
# --------------------------------------------------------------------------

OPEN_STATUSES = ("queued", "running", "awaiting_approval", "launch_failed")


def _job_deadline(job, cfg):
    if job.get("expiresAt"):
        return job["expiresAt"]
    start = _epoch(job.get("startedAt"))
    if start is None:
        return None
    return start + float(job.get("runTimeoutSeconds") or cfg["jobTimeoutSec"])


def refresh_jobs(state, processes, now, classifier=None):
    """Classify every open job; returns {'jobs': [...], 'unknown': set}."""
    cfg = {**DEFAULTS, **(state.get("config") or {})}
    unknown_goal_hashes = set()
    outcomes = []
    for job in (state.get("jobs") or {}).values():
        status = job.get("status")
        if status not in OPEN_STATUSES:
            continue
        if status == "queued":
            continue  # waiting for stagger; no transport yet
        if status == "running":
            dl = _job_deadline(job, cfg)
            if dl is not None and now >= dl:
                job["status"] = "interrupted"
                job["interruptionReason"] = "timeout"
                job["endedAt"] = now
        decision = classify_job(job, processes, now, classifier=classifier)
        verdict = decision.get("verdict")
        gh = job.get("goalHash")
        cur = state["goalCursor"].setdefault(
            gh, {"status": "queued", "jobIds": [], "attempts": 0,
                 "firstSeenAtUtc": _iso(now), "lastReason": None})
        job.setdefault("evidence", []).append(
            {"kind": "verdict", "verdict": verdict,
             "reason": decision.get("reason"), "atUtc": _iso(now)})
        if verdict == "DONE":
            job["status"], job["endedAt"] = "passed", now
            job["doneEvidence"] = True
            cur.update(status="done", lastReason="completed")
        elif verdict in ("EXITED_UNVERIFIED", "PARTIAL"):
            job["status"] = "exited_unverified"
            cur.update(status="admitted", lastReason=decision.get("reason"))
        elif verdict == "DENIED_FINAL":
            job["status"], job["endedAt"] = "failed", now
            job.setdefault("failures", []).append("user_denied")
            cur.update(status="denied", lastReason="user_denied_final")
        elif verdict == "STOP_NO_RETRY":
            job["status"], job["endedAt"] = "failed", now
            job.setdefault("failures", []).append(decision.get("reason"))
            reason = str(decision.get("reason") or "")
            if "429" in reason or "rate" in reason:
                cur.update(status="failed", lastReason=reason)
                rl = state.setdefault("rateLimit", {"hits": [], "cooldownUntil": None})
                rl.setdefault("hits", []).append(now)
                rl["cooldownUntil"] = now + cfg["rateLimitPadSec"]
            else:
                cur.update(status="failed_auth", lastReason=reason)
        elif verdict == "EXPIRED":
            job["status"], job["endedAt"] = "interrupted", now
            cur.update(status="failed", lastReason="expired:%s"
                       % decision.get("reason"))
        elif verdict == "RETRY_EXHAUSTED":
            job["status"], job["endedAt"] = "failed", now
            cur.update(status="failed", attempts=cfg["maxNonAuthRetries"],
                       lastReason="retry_exhausted")
        elif verdict in ("FAILED_RETRYABLE", "ORPHANED") \
                and decision.get("action") == "resume":
            attempts = int(cur.get("attempts", 0))
            if attempts < cfg["maxNonAuthRetries"]:
                cur.update(status="queued", attempts=attempts + 1,
                           lastReason="requeue:%s" % decision.get("reason"))
                job["status"] = "failed"
                job["endedAt"] = now
            else:
                job["status"], job["endedAt"] = "failed", now
                cur.update(status="failed", lastReason="retry_exhausted")
        elif verdict == "NEEDS_UI":
            job["status"] = "awaiting_approval"
            job["needsUi"] = True
            cur.update(status="admitted", lastReason="needs_ui")
        elif verdict == "TRANSPORT_UNKNOWN":
            unknown_goal_hashes.add(gh)
            cur.update(status="admitted", lastReason="transport_unknown")
        elif verdict == "STALLED":
            job["stalled"] = True
            job["review"] = "stop_review"
            cur.update(status="admitted", lastReason="stalled_review")
        elif verdict == "ALIVE":
            job["stalled"] = False
        else:  # INVALID / FOREIGN / HOLD / ORPHANED-finalize
            if verdict == "ORPHANED":
                job["status"], job["endedAt"] = "failed", now
                cur.update(status="failed", lastReason="orphaned_final")
            else:
                job["status"] = "hold"
                cur.update(status="hold", lastReason=str(verdict).lower())
        outcomes.append({"jobId": job.get("jobId"), "verdict": verdict,
                         "action": decision.get("action"),
                         "reason": decision.get("reason")})
    return {"outcomes": outcomes, "unknownGoalHashes": unknown_goal_hashes}


# --------------------------------------------------------------------------
# Brief render (goal data is data; the template is ours)
# --------------------------------------------------------------------------

BRIEF_TEMPLATE = """# DOT bounded-autonomy job (t337u protocol v1)

- task: {title}
- job: {jobId}  goal: {goalId} ({goalHash})  attempt: {attempt}
- scope (write-allowed, exact): {files}
- read-only: everything outside scope; foreign lanes; leases never force-cleared
- evidence: focused test `{test}` plus report under own journal dir | stop: acceptance done or HOLD
- deny: .env/.secrets/auth.json/credentials, git writes, foreign leases, product files outside scope, live product probes, outbound calls, admin/security changes, global defaults
- bounds: work_journal.py open + source_edit_session.ps1 begin + codex_work_checkpoint.py preimage before writes; ONE cause minimal diff; focused test only; no 401/403/429 retry; report file:line + real exit codes; unrun = NOT_RUN; tool-ran != verified
- context: goal evidence: {evidence}
- expected preimage hashes: {hashes}
"""


def render_brief(job, goal):
    hashes = ", ".join("%s=%s" % (k, v or "new-absent")
                       for k, v in sorted(goal.get("targetHashes", {}).items())) or "n/a"
    return BRIEF_TEMPLATE.format(
        title=goal["title"],
        jobId=job["jobId"], goalId=goal["id"], goalHash=job["goalHash"],
        attempt=int(goal.get("retryAttempt", 0)) + 1,
        files=", ".join(goal["allowedFiles"]),
        test=goal["testCommand"],
        evidence=goal["evidence"] or "n/a",
        hashes=hashes)


def write_brief(state_dir, job, text):
    path = Path(state_dir).parent.parent / job["briefPath"]
    if not str(path.resolve()).replace("\\", "/").startswith(
            str(Path(state_dir).parent.parent.resolve()).replace("\\", "/")):
        raise ValueError("brief-path-outside-root")
    _atomic_write(path, text)
    return path


# --------------------------------------------------------------------------
# Launcher (the installed kit does admission + dedupe + spawn)
# --------------------------------------------------------------------------

def find_kit(root):
    env = os.environ.get("DOT_BA_KIT")
    if env and Path(env).is_file():
        return Path(env)
    for cand in KIT_CANDIDATES:
        p = Path(cand)
        if p.is_file():
            return p
        alt = Path(root) / cand
        if alt.is_file():
            return alt
    return None


def kit_launch(kit, brief_path, task_id, root, run_root, timeout=120):
    """Invoke dot-codex.ps1 -Execute; returns (exit_code, parsed meta dict)."""
    cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
           "-File", str(kit), "-Brief", str(brief_path), "-TaskId", task_id,
           "-Root", str(root), "-RunRoot", str(run_root),
           "-Model", "gpt-6.2-sol", "-Effort", "ultra", "-Execute"]
    # Capture to real files, not pipes: the kit detaches the codex transport
    # with inherited std handles, so a pipe would stay open until all
    # grandchildren exit and communicate() can block past `timeout` (the
    # post-kill re-wait has no deadline). File sinks bound the wait to the
    # direct child's exit; `timeout` then applies for real.
    with tempfile.TemporaryFile(mode="w+b") as out_cap, \
            tempfile.TemporaryFile(mode="w+b") as err_cap:
        proc = subprocess.run(cmd, stdout=out_cap, stderr=err_cap,
                              timeout=timeout)
        out_cap.seek(0)
        out = out_cap.read().decode("utf-8", "replace")
    line = ""
    for candidate in out.splitlines():
        if candidate.strip():
            line = candidate.strip()
    try:
        meta = json.loads(line) if line else {}
    except ValueError:
        meta = {"ok": False, "reason": "kit_unparsed", "raw": line[:200]}
    return proc.returncode, meta


def launch_admission(root, state, admission, goal, cfg, launcher=None, now=None):
    """Write the brief and launch via the kit (or an injected fake)."""
    now = _now() if now is None else now
    state_dir = Path(root) / STATE_DIR
    text = render_brief(admission, goal)
    brief_path = write_brief(state_dir, admission, text)
    brief_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    not_before = _epoch(admission.get("notBeforeUtc"))
    if not_before and not_before > now:
        time.sleep(min(not_before - now, cfg["startStaggerSec"] + 1.0))
        now = _now()
    kit = find_kit(root)
    job = {
        "jobId": admission["jobId"], "runId": admission["runId"],
        "taskId": admission["taskId"], "goalId": admission["goalId"],
        "goalHash": admission["goalHash"], "title": admission["title"],
        "kind": admission["kind"], "integration": admission["integration"],
        "owner": RUN_OWNER, "claimedBy": RUN_OWNER,
        "allowedFiles": admission["allowedFiles"],
        "testCommand": admission["testCommand"],
        "briefPath": admission["briefPath"], "briefHash": brief_hash,
        "status": "queued", "transport": "dot-cli-kit",
        "interactive": False, "runDir": None, "pid": None,
        "startedAt": None, "endedAt": None, "exitCode": None,
        "lastToolAt": now, "heartbeatStaleSec": cfg["jobIdleSec"],
        "runTimeoutSeconds": cfg["jobTimeoutSec"],
        "expiresAt": now + cfg["jobTimeoutSec"],
        "failures": [], "evidence": [
            {"kind": "admitted", "atUtc": _iso(now), "tickNote": "execute"}],
        "recovery": {"attempts": admission.get("retryAttempt", 0),
                     "maxAttempts": cfg["maxNonAuthRetries"]},
        "admittedAt": now, "staggerIndex": admission["staggerIndex"],
    }
    if launcher is None and kit is None:
        job["status"] = "launch_failed"
        job["failures"].append("kit_missing")
        job["evidence"].append({"kind": "launch", "ok": False,
                                "reason": "kit_missing", "atUtc": _iso(now)})
        return job, {"ok": False, "reason": "kit_missing"}
    fn = launcher or (lambda brief, task: kit_launch(
        kit, brief, task, root, Path(root) / DEFAULT_RUN_ROOT))
    try:
        code, meta = fn(brief_path, admission["taskId"])
    except Exception as exc:
        job["status"] = "launch_failed"
        job["failures"].append("launcher_error")
        job["lastError"] = {"class": type(exc).__name__}
        job["evidence"].append({"kind": "launch", "ok": False,
                                "reason": "launcher_error", "atUtc": _iso(now)})
        return job, {"ok": False, "reason": "launcher_error"}
    if code == 3 or meta.get("reason") == "duplicate_brief_running":
        job["status"] = "queued"
        job["evidence"].append({"kind": "launch", "ok": False,
                                "reason": "duplicate_suppressed", "atUtc": _iso(now)})
        return job, {"ok": False, "reason": "duplicate_suppressed"}
    if code != 0 or not meta.get("ok"):
        reason = meta.get("reason") or ("exit%d" % code)
        if reason == "launch_admission":
            job["status"] = "queued"  # QUEUED_BEHIND: goal-level serialization kept
            job["evidence"].append({"kind": "launch", "ok": False,
                                    "reason": "queued_behind", "atUtc": _iso(now)})
            return job, {"ok": False, "reason": "queued_behind"}
        job["status"] = "launch_failed"
        job["failures"].append(str(reason))
        job["evidence"].append({"kind": "launch", "ok": False,
                                "reason": str(reason), "atUtc": _iso(now)})
        return job, {"ok": False, "reason": str(reason)}
    run_dir = meta.get("runDir")
    job.update(
        status="running",
        runDir=run_dir,
        pid=meta.get("pid") if isinstance(meta.get("pid"), int) else None,
        startedAt=_epoch(meta.get("startedAt")) or now,
        launchObservation={"observedAt": now},
        lastToolAt=now,
        commandArgv=[str(kit)] if kit else [],
        model=meta.get("model"), effort=meta.get("effort"),
        briefHash=meta.get("briefHash") or brief_hash,
    )
    job["evidence"].append({"kind": "launch", "ok": True, "atUtc": _iso(now),
                            "runDir": run_dir, "pid": job["pid"]})
    return job, meta


# --------------------------------------------------------------------------
# Tick orchestration
# --------------------------------------------------------------------------

def collect_inventory(root, state, open_jobs, now, cfg):
    processes = collect_processes(open_jobs)
    counts = count_dot_codex(Path(root) / DEFAULT_RUN_ROOT,
                             [j for j in open_jobs if j.get("runDir")],
                             shared_lock_dir=Path(root) / SHARED_LOCK_DIR)
    markers = scan_error_markers(Path(root) / DEFAULT_RUN_ROOT, now,
                                 cfg["rateLimitLookbackSec"])
    cooldown_until = None
    if markers["rateLimitAt"]:
        cooldown_until = markers["rateLimitAt"] + cfg["rateLimitPadSec"]
    rl = state.get("rateLimit") or {}
    if rl.get("cooldownUntil"):
        cooldown_until = max(cooldown_until or 0.0, _epoch(rl["cooldownUntil"]) or 0.0)
    auth_until = None
    if markers["authAt"]:
        auth_until = markers["authAt"] + cfg["authBlockSec"]
    if state.get("authBlockUntil"):
        auth_until = max(auth_until or 0.0, _epoch(state["authBlockUntil"]) or 0.0)
    return {
        "activeDotCodex": counts["active"],
        "unknownDotCodex": counts["unknown"],
        "sharedLocks": counts["sharedLocks"],
        "countItems": counts["items"],
        "freeRamGB": free_ram_gb(),
        "cooldownUntil": cooldown_until,
        "authBlockUntil": auth_until,
        "stopSentinel": (Path(root) / STATE_DIR / "STOP").is_file(),
        "processes": processes,
        "errorMarkers": markers,
    }


def resolve_goals_path(root, explicit=None):
    if explicit:
        return Path(explicit)
    env = os.environ.get("DOT_BA_GOALS")
    if env:
        return Path(env)
    for cand in GOALS_CANDIDATES:
        p = Path(root) / cand
        if p.is_file():
            return p
    for cand in GOALS_CANDIDATES[:1]:
        parent = (Path(root) / cand).parent.parent
        if parent.is_dir():
            for hit in sorted(parent.glob("07-*/GOALS.json")):
                return hit
    return Path(root) / GOALS_CANDIDATES[0]


def run_tick(root, goals_raw, execute, cfg_overrides=None, launcher=None,
             now=None, classifier=None):
    """One tick: refresh jobs -> inventory -> plan -> (optionally) launch."""
    now = _now() if now is None else now
    state_dir = Path(root) / STATE_DIR
    state = load_state(state_dir)
    if state is None:
        state = initial_state(now)
    if state.get("corrupt"):
        return {"schemaVersion": SCHEMA_PLAN, "action": "HOLD",
                "reason": "state_corrupt", "tickId": None}, 1
    cfg = {**DEFAULTS, **(state.get("config") or {}), **(cfg_overrides or {})}
    cfg["maxCodex"] = max(MIN_CODEX, min(MAX_CODEX, int(cfg["maxCodex"])))
    cfg["maxStartsPerTick"] = max(1, min(4, int(cfg["maxStartsPerTick"])))
    state["config"] = cfg

    refresh = refresh_jobs(state, collect_processes(
        [j for j in state["jobs"].values() if j.get("status") in OPEN_STATUSES
         and j.get("status") != "queued"]),
        now, classifier=classifier)
    open_jobs = [j for j in state["jobs"].values()
                 if j.get("status") in OPEN_STATUSES]
    inventory = collect_inventory(root, state, open_jobs, now, cfg)
    inventory["unknownGoalHashes"] = sorted(refresh["unknownGoalHashes"])
    inventory["blockedTargets"] = []
    plan = plan_tick(state, goals_raw or [], inventory, now)
    plan["refresh"] = refresh["outcomes"]
    plan["inventorySummary"] = {
        "freeRamGB": inventory["freeRamGB"],
        "activeDotCodex": inventory["activeDotCodex"],
        "unknownDotCodex": inventory["unknownDotCodex"],
        "sharedLocks": inventory["sharedLocks"],
        "stopSentinel": inventory["stopSentinel"],
    }

    results = []
    if execute and plan["admissions"]:
        plan["writesNothing"] = False
        goals_by_id = {}
        for raw in goals_raw or []:
            goal, reasons = normalize_goal(raw)
            if goal is not None and not reasons:
                goal["goalHash"] = goal_hash(goal)
                goals_by_id[goal["id"]] = goal
        for admission in plan["admissions"]:
            goal = goals_by_id[admission["goalId"]]
            goal["retryAttempt"] = admission["retryAttempt"]
            job, meta = launch_admission(root, state, admission, goal, cfg,
                                         launcher=launcher, now=now)
            state["jobs"][job["jobId"]] = job
            cur = state["goalCursor"].setdefault(
                job["goalHash"], {"status": "queued", "jobIds": [],
                                  "attempts": 0, "firstSeenAtUtc": _iso(now),
                                  "lastReason": None})
            if job["jobId"] not in cur.setdefault("jobIds", []):
                cur["jobIds"].append(job["jobId"])
            if job["status"] == "running":
                cur["status"] = "admitted"
            elif job["status"] == "launch_failed":
                cur["status"] = "failed"
                cur["attempts"] = int(cur.get("attempts", 0)) + 1
                cur["lastReason"] = (job.get("failures") or ["launch_failed"])[-1]
            elif meta.get("reason") == "duplicate_suppressed":
                cur["status"] = "admitted"
                cur["lastReason"] = "duplicate_suppressed"
            results.append({"jobId": job["jobId"], "status": job["status"],
                            "pid": job.get("pid"), "runDir": job.get("runDir"),
                            "reason": meta.get("reason")})
    plan["launches"] = results

    if execute:
        tick = state.setdefault("tick", {"count": 0})
        tick["count"] = int(tick.get("count", 0)) + 1
        tick["lastAtUtc"] = _iso(now)
        tick["lastAction"] = plan["action"]
        state["events"] = int(state.get("events", 0)) + 1
        save_state(state_dir, state)
        journal_event(state_dir, {
            "kind": "tick", "tickId": plan["tickId"], "atUtc": _iso(now),
            "action": plan["action"], "reason": plan["reason"],
            "admissions": len(plan["admissions"]),
            "launches": len(results), "execute": True})
        try:
            ticks_dir = state_dir / "ticks"
            _atomic_write(ticks_dir / ("%s.json" % plan["tickId"]),
                          json.dumps(plan, ensure_ascii=False, indent=1) + "\n")
        except (OSError, ValueError):
            pass

    if not execute:
        plan["writesNothing"] = True
    return plan, _tick_exit(plan, results)


def _tick_exit(plan, results):
    action = plan["action"]
    if action == "EXPIRED":
        return 6
    if action == "STOPPED":
        return 4
    if action in ("COOLDOWN", "BACKPRESSURE", "HOLD"):
        return 3
    if action == "NOOP" and plan.get("reason") == "all_queued":
        return 3
    if results and any(r["status"] == "launch_failed" for r in results):
        return 5 if any(r["status"] == "running" for r in results) else 3
    return 0


# --------------------------------------------------------------------------
# Status / contract
# --------------------------------------------------------------------------

def build_status(root, now=None):
    now = _now() if now is None else now
    state_dir = Path(root) / STATE_DIR
    state = load_state(state_dir) or initial_state(now)
    cfg = {**DEFAULTS, **(state.get("config") or {})}
    jobs = state.get("jobs") or {}
    open_jobs = [j for j in jobs.values() if j.get("status") in OPEN_STATUSES]
    counts = count_dot_codex(Path(root) / DEFAULT_RUN_ROOT,
                             [j for j in open_jobs if j.get("runDir")],
                             shared_lock_dir=Path(root) / SHARED_LOCK_DIR)
    goals_path = resolve_goals_path(root)
    goals_raw, goals_err = load_goals(goals_path) if goals_path.is_file() else ([], None)
    valid = rejected = 0
    if goals_raw:
        for raw in goals_raw:
            g, r = normalize_goal(raw)
            if g is not None and not r:
                valid += 1
            else:
                rejected += 1
    deadline = _epoch(state.get("deadline")) or _epoch(state.get("deadlineUtc")) or 0.0
    classifier, classifier_name = load_recovery_classifier()
    cursor = state.get("goalCursor") or {}
    return {
        "schemaVersion": SCHEMA_STATUS,
        "atUtc": _iso(now),
        "root": str(root),
        "stateDir": str(state_dir),
        "enabled": bool(state.get("enabled", True)) and not state.get("corrupt"),
        "stopSentinel": (state_dir / "STOP").is_file(),
        "activatedAtUtc": state.get("activatedAtUtc"),
        "deadlineUtc": _iso(deadline),
        "expiresInSec": max(0.0, deadline - now),
        "config": cfg,
        "capacity": {"maxCodex": cfg["maxCodex"], "slots": max(
            0, cfg["maxCodex"] - counts["active"]),
            "activeDotCodex": counts["active"],
            "unknownDotCodex": counts["unknown"],
            "sharedLocks": counts["sharedLocks"]},
        "ram": {"freeGB": free_ram_gb(), "measured": free_ram_gb() is not None},
        "jobs": {jid: {"status": j.get("status"), "goalId": j.get("goalId"),
                       "pid": j.get("pid"), "runDir": j.get("runDir"),
                       "stalled": j.get("stalled"), "needsUi": j.get("needsUi")}
                 for jid, j in jobs.items()},
        "cursorCounts": {k: sum(1 for c in cursor.values() if c.get("status") == k)
                         for k in ("queued", "admitted", "done", "failed",
                                   "denied", "hold")},
        "goals": {"path": str(goals_path), "present": goals_path.is_file(),
                  "count": len(goals_raw or []), "actionable": valid,
                  "rejected": rejected, "error": goals_err},
        "rateLimit": state.get("rateLimit"),
        "classifier": {"available": classifier is not None,
                       "module": classifier_name},
        "marks": {
            "INSTALLED": True,
            "LOADER_PARSED": "repo_convention",
            "INVOKED": int((state.get("tick") or {}).get("count", 0)) > 0,
            "LOOP_RUNNING": any(j.get("status") == "running" for j in jobs.values()),
        },
        "tick": state.get("tick"),
        "corrupt": bool(state.get("corrupt")),
    }


def contract_doc():
    """Peer-facing contract: schemas, CLI protocol, bounds, stage marks."""
    return {
        "schemaVersion": SCHEMA_CONTRACT,
        "purpose": "DOT bounded autonomy planner+runner; 06 integrator alone owns "
                   "initial real DOT-owned activation after tests+claims",
        "publicApi": {
            "plan_tick(state, goals, inventory, now) -> dict":
                "pure planner; goals = raw untrusted GOALS.json rows",
            "classify_job(job, processes, now, classifier=None) -> dict":
                "wraps scripts.dot_autonomy_recovery.classify_recovery; "
                "absent import => verdict HOLD",
            "count_dot_codex(run_root, own_jobs, shared_lock_dir=None) -> dict":
                "active/unknown DOT Codex transport count; Desktop exec-server "
                "never appears in run records",
            "free_ram_gb() -> float|None": "None when unmeasurable",
        },
        "cli": {
            "status --json": "read-only summary (state, capacity, marks)",
            "tick --dry-run": "plan only; writesNothing=true; no subprocess",
            "tick --execute": "brief write + kit -Execute per admission, "
                              "staggered by startStaggerSec",
            "collect --json": "refresh job health only (no admission)",
            "goals --json [--goals PATH]": "validated goal summary",
            "contract --json": "this document",
            "disable|enable": "toggle future admission (STOP sentinel honored)",
        },
        "exitCodes": {"0": "ok/NOOP", "1": "input/state error", "2": "usage",
                      "3": "nothing admitted", "4": "disabled/stop",
                      "5": "partial or malformed goals", "6": "expired"},
        "goalsSchema": {
            "schemaVersion": SCHEMA_GOALS,
            "required": ["id", "provenActionable|status=proven-actionable",
                         "ownProject=true", "allowedFiles[]", "testCommand"],
            "optional": ["kind", "title", "targetHashes{path:sha256|null}",
                         "priority 1..5", "deadlineUtc", "integration",
                         "evidence", "issuer"],
            "rejected": ["absolute/../ paths", ".env|.secrets|.git|auth.json|keys",
                         "globs in allowedFiles", "unlisted/metachar testCommand",
                         "protected actions (git/admin/credential/purchase)"],
        },
        "stateSchema": SCHEMA_STATE,
        "planSchema": SCHEMA_PLAN,
        "stageMarks": {"INSTALLED": "module+test exist and import",
                       "LOADER_PARSED": "skill loader accepted (repo convention)",
                       "INVOKED": "a tick ran (tick.count>0)",
                       "LOOP_RUNNING": "a job reached status=running inside "
                                       "the 24h deadline"},
        "bounds": dict(DEFAULTS),
        "runtimeOutputs": [STATE_DIR + "/**", DEFAULT_RUN_ROOT + "/**"],
        "never": ["codex spawn outside the kit", "global config/model writes",
                  "skip/dangerous/always-allow flags", "401/403/429 retry",
                  ">1 classified non-auth retry", "PID=healthy shortcuts",
                  "manufactured pass", "foreign lease force-clear"],
    }


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def _emit(obj, as_json=True):
    print(json.dumps(obj, ensure_ascii=False, sort_keys=True)
          if as_json else obj)


def _print_plan(plan, code):
    _emit(plan)
    return code


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="dot_bounded_autonomy",
                                 description=__doc__)
    ap.add_argument("--root", default=".")
    ap.add_argument("--goals", default=None, help="GOALS.json override")
    ap.add_argument("--state-dir", default=None,
                    help="state dir override (default <root>/%s)" % STATE_DIR)
    ap.add_argument("--max-codex", type=int, default=None,
                    help="DOT Codex concurrency cap (3..5)")
    ap.add_argument("--now", type=float, default=None,
                    help="epoch override (tests only)")
    sub = ap.add_subparsers(dest="command", required=True)
    p_status = sub.add_parser("status")
    p_status.add_argument("--json", action="store_true")
    p_tick = sub.add_parser("tick")
    mode = p_tick.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--execute", action="store_true")
    p_collect = sub.add_parser("collect")
    p_collect.add_argument("--json", action="store_true")
    p_goals = sub.add_parser("goals")
    p_goals.add_argument("--json", action="store_true")
    p_contract = sub.add_parser("contract")
    p_contract.add_argument("--json", action="store_true")
    sub.add_parser("disable")
    sub.add_parser("enable")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    state_dir = Path(args.state_dir).resolve() if args.state_dir else \
        root / STATE_DIR
    now = args.now if args.now is not None else _now()
    cfg_overrides = {}
    if args.max_codex is not None:
        cfg_overrides["maxCodex"] = args.max_codex

    if args.command == "status":
        _emit(build_status(root, now=now))
        return 0
    if args.command == "contract":
        _emit(contract_doc())
        return 0
    if args.command in ("disable", "enable"):
        state = load_state(state_dir) or initial_state(now)
        state["enabled"] = args.command == "enable"
        save_state(state_dir, state)
        journal_event(state_dir, {"kind": args.command, "atUtc": _iso(now)})
        _emit({"ok": True, "enabled": state["enabled"]})
        return 0
    if args.command == "goals":
        path = resolve_goals_path(root, args.goals)
        rows, err = load_goals(path)
        out = {"goalsPath": str(path), "present": path.is_file(), "error": err,
               "goals": [], "rejected": []}
        for raw in rows or []:
            goal, reasons = normalize_goal(raw)
            if goal is not None and not reasons:
                goal["goalHash"] = goal_hash(goal)
                out["goals"].append(goal)
            else:
                out["rejected"].append({"id": (raw or {}).get("id")
                                        if isinstance(raw, dict) else None,
                                        "reasons": reasons})
        _emit(out)
        return 1 if err else 0
    if args.command == "collect":
        state = load_state(state_dir)
        if state is None:
            state = initial_state(now)
        if state.get("corrupt"):
            _emit({"action": "HOLD", "reason": "state_corrupt"})
            return 1
        open_jobs = [j for j in state["jobs"].values()
                     if j.get("status") in OPEN_STATUSES]
        refresh = refresh_jobs(state, collect_processes(
            [j for j in open_jobs if j.get("status") != "queued"]), now)
        save_state(state_dir, state)
        _emit({"action": "COLLECTED", "outcomes": refresh["outcomes"],
               "unknownGoalHashes": sorted(refresh["unknownGoalHashes"])})
        return 0
    if args.command == "tick":
        goals_path = resolve_goals_path(root, args.goals)
        rows, err = load_goals(goals_path)
        if err:
            _emit({"schemaVersion": SCHEMA_PLAN, "action": "HOLD",
                   "reason": "goals_invalid", "goalsPath": str(goals_path)})
            return 5
        # honor the state-dir override by running the tick against root layout
        # only when --state-dir was not given; otherwise keep paths consistent.
        if state_dir != root / STATE_DIR:
            plan, code = _run_tick_at(state_dir, root, rows, args.execute,
                                      cfg_overrides, now)
            return _print_plan(plan, code)
        plan, code = run_tick(root, rows, args.execute,
                              cfg_overrides=cfg_overrides, now=now)
        return _print_plan(plan, code)
    ap.error("unknown command")
    return 2


def _run_tick_at(state_dir, root, goals_raw, execute, cfg_overrides, now):
    """State-dir override path: same orchestration, isolated state root."""
    state = load_state(state_dir)
    if state is None:
        state = initial_state(now)
    if state.get("corrupt"):
        return {"schemaVersion": SCHEMA_PLAN, "action": "HOLD",
                "reason": "state_corrupt", "tickId": None}, 1
    cfg = {**DEFAULTS, **(state.get("config") or {}), **(cfg_overrides or {})}
    cfg["maxCodex"] = max(MIN_CODEX, min(MAX_CODEX, int(cfg["maxCodex"])))
    cfg["maxStartsPerTick"] = max(1, min(4, int(cfg["maxStartsPerTick"])))
    state["config"] = cfg
    refresh = refresh_jobs(state, collect_processes(
        [j for j in state["jobs"].values() if j.get("status") in OPEN_STATUSES
         and j.get("status") != "queued"]), now)
    inventory = {
        "activeDotCodex": sum(1 for j in state["jobs"].values()
                              if j.get("status") in OPEN_STATUSES),
        "unknownDotCodex": 0,
        "freeRamGB": free_ram_gb(),
        "cooldownUntil": _epoch((state.get("rateLimit") or {}).get("cooldownUntil")),
        "authBlockUntil": _epoch(state.get("authBlockUntil")),
        "stopSentinel": (state_dir / "STOP").is_file(),
        "unknownGoalHashes": sorted(refresh["unknownGoalHashes"]),
        "blockedTargets": [],
    }
    plan = plan_tick(state, goals_raw or [], inventory, now)
    plan["refresh"] = refresh["outcomes"]
    results = []
    if execute and plan["admissions"]:
        plan["writesNothing"] = False
        goals_by_id = {}
        for raw in goals_raw or []:
            goal, reasons = normalize_goal(raw)
            if goal is not None and not reasons:
                goal["goalHash"] = goal_hash(goal)
                goals_by_id[goal["id"]] = goal
        for admission in plan["admissions"]:
            goal = goals_by_id[admission["goalId"]]
            text = render_brief(admission, goal)
            admission["briefPath"] = str(
                (state_dir / "briefs" / ("%s.txt" % admission["jobId"]))
                .resolve().relative_to(root.resolve())).replace("\\", "/")
            brief_file = state_dir / "briefs" / ("%s.txt" % admission["jobId"])
            _atomic_write(brief_file, text)
            brief_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
            job = {"jobId": admission["jobId"], "runId": admission["runId"],
                   "taskId": admission["taskId"], "goalId": admission["goalId"],
                   "goalHash": admission["goalHash"], "title": admission["title"],
                   "kind": admission["kind"], "integration": admission["integration"],
                   "owner": RUN_OWNER, "claimedBy": RUN_OWNER,
                   "allowedFiles": admission["allowedFiles"],
                   "testCommand": admission["testCommand"],
                   "briefPath": admission["briefPath"], "briefHash": brief_hash,
                   "status": "launch_failed", "transport": "state-dir-override",
                   "interactive": False, "failures": ["state_dir_override_execute"],
                   "evidence": [{"kind": "admitted", "atUtc": _iso(now)}],
                   "recovery": {"attempts": admission.get("retryAttempt", 0),
                                "maxAttempts": cfg["maxNonAuthRetries"]},
                   "admittedAt": now}
            state["jobs"][job["jobId"]] = job
            cur = state["goalCursor"].setdefault(
                job["goalHash"], {"status": "queued", "jobIds": [], "attempts": 0,
                                  "firstSeenAtUtc": _iso(now), "lastReason": None})
            cur["jobIds"].append(job["jobId"])
            cur["status"] = "failed"
            cur["attempts"] = int(cur.get("attempts", 0)) + 1
            cur["lastReason"] = "state_dir_override_execute"
            results.append({"jobId": job["jobId"], "status": job["status"],
                            "pid": None, "runDir": None,
                            "reason": "state_dir_override_execute"})
    plan["launches"] = results
    if execute or plan["action"] != "NOOP" or refresh["outcomes"]:
        tick = state.setdefault("tick", {"count": 0})
        tick["count"] = int(tick.get("count", 0)) + 1
        tick["lastAtUtc"] = _iso(now)
        tick["lastAction"] = plan["action"]
        save_state(state_dir, state)
        journal_event(state_dir, {"kind": "tick", "tickId": plan["tickId"],
                                  "atUtc": _iso(now), "action": plan["action"],
                                  "reason": plan["reason"],
                                  "admissions": len(plan["admissions"]),
                                  "launches": len(results),
                                  "execute": bool(execute)})
    if not execute:
        plan["writesNothing"] = True
    return plan, _tick_exit(plan, results)


if __name__ == "__main__":
    sys.exit(main())
