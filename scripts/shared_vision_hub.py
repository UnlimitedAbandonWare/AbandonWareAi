#!/usr/bin/env python3
"""Unified shared-vision hub for demo-1 agent coordination.

Own store: var/shared-vision/ (override with --store).  The hub mutates only
that store.  Foreign coordination stores are aggregated read-only, git is
queried read-only with GIT_OPTIONAL_LOCKS=0, and no runtime port is touched.

exit codes: 0 ok | 3 not-found/lock/conflict | 6 io/args
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA = "awx.shared-vision-hub.v1"
SNAPSHOT_SCHEMA = "awx.shared-vision.snapshot.v1"
EVENT_SCHEMA = "awx.shared-vision.event.v1"
INBOX_SCHEMA = "awx.shared-vision.inbox.v1"
CHECKPOINT_SCHEMA = "awx.shared-vision.checkpoint.v1"
SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
DEFAULT_STORE = ROOT / "var" / "shared-vision"
LOCK_TIMEOUT_SEC = 8
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,119}$")
ACTIVE_JOB_STATES = {
    "ACTIVE", "RUNNING", "PENDING", "DISPATCHING", "NEEDS_CONFIRM",
    "BLOCKED", "FAILED", "WAITING", "proposed", "admitted", "sealed",
    "reserved", "running", "claimed", "in-progress", "started",
}
INACTIVE_STATES = {
    "DONE", "RELEASED", "released", "closed", "CLOSED", "superseded",
    "ABANDONED", "SKIPPED", "complete", "completed", "expired", "STALE",
}
SENSITIVE_KEY_RE = re.compile(
    r"(?i)(api[_-]?key|secret|token|password|passwd|credential|authorization|"
    r"cookie|private[_-]?key|client[_-]?secret|access[_-]?key|auth\.json)"
)
SECRET_ASSIGNMENT_RE = re.compile(
    r"(?i)\b([A-Z0-9_]*(?:API_KEY|SECRET|TOKEN|PASSWORD|CREDENTIAL|AUTH)[A-Z0-9_]*)"
    r"\s*[=:]\s*([^\s,;&]+)"
)
BEARER_RE = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}")
TOKEN_PREFIX_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:sk-[A-Za-z0-9_-]{10,}|xox[baprs]-[A-Za-z0-9-]{10,}|"
    r"ghp_[A-Za-z0-9_]{10,}|github_pat_[A-Za-z0-9_]{10,}|glpat-[A-Za-z0-9_-]{10,}|"
    r"ya29\.[A-Za-z0-9_.-]{10,}|AIza[0-9A-Za-z_-]{10,}|hf_[A-Za-z0-9]{10,}|eyJ[A-Za-z0-9_-]{8,})"
)
SECRET_FILE_RE = re.compile(
    r"(?i)(^|/|\\\\)(\.env(?:\..*)?|auth\.json|credentials(?:\.json)?|"
    r"[^/\\\\]*secret[^/\\\\]*|[^/\\\\]*token[^/\\\\]*|[^/\\\\]*\.(?:pfx|p12|jks|keystore))$"
)


class HubError(Exception):
    def __init__(self, reason: str, code: int = 6):
        super().__init__(reason)
        self.code = code


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_now() -> str:
    return utc_now().isoformat()


def parse_iso(text):
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def rel_posix(path, root=ROOT) -> str:
    try:
        p = Path(path)
        if p.is_absolute():
            p = p.resolve().relative_to(root.resolve())
        return p.as_posix().lstrip("./")
    except (OSError, ValueError):
        return str(path).replace("\\", "/").lstrip("./")


def canon_path(path) -> str:
    text = str(path or "").strip().replace("\\", "/").lstrip("./")
    while "//" in text:
        text = text.replace("//", "/")
    return text.lower()


def paths_overlap(a: str, b: str) -> bool:
    a = canon_path(a)
    b = canon_path(b)
    return bool(a and b and (a == b or a.startswith(b + "/") or b.startswith(a + "/")))


def require_id(value, kind="agent") -> str:
    text = str(value or "").strip()
    if not ID_RE.match(text):
        raise HubError(f"{kind}-id-invalid")
    return text


def safe_json_loads(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig")), None
    except FileNotFoundError:
        return None, "missing"
    except (ValueError, OSError) as exc:
        return None, f"{exc.__class__.__name__}"


def atomic_write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def append_jsonl(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n")


def redacted_string(text: str, limit: int = 800) -> str:
    out = str(text)
    out = SECRET_ASSIGNMENT_RE.sub(lambda m: m.group(1) + "=<redacted>", out)
    out = BEARER_RE.sub("Bearer <redacted>", out)
    out = TOKEN_PREFIX_RE.sub("<redacted-token>", out)
    if len(out) > limit:
        out = out[: max(0, limit - 15)] + "...<truncated>"
    return out


def redact(value, key: str = ""):
    if isinstance(value, dict):
        result = {}
        for k, v in value.items():
            ks = str(k)
            if SENSITIVE_KEY_RE.search(ks):
                result[ks] = "<redacted>"
            else:
                result[ks] = redact(v, ks)
        return result
    if isinstance(value, list):
        return [redact(v, key) for v in value]
    if isinstance(value, tuple):
        return [redact(v, key) for v in value]
    if isinstance(value, str):
        if key and SENSITIVE_KEY_RE.search(str(key)):
            return "<redacted>"
        return redacted_string(value)
    return value


def cap_list(items, cap=80):
    seen = set()
    out = []
    for item in items or []:
        if item is None:
            continue
        text = str(item)
        if text in seen:
            continue
        seen.add(text)
        out.append(text)
        if len(out) >= cap:
            break
    return out


def machine_host_hash() -> str:
    name = os.environ.get("COMPUTERNAME")
    if not name:
        import platform
        name = platform.node() or ""
    return hashlib.sha256(name.lower().encode("utf-8")).hexdigest()


def pid_state(pid):
    """Return ('alive'|'exited'|'unknown', Windows FILETIME start or None)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return "unknown", None
    if pid <= 0:
        return "unknown", None
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return "exited", None
        except PermissionError:
            return "alive", None
        except OSError:
            return "unknown", None
        return "alive", None
    import ctypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel.GetProcessTimes.restype = ctypes.c_int
    kernel.GetProcessTimes.argtypes = [ctypes.c_void_p] * 5
    kernel.WaitForSingleObject.restype = ctypes.c_uint32
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.OpenProcess(0x1000 | 0x100000, False, pid)
    if not handle:
        return ("exited", None) if ctypes.get_last_error() == 87 else ("unknown", None)
    try:
        wait = kernel.WaitForSingleObject(handle, 0)
        if wait == 0:
            return "exited", None
        if wait != 0x102:
            return "unknown", None
        times = (ctypes.c_uint64 * 4)()
        if not kernel.GetProcessTimes(
            handle, ctypes.byref(times), ctypes.byref(times, 8),
            ctypes.byref(times, 16), ctypes.byref(times, 24)
        ):
            return "alive", None
        return "alive", int(times[0])
    finally:
        kernel.CloseHandle(handle)


def owner_probe(entry):
    result = {"bound": False, "state": "unbound", "live": False, "dead": False, "reused": False}
    try:
        pid = int((entry or {}).get("pid") or 0)
    except (TypeError, ValueError):
        pid = 0
    if pid <= 0:
        return result
    result["bound"] = True
    recorded_host = str((entry or {}).get("hostHash") or (entry or {}).get("ownerHostHash") or "").lower()
    if not recorded_host:
        result["state"] = "unknown"
        return result
    if recorded_host != machine_host_hash():
        result["state"] = "remote"
        return result
    state, ticks = pid_state(pid)
    recorded = (entry or {}).get("pidStart")
    if state == "exited":
        result.update(state="dead", dead=True)
    elif state == "alive":
        if recorded is not None and str(recorded).strip() != "":
            try:
                recorded_ticks = int(recorded)
            except (TypeError, ValueError):
                result["state"] = "unknown"
                return result
        else:
            recorded_ticks = None
        if recorded_ticks is not None and ticks:
            if recorded_ticks == int(ticks):
                result.update(state="alive", live=True)
            else:
                result.update(state="reused", dead=True, reused=True)
        else:
            result["state"] = "unknown"
    return result


def session_visibility(entry, now=None, stale_after_sec=900):
    now = now or utc_now()
    if not isinstance(entry, dict):
        return {"bound": False, "state": "unbound", "freshness": "missing", "ageSec": None, "staleAfterSec": int(stale_after_sec)}
    ownership = entry.get("ownership") or {}
    try:
        pid = int(ownership.get("pid") or 0)
    except (TypeError, ValueError):
        pid = 0
    bound = pid > 0
    state = str(ownership.get("ownerState") or ("unknown" if bound else "unbound"))[:40]
    if not bound:
        state = "unbound"
    stamp = parse_iso(entry.get("heartbeatAtUtc") or entry.get("updatedAtUtc") or entry.get("registeredAtUtc"))
    if stamp is not None and stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    age = max(0, int((now - stamp).total_seconds())) if stamp is not None else None
    freshness = "unknown" if age is None else ("fresh" if age <= int(stale_after_sec) else "stale")
    return {"bound": bound, "state": state, "freshness": freshness, "ageSec": age, "staleAfterSec": int(stale_after_sec)}


class Store:
    """Own shared-vision store with byte-range mutex and atomic state writes."""

    def __init__(self, path):
        self.dir = Path(path).resolve()
        self.state_path = self.dir / "state.json"
        self.lock_path = self.dir / "state.lock"
        self.snapshot_path = self.dir / "snapshot.json"
        self.summary_path = self.dir / "SUMMARY.md"
        self.events_path = self.dir / "events.jsonl"
        self.inbox_dir = self.dir / "inbox"
        self.checkpoints_dir = self.dir / "checkpoints"

    @contextmanager
    def mutex(self, *, blocking=True, read_only=False):
        if read_only:
            try:
                handle = self.lock_path.open("rb")
            except FileNotFoundError:
                yield
                return
        else:
            self.dir.mkdir(parents=True, exist_ok=True)
            handle = self.lock_path.open("a+b")
        locked = False
        try:
            if not read_only:
                handle.seek(0, os.SEEK_END)
                if handle.tell() < 1:
                    handle.write(b"\0")
                    handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                deadline = time.monotonic() + LOCK_TIMEOUT_SEC
                while True:
                    try:
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                        locked = True
                        break
                    except OSError:
                        if not blocking or time.monotonic() >= deadline:
                            raise HubError("state-lock-busy", 3)
                        time.sleep(0.02)
            else:
                import fcntl
                flags = fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB
                try:
                    fcntl.flock(handle.fileno(), flags)
                except BlockingIOError:
                    raise HubError("state-lock-busy", 3) from None
                locked = True
            yield
        finally:
            if locked:
                try:
                    handle.seek(0)
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            handle.close()

    def load(self):
        if not self.state_path.is_file():
            return default_state()
        doc, why = safe_json_loads(self.state_path)
        if why:
            raise HubError(f"state-corrupt:{why}")
        if not isinstance(doc, dict):
            raise HubError("state-corrupt:not-object")
        return normalize_state(doc)

    def save(self, doc) -> None:
        doc["schemaVersion"] = SCHEMA
        doc["updatedAtUtc"] = iso_now()
        atomic_write_json(self.state_path, redact(doc))


def default_state():
    now = iso_now()
    return {
        "schemaVersion": SCHEMA,
        "createdAtUtc": now,
        "updatedAtUtc": now,
        "agents": {},
        "lastReconcile": None,
    }


def blank_agent(agent: str):
    return {
        "agent": agent,
        "task": {"taskId": None, "role": None, "status": "observed", "goal": None},
        "editingFiles": [],
        "symbols": [],
        "domains": [],
        "plannedChanges": [],
        "dependsOn": [],
        "ownership": {
            "locks": [],
            "pid": None,
            "pidStart": None,
            "hostHash": None,
            "evidence": [],
        },
        "buildTestRestartFlags": {
            "build": False,
            "test": False,
            "restart": False,
            "needsRestart": False,
            "flags": {},
        },
        "failure": {"reason": None, "helpNeeded": False, "at": None},
        "completion": {"state": "incomplete", "at": None, "verificationReceipt": None},
        "base": {"commit": None, "preimages": {}, "dirtyPaths": []},
        "provenance": [],
        "registeredAtUtc": None,
        "updatedAtUtc": None,
        "heartbeatAtUtc": None,
    }


def sync_agent_aliases(entry):
    """Keep flat compatibility aliases in step with the canonical nested dimensions."""
    task = entry.get("task") or {}
    failure = entry.get("failure") or {}
    completion = entry.get("completion") or {}
    base = entry.get("base") or {}
    entry["taskId"] = task.get("taskId")
    entry["role"] = task.get("role")
    entry["failureReason"] = failure.get("reason")
    entry["helpNeeded"] = bool(failure.get("helpNeeded"))
    entry["verificationReceipt"] = completion.get("verificationReceipt")
    entry["baseCommit"] = base.get("commit")
    entry["preimages"] = base.get("preimages") or {}
    entry["dirtyPaths"] = base.get("dirtyPaths") or []
    return entry


def normalize_agent(agent: str, value):
    base = blank_agent(agent)
    if not isinstance(value, dict):
        return sync_agent_aliases(base)
    for key, incoming in value.items():
        if key in ("task", "ownership", "buildTestRestartFlags", "failure", "completion", "base") and isinstance(incoming, dict):
            base[key].update(incoming)
        elif key in ("editingFiles", "symbols", "domains", "plannedChanges", "dependsOn", "provenance", "dirtyPaths"):
            base[key] = cap_list(incoming if isinstance(incoming, list) else [incoming], 120)
        else:
            base[key] = incoming
    if not base["task"].get("taskId") and value.get("taskId"):
        base["task"]["taskId"] = value.get("taskId")
    if not base["task"].get("role") and value.get("role"):
        base["task"]["role"] = value.get("role")
    if not base["failure"].get("reason") and value.get("failureReason"):
        base["failure"]["reason"] = value.get("failureReason")
    if value.get("helpNeeded"):
        base["failure"]["helpNeeded"] = True
    if not base["completion"].get("verificationReceipt") and value.get("verificationReceipt"):
        base["completion"]["verificationReceipt"] = value.get("verificationReceipt")
    if not base["base"].get("commit") and value.get("baseCommit"):
        base["base"]["commit"] = value.get("baseCommit")
    if isinstance(value.get("preimages"), dict) and not base["base"].get("preimages"):
        base["base"]["preimages"] = value.get("preimages")
    if value.get("dirtyPaths") and not base["base"].get("dirtyPaths"):
        base["base"]["dirtyPaths"] = cap_list(value.get("dirtyPaths"), 120)
    base["agent"] = agent
    return sync_agent_aliases(base)


def normalize_state(doc):
    out = default_state()
    for key in ("schemaVersion", "createdAtUtc", "updatedAtUtc", "lastReconcile"):
        if key in doc:
            out[key] = doc[key]
    agents = doc.get("agents") if isinstance(doc.get("agents"), dict) else {}
    out["agents"] = {str(name): normalize_agent(str(name), value) for name, value in agents.items()}
    return out


def merge_unique(target, incoming, cap=80):
    seen = {str(x) for x in target}
    for item in incoming or []:
        if item is None:
            continue
        text = str(item)
        if text in seen:
            continue
        target.append(text)
        seen.add(text)
        if len(target) >= cap:
            break


def merge_dict_limited(target, incoming, cap=120):
    if not isinstance(incoming, dict):
        return
    for key, value in list(incoming.items())[:cap]:
        target.setdefault(str(key), value)


def choose_scalar(current, incoming):
    if incoming in (None, "", [], {}):
        return current
    if current in (None, "", "unknown", "observed"):
        return incoming
    return current


STATUS_RANK = {
    "observed": 0, "unknown": 0, "expired": 5, "STALE": 8,
    "proposed": 20, "admitted": 25, "sealed": 28, "WAITING": 30,
    "PENDING": 35, "active": 40, "ACTIVE": 45, "RUNNING": 50,
    "running": 50, "DISPATCHING": 55, "NEEDS_CONFIRM": 70,
    "BLOCKED": 80, "FAILED": 90, "DONE": 100, "RELEASED": 100,
}


def choose_status(current, incoming):
    if incoming in (None, ""):
        return current
    if current in (None, ""):
        return incoming
    return incoming if STATUS_RANK.get(str(incoming), 32) > STATUS_RANK.get(str(current), 32) else current


def merge_agent_entry(target, incoming):
    if not isinstance(incoming, dict):
        return target
    inc_task = incoming.get("task") or {}
    for key in ("taskId", "role", "goal"):
        target["task"][key] = choose_scalar(target["task"].get(key), inc_task.get(key))
    target["task"]["status"] = choose_status(target["task"].get("status"), inc_task.get("status"))
    merge_unique(target["editingFiles"], incoming.get("editingFiles"), 120)
    merge_unique(target["symbols"], incoming.get("symbols"), 120)
    merge_unique(target["domains"], incoming.get("domains"), 40)
    merge_unique(target["plannedChanges"], incoming.get("plannedChanges"), 120)
    merge_unique(target["dependsOn"], incoming.get("dependsOn"), 80)
    own_in = incoming.get("ownership") or {}
    for key in ("pid", "pidStart", "hostHash"):
        if target["ownership"].get(key) in (None, "") and own_in.get(key) not in (None, ""):
            target["ownership"][key] = own_in.get(key)
    def lock_key(item):
        if isinstance(item, dict):
            return json.dumps(item, sort_keys=True, ensure_ascii=False)
        return str(item)
    existing_lock_keys = {lock_key(x) for x in target["ownership"].get("locks", [])}
    for lock in own_in.get("locks", []) or []:
        key = lock_key(lock)
        if key in existing_lock_keys:
            continue
        target["ownership"]["locks"].append(lock)
        existing_lock_keys.add(key)
        if len(target["ownership"]["locks"]) >= 120:
            break
    merge_unique(target["ownership"]["evidence"], own_in.get("evidence"), 120)
    flags_in = incoming.get("buildTestRestartFlags") or {}
    for key in ("build", "test", "restart", "needsRestart"):
        target["buildTestRestartFlags"][key] = bool(target["buildTestRestartFlags"].get(key)) or bool(flags_in.get(key))
    merge_dict_limited(target["buildTestRestartFlags"]["flags"], flags_in.get("flags"))
    fail_in = incoming.get("failure") or {}
    if fail_in.get("reason") and not target["failure"].get("reason"):
        target["failure"]["reason"] = fail_in.get("reason")
        target["failure"]["at"] = fail_in.get("at")
    target["failure"]["helpNeeded"] = bool(target["failure"].get("helpNeeded")) or bool(fail_in.get("helpNeeded"))
    comp_in = incoming.get("completion") or {}
    if comp_in.get("verificationReceipt") and not target["completion"].get("verificationReceipt"):
        target["completion"]["verificationReceipt"] = comp_in.get("verificationReceipt")
    if comp_in.get("state") and target["completion"].get("state") in (None, "incomplete", "unknown"):
        target["completion"]["state"] = comp_in.get("state")
    if comp_in.get("at") and not target["completion"].get("at"):
        target["completion"]["at"] = comp_in.get("at")
    base_in = incoming.get("base") or {}
    if base_in.get("commit") and not target["base"].get("commit"):
        target["base"]["commit"] = base_in.get("commit")
    merge_dict_limited(target["base"]["preimages"], base_in.get("preimages"))
    merge_unique(target["base"]["dirtyPaths"], base_in.get("dirtyPaths"), 120)
    merge_unique(target["provenance"], incoming.get("provenance"), 120)
    for key in ("registeredAtUtc", "updatedAtUtc", "heartbeatAtUtc"):
        if incoming.get(key) and not target.get(key):
            target[key] = incoming.get(key)
    return sync_agent_aliases(target)


def load_domain_map(root=ROOT):
    path = root / "configs" / "shared_vision_domains.json"
    obj, why = safe_json_loads(path)
    if why or not isinstance(obj, dict):
        return {}, {"path": rel_posix(path, root), "status": "missing" if why == "missing" else "error", "error": why}
    return obj.get("domains") or {}, {"path": rel_posix(path, root), "status": "ok", "count": len(obj.get("domains") or {})}


def _glob_regex(pattern: str) -> str:
    out, index = [], 0
    while index < len(pattern):
        if pattern.startswith("**/", index):
            out.append("(?:.*/)?")
            index += 3
        elif pattern.startswith("**", index):
            out.append(".*")
            index += 2
        elif pattern[index] == "*":
            out.append("[^/]*")
            index += 1
        elif pattern[index] == "?":
            out.append("[^/]")
            index += 1
        else:
            out.append(re.escape(pattern[index]))
            index += 1
    return "^" + "".join(out) + "$"


def infer_domains(paths, domain_map, extra=()):
    found = set()
    for item in extra or []:
        text = str(item or "").strip()
        if text in domain_map:
            found.add(text)
    for path in paths or []:
        posix = str(path).replace("\\", "/").lstrip("./").lower()
        for domain, spec in (domain_map or {}).items():
            for pattern in (spec or {}).get("pathGlobs") or []:
                pat = str(pattern).replace("\\", "/").lstrip("./").lower()
                if re.match(_glob_regex(pat), posix):
                    found.add(domain)
                    break
    return sorted(found)


def is_secret_path(path) -> bool:
    text = str(path).replace("\\", "/").strip().lower()
    parts = [p for p in text.split("/") if p]
    leaf = parts[-1] if parts else text
    if any(part in (".secrets", "secrets", "secret", "secrets-store") for part in parts):
        return True
    if leaf.startswith(".env") or leaf in ("auth.json", "credentials", "credentials.json", "apikey.txt", "id_rsa", "id_dsa", "id_ed25519"):
        return True
    if leaf.endswith((".pem", ".key", ".pfx", ".p12", ".jks", ".keystore")):
        return True
    if leaf.startswith(("apikey", "api_key")):
        return True
    if "secret" in leaf or "token" in leaf or "credential" in leaf:
        return True
    return bool(SECRET_FILE_RE.search(text))


def preimage_hashes(root: Path, paths, cap=80):
    out = {}
    for raw in cap_list(paths, cap):
        if is_secret_path(raw):
            out[str(raw)] = "skipped-secret-path"
            continue
        try:
            p = (root / str(raw)).resolve()
            p.relative_to(root.resolve())
            if p.is_file() and p.stat().st_size <= 20 * 1024 * 1024:
                out[rel_posix(p, root)] = hashlib.sha256(p.read_bytes()).hexdigest()
        except (OSError, ValueError):
            continue
    return out


def run_git(root: Path, args, timeout=6):
    env = os.environ.copy()
    env["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        proc = subprocess.run(
            ["git", "-C", str(root)] + list(args),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"{exc.__class__.__name__}"
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace")[:160]
        return None, f"exit-{proc.returncode}:{redacted_string(err, 160)}"
    return proc.stdout, None


def git_snapshot(root: Path):
    head_raw, head_err = run_git(root, ["rev-parse", "HEAD"])
    head = head_raw.decode("ascii", "replace").strip() if head_raw else None
    status_raw, status_err = run_git(root, ["status", "--porcelain=v1", "-z", "--untracked-files=normal"], timeout=8)
    dirty = []
    untracked = 0
    if status_raw:
        parts = [p for p in status_raw.split(b"\0") if p]
        idx = 0
        while idx < len(parts):
            rec = parts[idx].decode("utf-8", "replace")
            idx += 1
            if len(rec) < 4:
                continue
            xy = rec[:2]
            path = rec[3:]
            if xy.startswith("R") or xy.startswith("C"):
                idx += 1
            if xy == "??":
                untracked += 1
            dirty.append(path)
    return {
        "head": head,
        "headShort": head[:12] if head else None,
        "dirtyCount": len(dirty),
        "dirtyPaths": cap_list(dirty, 100),
        "untrackedCount": untracked,
        "errors": [x for x in (head_err, status_err) if x],
        "optionalLocks": "0",
    }


def json_file_count(path: Path, pattern="*.json"):
    try:
        return len(list(path.glob(pattern)))
    except OSError:
        return 0


def source_status(sources, name, path, status="ok", count=0, error=None):
    sources[name] = {
        "path": str(path).replace("\\", "/"),
        "status": status,
        "count": count,
        "error": error,
    }


def add_lock(entry, lock):
    if not isinstance(lock, dict):
        return
    locks = entry["ownership"].setdefault("locks", [])
    fingerprint = json.dumps(lock, sort_keys=True, ensure_ascii=False)
    for existing in locks:
        if json.dumps(existing, sort_keys=True, ensure_ascii=False) == fingerprint:
            return
    locks.append(lock)


def observe_agent(observed, agent):
    agent = str(agent or "").strip()
    if not agent:
        return None
    if agent not in observed:
        observed[agent] = blank_agent(agent)
    return observed[agent]


def observe_common(entry, *, task_id=None, role=None, status=None, goal=None, paths=(), symbols=(), domains=(), planned=(), depends=(), provenance=None):
    if entry is None:
        return
    if task_id:
        entry["task"]["taskId"] = choose_scalar(entry["task"].get("taskId"), task_id)
    if role:
        entry["task"]["role"] = choose_scalar(entry["task"].get("role"), role)
    if status:
        entry["task"]["status"] = choose_status(entry["task"].get("status"), status)
    if goal:
        entry["task"]["goal"] = choose_scalar(entry["task"].get("goal"), goal)
    merge_unique(entry["editingFiles"], paths, 120)
    merge_unique(entry["symbols"], symbols, 120)
    merge_unique(entry["domains"], domains, 40)
    merge_unique(entry["plannedChanges"], planned, 120)
    merge_unique(entry["dependsOn"], depends, 80)
    if provenance:
        merge_unique(entry["provenance"], [provenance], 120)


def aggregate_central(root, observed, sources, domain_map):
    path = root / "var" / "central-coord" / "state.json"
    obj, why = safe_json_loads(path)
    if why or not isinstance(obj, dict):
        source_status(sources, "central-coord", rel_posix(path, root), "missing" if why == "missing" else "error", 0, why)
        return
    now = utc_now()
    claims = obj.get("claims") if isinstance(obj.get("claims"), list) else []
    for claim in claims:
        if not isinstance(claim, dict):
            continue
        worker = claim.get("worker")
        entry = observe_agent(observed, worker)
        if entry is None:
            continue
        paths = claim.get("paths") or []
        expires = parse_iso(claim.get("expiresAt"))
        active = expires is None or expires > now
        observe_common(
            entry,
            task_id=claim.get("taskId"),
            role="worker",
            status="active" if active else "expired",
            paths=paths,
            domains=infer_domains(paths, domain_map),
            provenance="var/central-coord/state.json:claims",
        )
        own = entry["ownership"]
        if claim.get("pid") and not own.get("pid"):
            own["pid"] = claim.get("pid")
        if claim.get("pidStart") and not own.get("pidStart"):
            own["pidStart"] = claim.get("pidStart")
        if claim.get("hostHash") and not own.get("hostHash"):
            own["hostHash"] = claim.get("hostHash")
        add_lock(entry, {
            "system": "central-coord",
            "kind": "source-edit",
            "id": claim.get("id"),
            "paths": cap_list(paths, 40),
            "active": active,
            "expiresAt": claim.get("expiresAt"),
            "generation": claim.get("generation"),
        })
        merge_dict_limited(entry["base"]["preimages"], claim.get("preimages"))
    queue = obj.get("verifyQueue") if isinstance(obj.get("verifyQueue"), list) else []
    for ticket in queue:
        if not isinstance(ticket, dict):
            continue
        entry = observe_agent(observed, ticket.get("worker"))
        if entry is None:
            continue
        state = str(ticket.get("state") or "pending")
        observe_common(
            entry,
            status=state,
            paths=ticket.get("paths") or [],
            domains=infer_domains(ticket.get("paths") or [], domain_map),
            planned=[ticket.get("note")] if ticket.get("note") else [],
            provenance="var/central-coord/state.json:verifyQueue",
        )
        entry["buildTestRestartFlags"]["test"] = True
        entry["buildTestRestartFlags"]["flags"]["verifyQueueState"] = state
        if ticket.get("cycleId") and not entry["completion"].get("verificationReceipt"):
            entry["completion"]["verificationReceipt"] = ticket.get("cycleId")
    auth = obj.get("portAuth")
    if isinstance(auth, dict):
        entry = observe_agent(observed, auth.get("worker"))
        if entry is not None:
            observe_common(entry, role="coordinator", status="active", provenance="var/central-coord/state.json:portAuth")
            entry["buildTestRestartFlags"]["restart"] = True
            add_lock(entry, {"system": "central-coord", "kind": "port-authority", "active": True, "expiresAt": auth.get("expiresAt")})
    source_status(sources, "central-coord", rel_posix(path, root), "ok", len(claims) + len(queue) + (1 if auth else 0))


def aggregate_source_edit_locks(root, observed, sources):
    base = root / "__patch_drop__" / "source-edit-locks"
    files = sorted(base.glob("*/lease.json")) if base.is_dir() else []
    now = utc_now()
    for path in files[:200]:
        obj, why = safe_json_loads(path)
        if why or not isinstance(obj, dict):
            continue
        agent = obj.get("ownerId") or obj.get("ownerHash") or obj.get("leaseId")
        entry = observe_agent(observed, agent)
        if entry is None:
            continue
        expires = parse_iso(obj.get("expiresAtUtc") or obj.get("expiresAt"))
        active = bool(obj.get("mutationAllowed")) and (expires is None or expires > now)
        observe_common(
            entry,
            task_id=obj.get("taskIdHash"),
            role=obj.get("role"),
            status="active" if active else "expired",
            planned=[obj.get("operation") or obj.get("topic")],
            provenance=rel_posix(path, root),
        )
        own = entry["ownership"]
        if obj.get("ownerProcessId") and not own.get("pid"):
            own["pid"] = obj.get("ownerProcessId")
        if obj.get("ownerProcessStartedAtUtc") and not own.get("pidStart"):
            own["pidStart"] = obj.get("ownerProcessStartedAtUtc")
        if obj.get("ownerHostHash") and not own.get("hostHash"):
            own["hostHash"] = obj.get("ownerHostHash")
        add_lock(entry, {
            "system": "source-edit-locks",
            "kind": "patchdrop-lease",
            "id": obj.get("leaseId"),
            "active": active,
            "expiresAt": obj.get("expiresAtUtc") or obj.get("expiresAt"),
            "targetManifestHash": obj.get("targetManifestHash"),
            "targetCount": obj.get("targetCount"),
        })
    source_status(sources, "source-edit-locks", rel_posix(base, root), "ok" if base.is_dir() else "missing", len(files))


def aggregate_change_plane(root, observed, sources, domain_map):
    path = root / "data" / "agent-handoff" / "change-plane" / "intents.json"
    obj, why = safe_json_loads(path)
    if why or not isinstance(obj, dict):
        source_status(sources, "change-plane", rel_posix(path, root), "missing" if why == "missing" else "error", 0, why)
        return
    rows = obj.get("intents") if isinstance(obj.get("intents"), list) else []
    count = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        state = str(row.get("state") or "")
        if state and state not in ACTIVE_JOB_STATES and state in INACTIVE_STATES:
            continue
        entry = observe_agent(observed, row.get("agent"))
        if entry is None:
            continue
        targets = row.get("targets") or []
        surfaces = row.get("surfaces") or []
        observe_common(
            entry,
            task_id=row.get("taskId"),
            role=state or "intent",
            status=state or None,
            goal=row.get("purpose"),
            paths=targets,
            symbols=surfaces,
            domains=infer_domains(targets, domain_map, surfaces),
            provenance="data/agent-handoff/change-plane/intents.json",
        )
        lease = row.get("lease")
        if isinstance(lease, dict):
            add_lock(entry, {"system": "change-plane", "kind": "intent-lease", "id": lease.get("leaseId") or lease.get("id"), "state": state, "fence": row.get("fence")})
        count += 1
    source_status(sources, "change-plane", rel_posix(path, root), "ok", count)


def aggregate_agent_intents(root, observed, sources, domain_map):
    base = root / "data" / "agent-intents"
    files = sorted(base.glob("*.json"), key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True) if base.is_dir() else []
    count = 0
    for path in files:
        if count >= 250:
            break
        obj, why = safe_json_loads(path)
        if why or not isinstance(obj, dict):
            continue
        status = str(obj.get("status") or "")
        if status not in ACTIVE_JOB_STATES:
            continue
        entry = observe_agent(observed, obj.get("agent") or obj.get("session_id") or path.stem)
        if entry is None:
            continue
        writes = obj.get("files_write") or []
        reads = obj.get("files_read_heavy") or []
        topics = obj.get("topics") or []
        observe_common(
            entry,
            task_id=obj.get("task_id") or obj.get("taskId"),
            role="intent",
            status=status,
            goal=obj.get("goal"),
            paths=writes,
            symbols=topics,
            domains=infer_domains(writes, domain_map, topics),
            planned=obj.get("outputs") or [],
            provenance=rel_posix(path, root),
        )
        if reads:
            entry["buildTestRestartFlags"]["flags"]["readHeavyCount"] = len(reads)
        if obj.get("needs_restart"):
            entry["buildTestRestartFlags"]["needsRestart"] = True
            entry["buildTestRestartFlags"]["restart"] = True
        if obj.get("stale"):
            entry["failure"]["reason"] = entry["failure"].get("reason") or "stale-intent"
        entry["heartbeatAtUtc"] = entry.get("heartbeatAtUtc") or obj.get("heartbeat_at")
        count += 1
    source_status(sources, "agent-intents", rel_posix(base, root), "ok" if base.is_dir() else "missing", count)


def aggregate_coop_verify(root, observed, sources, domain_map):
    path = root / "data" / "agent-handoff" / "coop-verify" / "state.json"
    obj, why = safe_json_loads(path)
    if why or not isinstance(obj, dict):
        source_status(sources, "coop-verify", rel_posix(path, root), "missing" if why == "missing" else "error", 0, why)
        return
    writers = obj.get("writers") if isinstance(obj.get("writers"), dict) else {}
    count = 0
    for writer_id, row in writers.items():
        if not isinstance(row, dict):
            continue
        state = str(row.get("state") or "")
        if state in INACTIVE_STATES:
            continue
        entry = observe_agent(observed, row.get("agent") or writer_id)
        if entry is None:
            continue
        paths = row.get("changedPaths") or []
        observe_common(
            entry,
            task_id=row.get("taskId"),
            role="coop-writer",
            status=state or "active",
            paths=paths,
            domains=infer_domains(paths, domain_map),
            provenance="data/agent-handoff/coop-verify/state.json",
        )
        if row.get("ownerPid") and not entry["ownership"].get("pid"):
            entry["ownership"]["pid"] = row.get("ownerPid")
        add_lock(entry, {"system": "coop-verify", "kind": "writer", "id": writer_id, "state": state, "leaseId": row.get("leaseId")})
        count += 1
    source_status(sources, "coop-verify", rel_posix(path, root), "ok", count)


def aggregate_port_leases(root, observed, sources):
    base = root / "var" / "agent-port-lease" / "leases"
    files = sorted(base.glob("*.json")) if base.is_dir() else []
    count = 0
    for path in files:
        obj, why = safe_json_loads(path)
        if why or not isinstance(obj, dict):
            continue
        state = str(obj.get("state") or "")
        if state not in ("reserved", "running", "active", "acquired", "bound"):
            continue
        entry = observe_agent(observed, obj.get("owner") or obj.get("session") or obj.get("leaseId"))
        if entry is None:
            continue
        observe_common(
            entry,
            role="port-owner",
            status=state,
            planned=[f"{obj.get('service')}:{obj.get('port')}"],
            provenance=rel_posix(path, root),
        )
        if obj.get("pid") and not entry["ownership"].get("pid"):
            entry["ownership"]["pid"] = obj.get("pid")
        if obj.get("processCreateTime") and not entry["ownership"].get("pidStart"):
            entry["ownership"]["pidStart"] = obj.get("processCreateTime")
        entry["buildTestRestartFlags"]["restart"] = True
        add_lock(entry, {
            "system": "agent-port-lease",
            "kind": "port",
            "id": obj.get("leaseId"),
            "service": obj.get("service"),
            "port": obj.get("port"),
            "state": state,
            "expiresAt": obj.get("expiresAt"),
        })
        count += 1
    source_status(sources, "agent-port-lease", rel_posix(base, root), "ok" if base.is_dir() else "missing", count)


def aggregate_fleet(root, observed, sources, domain_map):
    base = root / "data" / "agent-handoff" / "devin-fleet"
    files = sorted(base.glob("*.fleet-progress.json"), key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True) if base.is_dir() else []
    count = 0
    active_files = 0
    now_ts = time.time()
    for path in files:
        obj, why = safe_json_loads(path)
        if why or not isinstance(obj, dict):
            continue
        jobs = obj.get("jobs") if isinstance(obj.get("jobs"), dict) else {}
        active_rows = []
        live_fleet_process = False
        for job_id, job in jobs.items():
            if not isinstance(job, dict):
                continue
            state = str(job.get("state") or "")
            stage = str(job.get("stage") or "")
            if (not job.get("released")) and (state in ACTIVE_JOB_STATES or stage == "ACTIVE"):
                active_rows.append((job_id, job, state, stage))
                if state in ("ACTIVE", "RUNNING", "DISPATCHING") and job.get("pid"):
                    if pid_state(job.get("pid"))[0] == "alive":
                        live_fleet_process = True
        try:
            age_sec = now_ts - path.stat().st_mtime
        except OSError:
            age_sec = 10**9
        file_active = age_sec <= 7200 or live_fleet_process
        if not file_active:
            continue
        active_files += 1
        for job_id, job, state, stage in active_rows:
            if count >= 300:
                break
            if not isinstance(job, dict):
                continue
            state = str(job.get("state") or "")
            stage = str(job.get("stage") or "")
            active = (not job.get("released")) and (state in ACTIVE_JOB_STATES or stage == "ACTIVE")
            if not active:
                continue
            worker = job.get("worker") or job_id
            entry = observe_agent(observed, worker)
            if entry is None:
                continue
            paths = job.get("allowed_paths") or job.get("allowedPaths") or []
            text_bits = " ".join([job_id, state, stage, str(job.get("reason") or "")]).lower()
            observe_common(
                entry,
                task_id=job.get("run_id") or job.get("runId"),
                role=stage or "fleet-worker",
                status=state or stage or "active",
                goal=job_id,
                paths=paths,
                domains=infer_domains(paths, domain_map),
                planned=[job.get("reason")] if job.get("reason") else [],
                provenance=rel_posix(path, root),
            )
            if job.get("pid") and not entry["ownership"].get("pid"):
                entry["ownership"]["pid"] = job.get("pid")
            if job.get("pid"):
                proc_state, proc_start = pid_state(job.get("pid"))
                if proc_start and not entry["ownership"].get("pidStart"):
                    entry["ownership"]["pidStart"] = proc_start
                if not entry["ownership"].get("hostHash"):
                    entry["ownership"]["hostHash"] = machine_host_hash()
                merge_unique(entry["ownership"]["evidence"], [f"fleet-pid-state:{proc_state}"], 120)
                if proc_state == "exited" and state in ("ACTIVE", "RUNNING", "DISPATCHING"):
                    entry["failure"]["reason"] = entry["failure"].get("reason") or "owner-process-dead"
                    entry["failure"]["helpNeeded"] = True
            if state in ("BLOCKED", "FAILED", "NEEDS_CONFIRM") or job.get("reason") and state in ("BLOCKED", "FAILED"):
                entry["failure"]["reason"] = entry["failure"].get("reason") or job.get("reason") or state.lower()
                entry["failure"]["helpNeeded"] = True
            if "build" in text_bits or any("build.gradle" in str(p) or p == "gradle.lockfile" for p in paths):
                entry["buildTestRestartFlags"]["build"] = True
            if "test" in text_bits or any("test" in str(p).lower() for p in paths):
                entry["buildTestRestartFlags"]["test"] = True
            if "restart" in text_bits or any(str(p).startswith("run/g2-runtime") or "start_rag" in str(p) or "stop_rag" in str(p) for p in paths):
                entry["buildTestRestartFlags"]["restart"] = True
                entry["buildTestRestartFlags"]["needsRestart"] = True
            add_lock(entry, {"system": "devin-fleet", "kind": "job", "id": job_id, "state": state, "runId": job.get("run_id") or job.get("runId")})
            count += 1
    source_status(sources, "devin-fleet", rel_posix(base, root), "ok" if base.is_dir() else "missing", count)
    sources["devin-fleet"]["activeFiles"] = active_files


def runtime_snapshot(root):
    base = root / "run" / "g2-runtime"
    out = {}
    for name in ("main", "dev", "candidate", "current"):
        path = base / f"{name}.json"
        obj, why = safe_json_loads(path)
        if why or not isinstance(obj, dict):
            out[name] = {"status": "missing" if why == "missing" else "error", "error": why}
            continue
        row = dict(obj)
        pid = row.get("pid")
        if pid:
            state, ticks = pid_state(pid)
            row["pidState"] = state
            row["pidStartObserved"] = ticks
        out[name] = row
    return out


def latest_chat_build(root):
    base = root / "var" / "chat-vibe-refresh" / "cycles"
    builds = []
    if base.is_dir():
        for path in base.glob("*/build.json"):
            try:
                builds.append((path.stat().st_mtime, path))
            except OSError:
                pass
    if not builds:
        return {"status": "missing", "path": rel_posix(base, root)}
    builds.sort(reverse=True)
    path = builds[0][1]
    obj, why = safe_json_loads(path)
    if why or not isinstance(obj, dict):
        return {"status": "error", "path": rel_posix(path, root), "error": why}
    row = dict(obj)
    row["path"] = rel_posix(path, root)
    row["status"] = "ok"
    return row


def entry_active(entry) -> bool:
    status = str((entry.get("task") or {}).get("status") or "").strip()
    comp = str((entry.get("completion") or {}).get("state") or "").strip()
    if status in INACTIVE_STATES or comp in ("complete", "completed", "DONE"):
        return False
    return True


def compute_conflicts(agents, cap=100):
    rows = []
    items = [(name, entry) for name, entry in sorted(agents.items()) if entry_active(entry)]
    for i, (name_a, a) in enumerate(items):
        files_a = a.get("editingFiles") or []
        if not files_a:
            continue
        for name_b, b in items[i + 1:]:
            hits = []
            for pa in files_a:
                for pb in b.get("editingFiles") or []:
                    if paths_overlap(pa, pb):
                        hits.append({"a": pa, "b": pb, "exact": canon_path(pa) == canon_path(pb)})
                    if len(hits) >= 8:
                        break
                if len(hits) >= 8:
                    break
            if hits:
                rows.append({
                    "kind": "file-overlap",
                    "agents": [name_a, name_b],
                    "hits": hits,
                    "domains": sorted(set(a.get("domains") or []) & set(b.get("domains") or [])),
                    "severity": "high" if any(h["exact"] for h in hits) else "medium",
                })
                if len(rows) >= cap:
                    return rows
    return rows


def build_snapshot(root: Path, store: Store, state=None, domain_map=None):
    root = root.resolve()
    if state is None:
        with store.mutex(read_only=True):
            state = store.load()
    else:
        state = normalize_state(state)
    if domain_map is None:
        domain_map, domain_status = load_domain_map(root)
    else:
        domain_status = {"path": rel_posix(root / "configs" / "shared_vision_domains.json", root), "status": "provided", "count": len(domain_map)}
    observed = {}
    sources = {"domain-map": domain_status}
    aggregate_central(root, observed, sources, domain_map)
    aggregate_source_edit_locks(root, observed, sources)
    aggregate_change_plane(root, observed, sources, domain_map)
    aggregate_agent_intents(root, observed, sources, domain_map)
    aggregate_coop_verify(root, observed, sources, domain_map)
    aggregate_port_leases(root, observed, sources)
    aggregate_fleet(root, observed, sources, domain_map)
    git = git_snapshot(root)
    merged = {}
    normalized_observed = {}
    for name, entry in observed.items():
        normalized_observed[name] = normalize_agent(name, entry)
        merged[name] = normalize_agent(name, entry)
    for name, registered in (state.get("agents") or {}).items():
        if name not in merged:
            merged[name] = normalize_agent(name, registered)
        else:
            merged[name] = merge_agent_entry(merged[name], registered)
    session_states = {"bound": 0, "unbound": 0, "fresh": 0, "stale": 0, "unknown": 0}
    for name, entry in merged.items():
        if entry.get("editingFiles"):
            merge_unique(entry["domains"], infer_domains(entry.get("editingFiles"), domain_map, entry.get("domains")), 40)
        sync_agent_aliases(entry)
        visibility = session_visibility(entry)
        entry["session"] = visibility
        session_states["bound" if visibility["bound"] else "unbound"] += 1
        session_states[visibility["freshness"] if visibility["freshness"] in ("fresh", "stale") else "unknown"] += 1
    conflicts = compute_conflicts(merged)
    snap = {
        "schemaVersion": SNAPSHOT_SCHEMA,
        "generatedAtUtc": iso_now(),
        "root": str(root),
        "store": str(store.dir),
        "domains": domain_map,
        "git": git,
        "runtime": runtime_snapshot(root),
        "latestChatBuild": latest_chat_build(root),
        "sources": sources,
        "registeredAgents": state.get("agents") or {},
        "observedAgents": normalized_observed,
        "agents": merged,
        "conflicts": conflicts,
        "metrics": {
            "registeredAgents": len(state.get("agents") or {}),
            "observedAgents": len(observed),
            "agents": len(merged),
            "conflicts": len(conflicts),
            "activeJobs": sum(1 for e in merged.values() if entry_active(e)),
            "sessionStates": session_states,
        },
    }
    return redact(snap)


def summary_markdown(snapshot):
    lines = [
        "# Shared Vision Summary",
        "",
        f"- generatedAtUtc: `{snapshot.get('generatedAtUtc')}`",
        f"- git: `{(snapshot.get('git') or {}).get('headShort')}` dirty={(snapshot.get('git') or {}).get('dirtyCount')}",
        f"- agents: {(snapshot.get('metrics') or {}).get('agents')} active={(snapshot.get('metrics') or {}).get('activeJobs')} conflicts={(snapshot.get('metrics') or {}).get('conflicts')}",
        "",
        "## Runtime",
    ]
    runtime = snapshot.get("runtime") or {}
    for name in ("main", "dev", "candidate", "current"):
        row = runtime.get(name) or {}
        lines.append(f"- {name}: pid={row.get('pid')} ready={row.get('ready')} pidState={row.get('pidState')} release={row.get('release') or row.get('id')}")
    lines.extend(["", "## Active agents"])
    count = 0
    for name, entry in sorted((snapshot.get("agents") or {}).items()):
        if not entry_active(entry):
            continue
        files = entry.get("editingFiles") or []
        lines.append(
            f"- `{name}` task={entry.get('task', {}).get('taskId')} status={entry.get('task', {}).get('status')} "
            f"domains={','.join(entry.get('domains') or []) or '-'} files={len(files)} "
            f"restart={entry.get('buildTestRestartFlags', {}).get('restart')}"
        )
        count += 1
        if count >= 30:
            break
    if count == 0:
        lines.append("- none")
    lines.extend(["", "## Conflicts"])
    conflicts = snapshot.get("conflicts") or []
    if conflicts:
        for row in conflicts[:20]:
            lines.append(f"- {row.get('severity')}: `{row.get('agents', ['?', '?'])[0]}` vs `{row.get('agents', ['?', '?'])[1]}` ({len(row.get('hits') or [])} hits)")
    else:
        lines.append("- none")
    lines.extend(["", "## Sources"])
    for name, row in sorted((snapshot.get("sources") or {}).items()):
        lines.append(f"- {name}: {row.get('status')} count={row.get('count')} path=`{row.get('path')}`")
    return "\n".join(lines) + "\n"


def write_snapshot_files(store: Store, snapshot) -> None:
    store.dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(store.snapshot_path, snapshot)
    store.summary_path.write_text(summary_markdown(snapshot), encoding="utf-8")


def event_record(action, agent=None, task_id=None, outcome="ok", reason=None, extra=None):
    row = {
        "schema": EVENT_SCHEMA,
        "schemaVersion": EVENT_SCHEMA,
        "eventId": f"svh-{int(time.time() * 1000000)}-{os.getpid()}",
        "occurredAtUtc": iso_now(),
        "action": action,
        "agent": agent,
        "taskId": task_id,
        "outcome": outcome,
        "reason": reason,
    }
    if isinstance(extra, dict):
        row.update(extra)
    return redact(row)


def apply_agent_args(entry, args, root=ROOT, registering=False):
    now = iso_now()
    task_id = getattr(args, "task_id", None)
    role = getattr(args, "role", None)
    goal = getattr(args, "goal", None)
    status = getattr(args, "status", None)
    if task_id:
        entry["task"]["taskId"] = require_id(task_id, "task")
    if role:
        entry["task"]["role"] = str(role)[:120]
    if goal:
        entry["task"]["goal"] = redacted_string(goal, 500)
    if status:
        entry["task"]["status"] = str(status)[:80]
    elif registering and not entry["task"].get("status"):
        entry["task"]["status"] = "active"
    paths = getattr(args, "editing_files", None) or []
    merge_unique(entry["editingFiles"], paths, 120)
    merge_unique(entry["symbols"], getattr(args, "symbols", None) or [], 120)
    domains, _status = load_domain_map(root)
    merge_unique(entry["domains"], getattr(args, "domains", None) or [], 40)
    merge_unique(entry["domains"], infer_domains(entry["editingFiles"], domains, entry["domains"]), 40)
    merge_unique(entry["plannedChanges"], getattr(args, "planned_changes", None) or [], 120)
    merge_unique(entry["dependsOn"], getattr(args, "depends_on", None) or [], 80)
    pid = getattr(args, "pid", None)
    if pid is None and registering:
        pid = os.getpid()
    if pid:
        state, ticks = pid_state(pid)
        entry["ownership"]["pid"] = int(pid)
        entry["ownership"]["pidStart"] = getattr(args, "pid_start", None) or ticks
        entry["ownership"]["hostHash"] = machine_host_hash()
        entry["ownership"]["ownerState"] = state
    if getattr(args, "pid_start", None):
        entry["ownership"]["pidStart"] = getattr(args, "pid_start")
    flags = entry["buildTestRestartFlags"]
    for key in ("build", "test", "restart"):
        value = getattr(args, key, None)
        if value is not None:
            flags[key] = bool(value)
    needs_restart = getattr(args, "needs_restart", None)
    if needs_restart is not None:
        flags["needsRestart"] = bool(needs_restart)
        if needs_restart:
            flags["restart"] = True
    for item in getattr(args, "flag", None) or []:
        if "=" in item:
            key, value = item.split("=", 1)
            flags["flags"][key[:80]] = redacted_string(value, 300)
    base_commit = getattr(args, "base_commit", None)
    if base_commit:
        entry["base"]["commit"] = str(base_commit)[:80]
    elif registering and not entry["base"].get("commit"):
        entry["base"]["commit"] = git_snapshot(root).get("head")
    merge_unique(entry["base"]["dirtyPaths"], getattr(args, "dirty_paths", None) or [], 120)
    for item in getattr(args, "preimage", None) or []:
        if "=" in item:
            path, sha = item.split("=", 1)
            entry["base"]["preimages"][path] = sha
    if entry["editingFiles"]:
        for path, sha in preimage_hashes(root, entry["editingFiles"]).items():
            entry["base"]["preimages"].setdefault(path, sha)
    receipt = getattr(args, "verification_receipt", None)
    if receipt:
        entry["completion"]["verificationReceipt"] = redacted_string(receipt, 500)
    entry["updatedAtUtc"] = now
    if registering and not entry.get("registeredAtUtc"):
        entry["registeredAtUtc"] = now
        entry["heartbeatAtUtc"] = now
    return sync_agent_aliases(entry)


def cmd_register(store, args):
    agent = require_id(args.agent)
    with store.mutex():
        doc = store.load()
        existed = agent in doc["agents"]
        entry = normalize_agent(agent, doc["agents"].get(agent, blank_agent(agent)))
        entry["task"]["status"] = entry["task"].get("status") if existed and entry["task"].get("status") != "observed" else "active"
        entry = apply_agent_args(entry, args, root=Path(args.root), registering=True)
        entry["provenance"].append("shared-vision-hub:register")
        entry["provenance"] = cap_list(entry["provenance"], 120)
        doc["agents"][agent] = entry
        store.save(doc)
        append_jsonl(store.events_path, event_record("register", agent, entry["task"].get("taskId"), extra={"created": not existed}))
    return {"status": "registered" if not existed else "updated", "agent": agent, "entry": redact(entry)}, 0


def cmd_update(store, args):
    agent = require_id(args.agent)
    with store.mutex():
        doc = store.load()
        created = agent not in doc["agents"]
        entry = normalize_agent(agent, doc["agents"].get(agent, blank_agent(agent)))
        entry = apply_agent_args(entry, args, root=Path(args.root), registering=False)
        merge_unique(entry["provenance"], ["shared-vision-hub:update"], 120)
        doc["agents"][agent] = entry
        store.save(doc)
        append_jsonl(store.events_path, event_record("update", agent, entry["task"].get("taskId"), extra={"created": created}))
    return {"status": "updated", "agent": agent, "created": created, "entry": redact(entry)}, 0


def cmd_heartbeat(store, args):
    agent = require_id(args.agent)
    now = iso_now()
    with store.mutex():
        doc = store.load()
        if agent not in doc["agents"]:
            raise HubError("agent-not-found", 3)
        entry = normalize_agent(agent, doc["agents"][agent])
        entry["heartbeatAtUtc"] = now
        if args.status:
            entry["task"]["status"] = args.status
        entry["updatedAtUtc"] = now
        sync_agent_aliases(entry)
        doc["agents"][agent] = entry
        store.save(doc)
        append_jsonl(store.events_path, event_record("heartbeat", agent, entry["task"].get("taskId")))
    return {"status": "ok", "agent": agent, "heartbeatAtUtc": now}, 0


def cmd_fail(store, args):
    agent = require_id(args.agent)
    now = iso_now()
    reason = redacted_string(args.reason or "failed", 500)
    with store.mutex():
        doc = store.load()
        if agent not in doc["agents"]:
            raise HubError("agent-not-found", 3)
        entry = normalize_agent(agent, doc["agents"][agent])
        entry["task"]["status"] = "FAILED"
        entry["failure"] = {"reason": reason, "helpNeeded": bool(args.help_needed), "at": now}
        entry["updatedAtUtc"] = now
        sync_agent_aliases(entry)
        doc["agents"][agent] = entry
        store.save(doc)
        append_jsonl(store.events_path, event_record("fail", agent, entry["task"].get("taskId"), outcome="failed", reason=reason, extra={"helpNeeded": bool(args.help_needed)}))
    return {"status": "failed-recorded", "agent": agent, "failure": entry["failure"]}, 0


def cmd_complete(store, args):
    agent = require_id(args.agent)
    now = iso_now()
    with store.mutex():
        doc = store.load()
        if agent not in doc["agents"]:
            raise HubError("agent-not-found", 3)
        entry = normalize_agent(agent, doc["agents"][agent])
        receipt = redacted_string(args.verification_receipt or "", 500) or None
        entry["task"]["status"] = "DONE"
        entry["completion"] = {"state": "complete", "at": now, "verificationReceipt": receipt}
        entry["updatedAtUtc"] = now
        sync_agent_aliases(entry)
        doc["agents"][agent] = entry
        store.save(doc)
        append_jsonl(store.events_path, event_record("complete", agent, entry["task"].get("taskId"), extra={"verificationReceipt": receipt}))
    return {"status": "complete-recorded", "agent": agent, "completion": entry["completion"]}, 0


def cmd_snapshot(store, args):
    with store.mutex():
        doc = store.load()
        if not store.state_path.is_file():
            store.save(doc)
        snapshot = build_snapshot(Path(args.root), store, state=doc)
        write_snapshot_files(store, snapshot)
        store.inbox_dir.mkdir(parents=True, exist_ok=True)
        store.checkpoints_dir.mkdir(parents=True, exist_ok=True)
        append_jsonl(store.events_path, event_record("snapshot", None, None, extra={"agents": snapshot.get("metrics", {}).get("agents"), "conflicts": snapshot.get("metrics", {}).get("conflicts")}))
    return {
        "status": "snapshot-written",
        "snapshot": str(store.snapshot_path),
        "summary": str(store.summary_path),
        "agents": snapshot.get("metrics", {}).get("agents"),
        "conflicts": snapshot.get("metrics", {}).get("conflicts"),
    }, 0


def one_line(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def utf8_fit(text: str, max_bytes: int) -> str:
    max_bytes = int(max_bytes)
    if max_bytes <= 1:
        return ""
    raw = str(text).encode("utf-8")
    limit = max_bytes - 1
    if len(raw) <= limit:
        return text
    cut = raw[:limit]
    while cut:
        try:
            return cut.decode("utf-8")
        except UnicodeDecodeError:
            cut = cut[:-1]
    return ""


def json_utf8_fit(obj, max_bytes: int) -> str:
    """Return valid JSON strictly below max_bytes, shrinking noisy fields first."""
    max_bytes = int(max_bytes)
    if max_bytes <= 8:
        return "{}"
    base = redact(obj)
    candidates = []
    for file_count in (4, 2, 1, 0):
        for string_cap in (160, 100, 64, 32):
            row = dict(base)
            files = list(row.get("files") or [])[:file_count]
            row["files"] = [utf8_fit(x, string_cap + 1) for x in files]
            row["domains"] = [utf8_fit(x, string_cap + 1) for x in list(row.get("domains") or [])[:3]]
            for key in ("taskId", "failure", "head"):
                if row.get(key) is not None:
                    row[key] = utf8_fit(row[key], string_cap + 1)
            candidates.append(row)
    candidates.append({"agent": utf8_fit(base.get("agent") or "agent", 80), "status": base.get("status") or "unknown"})
    candidates.append({"status": "unknown"})
    for row in candidates:
        payload = json.dumps(row, ensure_ascii=False, separators=(",", ":"))
        if len(payload.encode("utf-8")) < max_bytes:
            return payload
    return "{}"


def digest_payload(snapshot, agent):
    entry = (snapshot.get("agents") or {}).get(agent)
    git = snapshot.get("git") or {}
    inbox_count = 0
    conflicts = []
    if entry:
        for row in snapshot.get("conflicts") or []:
            if agent in (row.get("agents") or []):
                conflicts.append(row)
    return entry, git, inbox_count, conflicts


def cmd_digest(store, args):
    agent = require_id(args.for_agent)
    max_bytes = int(args.max_bytes or 900)
    if max_bytes < 20:
        raise HubError("max-bytes-too-small")
    try:
        with store.mutex(read_only=True):
            doc = store.load()
    except HubError:
        doc = default_state()
    snapshot = build_snapshot(Path(args.root), store, state=doc)
    entry, git, _inbox_count, conflicts = digest_payload(snapshot, agent)
    session = (entry or {}).get("session") or session_visibility(entry)
    inbox_path = store.inbox_dir / f"{agent}.jsonl"
    try:
        inbox_count = sum(1 for _ in inbox_path.open("r", encoding="utf-8")) if inbox_path.is_file() else 0
    except OSError:
        inbox_count = 0
    if args.json:
        compact = {
            "agent": agent,
            "status": ((entry or {}).get("task") or {}).get("status") or "unknown",
            "taskId": ((entry or {}).get("task") or {}).get("taskId"),
            "files": (entry or {}).get("editingFiles", [])[:4],
            "domains": (entry or {}).get("domains", [])[:4],
            "locks": len(((entry or {}).get("ownership") or {}).get("locks") or []),
            "restart": (((entry or {}).get("buildTestRestartFlags") or {}).get("restart")) if entry else False,
            "failure": (((entry or {}).get("failure") or {}).get("reason")) if entry else None,
            "head": (git.get("head") or "")[:12],
            "dirty": git.get("dirtyCount"),
            "conflicts": len(conflicts),
            "inbox": inbox_count,
            "session": session,
        }
        payload = json_utf8_fit(compact, max_bytes)
        sys.stdout.write(payload)
        return None, 0
    else:
        if entry:
            task = entry.get("task") or {}
            flags = entry.get("buildTestRestartFlags") or {}
            failure = entry.get("failure") or {}
            files = entry.get("editingFiles") or []
            domains = entry.get("domains") or []
            status = task.get("status") or "unknown"
            task_id = task.get("taskId") or "-"
            file_text = ",".join(files[:3]) + ("..." if len(files) > 3 else "")
            payload = (
                f"SVH {agent} {status} task={one_line(task_id) or '-'} "
                f"files={len(files)}[{file_text}] domains={','.join(domains[:4]) or '-'} "
                f"locks={len((entry.get('ownership') or {}).get('locks') or [])} "
                f"pid={(entry.get('ownership') or {}).get('pid') or '-'} "
                f"bt={int(bool(flags.get('build')))}{int(bool(flags.get('test')))}{int(bool(flags.get('restart')))} "
                f"fail={one_line(failure.get('reason')) or '-'} help={int(bool(failure.get('helpNeeded')))} "
                f"receipt={'y' if (entry.get('completion') or {}).get('verificationReceipt') else 'n'} "
                f"head={(git.get('head') or '-')[:12]} dirty={git.get('dirtyCount')} "
                f"conflicts={len(conflicts)} inbox={inbox_count} "
                f"sess={session.get('state')}/{session.get('freshness')}/{session.get('ageSec') if session.get('ageSec') is not None else '-'}"
            )
        else:
            payload = f"SVH {agent} unknown files=0[] domains=- locks=0 pid=- bt=000 fail=- help=0 receipt=n head={(git.get('head') or '-')[:12]} dirty={git.get('dirtyCount')} conflicts=0 inbox={inbox_count} sess={session.get('state')}/{session.get('freshness')}/-"
    sys.stdout.write(utf8_fit(payload, max_bytes))
    return None, 0


def cmd_inbox(store, args):
    if args.to and args.message is not None:
        recipient = require_id(args.to, "recipient")
        sender = require_id(args.from_agent or "unknown", "sender")
        row = {
            "schema": INBOX_SCHEMA,
            "schemaVersion": INBOX_SCHEMA,
            "eventId": f"inbox-{int(time.time() * 1000000)}-{os.getpid()}",
            "occurredAtUtc": iso_now(),
            "from": sender,
            "to": recipient,
            "taskId": args.task_id,
            "kind": args.kind or "note",
            "message": redacted_string(args.message, 1200),
        }
        with store.mutex():
            store.load()
            append_jsonl(store.inbox_dir / f"{recipient}.jsonl", redact(row))
            append_jsonl(store.events_path, event_record("inbox-send", sender, args.task_id, extra={"to": recipient, "kind": row["kind"]}))
        return {"status": "queued", "to": recipient, "eventId": row["eventId"]}, 0
    agent = require_id(args.agent or args.for_agent or "", "agent")
    path = store.inbox_dir / f"{agent}.jsonl"
    rows = []
    if path.is_file():
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    rows.append({"malformed": redacted_string(line, 300)})
        except OSError as exc:
            raise HubError(f"inbox-read-failed:{exc.__class__.__name__}")
    if args.drain and path.is_file():
        with store.mutex():
            atomic_write_json(path.with_suffix(".drained.json"), {"drainedAtUtc": iso_now(), "messages": rows})
            path.write_text("", encoding="utf-8")
    return {"status": "ok", "agent": agent, "count": len(rows), "messages": redact(rows[-50:])}, 0


def checkpoint_path(store: Store, task_id: str) -> Path:
    return store.checkpoints_dir / f"{require_id(task_id, 'task')}.json"


def resume_hash(agent, task_id, entry, checkpoint_kind="checkpoint"):
    material = {
        "kind": checkpoint_kind,
        "agent": agent,
        "taskId": task_id,
        "task": entry.get("task"),
        "editingFiles": entry.get("editingFiles"),
        "symbols": entry.get("symbols"),
        "domains": entry.get("domains"),
        "plannedChanges": entry.get("plannedChanges"),
        "dependsOn": entry.get("dependsOn"),
        "base": entry.get("base"),
        "completion": entry.get("completion"),
    }
    return hashlib.sha256(json.dumps(redact(material), sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def cmd_checkpoint(store, args):
    agent = require_id(args.agent)
    with store.mutex():
        doc = store.load()
        if agent not in doc["agents"]:
            raise HubError("agent-not-found", 3)
        entry = normalize_agent(agent, doc["agents"][agent])
        task_id = require_id(args.task_id or entry["task"].get("taskId") or f"task-{agent}", "task")
        data = {}
        if args.data:
            try:
                parsed = json.loads(args.data)
                if isinstance(parsed, dict):
                    data = parsed
                else:
                    data = {"value": parsed}
            except ValueError:
                raise HubError("checkpoint-data-invalid-json")
        now = iso_now()
        checkpoint = {
            "schema": CHECKPOINT_SCHEMA,
            "schemaVersion": CHECKPOINT_SCHEMA,
            "checkpointId": f"ckpt-{int(time.time() * 1000000)}-{os.getpid()}",
            "createdAtUtc": now,
            "agent": agent,
            "taskId": task_id,
            "status": args.status or entry["task"].get("status"),
            "note": redacted_string(args.note or "", 800),
            "progress": args.progress,
            "data": redact(data),
            "agentEntry": redact(entry),
        }
        checkpoint["resumeHash"] = resume_hash(agent, task_id, entry)
        path = checkpoint_path(store, task_id)
        existing, why = safe_json_loads(path)
        if why or not isinstance(existing, dict):
            existing = {"schema": CHECKPOINT_SCHEMA + "-file", "taskId": task_id, "history": []}
        history = existing.get("history") if isinstance(existing.get("history"), list) else []
        history.append({"checkpointId": checkpoint["checkpointId"], "createdAtUtc": now, "agent": agent, "resumeHash": checkpoint["resumeHash"]})
        existing.update({"latest": checkpoint, "history": history[-30:], "updatedAtUtc": now})
        atomic_write_json(path, redact(existing))
        entry["updatedAtUtc"] = now
        entry["completion"]["checkpointReceipt"] = checkpoint["checkpointId"]
        sync_agent_aliases(entry)
        doc["agents"][agent] = entry
        store.save(doc)
        append_jsonl(store.events_path, event_record("checkpoint", agent, task_id, extra={"checkpointId": checkpoint["checkpointId"], "resumeHash": checkpoint["resumeHash"]}))
    return {"status": "checkpoint-written", "path": str(path), "checkpoint": redact(checkpoint)}, 0


def load_checkpoint(store: Store, task_id=None, agent=None):
    if task_id:
        path = checkpoint_path(store, task_id)
        obj, why = safe_json_loads(path)
        if why or not isinstance(obj, dict):
            return None, rel_posix(path, ROOT), "missing" if why == "missing" else "error"
        return obj, rel_posix(path, ROOT), "ok"
    if agent:
        candidates = []
        if store.checkpoints_dir.is_dir():
            for path in store.checkpoints_dir.glob("*.json"):
                obj, why = safe_json_loads(path)
                if why or not isinstance(obj, dict):
                    continue
                latest = obj.get("latest") or {}
                if latest.get("agent") == agent:
                    try:
                        mtime = path.stat().st_mtime
                    except OSError:
                        mtime = 0
                    candidates.append((mtime, path, obj))
        if candidates:
            candidates.sort(reverse=True)
            return candidates[0][2], rel_posix(candidates[0][1], ROOT), "ok"
    return None, None, "missing"


def cmd_resume_packet(store, args):
    agent = require_id(args.agent) if args.agent else None
    task_id = require_id(args.task_id, "task") if args.task_id else None
    checkpoint, checkpoint_ref, checkpoint_status = load_checkpoint(store, task_id, agent)
    with store.mutex(read_only=True):
        doc = store.load()
    snapshot = build_snapshot(Path(args.root), store, state=doc)
    if not agent and checkpoint:
        agent = ((checkpoint.get("latest") or {}).get("agent"))
    entry = (snapshot.get("agents") or {}).get(agent) if agent else None
    latest = (checkpoint or {}).get("latest") or {}
    packet = {
        "schema": "awx.shared-vision.resume-packet.v1",
        "generatedAtUtc": iso_now(),
        "status": "ok" if checkpoint else "missing-checkpoint",
        "agent": agent,
        "taskId": task_id or latest.get("taskId"),
        "checkpoint": latest or None,
        "checkpointPath": checkpoint_ref,
        "checkpointStatus": checkpoint_status,
        "resumeHash": latest.get("resumeHash") or (resume_hash(agent, task_id or latest.get("taskId"), entry) if entry and agent else None),
        "currentAgentEntry": entry,
        "git": snapshot.get("git"),
        "conflicts": [row for row in snapshot.get("conflicts") or [] if agent in (row.get("agents") or [])],
        "runtime": snapshot.get("runtime"),
    }
    if args.max_bytes and int(args.max_bytes) > 0:
        packet["truncatedToMaxBytes"] = int(args.max_bytes)
        text = json.dumps(redact(packet), ensure_ascii=False, separators=(",", ":"))
        return {"raw": utf8_fit(text, int(args.max_bytes))}, 0
    return redact(packet), 0 if checkpoint else 3


def cmd_reconcile(store, args):
    now = utc_now()
    ttl = timedelta(seconds=int(args.stale_after_sec))
    with store.mutex():
        doc = store.load()
        snapshot = build_snapshot(Path(args.root), store, state=doc)
        stale = []
        dead = []
        for agent, raw in list((doc.get("agents") or {}).items()):
            entry = normalize_agent(agent, raw)
            hb = parse_iso(entry.get("heartbeatAtUtc") or entry.get("updatedAtUtc") or entry.get("registeredAtUtc"))
            if hb and now - hb > ttl and entry_active(entry):
                entry["task"]["status"] = "STALE"
                entry["failure"]["reason"] = entry["failure"].get("reason") or "heartbeat-stale"
                stale.append(agent)
            probe = owner_probe(entry.get("ownership") or {})
            entry["ownership"]["ownerState"] = probe.get("state")
            if probe.get("dead") and entry_active(entry):
                entry["failure"]["reason"] = entry["failure"].get("reason") or ("owner-pid-reused" if probe.get("reused") else "owner-process-dead")
                entry["failure"]["helpNeeded"] = True
                dead.append(agent)
            entry["updatedAtUtc"] = iso_now()
            sync_agent_aliases(entry)
            doc["agents"][agent] = entry
        doc["lastReconcile"] = {
            "atUtc": iso_now(),
            "stale": stale,
            "dead": dead,
            "conflictCount": len(snapshot.get("conflicts") or []),
        }
        store.save(doc)
        append_jsonl(store.events_path, event_record("reconcile", None, None, extra={"stale": stale, "dead": dead, "conflicts": len(snapshot.get("conflicts") or [])}))
    return {"status": "reconciled", "stale": stale, "dead": dead, "conflicts": snapshot.get("conflicts") or []}, 0


def emit(result, args, text=None):
    if result is None:
        return
    if args.json:
        sys.stdout.write(json.dumps(redact(result), ensure_ascii=False, separators=(",", ":")) + "\n")
    elif text is not None:
        sys.stdout.write(str(text) + "\n")
    else:
        sys.stdout.write(json.dumps(redact(result), ensure_ascii=False, indent=1) + "\n")


def add_agent_write_options(parser):
    parser.add_argument("--task-id")
    parser.add_argument("--role")
    parser.add_argument("--goal")
    parser.add_argument("--status")
    parser.add_argument("--path", "--file", "--editing-file", dest="editing_files", action="append", default=[])
    parser.add_argument("--symbol", dest="symbols", action="append", default=[])
    parser.add_argument("--domain", dest="domains", action="append", default=[])
    parser.add_argument("--planned-change", "--planned", dest="planned_changes", action="append", default=[])
    parser.add_argument("--depends-on", dest="depends_on", action="append", default=[])
    parser.add_argument("--pid", type=int)
    parser.add_argument("--pid-start")
    parser.add_argument("--base-commit")
    parser.add_argument("--dirty-path", dest="dirty_paths", action="append", default=[])
    parser.add_argument("--preimage", action="append", default=[], help="path=sha256")
    parser.add_argument("--verification-receipt", "--receipt", dest="verification_receipt")
    parser.add_argument("--flag", action="append", default=[], help="build/test/restart custom key=value")
    for key in ("build", "test", "restart", "needs_restart"):
        dest = key
        cli = key.replace("_", "-")
        group = parser.add_mutually_exclusive_group()
        group.add_argument(f"--{cli}", dest=dest, action="store_true", default=None)
        group.add_argument(f"--no-{cli}", dest=dest, action="store_false")


def build_parser():
    parser = argparse.ArgumentParser(prog="shared_vision_hub.py", description=__doc__.splitlines()[0],
                                     epilog="For Desktop slots and task ownership, use commander --help.")
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--store", default=str(DEFAULT_STORE), help="shared-vision store directory")
    shared.add_argument("--root", default=str(ROOT), help="repository root for read-only aggregation")
    shared.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    sub = parser.add_subparsers(dest="action", required=True)

    p = sub.add_parser("register", parents=[shared])
    p.add_argument("--agent", required=True)
    add_agent_write_options(p)
    p.set_defaults(func=cmd_register)

    p = sub.add_parser("update", parents=[shared])
    p.add_argument("--agent", required=True)
    add_agent_write_options(p)
    p.set_defaults(func=cmd_update)

    p = sub.add_parser("heartbeat", parents=[shared])
    p.add_argument("--agent", required=True)
    p.add_argument("--status")
    p.set_defaults(func=cmd_heartbeat)

    p = sub.add_parser("fail", parents=[shared])
    p.add_argument("--agent", required=True)
    p.add_argument("--reason")
    p.add_argument("--help-needed", action="store_true")
    p.set_defaults(func=cmd_fail)

    p = sub.add_parser("complete", parents=[shared])
    p.add_argument("--agent", required=True)
    p.add_argument("--verification-receipt", "--receipt", dest="verification_receipt")
    p.set_defaults(func=cmd_complete)

    p = sub.add_parser("snapshot", parents=[shared])
    p.set_defaults(func=cmd_snapshot)

    p = sub.add_parser("digest", parents=[shared])
    p.add_argument("--for", dest="for_agent", required=True)
    p.add_argument("--max-bytes", type=int, default=900)
    p.set_defaults(func=cmd_digest)

    p = sub.add_parser("inbox", parents=[shared])
    p.add_argument("--agent")
    p.add_argument("--for", dest="for_agent")
    p.add_argument("--to")
    p.add_argument("--from", dest="from_agent")
    p.add_argument("--task-id")
    p.add_argument("--kind")
    p.add_argument("--message")
    p.add_argument("--drain", action="store_true")
    p.set_defaults(func=cmd_inbox)

    p = sub.add_parser("checkpoint", parents=[shared])
    p.add_argument("--agent", required=True)
    p.add_argument("--task-id")
    p.add_argument("--status")
    p.add_argument("--note")
    p.add_argument("--progress", type=float)
    p.add_argument("--data", help="JSON object or value")
    p.set_defaults(func=cmd_checkpoint)

    p = sub.add_parser("resume-packet", parents=[shared])
    p.add_argument("--agent")
    p.add_argument("--task-id")
    p.add_argument("--max-bytes", type=int, default=0)
    p.set_defaults(func=cmd_resume_packet)

    p = sub.add_parser("reconcile", parents=[shared])
    p.add_argument("--stale-after-sec", type=int, default=900)
    p.set_defaults(func=cmd_reconcile)
    return parser


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["commander"]:
        import shared_vision_commanders
        return shared_vision_commanders.main(argv[1:])
    parser = build_parser()
    args = parser.parse_args(argv)
    store = Store(args.store)
    try:
        result, code = args.func(store, args)
        if args.action != "digest":
            emit(result, args)
        return int(code)
    except HubError as exc:
        err = {"status": "error", "reason": str(exc)}
        if args.json:
            sys.stderr.write(json.dumps(err, ensure_ascii=False) + "\n")
        else:
            sys.stderr.write("ERROR: " + str(exc) + "\n")
        return exc.code
    except (OSError, ValueError) as exc:
        err = {"status": "error", "reason": f"{exc.__class__.__name__}"}
        if args.json:
            sys.stderr.write(json.dumps(err, ensure_ascii=False) + "\n")
        else:
            sys.stderr.write("ERROR: " + err["reason"] + "\n")
        return 6


if __name__ == "__main__":
    raise SystemExit(main())
