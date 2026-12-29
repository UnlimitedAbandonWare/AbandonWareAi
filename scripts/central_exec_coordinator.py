#!/usr/bin/env python3
"""Central execution-authority coordinator for concurrent Devin/Codex workers.

Serializes shared resources under var/central-coord/ (override: --store):
disjoint source-edit claims (agent_scope_lease canon/overlap rules), one
serialized port-restart authority (``worker`` can never acquire it -- files
an ``enqueue-verify`` ticket; ``coordinator`` only), and the verify queue.
state.json changes only under byte-range lock state.lock (msvcrt/flock);
entries carry owner pid/start/host evidence so ``reap-stale`` (also lazy
before each mutation) reclaims proven-dead/reused-pid entries. TTL is only the
fallback for entries without process ownership evidence; expiry alone never
strips a bound writer whose owner state is live or merely unverifiable.

exit codes: 0 ok | 3 role/lock/not-holder | 6 io/args | 7 conflict
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import time
import threading
from contextlib import contextmanager
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from importlib import import_module
from pathlib import Path

SCHEMA = "awx.central-exec-coordinator.v1"
SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_STORE = SCRIPT_DIR.parent / "var" / "central-coord"
DEFAULT_FLEET_DIR = SCRIPT_DIR.parent / "data" / "agent-handoff" / "devin-fleet"
ACTIVE_RUN_STATES = frozenset({"PENDING", "QUEUED", "RUNNING", "DISPATCHING"})
TERMINAL_RUN_STATES = frozenset({
    "DONE", "FAILED", "CANCELLED", "STOPPED", "BLOCKED", "EXITED", "REJECTED", "COMPLETED",
})
DEFAULT_TTL_SEC = 900
LOCK_TIMEOUT_SEC = 8
ROLES = ("worker", "coordinator")
_COMMON = ("claim-edit", "bind-edit-run", "release-edit", "enqueue-verify",
           "check-role", "reap-stale", "scan-blockers", "status")
ROLE_ACTIONS = {
    "worker": frozenset(_COMMON),
    "coordinator": frozenset(
        _COMMON + ("acquire-port-auth", "release-port-auth",
                   "resolve-verify", "reconcile-verify")),
}
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")
_BAD_CHARS = re.compile(r'[:<>"|?*\x00-\x1f]')
_RESERVED_NAME = re.compile(r"(?i)^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\.|$)")


class CoordError(Exception):
    def __init__(self, reason, code=6):
        super().__init__(reason)
        self.code = code


def utc_now():
    return datetime.now(timezone.utc)


def parse_iso(text):
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


def canon(path_text: str) -> str:
    """agent_scope_lease canon(): repo-relative, lowercase, '/'-joined."""
    text = str(path_text or "").strip()
    if not text or os.path.isabs(text) or _BAD_CHARS.search(text):
        raise CoordError("target-path-invalid")
    parts = [p for p in text.replace("\\", "/").split("/") if p != "."]
    if not parts:
        raise CoordError("target-path-invalid")
    for part in parts:
        if not part or part in ("..", ".git") or part[-1] in ". " \
                or _RESERVED_NAME.match(part):
            raise CoordError("target-path-invalid")
    return "/".join(parts).lower()


def overlap(a: str, b: str) -> bool:
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def require_id(value, kind):
    text = str(value or "").strip()
    if not ID_RE.match(text):
        raise CoordError(f"{kind}-id-invalid")
    return text


def pid_state(pid):
    """(state, startTicks): 'alive'|'exited'|'unknown'.

    'unknown' is never proof of death (mirrors Get-AwxLeaseLifetime).
    startTicks = Windows FILETIME create time so pid reuse fails the match.
    """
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
    kernel.OpenProcess.argtypes = [
        ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel.GetProcessTimes.restype = ctypes.c_int
    kernel.GetProcessTimes.argtypes = [ctypes.c_void_p] * 5
    kernel.WaitForSingleObject.restype = ctypes.c_uint32
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.OpenProcess(0x1000 | 0x100000, False, pid)
    if not handle:
        # 87 = ERROR_INVALID_PARAMETER: no such pid -> provably exited
        return ("exited", None) if ctypes.get_last_error() == 87 \
            else ("unknown", None)
    try:
        # Only a nonsignaled process (WAIT_TIMEOUT) has a live identity.
        wait = kernel.WaitForSingleObject(handle, 0)
        if wait == 0:  # WAIT_OBJECT_0
            return "exited", None
        if wait != 0x102:  # WAIT_TIMEOUT
            return "unknown", None
        times = (ctypes.c_uint64 * 4)()
        if not kernel.GetProcessTimes(
                handle, ctypes.byref(times), ctypes.byref(times, 8),
                ctypes.byref(times, 16), ctypes.byref(times, 24)):
            return "alive", None
        return "alive", int(times[0])
    finally:
        kernel.CloseHandle(handle)


def windows_last_boot_time(now):
    """Return a conservative UTC estimate of the local Windows boot time."""
    if os.name != "nt" or now.tzinfo is None:
        return None
    try:
        import ctypes
        ticks = ctypes.windll.kernel32.GetTickCount64
        ticks.restype = ctypes.c_uint64
        return now - timedelta(milliseconds=ticks())
    except (AttributeError, OSError, OverflowError):
        return None


def machine_host_hash():
    """Stable non-secret host identity used before trusting a local pid probe."""
    name = os.environ.get("COMPUTERNAME")
    if not name:
        import platform
        name = platform.node() or ""
    return hashlib.sha256(name.lower().encode("utf-8")).hexdigest()


def _owner_probe(entry):
    """Classify owner-process evidence without treating TTL as ownership.

    ``live`` means same-host pid + recorded start ticks still match. ``dead``
    means the process is provably gone or the pid was reused. Missing, foreign
    or unverifiable evidence keeps a PID-bound owner protected.
    """
    result = {"bound": False, "state": "unbound", "live": False,
              "dead": False, "reused": False}
    try:
        pid = int(entry.get("pid") or 0)
    except (TypeError, ValueError):
        pid = 0
    if pid <= 0:
        return result
    result["bound"] = True
    recorded_host = str(entry.get("hostHash") or entry.get("ownerHostHash") or "").strip().lower()
    if not recorded_host:
        result["state"] = "unknown"
        return result
    if recorded_host != machine_host_hash():
        result["state"] = "remote"
        return result
    state, ticks = pid_state(pid)
    recorded = entry.get("pidStart")
    if state == "exited":
        result.update(state="dead", dead=True)
    else:
        result["state"] = "unknown"
        if state == "alive" and ticks and re.fullmatch(r"[1-9][0-9]{0,19}", str(recorded)):
            if int(recorded) == ticks:
                result.update(state="alive", live=True)
            else:
                result.update(state="reused", dead=True, reused=True)
    return result


def _claim_run_state(entry, run_lookup=None):
    try:
        return (run_lookup or fleet_run_lookup())(entry)
    except (OSError, ValueError, TypeError):
        return None


def _owner_live(entry, now, boot=None, run_lookup=None):
    run_id = entry.get("runId") or entry.get("run_id")
    if run_id and _claim_run_state(entry, run_lookup=run_lookup) not in TERMINAL_RUN_STATES:
        return True
    if not run_id and entry.get("registrationAttemptId"):
        # A submitted registration can still report its run ID after expiry.
        return True
    probe = _owner_probe(entry)
    if probe["dead"]:
        return False
    if not probe["bound"] and boot is not None:
        acquired = parse_iso(entry.get("acquiredAt"))
        if acquired is not None and acquired.tzinfo is not None and acquired < boot - timedelta(seconds=5):
            return False
    expires = parse_iso(entry.get("expiresAt"))
    if expires is None or expires > now:
        return True
    # TTL is only the fallback for entries with no process binding. Once a
    # bound owner is not proven dead/reused, expiry is a stale observation --
    # never proof that the writer stopped -- so the central claim stays fenced.
    return bool(probe["bound"])


class Store:
    """state.json plus the state.lock byte-range mutex."""

    def __init__(self, path):
        self.dir = Path(path)
        self.state_path = self.dir / "state.json"
        self.lock_path = self.dir / "state.lock"
        self.backup_path = self.dir / "state.json.bak"
        self.digest_path = self.dir / "state.json.sha256"
        self._lock_state = threading.local()

    @contextmanager
    def mutex(self, *, blocking=True, read_only=False):
        if read_only:
            try:
                handle = self.lock_path.open("rb")
            except FileNotFoundError:
                # An untouched store has no lock to acquire.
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
                        # expected contention; only the deadline raises
                        if not blocking or time.monotonic() >= deadline:
                            raise CoordError("state-lock-busy", 3)
                        time.sleep(0.02)
            else:
                import fcntl
                flags = fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB
                try:
                    fcntl.flock(handle.fileno(), flags)
                except BlockingIOError:
                    raise CoordError("state-lock-busy", 3) from None
                locked = True
            self._lock_state.writer = not read_only
            yield
        finally:
            if locked:
                self._lock_state.writer = False
                try:
                    handle.seek(0)
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass  # unlock failure is harmless; handle still closes
            handle.close()

    @staticmethod
    def _decode(data, *, recovery=False):
        doc = json.loads(data.decode("utf-8-sig"))
        if isinstance(doc, dict) and doc.get("schemaVersion", SCHEMA) != SCHEMA:
            raise CoordError("state-corrupt:unsupported-schema")
        if (not isinstance(doc, dict) or "claims" not in doc
                or (recovery and (doc.get("schemaVersion") != SCHEMA
                                  or "verifyQueue" not in doc or "portAuth" not in doc))):
            raise ValueError("invalid-state")
        doc.setdefault("verifyQueue", [])
        doc.setdefault("portAuth", None)
        for key in ("claims", "verifyQueue"):
            if not isinstance(doc[key], list) or not all(isinstance(row, dict) for row in doc[key]):
                raise ValueError("invalid-entries")
        if doc["portAuth"] is not None and not isinstance(doc["portAuth"], dict):
            raise ValueError("invalid-authority")
        return doc

    @staticmethod
    def _read(path):
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise CoordError("state-corrupt:unsafe-file")
        return path.read_bytes()

    def _atomic(self, path, data, *, commit=False):
        tmp = self.dir / (path.name + ".tmp." + str(os.getpid()) + "." + os.urandom(8).hex())
        try:
            tmp.write_text(data.decode("utf-8"), encoding="utf-8", newline="")
            with tmp.open("r+b") as handle:
                os.fsync(handle.fileno())
            if commit:
                # Fence an old mirror before committing a new generation. A crash
                # in the middle must not bring a released claim back to life.
                self._atomic(self.digest_path, hashlib.sha256(data).hexdigest().encode("ascii"))
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)

    def load(self):
        try:
            try:
                return self._decode(self._read(self.state_path))
            except FileNotFoundError:
                if not self.digest_path.exists() and not self.backup_path.exists():
                    return {"schemaVersion": SCHEMA, "claims": [], "verifyQueue": [], "portAuth": None}
            except ValueError:
                pass
            data = self._read(self.backup_path)
            if hashlib.sha256(data).hexdigest().encode("ascii") != self._read(self.digest_path):
                raise CoordError("state-corrupt:backup-generation")
            doc = self._decode(data, recovery=True)
            # Status and dry-run callers may inspect the verified copy only.
            if getattr(self._lock_state, "writer", False):
                self._atomic(self.state_path, data)
            return doc
        except (ValueError, OSError) as exc:
            raise CoordError(f"state-corrupt:{exc.__class__.__name__}") from exc

    def seed_backup(self):
        """Initialize a pre-upgrade store without changing the selected state."""
        with self.mutex():
            data = self._read(self.state_path)
            self._decode(data, recovery=True)
            self._atomic(self.digest_path, hashlib.sha256(data).hexdigest().encode("ascii"))
            self._atomic(self.backup_path, data)

    def save(self, doc):
        doc["schemaVersion"] = SCHEMA
        doc["updatedAt"] = utc_now().isoformat()
        data = (json.dumps(doc, ensure_ascii=True, indent=1) + "\n").encode("utf-8")
        self._decode(data, recovery=True)
        # Normal writers have loaded and repaired under the same mutex. A raw
        # save over corrupt bytes must leave the last good backup untouched.
        mirror = True
        try:
            self._decode(self._read(self.state_path))
        except FileNotFoundError:
            pass
        except ValueError:
            mirror = False
        self._atomic(self.state_path, data, commit=True)
        if mirror:
            self._atomic(self.backup_path, data)


def reap_stale(doc, now=None, run_lookup=None, *, retain_claim=None):
    """Drop proven-dead owners; TTL expires only ownership-unbound entries."""
    now = now or utc_now()
    boot = windows_last_boot_time(now)
    auth = doc.get("portAuth")
    entries = [*doc["claims"], *([auth] if isinstance(auth, dict) else [])]
    if run_lookup is None and any(e.get("runId") or e.get("run_id") for e in entries if isinstance(e, dict)):
        try:
            run_lookup = fleet_run_lookup()
        except (OSError, ValueError, TypeError):
            run_lookup = None
    before = len(doc["claims"])
    doc["claims"] = [c for c in doc["claims"]
                     if c is retain_claim or _owner_live(c, now, boot, run_lookup=run_lookup)]
    auth_reaped = bool(auth) and not _owner_live(auth, now, boot, run_lookup=run_lookup)
    if auth_reaped:
        doc["portAuth"] = None
    return {"claimsReaped": before - len(doc["claims"]),
            "portAuthReaped": auth_reaped}


def _entry(worker, pid, ttl_sec, now, task_id=None):
    _, ticks = pid_state(pid) if pid else ("unknown", None)
    entry = {"worker": worker, "pid": pid, "pidStart": ticks,
             "hostHash": machine_host_hash(),
             "acquiredAt": now.isoformat(),
             "expiresAt": (now + timedelta(seconds=ttl_sec)).isoformat()}
    if task_id:
        entry["taskId"] = task_id
    return entry


def _claim_preimages(root, paths):
    from vibe_chat_autorefresh import assert_plain, protected_name, cycle

    images = {}
    for path in paths:
        parts = path.split("/")
        if any(protected_name(part) or part in {".aws", ".codex", ".ssh", "secrets"}
               for part in parts):
            continue
        candidate = root / path
        try:
            for parent in reversed(candidate.parents):
                if parent.is_relative_to(root):
                    assert_plain(parent)
            info = assert_plain(candidate)
            if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                images[path] = cycle.sha256_file(candidate)
        except FileNotFoundError:
            if not candidate.exists():
                images[path] = None  # baseline for newly created source files
        except (OSError, RuntimeError):
            continue
    return images


def _claim_metadata(args):
    metadata = {}
    base = getattr(args, "base_commit", None)
    if base:
        if not re.fullmatch(r"[0-9a-fA-F]{7,64}", base):
            raise CoordError("base-commit-invalid")
        metadata["baseCommit"] = base.lower()
    for key in ("symbols", "domains"):
        items = getattr(args, key, None)
        if items:
            metadata[key] = list(dict.fromkeys(items))
    goal = getattr(args, "goal", None)
    if goal:
        from fleet_exec_trace import redact_text
        metadata["goal"] = redact_text(goal)[:400]
    return metadata


def _vision_store_path(store):
    if store.dir.resolve() == DEFAULT_STORE.resolve():
        return DEFAULT_STORE.with_name("shared-vision")
    return store.dir / "shared-vision"


def shared_vision_decisions(proposals, store_dir=DEFAULT_STORE):
    """Use the arbiter's advisory verdicts with a fresh view of central claims."""
    if not proposals:
        return []
    try:
        if __package__:
            from . import shared_vision_arbiter as arbiter
        else:
            import shared_vision_arbiter as arbiter
        store = Store(store_dir)
        snapshot = arbiter.load_snapshot(_vision_store_path(store))
        now = utc_now()
        snapshot["claims"] = [claim for claim in store.load()["claims"] if _owner_live(claim, now)]
        return [arbiter.decide_action(snapshot, proposal) for proposal in proposals]
    except Exception:
        # Vision is optional. The normal claim path still owns write admission.
        return []


def _notify_vision(store, action, worker, task_id=None):
    try:
        if __package__:
            from . import shared_vision_hub as hub
        else:
            import shared_vision_hub as hub
        vision = hub.Store(_vision_store_path(store))
        with vision.mutex(blocking=False):
            hub.append_jsonl(vision.events_path, hub.event_record(action, worker, task_id))
    except Exception:
        # The central operation has already committed; vision is best effort.
        pass


def cmd_claim_edit(store, args):
    worker = require_id(args.worker, "worker")
    pid = int(args.pid) if args.pid is not None else None
    run_id = str(getattr(args, "run_id", None) or "").strip()[:80] or None
    task_id = str(getattr(args, "task_id", None) or "").strip()[:80] or None
    if task_id:
        task_id = require_id(task_id, "task")
    attempt_id = getattr(args, "registration_attempt_id", None)
    if attempt_id is not None:
        attempt_id = require_id(attempt_id, "registration-attempt")
        if not task_id or run_id:
            raise CoordError("registration-claim-binding-invalid")
    paths = sorted({canon(p) for p in args.path})
    metadata = _claim_metadata(args)
    with store.mutex():
        now = utc_now()
        doc = store.load()
        reaped = reap_stale(doc, now)
        changed = any(reaped.values())
        auth = doc.get("portAuth")
        if auth and auth.get("fenceWriters") and auth["worker"] != worker:
            if changed:
                store.save(doc)
            return {"status": "conflict", "reason": "deployment-in-progress"}, 7
        hits = [{"path": want, "blockedBy": have, "owner": c["worker"]}
                for c in doc["claims"] if c["worker"] != worker
                for have in c["paths"] for want in paths
                if overlap(want, have)]
        if hits:
            if changed:
                store.save(doc)
            return {"status": "conflict", "reason": "source-target-overlap",
                    "conflicts": hits}, 7
        claim = next((c for c in doc["claims"] if c["worker"] == worker), None)
        if claim is None:
            claim = {"id": f"ce-{worker}", "worker": worker, "paths": [],
                     "generation": 0}
            doc["claims"].append(claim)
        else:
            if attempt_id or claim.get("registrationAttemptId"):
                if changed:
                    store.save(doc)
                return {"status": "conflict", "reason": "registration-claim-already-held"}, 7
            prev_run = claim.get("runId")
            if run_id and prev_run and prev_run != run_id and claim.get("pid"):
                if changed:
                    store.save(doc)
                return {"status": "conflict", "reason": "run-id-active-conflict",
                        "ownerRunId": prev_run,
                        "generation": int(claim.get("generation") or 1)}, 7
            prev_task = claim.get("taskId")
            if task_id and prev_task and prev_task != task_id and claim.get("pid"):
                if changed:
                    store.save(doc)
                return {"status": "conflict", "reason": "task-id-active-conflict",
                        "ownerTaskId": prev_task,
                        "generation": int(claim.get("generation") or 1)}, 7
        preimages = claim.setdefault("preimages", {})
        for path, sha in _claim_preimages(SCRIPT_DIR.parent, paths).items():
            preimages.setdefault(path, sha)
        prev_gen = int(claim.get("generation") or 0)
        refreshed = _entry(worker, pid, args.ttl_sec, now, task_id)
        if pid is None and claim.get("pid"):
            # Extending a scope without a PID must keep its existing process binding.
            for key in ("pid", "pidStart", "hostHash"):
                del refreshed[key]
        claim.update(refreshed)
        claim["generation"] = prev_gen + 1
        if run_id:
            claim["runId"] = run_id
        if attempt_id:
            claim["registrationAttemptId"] = attempt_id
        claim.update(metadata)
        claim["paths"] = sorted(set(claim["paths"]) | set(paths))
        store.save(doc)
    _notify_vision(store, "claim-edit", worker, claim.get("taskId"))
    return {"status": "claimed", "claim": claim, "reaped": reaped}, 0


def _bind_denial(claim, args, paths):
    if not claim:
        return "claim-not-found-or-expired"
    generation = getattr(args, "claim_gen", None)
    acquired_at = getattr(args, "claim_acquired_at", None)
    if type(generation) is not int or generation < 1 or not acquired_at or not paths:
        return "claim-binding-evidence-missing"
    if generation != claim.get("generation"):
        return "claim-generation-mismatch"
    if acquired_at != claim.get("acquiredAt"):
        return "claim-acquisition-mismatch"
    if claim.get("id") != f"ce-{args.worker}":
        return "claim-id-mismatch"
    if paths != sorted(claim.get("paths") or []):
        return "claim-paths-mismatch"
    if getattr(args, "task_id", None) != claim.get("taskId"):
        return "claim-task-id-mismatch"
    attempt_id = claim.get("registrationAttemptId")
    if getattr(args, "registration_attempt_id", None) != attempt_id:
        return "claim-registration-attempt-mismatch"
    preimages = getattr(args, "claim_preimages", None)
    if attempt_id or preimages is not None:
        if (not isinstance(preimages, dict) or set(preimages) != set(paths)
                or any(sha is not None and (not isinstance(sha, str)
                       or not re.fullmatch(r"[0-9a-f]{64}", sha)) for sha in preimages.values())):
            return "claim-preimages-unproven"
        if preimages != claim.get("preimages"):
            return "claim-preimages-mismatch"
    return None


def cmd_bind_edit_run(store, args):
    """Attach the exact post-delegation runId to a live edit claim without bumping generation."""
    worker = require_id(args.worker, "worker")
    run_id = _run_id({"runId": getattr(args, "run_id", None)})
    if run_id is None:
        raise CoordError("run-id-invalid")
    paths = sorted({canon(p) for p in args.path}) if args.path else None
    with store.mutex():
        doc = store.load()
        claim = next((c for c in doc["claims"] if c["worker"] == worker), None)
        reason = _bind_denial(claim, args, paths)
        if not reason and claim.get("runId") == run_id:
            # Verification of an existing binding can follow remote completion.
            return {"status": "bound", "claim": claim}, 0
        reaped = reap_stale(doc)
        if claim is not None and claim not in doc["claims"]:
            reason = "claim-not-found-or-expired"
        if reason:
            if any(reaped.values()):
                store.save(doc)
            return {"status": "denied", "reason": reason, "worker": worker}, 3
        prev_run = claim.get("runId") or claim.get("run_id")
        if prev_run and prev_run != run_id:
            if any(reaped.values()):
                store.save(doc)
            return {"status": "conflict", "reason": "claim-run-id-already-bound",
                    "worker": worker, "ownerRunId": prev_run}, 7
        changed = claim.get("runId") != run_id
        if changed:
            claim["runId"] = run_id
        if changed or any(reaped.values()):
            store.save(doc)
    if changed:
        _notify_vision(store, "bind-edit-run", worker, claim.get("taskId"))
    return {"status": "bound", "claim": claim}, 0


def bind_delegated_edit_run(store_path, worker_name, allowed_paths, claim_obj, run_id):
    """In-process post-delegation runId binder returning updated claim dict on success or None."""
    res = bind_delegated_edit_run_outcome(store_path, worker_name, allowed_paths, claim_obj, run_id)
    return res.get("claim") if res.get("ok") and res.get("status") == "bound" else None


def bind_delegated_edit_run_outcome(store_path, worker_name, allowed_paths, claim_obj, run_id,
                                   *, registration_attempt_id=None):
    """Structured post-delegation runId binder distinguishing bare unit-test stubs from missing coordinator state."""
    if not run_id:
        return {"ok": True, "status": "skipped", "claim": claim_obj}
    if not isinstance(claim_obj, dict):
        return {"ok": False, "status": "denied", "reason": "claim-object-missing"}
    if not store_path:
        return {"ok": False, "status": "denied", "reason": "claim-store-missing"}
    sdir = Path(str(store_path))
    if not (sdir / "state.json").is_file():
        if registration_attempt_id is None and set(claim_obj.keys()) <= {"paths"}:
            return {"ok": True, "status": "skipped_mock_claim", "claim": claim_obj}
        return {"ok": False, "status": "denied", "reason": "claim-store-missing"}
    try:
        paths = sorted({canon(p) for p in allowed_paths or []})
        if (claim_obj.get("worker") != worker_name or claim_obj.get("id") != f"ce-{worker_name}"
                or sorted({canon(p) for p in claim_obj.get("paths") or []}) != paths
                or claim_obj.get("registrationAttemptId") != registration_attempt_id
                or claim_obj.get("runId") not in (None, run_id)
                or not isinstance(claim_obj.get("preimages"), dict)):
            return {"ok": False, "status": "denied", "reason": "original-claim-binding-unproven"}
        from types import SimpleNamespace as _NS
        bind_args = _NS(
            worker=worker_name,
            run_id=run_id,
            claim_gen=claim_obj.get("generation"),
            claim_acquired_at=claim_obj.get("acquiredAt"),
            task_id=claim_obj.get("taskId"),
            registration_attempt_id=registration_attempt_id,
            claim_preimages=claim_obj["preimages"],
            path=paths,
        )
        body, code = cmd_bind_edit_run(Store(sdir), bind_args)
        if code == 0 and isinstance(body, dict) and body.get("status") == "bound":
            bound = body.get("claim")
            if (isinstance(bound, dict) and bound.get("worker") == worker_name
                    and bound.get("runId") == run_id and _bind_denial(bound, bind_args, paths) is None):
                return {"ok": True, "status": "bound", "claim": bound}
        reason = body.get("reason") if isinstance(body, dict) else "bind-error"
        return {"ok": False, "status": "denied", "reason": str(reason or "bind-denied"), "code": code}
    except Exception as exc:
        return {"ok": False, "status": "error", "reason": str(exc)}


def apply_delegated_run_bind(result_row, store_path, worker_name, allowed_paths, claim_obj,
                             *, registration_attempt_id=None):
    """Bind run_id onto a live coordinator edit claim or convert row into an explicit RECONCILE_HOLD."""
    out = bind_delegated_edit_run_outcome(
        store_path, worker_name, allowed_paths, claim_obj, result_row.get("run_id"),
        registration_attempt_id=registration_attempt_id)
    if out.get("ok"):
        if out.get("status") == "bound" and isinstance(out.get("claim"), dict):
            result_row["claim"] = out["claim"]
        return result_row
    result_row.update(
        delegated=False,
        bindHold=True,
        state="RECONCILE_HOLD",
        reason="claim_run_bind_failed:%s" % (out.get("reason") or "denied"),
    )
    return result_row


def _release_denial(claim, args, paths):
    if claim is None:
        return "claim-not-found-or-expired"
    expected_gen = getattr(args, "claim_gen", None)
    expected_acquired_at = getattr(args, "claim_acquired_at", None)
    expected_run = getattr(args, "run_id", None) or None
    expected_task = getattr(args, "task_id", None) or None
    expected_attempt = getattr(args, "registration_attempt_id", None)
    run_id = (claim.get("runId") or claim.get("run_id")) or None
    attempt_id = claim.get("registrationAttemptId")
    full_scope = bool(attempt_id or getattr(args, "require_full_scope", False))
    if expected_gen is not None and (type(expected_gen) is not int or expected_gen != claim.get("generation")):
        return "claim-generation-mismatch"
    if (expected_acquired_at is not None or full_scope) and expected_acquired_at != claim.get("acquiredAt"):
        return "claim-acquisition-mismatch"
    if full_scope and not expected_acquired_at:
        return "claim-acquisition-unproven"
    if (expected_task is not None or full_scope) and expected_task != claim.get("taskId"):
        return "claim-task-id-mismatch"
    if expected_attempt != attempt_id:
        return "claim-registration-attempt-mismatch"
    if (full_scope or run_id and paths is not None) and paths != sorted(claim["paths"]):
        return "claim-paths-mismatch"
    if getattr(args, "require_owner_stopped", False) and claim.get("pid") is not None:
        probe = _owner_probe(claim)
        if not probe["dead"]:
            return "claim-owner-stop-unproven"
    release_pid = int(args.pid) if getattr(args, "pid", None) is not None else None
    if release_pid is not None:
        claimed_pid = claim.get("pid")
        if not claimed_pid or int(claimed_pid) != release_pid:
            return "claim-owner-pid-mismatch"
        if _owner_probe(claim)["reused"]:
            return "claim-owner-pid-reused"
    if expected_run != run_id:
        return "claim-run-id-mismatch"
    if (run_id or full_scope) and expected_gen is None:
        return "claim-generation-unproven"
    return None


def cmd_release_edit(store, args):
    worker = require_id(args.worker, "worker")
    paths = sorted({canon(p) for p in args.path}) if args.path else None
    with store.mutex():
        doc = store.load()
        claim = next((c for c in doc["claims"] if c["worker"] == worker), None)
        reason = _release_denial(claim, args, paths)
        # This command needs an attributable release receipt for the selected
        # claim. Lazy reaping may remove other owners independently.
        reaped = reap_stale(doc, retain_claim=claim)
        if reason:
            if any(reaped.values()):
                store.save(doc)
            return {"status": "denied", "worker": worker, "reason": reason}, 3
        released = [p for p in claim["paths"] if paths is None or p in paths]
        if not released:
            if any(reaped.values()):
                store.save(doc)
            return {"status": "denied", "worker": worker, "reason": "claim-paths-no-match"}, 3
        remaining = [p for p in claim["paths"] if p not in released]
        claim["paths"] = remaining
        for path in released:
            claim.get("preimages", {}).pop(path, None)
        if not remaining:
            doc["claims"].remove(claim)
        store.save(doc)
    _notify_vision(store, "release-edit", worker, claim.get("taskId"))
    return {"status": "released", "worker": worker,
            "released": released, "remaining": remaining}, 0


def _completion_binding(claim, args):
    generation = getattr(args, "claim_gen", None)
    acquired_at = getattr(args, "claim_acquired_at", None)
    run_id = _run_id({"runId": getattr(args, "run_id", None)})
    task_id = getattr(args, "task_id", None)
    if not run_id or not acquired_at or type(generation) is not int or generation < 1:
        return None
    if (claim.get("generation") != generation or claim.get("acquiredAt") != acquired_at
            or claim.get("runId") not in (None, run_id) or claim.get("taskId") != task_id):
        return None
    attempt_id = claim.get("registrationAttemptId")
    if getattr(args, "registration_attempt_id", None) != attempt_id:
        return None
    binding = {"claimGeneration": generation, "claimAcquiredAt": acquired_at, "runId": run_id,
               "taskId": task_id}
    if attempt_id:
        try:
            claim_paths = sorted({canon(path) for path in getattr(args, "claim_path", None) or []})
        except CoordError:
            return None
        if (claim.get("id") != f"ce-{claim['worker']}" or not task_id or claim.get("runId") != run_id
                or not claim_paths or claim_paths != sorted(claim["paths"])):
            return None
        binding.update(registrationAttemptId=attempt_id, claimPaths=claim_paths)
    return binding


def has_completed_edit_binding(ticket):
    """Identify a managed completed edit issued with the current claim contract."""
    binding = ticket.get("completion")
    if not isinstance(binding, dict) or "taskId" not in binding:
        return False
    generation = binding.get("claimGeneration")
    acquired_at = binding.get("claimAcquiredAt")
    acquired = parse_iso(acquired_at) if isinstance(acquired_at, str) else None
    task_id = binding["taskId"]
    return (type(generation) is int and generation > 0
            and acquired is not None and acquired.tzinfo is not None
            and _run_id({"runId": binding.get("runId")}) is not None
            and (task_id is None or isinstance(task_id, str) and ID_RE.fullmatch(task_id) is not None))


def _prepare_completed_verify(doc, claim, binding, args, ticket):
    paths = ticket["paths"]
    if not claim or not paths or any(p not in claim["paths"] for p in paths):
        return {"status": "denied", "reason": "completion-scope-unproven"}, 3
    if binding is None:
        return {"status": "denied", "reason": "completion-claim-unproven"}, 3
    try:
        expected = json.loads(getattr(args, "expected_postimages", None) or "{}")
    except (TypeError, ValueError):
        expected = None
    if (not isinstance(expected, dict) or set(expected) != set(paths)
            or any(sha is not None and (not isinstance(sha, str)
                   or not re.fullmatch(r"[0-9a-f]{64}", sha)) for sha in expected.values())):
        return {"status": "denied", "reason": "completion-postimage-unproven"}, 3
    from vibe_chat_autorefresh import scoped_postimages
    images = scoped_postimages(SCRIPT_DIR.parent, paths)
    if images != expected:
        return {"status": "denied", "reason": "completion-postimage-mismatch"}, 3
    before = claim.get("preimages", {})
    if any(path not in before for path in images):
        return {"status": "denied", "reason": "completion-preimage-unproven"}, 3
    changed = {path: sha for path, sha in images.items() if sha != before[path]}
    if not changed:
        return {"status": "ignored", "reason": "no-runtime-paths"}, 0
    ticket.update(paths=sorted(changed), postimages=changed, completion=binding)
    prior = next((t for t in doc["verifyQueue"] if t.get("state") in ("pending", "verified")
                  and t["worker"] == ticket["worker"] and t.get("completion") == binding
                  and t.get("postimages") == changed), None)
    if prior:
        return {"status": "enqueued", "ticket": prior}, 0
    return None


def _prepare_verify_and_release(doc, claim, binding, args, ticket):
    if not binding or not binding.get("registrationAttemptId"):
        return ({"status": "denied", "reason": "completion-release-binding-unproven"}, 3), False
    reason = _release_denial(claim, args, binding["claimPaths"])
    if reason:
        return ({"status": "denied", "reason": reason}, 3), False
    outcome = _prepare_completed_verify(doc, claim, binding, args, ticket)
    if outcome is not None and (outcome[1] != 0 or outcome[0]["status"] != "enqueued"):
        return outcome, False
    enqueued = ticket if outcome is None else outcome[0]["ticket"]
    receipt = {"worker": ticket["worker"], "run_id": binding["runId"],
               "claimGen": binding["claimGeneration"], "acquiredAt": binding["claimAcquiredAt"],
               "taskId": binding["taskId"], "registrationAttemptId": binding["registrationAttemptId"],
               "paths": binding["claimPaths"]}
    if "releaseReceipt" in enqueued and enqueued["releaseReceipt"] != receipt:
        return ({"status": "denied", "reason": "completion-release-receipt-mismatch"}, 3), False
    enqueued["releaseReceipt"] = receipt
    doc["claims"].remove(claim)
    return outcome, True


def cmd_enqueue_verify(store, args):
    worker = require_id(args.worker, "worker")
    release_on_enqueue = getattr(args, "release_on_enqueue", False)
    if release_on_enqueue and not args.completed_edit:
        return {"status": "denied", "reason": "completion-release-requires-completed-edit"}, 3
    paths = sorted({canon(p) for p in args.path}) if args.path else []
    now = utc_now()
    ticket = {"id": f"vq-{int(now.timestamp() * 1000000)}-{os.getpid()}",
              "worker": worker, "pid": os.getpid(), "state": "pending",
              "note": str(args.note or "")[:400], "paths": paths,
              "enqueuedAt": now.isoformat()}
    with store.mutex():
        doc = store.load()
        outcome = None
        released = False
        if args.completed_edit:
            claim = next((c for c in doc["claims"] if c["worker"] == worker), None)
            binding = _completion_binding(claim, args) if claim else None
            if release_on_enqueue:
                outcome, released = _prepare_verify_and_release(doc, claim, binding, args, ticket)
                reaped = reap_stale(doc, now, retain_claim=claim)
            elif binding and binding.get("registrationAttemptId"):
                # An exact completed registration can publish after its TTL.
                # Preserve that claim only for this operation and valid evidence.
                outcome = _prepare_completed_verify(doc, claim, binding, args, ticket)
                retain = claim if outcome is None or outcome[1] == 0 else None
                reaped = reap_stale(doc, now, retain_claim=retain)
            else:
                reaped = reap_stale(doc, now)
                outcome = _prepare_completed_verify(
                    doc, claim if claim in doc["claims"] else None, binding, args, ticket)
            if outcome is None and not released:
                claim["runId"] = binding["runId"]
        else:
            reaped = reap_stale(doc, now)
        if outcome is None:
            doc["verifyQueue"].append(ticket)
        if outcome is None or released or any(reaped.values()):
            store.save(doc)
    if released:
        _notify_vision(store, "release-edit", worker, claim.get("taskId"))
    if outcome is not None:
        return outcome
    return {"status": "enqueued", "ticket": ticket}, 0


def cmd_acquire_port_auth(store, args):
    worker = require_id(args.worker, "worker")
    role = str(args.role or "worker")
    if role != "coordinator":
        return {"status": "denied", "reason": "role-requires-coordinator",
                "role": role, "hint": "worker files enqueue-verify"}, 3
    pid = int(args.pid) if args.pid is not None else None
    with store.mutex():
        now = utc_now()
        doc = store.load()
        reaped = reap_stale(doc, now)
        auth = doc.get("portAuth")
        if auth and auth["worker"] != worker:
            if any(reaped.values()):
                store.save(doc)
            return {"status": "conflict", "reason": "port-auth-held",
                    "holder": auth}, 7
        if auth and auth.get("rolloutTickets"):
            return {"status": "conflict", "reason": "ticket-in-rollout"}, 7
        doc["portAuth"] = _entry(worker, pid, args.ttl_sec, now)
        doc["portAuth"]["role"] = role
        doc["portAuth"]["fenceWriters"] = args.fence_writers
        store.save(doc)
    _notify_vision(store, "acquire-port-auth", worker)
    return {"status": "acquired", "portAuth": doc["portAuth"],
            "reaped": reaped}, 0


def cmd_release_port_auth(store, args):
    worker = require_id(args.worker, "worker")
    with store.mutex():
        doc = store.load()
        reap_stale(doc)
        auth = doc.get("portAuth")
        if auth and auth["worker"] != worker:
            store.save(doc)
            return {"status": "denied", "reason": "not-port-auth-holder",
                    "holder": auth["worker"]}, 3
        doc["portAuth"] = None
        store.save(doc)
    _notify_vision(store, "release-port-auth", worker)
    return {"status": "released", "wasHeld": bool(auth)}, 0


def cmd_check_role(store, args):
    role, action = str(args.role or ""), str(args.action or "")
    if role not in ROLES:
        raise CoordError("role-invalid")
    allowed = action in ROLE_ACTIONS[role]
    body = {"status": "ok" if allowed else "denied", "role": role,
            "action": action, "allowed": allowed}
    if not allowed:
        body["reason"] = "role-requires-coordinator"
        if action in ("acquire-port-auth", "release-port-auth",
                      "resolve-verify", "reconcile-verify"):
            body["hint"] = "worker files enqueue-verify"
    return body, 0 if allowed else 3


def reserve_rollout_tickets(store, worker, tickets):
    """Commit point for cancellation. Reserve only the still-pending images through port release."""
    wanted = {row["id"] for row in tickets}
    with store.mutex():
        doc = store.load()
        reap_stale(doc)
        auth = doc.get("portAuth") or {}
        if (not wanted or auth.get("worker") != worker or auth.get("pid") != os.getpid()
                or not auth.get("fenceWriters") or auth.get("rolloutTickets")):
            return False
        live = [t for t in doc["verifyQueue"] if t["id"] in wanted and t["state"] == "pending"]
        if live != tickets or len(live) != len(wanted):
            return False
        auth["rolloutTickets"] = sorted(wanted)
        store.save(doc)
        return True


def cmd_resolve_verify(store, args):
    role = str(args.role or "worker")
    if role != "coordinator":
        return {"status": "denied", "reason": "role-requires-coordinator",
                "role": role, "hint": "coordinator resolves verifyQueue"}, 3
    verdict = str(args.verdict or "verified")
    ticket_ids = set(args.ticket or ())
    cycle_id = str(args.cycle_id or "")[:80]
    now = utc_now()
    resolved_ids = []
    with store.mutex():
        doc = store.load()
        reap_stale(doc, now)
        if args.worker and (doc.get("portAuth") or {}).get("worker") != args.worker:
            return {"status": "denied", "reason": "not-port-auth-holder"}, 3
        auth = doc.get("portAuth") or {}
        held = set(auth.get("rolloutTickets", ()))
        if held and (not ticket_ids or held & ticket_ids) and not (
                args.worker == auth.get("worker") == cycle_id and verdict == "verified" and ticket_ids == held):
            return {"status": "denied", "reason": "ticket-in-rollout"}, 3
        for t in doc["verifyQueue"]:
            if t.get("state") != "pending":
                continue
            if ticket_ids and t.get("id") not in ticket_ids:
                continue
            t["state"] = verdict
            t["resolvedAt"] = now.isoformat()
            if cycle_id:
                t["cycleId"] = cycle_id
            resolved_ids.append(t.get("id"))
        pending = [t for t in doc["verifyQueue"] if t.get("state") == "pending"]
        history = [t for t in doc["verifyQueue"] if t.get("state") != "pending"]
        doc["verifyQueue"] = history[-50:] + pending
        store.save(doc)
    return {"status": "resolved", "verdict": verdict,
            "resolvedCount": len(resolved_ids), "resolvedIds": resolved_ids,
            "pendingRemaining": len(pending)}, 0


def cmd_reconcile_verify(store, args):
    role = str(args.role or "worker")
    if role != "coordinator":
        return {"status": "denied", "reason": "role-requires-coordinator",
                "role": role, "hint": "coordinator reconciles verifyQueue"}, 3
    old_id = require_id(args.ticket, "ticket")
    rep_id = require_id(args.replacement, "ticket") if args.replacement else ""
    now = utc_now()
    with store.mutex():
        doc = store.load()
        reaped = reap_stale(doc, now)
        if args.worker and (doc.get("portAuth") or {}).get("worker") != args.worker:
            return {"status": "denied", "reason": "not-port-auth-holder"}, 3
        if old_id in (doc.get("portAuth") or {}).get("rolloutTickets", ()):
            return {"status": "denied", "reason": "ticket-in-rollout"}, 3
        old_t = next((t for t in doc["verifyQueue"] if t.get("id") == old_id), None)
        if old_t is None:
            return {"status": "denied", "reason": "ticket-not-found"}, 3
        if old_t.get("state") == "superseded" and (not rep_id or old_t.get("supersededBy") == rep_id):
            pending = [t for t in doc["verifyQueue"] if t.get("state") == "pending"]
            return {"status": "reconciled", "idempotentReplay": True, "ticket": old_id,
                    "supersededBy": old_t.get("supersededBy"), "pendingRemaining": len(pending)}, 0
        if old_t.get("state") != "pending":
            return {"status": "denied", "reason": "ticket-not-pending"}, 3
        old_paths = [canon(p) for p in (old_t.get("paths") or [])]
        old_images = old_t.get("postimages")
        unscoped = not old_paths and not old_images
        if not old_paths and old_images:
            return {"status": "denied", "reason": "advisory-or-unscoped-ticket"}, 3
        norm_images = {}
        if old_paths:
            from vibe_chat_autorefresh import ignored, protected_name
            if any(
                protected_name(part) or ignored(part) or part in {".aws", ".codex", ".ssh", "secrets"}
                for op in old_paths
                for part in op.split("/")
            ):
                return {"status": "denied", "reason": "advisory-or-unscoped-ticket"}, 3
            if not isinstance(old_images, dict) or not old_images:
                return {"status": "denied", "reason": "advisory-or-unscoped-ticket"}, 3
            for raw_k, raw_v in old_images.items():
                try:
                    ck = canon(raw_k)
                except (CoordError, TypeError, ValueError):
                    return {"status": "denied", "reason": "advisory-or-unscoped-ticket"}, 3
                if raw_v is None:
                    norm_v = None
                elif isinstance(raw_v, str) and re.fullmatch(r"[0-9a-fA-F]{64}", raw_v):
                    norm_v = raw_v.lower()
                else:
                    return {"status": "denied", "reason": "advisory-or-unscoped-ticket"}, 3
                if ck in norm_images and norm_images[ck] != norm_v:
                    return {"status": "denied", "reason": "advisory-or-unscoped-ticket"}, 3
                norm_images[ck] = norm_v
            if set(norm_images) != set(old_paths):
                return {"status": "denied", "reason": "advisory-or-unscoped-ticket"}, 3
        if unscoped and rep_id:
            return {"status": "denied", "reason": "advisory-or-unscoped-ticket"}, 3
        if old_paths and any(overlap(op, cp) for op in old_paths for c in doc.get("claims", []) for cp in (c.get("paths") or [])):
            if any(reaped.values()):
                store.save(doc)
            return {"status": "conflict", "reason": "active-claim-overlaps-ticket"}, 7
        pstate, ticks = pid_state(int(old_t.get("pid") or 0))
        enq = parse_iso(old_t.get("enqueuedAt"))
        boot = windows_last_boot_time(now)
        reused = bool(enq and boot and enq < boot - timedelta(seconds=5))
        if not reused and pstate == "alive" and ticks and enq is not None and enq.tzinfo is not None:
            proc_start = datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=ticks / 10)
            reused = proc_start > enq + timedelta(seconds=5)
        if pstate == "alive" and not reused:
            return {"status": "denied", "reason": "ticket-worker-still-alive"}, 3
        if pstate != "exited" and not reused:
            return {"status": "denied", "reason": "ticket-worker-liveness-unknown"}, 3
        if unscoped:
            chosen_rep = "worker-exited-unscoped-stale"
        else:
            live_images = _claim_preimages(SCRIPT_DIR.parent, old_paths)
            if set(live_images) != set(old_paths):
                return {"status": "denied", "reason": "advisory-or-unscoped-ticket"}, 3
            if live_images == norm_images:
                return {"status": "unchanged", "reason": "postimages-still-current", "ticket": old_id}, 0
            chosen_rep = rep_id
            if rep_id:
                rep_t = next((t for t in doc["verifyQueue"] if t.get("id") == rep_id), None)
                if rep_t is None or rep_t.get("id") == old_id or rep_t.get("state") not in ("verified", "pending"):
                    return {"status": "denied", "reason": "replacement-ticket-invalid"}, 3
                rep_paths = {canon(p) for p in (rep_t.get("paths") or [])}
                if not (set(old_paths) <= rep_paths):
                    return {"status": "denied", "reason": "replacement-does-not-cover-paths"}, 3
            else:
                chosen_rep = "live-source-postimage-diverged"
        old_t["state"] = "superseded"
        old_t["supersededBy"] = chosen_rep
        old_t["resolvedAt"] = now.isoformat()
        pending = [t for t in doc["verifyQueue"] if t.get("state") == "pending"]
        history = [t for t in doc["verifyQueue"] if t.get("state") != "pending"]
        doc["verifyQueue"] = history[-50:] + pending
        store.save(doc)
    return {"status": "reconciled", "ticket": old_id, "supersededBy": chosen_rep,
            "pendingRemaining": len(pending)}, 0


def cmd_reap_stale(store, args):
    if hasattr(args, "verify_runs"):
        return inspect_and_reap_stale(store, verify_runs=args.verify_runs,
                                      fleet_dir=args.fleet_dir, dry_run=args.dry_run,
                                      runs_root=getattr(args, "runs_root", None)), 0
    with store.mutex():
        doc = store.load()
        result = reap_stale(doc)
        store.save(doc)
    return {"status": "ok", **result}, 0


def _read_run_manifest(path):
    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def _fleet_run_rows(fleet_dir):
    rows = []
    manifest_paths = []
    seen = set()
    candidates = [
        *fleet_dir.glob("*.fleet-progress.json"),
        *fleet_dir.glob("*/*.fleet-progress.json"),
    ]
    campaigns_dir = fleet_dir.parent / "agy-campaigns"
    if campaigns_dir.is_dir():
        candidates.extend(campaigns_dir.glob("*/waves/*.fleet-progress.json"))
    for path in candidates:
        key = str(path.resolve())
        if key not in seen:
            seen.add(key)
            manifest_paths.append(path)
    for path in manifest_paths:
        doc = _read_run_manifest(path)
        for key in ("jobs", "workers"):
            group = doc.get(key)
            if isinstance(group, dict):
                rows.extend(row for row in group.values() if isinstance(row, dict))
            elif isinstance(group, list):
                rows.extend(row for row in group if isinstance(row, dict))
    return rows


def _run_id(row):
    value = row.get("run_id") or row.get("runId")
    if isinstance(value, str) and ID_RE.fullmatch(value) and ":" not in value:
        return value
    return None


def _parse_receipt_ts(text):
    if not text:
        return None
    raw = str(text).strip()
    dt = parse_iso(raw)
    if dt is not None:
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    if raw.endswith(" KST"):
        dt = parse_iso(raw[:-4].strip())
        if dt is not None:
            return dt.replace(tzinfo=timezone(timedelta(hours=9)))
    return None


def _sol62_fallback_rows(fleet_dir):
    rows = {}
    fb_root = Path(fleet_dir) / "sol62-fallback"
    if not fb_root.is_dir():
        return rows
    for path in sorted(fb_root.glob("*/*/result.json")):
        dir_worker = path.parent.name.strip()
        doc = _read_run_manifest(path)
        raw_worker = doc.get("worker") if isinstance(doc, dict) else None
        if not doc or (raw_worker is not None and (not isinstance(raw_worker, str) or not raw_worker.strip())):
            if dir_worker:
                rows.setdefault(dir_worker, []).append({"state": "UNCONFIRMED", "terminal": False})
            continue
        if raw_worker is not None and dir_worker and raw_worker.strip() != dir_worker:
            rows.setdefault(dir_worker, []).append({"state": "UNCONFIRMED", "terminal": False})
            rows.setdefault(raw_worker.strip(), []).append({"state": "UNCONFIRMED", "terminal": False})
            continue
        worker = str(raw_worker or dir_worker).strip()
        raw_status = doc.get("status")
        if not isinstance(raw_status, str) or not raw_status.strip():
            if worker:
                rows.setdefault(worker, []).append({"state": "UNCONFIRMED", "terminal": False})
            if dir_worker and dir_worker != worker:
                rows.setdefault(dir_worker, []).append({"state": "UNCONFIRMED", "terminal": False})
            continue
        st = raw_status.strip().upper()
        if worker:
            rows.setdefault(worker, []).append({"state": st, "terminal": st in TERMINAL_RUN_STATES})
        if dir_worker and dir_worker != worker:
            rows.setdefault(dir_worker, []).append({"state": "UNCONFIRMED", "terminal": False})
    return rows


def _observed_run_state(row):
    state = str(row.get("state") or row.get("status") or "").upper()
    if state == "NEEDS_CONFIRM":
        if row.get("terminal") is False:
            return state
        if row.get("terminal") is True:
            return "EXITED"
        ended = _parse_receipt_ts(row.get("endedAt") or row.get("completedAt") or row.get("updatedAt"))
        pid_live = False
        if row.get("pid"):
            try:
                pstate, _ = pid_state(int(row["pid"]))
                pid_live = pstate == "alive"
            except (OSError, ValueError, TypeError):
                pid_live = False
        if ended is not None and not pid_live and (utc_now() - ended).total_seconds() > 600:
            return "EXITED"
        return state
    if state in TERMINAL_RUN_STATES and row.get("terminal") is False:
        return None
    return state or None


def fleet_run_lookup(fleet_dir=None, run_state_fn=None, *, runs_root=None):
    """Require a unique link for terminal evidence and honor any active match."""
    directory = Path(fleet_dir) if fleet_dir is not None else DEFAULT_FLEET_DIR
    if runs_root is not None:
        run_roots = [Path(runs_root)]
    else:
        run_roots = [directory.parent / "devin-sub", directory / "devin-sub"]
        if directory.resolve() == DEFAULT_FLEET_DIR.resolve():
            tools_root = Path(os.environ.get("AWX_TOOLS_ROOT", str(Path.home() / "grokbot-tools")))
            run_roots.extend((tools_root / "devin-sub" / "runs", SCRIPT_DIR.parent / "data" / "agent-handoff" / "devin-sub"))

    @lru_cache(maxsize=None)
    def fleet_rows():
        return _fleet_run_rows(directory)

    @lru_cache(maxsize=None)
    def sol_fallback_rows():
        return _sol62_fallback_rows(directory)

    @lru_cache(maxsize=None)
    def observe(run_id):
        if run_state_fn is not None:
            observed = run_state_fn(run_id)
            if isinstance(observed, str):
                observed = {"state": observed}
            return _observed_run_state(observed) if isinstance(observed, dict) else None
        native_receipts = []
        for root in run_roots:
            sub_pair = []
            for name in ("sub-run.json", "sub-run.json.replica"):
                receipt = _read_run_manifest(root / run_id / name)
                if receipt and (receipt.get("run_id") or receipt.get("runId") or receipt.get("id") or run_id) == run_id:
                    sub_pair.append(receipt)
            if sub_pair:
                if all(isinstance(r.get("storageRevision"), int) for r in sub_pair):
                    max_rev = max(r["storageRevision"] for r in sub_pair)
                    native_receipts.extend(r for r in sub_pair if r["storageRevision"] == max_rev)
                else:
                    native_receipts.extend(sub_pair)
            paths = [root / run_id / name for name in ("state.json", "status.json", "run.json", "record.json")]
            for path in (*paths, root / f"{run_id}.json"):
                receipt = _read_run_manifest(path)
                if receipt and (receipt.get("run_id") or receipt.get("runId") or receipt.get("id") or run_id) == run_id:
                    native_receipts.append(receipt)
        if run_id.startswith("sol62-"):
            sol_rows = sol_fallback_rows()
            tail = run_id[len("sol62-"):]
            matched_sol = list(sol_rows.get(tail) or ())
            if not matched_sol and len(run_id) >= 44 and len(tail) >= 38:
                prefix_workers = [w for w in sol_rows if w.startswith(tail)]
                if len(prefix_workers) == 1:
                    matched_sol = list(sol_rows[prefix_workers[0]])
                elif len(prefix_workers) > 1:
                    matched_sol = [{"state": "UNCONFIRMED", "terminal": False}]
            native_receipts.extend(matched_sol)
        # Native run receipts take precedence over stale .fleet-progress.json rows for the same run_id.
        matching = native_receipts or [row for row in fleet_rows() if _run_id(row) == run_id]
        states = {_observed_run_state(row) for row in matching} - {None}
        active = states & ACTIVE_RUN_STATES
        if active:
            return sorted(active)[0]
        if "DELIVERY_UNKNOWN" in states:
            return "DELIVERY_UNKNOWN"
        if any(row.get("terminal") is False for row in matching):
            return None
        return next(iter(states)) if len(states) == 1 else None

    def lookup(claim):
        if claim.get("runId") or claim.get("run_id"):
            run_id = _run_id(claim)
            return observe(run_id) if run_id is not None else None
        worker = claim.get("worker")
        claim_gen = claim.get("generation")
        matching = [
            row for row in fleet_rows()
            if worker and row.get("worker") == worker and row.get("released") is not True
            and (claim_gen is None or row.get("claimGen") is None or int(row.get("claimGen")) == int(claim_gen))
        ]
        candidates = {_run_id(row) for row in matching}
        states = {observe(run_id) for run_id in candidates if run_id is not None}
        # A dispatched or queued worker may have a fleet row before it has a run ID.
        active = ACTIVE_RUN_STATES & (states | {_observed_run_state(row) for row in matching})
        if active:
            return sorted(active)[0]
        if len(candidates) == 1 and len(states) == 1:
            return next(iter(states))
        return None

    return lookup


def inspect_claim_liveness(entry, *, now, pid_alive_fn=None, run_lookup=None):
    """Return one disposition and its reason without modifying the entry."""
    pid = entry.get("pid")
    live = dead = False
    if pid is not None:
        try:
            candidate = int(pid)
            host = str(entry.get("hostHash") or entry.get("ownerHostHash") or "").lower()
            if candidate > 0 and (not host or host == machine_host_hash()):
                if pid_alive_fn is not None:
                    alive = pid_alive_fn(candidate)
                    live, dead = alive is True, alive is False
                else:
                    state, ticks = pid_state(candidate)
                    start = entry.get("pidStart")
                    reused = state == "alive" and ticks and start and int(start) != ticks
                    live = state == "alive" and not reused
                    dead = state == "exited" or bool(reused)
        except (OSError, ValueError, TypeError):
            pass
    if live:
        return "live", "live_pid"
    run_id_str = str(entry.get("runId") or entry.get("run_id") or "")
    run_bound = bool(run_id_str)
    state = _claim_run_state(entry, run_lookup) if run_lookup is not None or run_bound else None
    if state in ACTIVE_RUN_STATES:
        return "live", "active_run"
    if state == "DELIVERY_UNKNOWN":
        return "HOLD_AMBIGUOUS", "remote_delivery_unknown"
    if not run_bound and entry.get("registrationAttemptId"):
        return "HOLD_AMBIGUOUS", "registration_run_unbound"
    if run_bound and state not in TERMINAL_RUN_STATES:
        if dead and run_id_str.startswith("sol62-") and state not in ACTIVE_RUN_STATES and state != "DELIVERY_UNKNOWN":
            return "reclaimable", "dead_pid"
        return "HOLD_AMBIGUOUS", "remote_run_unconfirmed"
    if dead:
        return "reclaimable", "dead_pid"
    if pid is None:
        if state in TERMINAL_RUN_STATES:
            return "reclaimable", "terminal_run"
        expires = parse_iso(entry.get("expiresAt"))
        if expires is not None and expires.tzinfo is not None and expires <= now:
            return "reclaimable", "ttl_expired"
    return "HOLD_AMBIGUOUS", "owner_liveness_unproven"


def _inspection_state(store):
    return store.load()


def inspect_and_reap_stale(store, *, verify_runs=False, fleet_dir=None, dry_run=False,
                           now=None, pid_alive_fn=None, run_state_fn=None, runs_root=None):
    """Inspect claims and port authority; dry runs leave state and mutex untouched."""
    now = now if now is not None else utc_now()
    buckets = {"reclaimable": [], "HOLD_AMBIGUOUS": [], "live": []}
    with nullcontext() if dry_run else store.mutex():
        doc = _inspection_state(store)
        lookup = fleet_run_lookup(fleet_dir, run_state_fn, runs_root=runs_root) if verify_runs else None
        retained = []
        for entry in doc.get("claims", []):
            disposition, reason = inspect_claim_liveness(
                entry, now=now, pid_alive_fn=pid_alive_fn, run_lookup=lookup)
            buckets[disposition].append({**entry, "reason": reason, "classification": disposition})
            if disposition != "reclaimable":
                retained.append(entry)
        auth = doc.get("portAuth")
        auth_reap = bool(auth) and inspect_claim_liveness(
            auth, now=now, pid_alive_fn=pid_alive_fn)[0] == "reclaimable"
        reaped = buckets["reclaimable"]
        if not dry_run and (reaped or auth_reap):
            doc["claims"] = retained
            if auth_reap:
                doc["portAuth"] = None
            store.save(doc)
    held, live = buckets["HOLD_AMBIGUOUS"], buckets["live"]
    return {"status": "ok", "ok": True, "dryRun": dry_run,
            "reapedCount": len(reaped), "heldAmbiguousCount": len(held), "liveCount": len(live),
            "reaped": reaped, "heldAmbiguous": held, "live": live,
            "claimsReaped": len(reaped), "portAuthReaped": auth_reap}


def cmd_release_by_id(store, args):
    claim_id = str(args.id)
    if not claim_id.startswith("ce-") or not ID_RE.fullmatch(claim_id[3:]):
        raise CoordError("claim-id-invalid")
    expected_worker = str(getattr(args, "worker", None) or "").strip()[:80] or None
    expected_gen = getattr(args, "claim_gen", None)
    expected_acquired_at = getattr(args, "claim_acquired_at", None)
    expected_run = str(getattr(args, "run_id", None) or "").strip()[:80] or None
    expected_task = str(getattr(args, "task_id", None) or "").strip()[:80] or None
    with store.mutex():
        doc = store.load()
        claim = next((entry for entry in doc["claims"] if entry.get("id") == claim_id), None)
        if claim is None:
            return {"status": "denied", "reason": "claim-id-not-found", "id": claim_id}, 3
        if claim.get("registrationAttemptId"):
            return {"status": "denied", "reason": "claim-release-requires-scope", "id": claim_id}, 3
        if expected_worker and claim.get("worker") != expected_worker:
            return {"status": "denied", "reason": "claim-worker-mismatch", "id": claim_id,
                    "expectedWorker": expected_worker, "currentWorker": claim.get("worker")}, 3
        if expected_acquired_at is not None and claim.get("acquiredAt") != expected_acquired_at:
            return {"status": "denied", "reason": "claim-acquisition-mismatch", "id": claim_id}, 3
        cur_gen = int(claim.get("generation") or 1)
        if expected_gen is not None and int(expected_gen) != cur_gen:
            return {"status": "denied", "reason": "claim-generation-mismatch", "id": claim_id,
                    "expectedGen": int(expected_gen), "currentGen": cur_gen}, 3
        cur_run = claim.get("runId")
        if expected_run and expected_run != cur_run:
            return {"status": "denied", "reason": "claim-run-id-mismatch", "id": claim_id,
                    "expectedRunId": expected_run, "currentRunId": cur_run}, 3
        cur_task = claim.get("taskId")
        if expected_task and expected_task != cur_task:
            return {"status": "denied", "reason": "claim-task-id-mismatch", "id": claim_id,
                    "expectedTaskId": expected_task, "currentTaskId": cur_task}, 3
        doc["claims"].remove(claim)
        store.save(doc)
    return {"status": "released", "id": claim_id, "worker": claim["worker"],
            "released": claim["paths"]}, 0


def read_status(store, *, read_only=False):
    if read_only:
        # Store.save uses atomic os.replace of complete JSON: read without acquiring the exclusive
        # byte-lock so 5-session monitors never convoy behind or starve claim writers (d13 C6).
        doc = None
        for _ in range(3):
            try:
                doc = store.load()
                break
            except CoordError:
                time.sleep(0.01)
        if doc is None:
            with store.mutex(read_only=True):
                doc = store.load()
        reap_stale(doc)
    else:
        with store.mutex(read_only=False):
            doc = store.load()
            changed = reap_stale(doc)
            if changed["claimsReaped"] or changed["portAuthReaped"]:
                store.save(doc)
    pending = [t for t in doc["verifyQueue"] if t.get("state") == "pending"]
    doc.update(schemaVersion=SCHEMA, store=str(store.dir),
               counts={"claims": len(doc["claims"]),
                       "verifyPending": len(pending),
                       "verifyTotal": len(doc["verifyQueue"]),
                       "portAuthHeld": bool(doc.get("portAuth"))})
    return doc


def cmd_status(store, args):
    doc = read_status(store, read_only=args.read_only)
    if args.compact:
        print(json.dumps(doc, ensure_ascii=True, separators=(",", ":")))
    else:
        print(json.dumps(doc, ensure_ascii=True, indent=1))
    return None


def scan_blockers(store, paths=None):
    """Classify persisted claim scopes without reaping or creating a store."""
    requested = [canon(path) for path in paths or ()]
    module = "rag_edit_impact_classifier"
    try:
        classifier = import_module(f"{__package__}.{module}" if __package__ else module)
    except (ImportError, OSError, SyntaxError):
        classifier = None

    report = {"schemaVersion": SCHEMA, "status": "ok", "blocking": [], "nonBlocking": []}
    for claim in _inspection_state(store).get("claims", []):
        paths = claim.get("paths")
        try:
            scope = [canon(path) for path in paths] if isinstance(paths, list) else []
        except CoordError:
            scope = []
        impact = classifier.classify_scope(scope) if classifier is not None else None

        if not scope:
            bucket, reason = "blocking", "unscoped-or-invalid-claim"
        elif requested and not any(overlap(path, target) for path in scope for target in requested):
            bucket, reason = "nonBlocking", "outside-requested-paths"
        elif classifier is None:
            bucket, reason = "blocking", "impact-classifier-unavailable"
        else:
            bucket = "nonBlocking" if impact == classifier.UNRELATED_NON_BLOCKING else "blocking"
            reason = "scope-impact"
        report[bucket].append({"id": claim.get("id"), "worker": claim.get("worker"),
                               "paths": scope, "impact": impact, "reason": reason})
    return report


def cmd_scan_blockers(store, args):
    print(json.dumps(scan_blockers(store, args.path), ensure_ascii=True,
                     indent=None if args.compact else 1,
                     separators=(",", ":") if args.compact else None))


def build_parser():
    parser = argparse.ArgumentParser(
        prog="central_exec_coordinator.py",
        description=__doc__.splitlines()[0])
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--store", default=str(DEFAULT_STORE),
                        help="coordination store dir (state.json + *.lock)")
    sub = parser.add_subparsers(dest="action", required=True)

    def add(name, func, options=()):
        p = sub.add_parser(name, parents=[shared])
        p.add_argument("--worker", default=None, help="worker/agent id")
        p.add_argument("--path", action="append", default=None,
                       help="repo-relative target path (repeatable)")
        p.add_argument("--pid", type=int, default=None,
                       help="owner PID evidence. New entries without a PID expire by TTL. "
                            "Refreshing an edit claim without a PID preserves its existing binding.")
        for flag, kw in options:
            p.add_argument(flag, **kw)
        p.set_defaults(func=func)
        return p

    add("claim-edit", cmd_claim_edit,
        [("--ttl-sec", {"type": int, "default": DEFAULT_TTL_SEC}),
         ("--run-id", {"default": None}),
         ("--task-id", {"default": None}),
         ("--registration-attempt-id", {}),
         ("--symbols", {"action": "extend", "nargs": "+"}),
         ("--domains", {"action": "extend", "nargs": "+"}),
         ("--base-commit", {}), ("--goal", {})])
    add("bind-edit-run", cmd_bind_edit_run,
        [("--run-id", {"required": True}),
         ("--task-id", {}), ("--registration-attempt-id", {}),
         ("--claim-preimages", {"type": json.loads}),
         ("--claim-gen", {"type": int, "default": None}),
         ("--claim-acquired-at", {"default": None})])
    add("release-edit", cmd_release_edit,
        [("--run-id", {"default": None}),
         ("--registration-attempt-id", {}),
         ("--task-id", {"default": None}),
         ("--claim-gen", {"type": int, "default": None}),
         ("--claim-acquired-at", {"default": None})])
    add("enqueue-verify", cmd_enqueue_verify,
        [("--note", {"default": ""}),
         ("--completed-edit", {"action": "store_true"}),
         ("--release-on-enqueue", {"action": "store_true"}),
         ("--registration-attempt-id", {}),
         ("--claim-path", {"action": "append"}),
         ("--claim-gen", {"type": int, "default": None}),
         ("--claim-acquired-at", {"default": None}),
         ("--run-id", {"default": None}),
         ("--task-id", {"default": None}),
         ("--expected-postimages", {"default": None})])
    add("resolve-verify", cmd_resolve_verify,
        [("--role", {"default": "worker", "choices": list(ROLES)}),
         ("--ticket", {"action": "append"}),
         ("--verdict", {"default": "verified",
                        "choices": ("verified", "failed")}),
         ("--cycle-id", {"default": ""})])
    add("reconcile-verify", cmd_reconcile_verify,
        [("--role", {"default": "worker", "choices": list(ROLES)}),
         ("--ticket", {"required": True}),
         ("--replacement", {"default": ""})])
    add("acquire-port-auth", cmd_acquire_port_auth,
        [("--role", {"default": "worker", "choices": list(ROLES)}),
         ("--ttl-sec", {"type": int, "default": DEFAULT_TTL_SEC}),
         ("--fence-writers", {"action": "store_true"})])
    add("release-port-auth", cmd_release_port_auth)
    add("check-role", cmd_check_role, [(f, {"required": True})
                                     for f in ("--role", "--action")])
    add("reap-stale", cmd_reap_stale)
    reaper = sub.choices["reap-stale"]
    reaper.add_argument("--verify-runs", action="store_true")
    reaper.add_argument("--fleet-dir", type=Path)
    reaper.add_argument("--runs-root", type=Path, help="directory containing per-run receipts")
    reaper.add_argument("--dry-run", action="store_true")
    scan = sub.add_parser("scan-blockers", parents=[shared],
                          help="classify edit claims without changing the store")
    scan.add_argument("--path", action="append", help="limit blockers to overlapping repo-relative scopes")
    scan.add_argument("--compact", action="store_true")
    scan.set_defaults(func=cmd_scan_blockers)
    release = sub.add_parser("release", parents=[shared])
    release.add_argument("--id", required=True)
    release.add_argument("--worker")
    release.add_argument("--claim-gen", type=int)
    release.add_argument("--claim-acquired-at")
    release.add_argument("--run-id")
    release.add_argument("--task-id")
    release.set_defaults(func=cmd_release_by_id)
    add("status", cmd_status, [
        ("--compact", {"action": "store_true"}),
        ("--read-only", {"action": "store_true", "help": "report a snapshot without writing to the store"}),
    ])
    return parser


def _stdio_replace_errors():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def main(argv=None):
    _stdio_replace_errors()
    args = build_parser().parse_args(argv)
    try:
        result = args.func(Store(args.store), args)
        if result is None:
            return 0
        body, code = result
        body.setdefault("schemaVersion", SCHEMA)
        print(json.dumps(body, ensure_ascii=True))
        return code
    except CoordError as error:
        print(json.dumps({"schemaVersion": SCHEMA, "status": "error",
                          "reason": str(error)}, ensure_ascii=True))
        return error.code
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(json.dumps({"schemaVersion": SCHEMA, "status": "error",
                          "reason": f"coord-io-or-args:{error}"},
                         ensure_ascii=True))
        return 6


if __name__ == "__main__":
    sys.exit(main())
