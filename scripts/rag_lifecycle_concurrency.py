#!/usr/bin/env python3
"""Caller, lifecycle-lock, conflict, and manual-stop coordination for demo-1 RAG.

The module is deliberately stdlib-only.  Runtime state lives below the caller's
repository root, so unit tests can use a disposable root while production uses
the normal demo-1 root.  No function prints or returns raw environment values;
caller evidence is limited to variable names and redacted labels.
"""
from __future__ import annotations

import errno
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:  # The canonical implementation is required when running inside demo-1.
    import central_exec_coordinator as _central_exec_coordinator

    def pid_state(pid):
        # Resolve dynamically so tests and the coordinator owner can patch the
        # canonical probe in one place.
        return _central_exec_coordinator.pid_state(pid)

    def machine_host_hash():
        return _central_exec_coordinator.machine_host_hash()
except Exception:  # pragma: no cover - only for isolated use outside scripts/.
    def pid_state(pid):
        try:
            pid = int(pid)
        except (TypeError, ValueError):
            return "unknown", None
        if pid <= 0:
            return "unknown", None
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return "exited", None
        except PermissionError:
            return "alive", None
        except OSError:
            return "unknown", None
        return "alive", None

    def machine_host_hash():
        import hashlib
        import platform
        return hashlib.sha256((platform.node() or "").lower().encode("utf-8")).hexdigest()


SCHEMA_CALLER = "awx.rag_caller_classification.v1"
SCHEMA_LIFECYCLE = "awx.rag_lifecycle_state.v1"
SCHEMA_COALESCE = "awx.rag_lifecycle_coalesce.v1"
SCHEMA_CONFLICT = "awx.rag_agent_conflict_check.v1"
SCHEMA_MANUAL_STOP = "awx.rag_manual_stop.v1"
SERVICE = "rag-backend-18180"
LAUNCHER_DIR = Path("var") / "rag-launcher"
LIFECYCLE_LOCK = LAUNCHER_DIR / "lifecycle.lock"
LIFECYCLE_STATE = LAUNCHER_DIR / "lifecycle-state.json"
MANUAL_STOP = LAUNCHER_DIR / "manual-stop.json"
GUARD_STATE = Path("var") / "post-boot-restart-guard" / "state.json"
CENTRAL_STATE = Path("var") / "central-coord" / "state.json"
LIVE_TEST_MARKER = Path("var") / "live-test" / "active.json"
G2_TRANSACTION = Path("run") / "g2-runtime" / "transaction.json"
SOURCE_EDIT_LOCKS = Path("__patch_drop__") / "source-edit-locks"
SOURCE_EDIT_SCOPES = Path("__patch_drop__") / "source-edit-scopes"
SOURCE_EDIT_HEARTBEATS = Path("__patch_drop__") / "source-edit-heartbeats"

USER_CALLERS = {"user", "human", "operator", "manual", "bat", "desktop", "local-user", "desktop-user"}
AGENT_CALLERS = {
    "agent", "ai", "bot", "automation", "worker", "orchestrator", "devin", "codex",
    "grok", "sol", "agy", "antigravity", "devin-sub", "codex-sub",
}
CI_CALLERS = {
    "ci", "continuous-integration", "github-actions", "gitlab-ci", "jenkins",
    "azure-pipelines", "teamcity", "buildkite", "appveyor", "drone",
}
CALLER_ENV_NAMES = ("AWX_CALLER", "RAG_LIFECYCLE_CALLER", "RAG_CALLER", "CALLER")
CI_ENV_NAMES = (
    "CI", "CONTINUOUS_INTEGRATION", "GITHUB_ACTIONS", "GITLAB_CI", "TF_BUILD",
    "BUILDKITE", "JENKINS_URL", "TEAMCITY_VERSION", "APPVEYOR", "DRONE",
    "BITBUCKET_BUILD_NUMBER",
)
AGENT_ENV_NAMES = (
    "DEVIN", "DEVIN_SESSION", "DEVIN_SESSION_ID", "DEVIN_RUN_ID", "CODEX",
    "CODEX_SESSION", "CODEX_SESSION_ID", "CODEX_THREAD_ID", "AWX_AGENT_WORKER",
    "AWX_AGENT_HOST", "AGENT_SESSION", "ANTIGRAVITY", "AGY_SESSION",
    "AWX_NONINTERACTIVE", "NONINTERACTIVE",
)

TERMINAL_OPERATION_STATES = {
    "", "complete", "completed", "done", "released", "failed", "aborted", "cancelled", "canceled",
}
TERMINAL_TRANSACTION_PHASES = {"", "complete", "completed", "rolled-back", "committed", "none", "idle"}
LIFECYCLE_ACTIONS = {"start", "stop", "restart", "reflect", "manual-stop", "clear-manual-stop", "deploy"}
BUILD_WORDS = ("build", "compile", "gradle", "package", "test", "verify")

_SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|token|secret|password|passwd|client[_-]?secret)"
    r"(\s*[:=]\s*)[^\s,;]+"
)
_SECRET_TOKEN = re.compile(
    r"(?i)\b((?:sk|xai|gsk|pcsk)[-_][A-Za-z0-9][A-Za-z0-9_-]{6,}|AIza[0-9A-Za-z_-]{20,}|"
    r"(?:xox[baprs]-|ghp_|github_pat_)[A-Za-z0-9_-]{8,}|"
    r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,})\b"
)
_BEARER = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+")
_ID_CLEAN = re.compile(r"[^a-z0-9._:-]+")
_OPERATION_RE = re.compile(r"^[a-z][a-z0-9._-]{0,63}$")
_HEX_64 = re.compile(r"^[a-fA-F0-9]{64}$")
KST = timezone(timedelta(hours=9), name="KST")


class LifecycleLockError(RuntimeError):
    """Base class for lifecycle lock failures with a safe decision code."""

    decision = "LIFECYCLE_LOCK_ERROR"

    def __init__(self, message=None, *, result=None):
        super().__init__(message or self.decision)
        self.result = result or {"decision": self.decision}


class LifecycleLockBusy(TimeoutError):
    """The byte-range lifecycle mutex stayed busy past timeout."""

    def __init__(self, path, operation, timeout_s):
        super().__init__(f"lifecycle lock busy: {path}")
        self.result = {
            "decision": "LOCK_BUSY",
            "operation": operation,
            "path": str(path),
            "timeoutSeconds": timeout_s,
            "blocked": True,
            "acquired": False,
        }


class LifecycleOperationConflict(LifecycleLockError):
    decision = "OPERATION_ACTIVE"


class LifecycleStateCorrupt(LifecycleLockError):
    decision = "STATE_CORRUPT"


def utc_now():
    return datetime.now(timezone.utc)


def iso_now():
    return utc_now().isoformat()


def parse_time(value):
    if value in (None, ""):
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError, OverflowError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def redact_text(text, limit=240):
    if text is None:
        return ""
    value = str(text)
    value = _BEARER.sub("Bearer <redacted>", value)
    value = _SECRET_ASSIGNMENT.sub(r"\1\2<redacted>", value)
    value = _SECRET_TOKEN.sub("<redacted>", value)
    value = value.replace("\x00", "\\x00")
    if len(value) > limit:
        return value[:limit] + "...<truncated>"
    return value


def _safe_label(value, default="unknown"):
    text = redact_text(value, limit=120).strip().lower()
    if "<redacted>" in text:
        return "redacted"
    text = _ID_CLEAN.sub("-", text).strip("-.:")
    return (text or default)[:80]


def _bool(value):
    return value is True or (isinstance(value, str) and value.strip().lower() in {"1", "true", "yes", "on"})


def _kind_for_caller(label):
    if label in USER_CALLERS:
        return "user"
    if label in CI_CALLERS:
        return "ci"
    if label in AGENT_CALLERS:
        return "agent"
    return "unknown"


def _caller_result(label, kind, source, confidence, evidence):
    return {
        "schema": SCHEMA_CALLER,
        "caller": label,
        "kind": kind,
        "classification": kind,
        "isUser": kind == "user",
        "is_user": kind == "user",
        "isAgent": kind == "agent",
        "is_agent": kind == "agent",
        "isCI": kind == "ci",
        "is_ci": kind == "ci",
        "manual": kind == "user",
        "trustedUser": kind == "user",
        "source": source,
        "confidence": confidence,
        "evidence": list(evidence),
    }


def classify_caller(env=None, explicit_caller=None, interactive_hint=None):
    """Classify a caller as user, AI/automation agent, CI, or unknown.

    ``explicit_caller`` is authoritative.  Without it, reviewed caller metadata
    (for example AWX_CALLER) wins over generic CI/agent markers.  Environment
    values are never copied into the result; evidence records variable names.
    A non-interactive hint is fail-closed and is never treated as a user.
    """
    env_map = os.environ if env is None else dict(env or {})
    if explicit_caller not in (None, ""):
        label = _safe_label(explicit_caller)
        return _caller_result(label, _kind_for_caller(label), "explicit", "high", ["explicit-caller"])

    for name in CALLER_ENV_NAMES:
        if env_map.get(name):
            label = _safe_label(env_map.get(name))
            return _caller_result(label, _kind_for_caller(label), "environment", "high", [f"env:{name}"])

    ci_hits = [name for name in CI_ENV_NAMES if env_map.get(name)]
    if ci_hits:
        return _caller_result("ci", "ci", "environment", "high", [f"env:{name}" for name in ci_hits])

    agent_hits = [name for name in AGENT_ENV_NAMES if env_map.get(name)]
    if agent_hits:
        return _caller_result("agent", "agent", "environment", "high", [f"env:{name}" for name in agent_hits])

    if interactive_hint is True:
        return _caller_result("user", "user", "interactive-hint", "medium", ["interactive-hint:true"])
    if interactive_hint is False:
        return _caller_result(
            "agent", "agent", "interactive-hint", "low", ["interactive-hint:false-noninteractive"]
        )
    return _caller_result("unknown", "unknown", "default", "low", ["no-caller-evidence"])


def _coerce_caller_info(caller_info):
    if isinstance(caller_info, dict):
        base = dict(caller_info)
        label = _safe_label(base.get("caller") or base.get("label") or base.get("name") or "unknown")
        kind = str(base.get("kind") or base.get("classification") or "").strip().lower()
        if kind not in {"user", "agent", "ci", "unknown"}:
            kind = _kind_for_caller(label)
        classified = _caller_result(label, kind, base.get("source") or "provided", base.get("confidence") or "medium",
                                    base.get("evidence") or ["provided-caller-info"])
        classified.update({key: value for key, value in base.items() if key not in classified})
        # ``manual`` is also a classification convenience (user-like), but an
        # orchestration layer may explicitly mark an agent stop as manual.
        # Preserve that authority bit instead of collapsing it to False.
        for key in ("manual", "manualRequested", "manual_requested", "manualOverride", "manual_override", "explicitManual"):
            if key in base:
                classified[key] = base[key]
        classified["caller"] = label
        classified["kind"] = classified["classification"] = kind
        classified["isUser"] = classified["is_user"] = kind == "user"
        classified["isAgent"] = classified["is_agent"] = kind == "agent"
        classified["isCI"] = classified["is_ci"] = kind == "ci"
        return classified
    if isinstance(caller_info, str) and caller_info.strip():
        return classify_caller(env={}, explicit_caller=caller_info, interactive_hint=None)
    return classify_caller(env={}, interactive_hint=False)


def _public_caller(caller_info):
    info = _coerce_caller_info(caller_info)
    return {
        "caller": info.get("caller"),
        "kind": info.get("kind"),
        "classification": info.get("classification"),
        "isUser": bool(info.get("isUser")),
        "isAgent": bool(info.get("isAgent")),
        "isCI": bool(info.get("isCI")),
        "source": info.get("source"),
        "confidence": info.get("confidence"),
    }


def _manual_authority(caller_info):
    info = _coerce_caller_info(caller_info)
    explicit_manual = any(
        _bool(info.get(key))
        for key in ("manual", "manualRequested", "manual_requested", "manualOverride", "manual_override", "explicitManual")
    )
    return explicit_manual or info.get("kind") == "user" or info.get("caller") in USER_CALLERS


def _read_json(path, default=None):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return default
    except (OSError, ValueError, UnicodeDecodeError):
        return default
    return value


def _atomic_write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def _positive_int(value):
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number > 0 else None


def _filetime_to_datetime(ticks):
    try:
        # Windows FILETIME: 100 ns intervals since 1601-01-01 UTC.
        return datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=int(ticks) / 10)
    except (TypeError, ValueError, OverflowError):
        return None


def _pid_reused(pid, recorded_ticks=None, recorded_time=None):
    state, ticks = pid_state(pid)
    if state != "alive":
        return state, False
    if recorded_ticks and ticks:
        try:
            return state, int(recorded_ticks) != int(ticks)
        except (TypeError, ValueError):
            return state, False
    started = parse_time(recorded_time)
    actual = _filetime_to_datetime(ticks) if ticks else None
    if started and actual:
        return state, abs((actual - started).total_seconds()) > 5
    return state, False


def _entry_liveness(entry, now=None):
    """Classify one pid/ttl owner row; only proven-dead rows are reclaimable."""
    now = now or utc_now()
    row = entry if isinstance(entry, dict) else {}
    expires = parse_time(row.get("expiresAt") or row.get("expiresAtUtc"))
    pid = _positive_int(row.get("pid", row.get("ownerPid", row.get("ownerProcessId"))))
    if pid is None:
        if expires is not None and expires <= now:
            return {"classification": "reclaimable", "reason": "ttl_expired", "blocking": False, "pid": None}
        return {"classification": "ambiguous", "reason": "owner_unbound", "blocking": True, "pid": None}

    recorded_host = str(row.get("hostHash") or row.get("ownerHostHash") or "").lower()
    if recorded_host and recorded_host != str(machine_host_hash()).lower():
        # A numeric pid is meaningful only on the host that wrote it.  Remote
        # ownership is never reaped by the local pid probe, even after TTL.
        return {"classification": "ambiguous", "reason": "remote_owner_unproven", "blocking": True, "pid": pid}

    state, reused = _pid_reused(
        pid,
        row.get("pidStart") or row.get("pid_start"),
        row.get("ownerProcessStartedAtUtc") or row.get("processStartedAtUtc"),
    )
    if state == "exited" or reused:
        return {"classification": "reclaimable", "reason": "pid_reused" if reused else "dead_pid",
                "blocking": False, "pid": pid}
    if state == "alive":
        return {"classification": "live", "reason": "live_pid", "blocking": True, "pid": pid}
    return {"classification": "ambiguous", "reason": "owner_liveness_unproven", "blocking": True, "pid": pid}


def _normal_operation(operation):
    text = str(operation or "").strip().lower()
    if not _OPERATION_RE.fullmatch(text):
        raise ValueError("operation must be 1-64 chars: lowercase letter then lowercase letters, digits, ., _, -")
    return text


def _launcher_paths(root):
    base = Path(root).resolve()
    launcher = base / LAUNCHER_DIR
    return base, launcher, base / LIFECYCLE_LOCK, base / LIFECYCLE_STATE


def _default_lifecycle_state():
    return {
        "schema": SCHEMA_LIFECYCLE,
        "updatedAtUtc": iso_now(),
        "operations": {},
        "activeOperation": None,
    }


def _load_lifecycle_state(path):
    path = Path(path)
    if not path.is_file():
        return _default_lifecycle_state(), False
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError):
        return _default_lifecycle_state(), True
    if not isinstance(raw, dict):
        return _default_lifecycle_state(), True
    state = _default_lifecycle_state()
    state.update(raw)
    operations = raw.get("operations")
    if not isinstance(operations, dict):
        operations = {}
        active = raw.get("activeOperation")
        if isinstance(active, dict) and active.get("operation"):
            operations[str(active["operation"]).lower()] = active
    state["operations"] = {str(key).lower(): value for key, value in operations.items() if isinstance(value, dict)}
    return state, False


def _operation_terminal(entry):
    return str(entry.get("state") or entry.get("status") or "active").strip().lower() in TERMINAL_OPERATION_STATES


def _sync_active_operation(state):
    operations = state.setdefault("operations", {})
    active = [entry for entry in operations.values() if isinstance(entry, dict) and not _operation_terminal(entry)]
    state["activeOperation"] = dict(active[0]) if active else None
    state["updatedAtUtc"] = iso_now()
    return state


def _reap_lifecycle_state(state, now=None):
    """Remove terminal rows and rows whose owner pid is provably dead/reused."""
    now = now or utc_now()
    operations = state.setdefault("operations", {})
    reaped = []
    retained = {}
    for operation, entry in list(operations.items()):
        if not isinstance(entry, dict):
            reaped.append({"operation": operation, "reason": "invalid-shape"})
            continue
        if _operation_terminal(entry):
            reaped.append({"operation": operation, "reason": "terminal"})
            continue
        liveness = _entry_liveness(entry, now)
        if liveness["classification"] == "reclaimable":
            reaped.append({"operation": operation, "reason": liveness["reason"], "pid": liveness.get("pid")})
            continue
        retained[operation] = entry
    state["operations"] = retained
    _sync_active_operation(state)
    return state, reaped


def _write_lifecycle_state(path, state):
    state["schema"] = SCHEMA_LIFECYCLE
    _sync_active_operation(state)
    _atomic_write_json(path, state)


def _retryable_lock_error(exc):
    return getattr(exc, "errno", None) in {
        errno.EACCES, errno.EAGAIN, errno.EDEADLK, errno.EINVAL, errno.EBUSY,
    } or getattr(exc, "winerror", None) in {32, 33, 36, 140}


def _lock_byte(handle):
    if os.name == "nt":
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_byte(handle):
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


def _acquire_handle(path, timeout_s):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+b")
    try:
        handle.seek(0, os.SEEK_END)
        if handle.tell() < 1:
            handle.write(b"\0")
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        deadline = time.monotonic() + max(0.0, float(timeout_s))
        while True:
            try:
                _lock_byte(handle)
                return handle
            except OSError as exc:
                if not _retryable_lock_error(exc):
                    raise
                if time.monotonic() >= deadline:
                    raise LifecycleLockBusy(path, "lifecycle", timeout_s) from None
                time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
    except Exception:
        handle.close()
        raise


class LifecycleLock:
    """Serialize one lifecycle operation with the first byte of lifecycle.lock.

    The mutex is the byte lock; lifecycle-state.json is the durable ownership
    record.  If a holder crashes, the OS releases the byte lock while the state
    row remains.  The next acquirer reaps that row only when ``pid_state``
    proves the owner exited or the pid was reused; ambiguous ownership remains
    a conflict.  Use ``coalesce_active_operation`` before entering when a
    duplicate operation should be folded into the active one.
    """

    def __init__(self, root, operation="start", caller_info=None, timeout_s=30.0, source_sha=None):
        self.root, self.launcher_dir, self.lock_path, self.state_path = _launcher_paths(root)
        self.operation = _normal_operation(operation)
        self.caller_info = _coerce_caller_info(caller_info)
        self.timeout_s = max(0.0, min(300.0, float(timeout_s)))
        self.source_sha = str(source_sha)[:128] if source_sha else None
        self.lock_id = uuid.uuid4().hex
        self.acquired = False
        self.coalesced = False
        self.result = {
            "decision": "NOT_ACQUIRED",
            "operation": self.operation,
            "acquired": False,
            "coalesced": False,
            "blocked": False,
            "lockId": self.lock_id,
        }
        self._handle = None
        self._entry = None
        self._reaped = []

    def _caller_state(self):
        public = _public_caller(self.caller_info)
        return {
            "caller": public.get("caller"),
            "callerKind": public.get("kind"),
            "callerSource": public.get("source"),
        }

    def acquire(self):
        if self.acquired and self._handle is not None:
            return self
        handle = None
        try:
            handle = _acquire_handle(self.lock_path, self.timeout_s)
        except LifecycleLockBusy as busy:
            busy.result["operation"] = self.operation
            self.result = dict(busy.result)
            raise
        self._handle = handle
        try:
            state, corrupt = _load_lifecycle_state(self.state_path)
            if corrupt:
                raise LifecycleStateCorrupt(result={
                    "decision": "STATE_CORRUPT",
                    "operation": self.operation,
                    "path": str(self.state_path),
                    "blocked": True,
                    "acquired": False,
                })
            state, self._reaped = _reap_lifecycle_state(state)
            active = [entry for entry in state.get("operations", {}).values() if isinstance(entry, dict)]
            if active:
                current = active[0]
                current_operation = str(current.get("operation") or "unknown")
                decision = "OPERATION_ACTIVE" if current_operation == self.operation else "OPERATION_CONFLICT"
                raise LifecycleOperationConflict(result={
                    "decision": decision,
                    "operation": self.operation,
                    "activeOperation": _sanitize(current),
                    "blocked": True,
                    "acquired": False,
                    "staleReapedCount": len(self._reaped),
                })
            now = iso_now()
            _, own_start = pid_state(os.getpid())
            entry = {
                "id": self.lock_id,
                "operation": self.operation,
                "state": "active",
                "pid": os.getpid(),
                "pidStart": own_start,
                "hostHash": machine_host_hash(),
                "acquiredAtUtc": now,
                "heartbeatAtUtc": now,
                "sourceSha": self.source_sha,
                **self._caller_state(),
            }
            state.setdefault("operations", {})[self.operation] = entry
            _write_lifecycle_state(self.state_path, state)
            self._entry = dict(entry)
            self.acquired = True
            self.result = {
                "decision": "ACQUIRED",
                "operation": self.operation,
                "acquired": True,
                "coalesced": False,
                "blocked": False,
                "lockId": self.lock_id,
                "pid": os.getpid(),
                "pidStart": own_start,
                "sourceSha": self.source_sha,
                "statePath": str(self.state_path),
                "staleReapedCount": len(self._reaped),
                "staleReaped": _sanitize(self._reaped),
            }
            return self
        except Exception:
            self._release_handle_only()
            raise

    def _release_handle_only(self):
        handle, self._handle = self._handle, None
        if handle is not None:
            try:
                _unlock_byte(handle)
            finally:
                handle.close()
        self.acquired = False

    def release(self):
        handle = self._handle
        if handle is None:
            self.acquired = False
            return
        write_error = None
        try:
            if self._entry is not None:
                try:
                    state, corrupt = _load_lifecycle_state(self.state_path)
                    if not corrupt:
                        current = state.get("operations", {}).get(self.operation)
                        if isinstance(current, dict) and current.get("id") == self.lock_id:
                            state["operations"].pop(self.operation, None)
                            _write_lifecycle_state(self.state_path, state)
                except Exception as exc:  # unlock is still mandatory
                    write_error = exc
        finally:
            self._release_handle_only()
        if self._entry is not None:
            self.result = {**self.result, "decision": "RELEASED", "acquired": False}
        self._entry = None
        if write_error is not None:
            raise write_error

    def heartbeat(self):
        if not self.acquired or self._handle is None or self._entry is None:
            return False
        state, corrupt = _load_lifecycle_state(self.state_path)
        if corrupt:
            return False
        current = state.get("operations", {}).get(self.operation)
        if not isinstance(current, dict) or current.get("id") != self.lock_id:
            return False
        current["heartbeatAtUtc"] = iso_now()
        self._entry["heartbeatAtUtc"] = current["heartbeatAtUtc"]
        _write_lifecycle_state(self.state_path, state)
        return True

    def as_dict(self):
        return dict(self.result)

    def __enter__(self):
        return self.acquire()

    def __exit__(self, exc_type, exc, traceback):
        self.release()
        return False


def _try_probe_lock(path, timeout_s=0.0):
    try:
        handle = _acquire_handle(path, timeout_s)
    except LifecycleLockBusy:
        return None, True
    return handle, False


def coalesce_active_operation(root, operation):
    """Return whether ``operation`` can be folded into an active lifecycle row.

    Stale rows are removed only while the byte mutex is held.  When the mutex is
    busy the state is still inspected read-only and the busy lock itself is
    treated as conservative evidence of an active lifecycle operation.
    """
    operation = _normal_operation(operation)
    root, _launcher, lock_path, state_path = _launcher_paths(root)
    now = utc_now()
    result = {
        "schema": SCHEMA_COALESCE,
        "operation": operation,
        "active": False,
        "coalesced": False,
        "conflict": False,
        "decision": "IDLE",
        "existingOperation": None,
        "activeOperations": [],
        "staleReapedCount": 0,
        "staleReaped": [],
        "lockBusy": False,
        "statePath": str(state_path),
    }
    handle, busy = _try_probe_lock(lock_path, 0.0)
    result["lockBusy"] = busy
    try:
        state, corrupt = _load_lifecycle_state(state_path)
        if corrupt:
            result.update(decision="STATE_CORRUPT", active=True, conflict=True)
            return result
        state, reaped = _reap_lifecycle_state(state, now)
        result["staleReapedCount"] = len(reaped)
        result["staleReaped"] = _sanitize(reaped)
        if handle is not None and reaped:
            _write_lifecycle_state(state_path, state)
        operations = state.get("operations", {})
        active = [entry for entry in operations.values() if isinstance(entry, dict) and not _operation_terminal(entry)]
        result["activeOperations"] = _sanitize(active)
        existing = next((entry for entry in active if str(entry.get("operation") or "").lower() == operation), None)
        if existing is not None:
            result.update(active=True, coalesced=True, decision="COALESCED", existingOperation=_sanitize(existing))
        elif active:
            result.update(active=True, conflict=True, decision="OPERATION_CONFLICT",
                          existingOperation=_sanitize(active[0]))
        elif busy:
            # The owner may not have published its state row yet.  Never use this
            # race to start a duplicate lifecycle operation.
            result.update(active=True, coalesced=True, decision="LOCK_BUSY")
        else:
            result.update(decision="IDLE")
        return result
    finally:
        if handle is not None:
            try:
                _unlock_byte(handle)
            finally:
                handle.close()


def _sanitize(value, depth=0):
    if depth > 6:
        return "<truncated>"
    if isinstance(value, dict):
        clean = {}
        for key, item in value.items():
            key_text = redact_text(str(key), limit=80) or "key"
            lowered = key_text.lower()
            if any(word in lowered for word in ("secret", "token", "password", "apikey", "api-key")):
                clean[key_text] = "<redacted>"
            else:
                clean[key_text] = _sanitize(item, depth + 1)
        return clean
    if isinstance(value, (list, tuple)):
        return [_sanitize(item, depth + 1) for item in list(value)[:20]]
    if isinstance(value, str):
        return redact_text(value, limit=240)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return redact_text(value, limit=120)


def _manual_path(root):
    return Path(root).resolve() / MANUAL_STOP


def _guard_path(root):
    return Path(root).resolve() / GUARD_STATE


def read_manual_stop(root):
    """Read the launcher manual-stop SSOT; corrupt markers fail closed."""
    path = _manual_path(root)
    if not path.is_file():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        return {
            "schema": SCHEMA_MANUAL_STOP,
            "active": True,
            "corrupt": True,
            "readError": type(exc).__name__,
        }
    return dict(value) if isinstance(value, dict) else {
        "schema": SCHEMA_MANUAL_STOP,
        "active": True,
        "corrupt": True,
        "readError": "invalid-shape",
    }


def _guard_manual_stop_active(root):
    path = _guard_path(root)
    guard = _read_json(path, default=None)
    if not isinstance(guard, dict):
        # A present but unreadable/non-object guard cannot disprove a manual stop.
        return path.is_file()
    row = guard.get("services", {}).get(SERVICE, {})
    return isinstance(row, dict) and (row.get("status") == "HOLD_MANUAL_STOP" or bool(row.get("manualStop")))


def is_manual_stop_active(root):
    marker = read_manual_stop(root)
    return marker.get("active") is True or bool(marker.get("corrupt")) or _guard_manual_stop_active(root)


def _restart_guard_script(root):
    root_script = Path(root).resolve() / "scripts" / "post_boot_restart_guard.py"
    if root_script.is_file():
        return root_script
    sibling = Path(__file__).resolve().parent / "post_boot_restart_guard.py"
    return sibling if sibling.is_file() else None


def _sync_restart_guard(root, active, reason):
    """Best-effort CLI synchronization; callers always keep the atomic SSOT."""
    script = _restart_guard_script(root)
    if script is None:
        return {"attempted": False, "ok": False, "status": "SKIPPED_NO_SCRIPT"}
    action = "manual-stop" if active else "clear-manual-stop"
    command = [
        sys.executable, "-B", str(script),
        "--state", str(_guard_path(root)),
        action, "--service", SERVICE, "--reason", redact_text(reason, limit=240), "--json",
    ]
    try:
        completed = subprocess.run(
            command,
            cwd=str(Path(root).resolve()) if Path(root).exists() else str(script.parent.parent),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as exc:
        # Guard synchronization is explicitly fail-soft: even a mocked or
        # unexpectedly broken runner must never undo the atomic SSOT write.
        return {"attempted": True, "ok": False, "status": "SYNC_FAILED", "error": type(exc).__name__}
    result = {
        "attempted": True,
        "ok": completed.returncode == 0,
        "status": "SYNCED" if completed.returncode == 0 else "SYNC_FAILED",
        "exitCode": completed.returncode,
    }
    if completed.returncode != 0:
        detail = redact_text((completed.stderr or completed.stdout or "").strip(), limit=160)
        if detail:
            result["detail"] = detail
    return result


def set_manual_stop(root, caller_info, reason="manual-stop", pid_stopped=None, release=None):
    """Set the atomic manual-stop SSOT and best-effort sync the restart guard.

    AI/CI callers cannot create a *manual* stop merely by calling this helper;
    an agent must carry an explicit manual flag from the calling interface.
    """
    info = _coerce_caller_info(caller_info)
    if not _manual_authority(info):
        return {
            "schema": SCHEMA_MANUAL_STOP,
            "ok": False,
            "decision": "MANUAL_AUTHORITY_REQUIRED",
            "active": is_manual_stop_active(root),
            "caller": info.get("caller"),
            "callerKind": info.get("kind"),
            "guardSync": {"attempted": False, "ok": False, "status": "NOT_ATTEMPTED"},
        }
    root = Path(root).resolve()
    path = _manual_path(root)
    previous = read_manual_stop(root)
    if previous.get("corrupt"):
        previous = {}
    now = iso_now()
    pid = _positive_int(pid_stopped)
    record = {
        "schema": SCHEMA_MANUAL_STOP,
        "active": True,
        "stoppedAtUtc": now,
        "clearedAtUtc": None,
        "caller": info.get("caller"),
        "callerKind": info.get("kind"),
        "reason": redact_text(reason or "manual-stop", limit=240),
        "pidAtStop": pid if pid is not None else previous.get("pidAtStop"),
        "release": redact_text(release, limit=160) if release else previous.get("release"),
        "updatedAtUtc": now,
        "guardSync": {"attempted": False, "ok": False, "status": "PENDING"},
    }
    _atomic_write_json(path, record)
    sync = _sync_restart_guard(root, True, record["reason"])
    record["guardSync"] = sync
    _atomic_write_json(path, record)
    return {**record, "ok": True, "decision": "MANUAL_STOP_SET"}


def clear_manual_stop(root, caller_info, reason="manual-start"):
    """Clear the manual-stop SSOT; non-user automation cannot clear it."""
    info = _coerce_caller_info(caller_info)
    if not _manual_authority(info):
        return {
            "schema": SCHEMA_MANUAL_STOP,
            "ok": False,
            "decision": "MANUAL_AUTHORITY_REQUIRED",
            "active": is_manual_stop_active(root),
            "caller": info.get("caller"),
            "callerKind": info.get("kind"),
            "guardSync": {"attempted": False, "ok": False, "status": "NOT_ATTEMPTED"},
        }
    root = Path(root).resolve()
    path = _manual_path(root)
    previous = read_manual_stop(root)
    if previous.get("corrupt"):
        previous = {}
    now = iso_now()
    record = {
        "schema": SCHEMA_MANUAL_STOP,
        "active": False,
        "stoppedAtUtc": previous.get("stoppedAtUtc"),
        "clearedAtUtc": now,
        "caller": info.get("caller"),
        "callerKind": info.get("kind"),
        "reason": redact_text(reason or "manual-start", limit=240),
        "pidAtStop": previous.get("pidAtStop"),
        "release": previous.get("release"),
        "updatedAtUtc": now,
        "guardSync": {"attempted": False, "ok": False, "status": "PENDING"},
    }
    _atomic_write_json(path, record)
    sync = _sync_restart_guard(root, False, record["reason"])
    record["guardSync"] = sync
    _atomic_write_json(path, record)
    return {**record, "ok": True, "decision": "MANUAL_STOP_CLEARED"}


def _canonical_path_text(value):
    text = str(value or "").replace("\\", "/").strip().lower().removeprefix("./")
    while "//" in text:
        text = text.replace("//", "/")
    return text


def _server_affecting_paths(paths):
    if not isinstance(paths, list) or not paths:
        return True
    exact = {
        "start-rag.bat", "close-rag.bat", "forcerestart-rag.bat", "gradlew", "gradlew.bat",
        "gradle.properties", "settings.gradle", "scripts/start_rag_stack.ps1",
        "scripts/stop_rag_stack.ps1", "scripts/dev_reload_watch.ps1",
        "scripts/post_boot_recover.py", "scripts/git_ship.py", "scripts/chat_patch_verify_cycle.py",
        "scripts/rag_bat_controller_bridge.py", "scripts/rag_lifecycle_concurrency.py",
        "data/train_rag.jsonl",
    }
    impacting_dirs = (
        "main/java", "main/resources", "gradle", "run/g2-runtime", "configs", "src/test/java",
    )
    harmless_dirs = ("docs", "data/agent-handoff", "uaw", "scripts/tests")
    for raw in paths:
        path = _canonical_path_text(raw)
        if not path or path == "<unknown>":
            return True
        if path in exact or path.startswith("build.gradle") or any(
                path == folder or path.startswith(folder + "/") for folder in impacting_dirs):
            return True
        if path.endswith(".md") or path in {"uaw.txt", "abandon_x.txt"} or any(
                path == folder or path.startswith(folder + "/") for folder in harmless_dirs):
            continue
        if path.startswith("scripts/"):
            continue
        return True
    return False


def _is_build_action(action):
    text = str(action or "").strip().lower()
    return any(text == word or text.startswith(word + "-") or text.startswith(word + "_") or word in text
               for word in BUILD_WORDS)


def _is_lifecycle_action(action):
    text = str(action or "").strip().lower()
    return text in LIFECYCLE_ACTIONS or any(text.startswith(name + "-") for name in LIFECYCLE_ACTIONS)


def _new_conflict_result(root, action, caller_info):
    action_text = str(action or "").strip().lower() or "unknown"
    return {
        "schema": SCHEMA_CONFLICT,
        "checkedAtUtc": iso_now(),
        "root": str(Path(root).resolve()),
        "action": action_text,
        "caller": _public_caller(caller_info),
        "allowed": True,
        "blocked": False,
        "decision": "ALLOWED",
        "blockers": [],
        "conflicts": [],
        "blockingReasons": [],
        "reasons": [],
        "manualStopActive": is_manual_stop_active(root),
    }


def _add_blocker(result, code, kind, detail=None):
    row = {"code": code, "kind": kind, "blocking": True}
    if detail:
        row.update(_sanitize(detail))
    result["blockers"].append(row)
    result["conflicts"].append(row)
    result["blockingReasons"].append(code)
    result["reasons"].append(code)


def _finish_conflict_result(result):
    if result["blockers"]:
        result["allowed"] = False
        result["blocked"] = True
        result["decision"] = result["blockers"][0]["code"]
    return result


def _central_conflicts(root, action, result):
    path = Path(root).resolve() / CENTRAL_STATE
    if not path.is_file():
        return
    raw = _read_json(path, default=None)
    if not isinstance(raw, dict):
        _add_blocker(result, "CENTRAL_STATE_CORRUPT", "central-coord", {"path": str(path)})
        return
    now = utc_now()
    build_action = _is_build_action(action)
    lifecycle_action = _is_lifecycle_action(action) or build_action
    for entry in raw.get("claims") if isinstance(raw.get("claims"), list) else []:
        if not isinstance(entry, dict):
            continue
        liveness = _entry_liveness(entry, now)
        if not liveness["blocking"]:
            continue
        paths = entry.get("paths") if isinstance(entry.get("paths"), list) else []
        relevant = build_action or (lifecycle_action and _server_affecting_paths(paths))
        if relevant:
            _add_blocker(result, "SOURCE_EDIT_CLAIM_ACTIVE", "central-claim", {
                "worker": entry.get("worker") or entry.get("id"),
                "claimId": entry.get("id"),
                "paths": paths[:10],
                "liveness": liveness["classification"],
                "livenessReason": liveness["reason"],
            })
    port_auth = raw.get("portAuth")
    if isinstance(port_auth, dict) and port_auth:
        liveness = _entry_liveness(port_auth, now)
        if liveness["blocking"] and lifecycle_action:
            _add_blocker(result, "PORT_AUTHORITY_ACTIVE", "central-portAuth", {
                "worker": port_auth.get("worker"),
                "liveness": liveness["classification"],
                "livenessReason": liveness["reason"],
            })


def _scope_targets(root, manifest_hash):
    if not manifest_hash or not _HEX_64.fullmatch(str(manifest_hash)):
        return []
    scope = _read_json(Path(root).resolve() / SOURCE_EDIT_SCOPES / (str(manifest_hash).lower() + ".json"), default=None)
    if not isinstance(scope, dict):
        return []
    if isinstance(scope.get("targetPaths"), list):
        return [str(item) for item in scope["targetPaths"][:10]]
    targets = []
    for row in scope.get("targets") if isinstance(scope.get("targets"), list) else []:
        if isinstance(row, dict) and row.get("path"):
            targets.append(str(row["path"]))
    return targets[:10]


def _lease_liveness(root, lease, now):
    if not isinstance(lease, dict):
        return {"active": True, "status": "corrupt", "reason": "lease-invalid", "paths": []}
    terminal = str(lease.get("status") or lease.get("state") or "").strip().lower()
    if terminal in {"released", "complete", "completed", "aborted", "expired-released"}:
        return {"active": False, "status": terminal, "reason": "terminal", "paths": lease.get("targetPaths") or []}
    paths = lease.get("targetPaths") if isinstance(lease.get("targetPaths"), list) else _scope_targets(root, lease.get("targetManifestHash"))
    lease_id = str(lease.get("leaseId") or "")
    expiry_candidates = [parse_time(lease.get("expiresAtUtc") or lease.get("expiresAt"))]
    if lease_id:
        heartbeat = _read_json(Path(root).resolve() / SOURCE_EDIT_HEARTBEATS / (lease_id + ".json"), default=None)
        if isinstance(heartbeat, dict) and str(heartbeat.get("leaseId") or "") == lease_id:
            expiry_candidates.append(parse_time(heartbeat.get("expiresAtUtc") or heartbeat.get("renewedAtUtc")))
    expiry_candidates = [item for item in expiry_candidates if item is not None]
    expires = max(expiry_candidates) if expiry_candidates else None
    pid = _positive_int(lease.get("ownerProcessId"))
    if pid is not None:
        recorded_host = str(lease.get("ownerHostHash") or lease.get("hostHash") or "").lower()
        if recorded_host and recorded_host != str(machine_host_hash()).lower():
            return {"active": True, "status": "active", "reason": "remote_owner_unproven", "paths": paths, "pid": pid,
                    "expiresAtUtc": expires.isoformat() if expires else None}
        state, reused = _pid_reused(pid, recorded_time=lease.get("ownerProcessStartedAtUtc"))
        if state == "exited" or reused:
            return {"active": False, "status": "stale", "reason": "pid_reused" if reused else "dead_pid", "paths": paths, "pid": pid}
        if state == "alive":
            return {"active": True, "status": "active", "reason": "live_owner", "paths": paths, "pid": pid,
                    "expiresAtUtc": expires.isoformat() if expires else None}
        return {"active": True, "status": "active", "reason": "owner_liveness_unproven", "paths": paths, "pid": pid,
                "expiresAtUtc": expires.isoformat() if expires else None}
    # The source-edit lease contract intentionally keeps expired leases with
    # unknown owner evidence blocking overlapping work.  A build overlaps all
    # source targets, so it remains fenced until recovery classifies the owner.
    reason = "owner-evidence-needed" if expires is None or expires <= now else "unexpired-unbound-owner"
    return {"active": True, "status": "active", "reason": reason, "paths": paths,
            "expiresAtUtc": expires.isoformat() if expires else None}


def _source_lease_conflicts(root, action, result):
    if not (_is_build_action(action) or _is_lifecycle_action(action)):
        return
    lock_root = Path(root).resolve() / SOURCE_EDIT_LOCKS
    if not lock_root.is_dir():
        return
    now = utc_now()
    try:
        lock_dirs = sorted(lock_root.glob("*.lock"))
    except OSError:
        _add_blocker(result, "SOURCE_EDIT_LEASE_UNREADABLE", "source-edit-lease", {"path": str(lock_root)})
        return
    for lock_dir in lock_dirs:
        lease_path = lock_dir / "lease.json"
        lease = _read_json(lease_path, default=None)
        if lease is None and lease_path.exists():
            lease = None
        liveness = _lease_liveness(root, lease, now)
        if not liveness["active"]:
            continue
        # Lifecycle operations are path-sensitive; builds overlap every edit.
        relevant = _is_build_action(action) or _server_affecting_paths(liveness.get("paths") or [])
        if relevant:
            _add_blocker(result, "SOURCE_EDIT_LEASE_ACTIVE", "source-edit-lease", {
                "topic": lock_dir.name[:-5] if lock_dir.name.endswith(".lock") else lock_dir.name,
                "leasePath": str(lease_path),
                "targetPaths": (liveness.get("paths") or [])[:10],
                "leaseStatus": liveness.get("status"),
                "livenessReason": liveness.get("reason"),
            })


def _live_test_status(root):
    path = Path(root).resolve() / LIVE_TEST_MARKER
    if not path.is_file():
        return {"active": False, "status": "absent"}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        until = parse_time(data.get("untilKst")) if isinstance(data, dict) else None
        if until is None:
            raise ValueError("untilKst-missing")
        active = utc_now() < until
        return {"active": active, "status": "active" if active else "expired", "untilKst": until.isoformat()}
    except (OSError, ValueError, UnicodeDecodeError):
        try:
            fresh = (time.time() - path.stat().st_mtime) < 24 * 3600
        except OSError:
            fresh = True
        return {"active": fresh, "status": "corrupt"}


def _live_test_conflicts(root, action, result, caller_info):
    status = _live_test_status(root)
    if not status.get("active"):
        return
    if _coerce_caller_info(caller_info).get("kind") == "user":
        return
    if _is_build_action(action) or str(action).lower() in {"start", "stop", "restart", "reflect", "deploy"}:
        _add_blocker(result, "LIVE_TEST_ACTIVE", "live-test", status)


def _lifecycle_conflicts(root, action, result, caller_info=None):
    """Read-only lifecycle-state fence for builds and other lifecycle actions."""
    if str(action).strip().lower() in {"status", "inspect", "scan"}:
        return
    _base, _launcher, lock_path, state_path = _launcher_paths(root)
    state, corrupt = _load_lifecycle_state(state_path)
    if corrupt:
        _add_blocker(result, "LIFECYCLE_STATE_CORRUPT", "lifecycle", {"path": str(state_path)})
        return
    state, _reaped = _reap_lifecycle_state(state)
    info = caller_info if isinstance(caller_info, dict) else {}
    owned_lock_ids = {str(info.get(key)) for key in ("lockId", "lock_id", "lifecycleLockId") if info.get(key)}
    rows = [entry for entry in state.get("operations", {}).values()
            if isinstance(entry, dict) and not _operation_terminal(entry)]
    active = [entry for entry in rows if str(entry.get("id") or "") not in owned_lock_ids]
    self_active = len(active) != len(rows)
    if active:
        current = active[0]
        same = str(current.get("operation") or "").lower() == str(action).lower()
        _add_blocker(result,
                     "LIFECYCLE_OPERATION_ACTIVE" if same else "LIFECYCLE_OPERATION_CONFLICT",
                     "lifecycle", {
                         "activeOperation": current.get("operation"),
                         "pid": current.get("pid"),
                         "callerKind": current.get("callerKind"),
                         "acquiredAtUtc": current.get("acquiredAtUtc"),
                     })
        return
    # A held byte lock without a published row is a narrow publish race.  Probe
    # only when the file already exists; this never creates runtime state.
    if lock_path.is_file() and not self_active:
        handle, busy = _try_probe_lock(lock_path, 0.0)
        if handle is not None:
            try:
                _unlock_byte(handle)
            finally:
                handle.close()
        if busy:
            _add_blocker(result, "LIFECYCLE_LOCK_BUSY", "lifecycle", {"path": str(lock_path)})


def _transaction_conflicts(root, action, result):
    if str(action).strip().lower() in {"status", "inspect", "scan"}:
        return
    path = Path(root).resolve() / G2_TRANSACTION
    if not path.is_file():
        return
    raw = _read_json(path, default=None)
    if not isinstance(raw, dict):
        _add_blocker(result, "RUNTIME_TRANSACTION_UNREADABLE", "g2-transaction", {"path": str(path)})
        return
    phase = str(raw.get("phase") or "").strip().lower()
    if phase in TERMINAL_TRANSACTION_PHASES:
        return
    _add_blocker(result, "RUNTIME_TRANSACTION_ACTIVE", "g2-transaction", {
        "phase": raw.get("phase"),
        "time": raw.get("time"),
        "startupOnly": raw.get("startupOnly") is True,
    })


def _manual_stop_conflicts(root, action, result, caller_info):
    if not result["manualStopActive"]:
        return
    info = _coerce_caller_info(caller_info)
    if info.get("kind") == "user" or _manual_authority(info):
        return
    text = str(action or "").strip().lower()
    if text in {"start", "restart", "reflect", "clear-manual-stop", "deploy"}:
        _add_blocker(result, "MANUAL_STOP_ACTIVE", "manual-stop", {
            "service": SERVICE,
            "marker": _sanitize({key: read_manual_stop(root).get(key) for key in ("stoppedAtUtc", "caller", "callerKind")}),
        })


def check_agent_conflicts(root, action, caller_info):
    """Evaluate agent/build conflicts without mutating coordination state.

    Builds are fenced by every active or owner-ambiguous source-edit claim and
    lease.  Lifecycle operations additionally honor port authority, live-test
    windows, runtime transactions, and the user-owned manual-stop SSOT.  A user
    caller may clear manual-stop, but source-edit ownership conflicts still
    apply to every caller because they protect bytes rather than preference.
    """
    result = _new_conflict_result(root, action, caller_info)
    root = Path(root).resolve()
    action_text = result["action"]
    _manual_stop_conflicts(root, action_text, result, caller_info)
    _lifecycle_conflicts(root, action_text, result, caller_info)
    _central_conflicts(root, action_text, result)
    _source_lease_conflicts(root, action_text, result)
    _live_test_conflicts(root, action_text, result, caller_info)
    _transaction_conflicts(root, action_text, result)
    return _finish_conflict_result(result)


__all__ = [
    "LifecycleLock",
    "LifecycleLockBusy",
    "LifecycleLockError",
    "LifecycleOperationConflict",
    "LifecycleStateCorrupt",
    "check_agent_conflicts",
    "classify_caller",
    "clear_manual_stop",
    "coalesce_active_operation",
    "is_manual_stop_active",
    "read_manual_stop",
    "set_manual_stop",
]
