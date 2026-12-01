#!/usr/bin/env python3
"""Central execution-authority coordinator for concurrent Devin/Codex workers.

Serializes shared resources under var/central-coord/ (override: --store):
disjoint source-edit claims (agent_scope_lease canon/overlap rules), one
serialized port-restart authority (``worker`` can never acquire it -- files
an ``enqueue-verify`` ticket; ``coordinator`` only), and the verify queue.
state.json changes only under byte-range lock state.lock (msvcrt/flock);
entries carry an owner pid (+Windows start ticks) so ``reap-stale`` (also
lazy before each mutation) reclaims dead/reused-pid or expired entries.

exit codes: 0 ok | 3 role/lock/not-holder | 6 io/args | 7 conflict
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA = "awx.central-exec-coordinator.v1"
SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_STORE = SCRIPT_DIR.parent / "var" / "central-coord"
DEFAULT_TTL_SEC = 900
LOCK_TIMEOUT_SEC = 8
ROLES = ("worker", "coordinator")
_COMMON = ("claim-edit", "release-edit", "enqueue-verify",
           "check-role", "reap-stale", "status")
ROLE_ACTIONS = {
    "worker": frozenset(_COMMON),
    "coordinator": frozenset(
        _COMMON + ("acquire-port-auth", "release-port-auth",
                   "resolve-verify")),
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


def _owner_live(entry, now, boot=None):
    pid = entry.get("pid")
    if pid:
        state, ticks = pid_state(pid)
        recorded = entry.get("pidStart")
        if state == "exited" or (
                state == "alive" and recorded and ticks
                and int(recorded) != ticks):
            return False  # owner provably dead or the pid was reused
    elif boot is not None:
        acquired = parse_iso(entry.get("acquiredAt"))
        if acquired is not None and acquired.tzinfo is not None and acquired < boot - timedelta(seconds=5):
            return False
    expires = parse_iso(entry.get("expiresAt"))
    return expires is None or expires > now


class Store:
    """state.json plus the state.lock byte-range mutex."""

    def __init__(self, path):
        self.dir = Path(path)
        self.state_path = self.dir / "state.json"
        self.lock_path = self.dir / "state.lock"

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
                    pass  # unlock failure is harmless; handle still closes
            handle.close()

    def load(self):
        if not self.state_path.is_file():
            return {"schemaVersion": SCHEMA, "claims": [],
                    "verifyQueue": [], "portAuth": None}
        try:
            doc = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (ValueError, OSError) as exc:
            raise CoordError(f"state-corrupt:{exc.__class__.__name__}")
        for key, default in (("claims", []), ("verifyQueue", []),
                             ("portAuth", None)):
            doc.setdefault(key, default)
        return doc

    def save(self, doc):
        doc["schemaVersion"] = SCHEMA
        doc["updatedAt"] = utc_now().isoformat()
        tmp = self.dir / (f"state.json.tmp.{os.getpid()}")
        tmp.write_text(json.dumps(doc, ensure_ascii=True, indent=1) + "\n",
                       encoding="utf-8")
        os.replace(tmp, self.state_path)


def reap_stale(doc, now=None):
    """Drop expired claims, proven-dead owners and PID-less preboot claims."""
    now = now or utc_now()
    boot = windows_last_boot_time(now)
    before = len(doc["claims"])
    doc["claims"] = [c for c in doc["claims"] if _owner_live(c, now, boot)]
    auth = doc.get("portAuth")
    auth_reaped = bool(auth) and not _owner_live(auth, now, boot)
    if auth_reaped:
        doc["portAuth"] = None
    return {"claimsReaped": before - len(doc["claims"]),
            "portAuthReaped": auth_reaped}


def _entry(worker, pid, ttl_sec, now):
    _, ticks = pid_state(pid) if pid else ("unknown", None)
    return {"worker": worker, "pid": pid, "pidStart": ticks,
            "acquiredAt": now.isoformat(),
            "expiresAt": (now + timedelta(seconds=ttl_sec)).isoformat()}


def cmd_claim_edit(store, args):
    worker = require_id(args.worker, "worker")
    pid = int(args.pid) if args.pid is not None else None
    run_id = str(getattr(args, "run_id", None) or "").strip()[:80] or None
    paths = sorted({canon(p) for p in args.path})
    now = utc_now()
    with store.mutex():
        doc = store.load()
        reaped = reap_stale(doc, now)
        auth = doc.get("portAuth")
        if auth and auth.get("fenceWriters") and auth["worker"] != worker:
            store.save(doc)
            return {"status": "conflict", "reason": "deployment-in-progress"}, 7
        hits = [{"path": want, "blockedBy": have, "owner": c["worker"]}
                for c in doc["claims"] if c["worker"] != worker
                for have in c["paths"] for want in paths
                if overlap(want, have)]
        if hits:
            store.save(doc)
            return {"status": "conflict", "reason": "source-target-overlap",
                    "conflicts": hits}, 7
        claim = next((c for c in doc["claims"] if c["worker"] == worker), None)
        if claim is None:
            claim = {"id": f"ce-{worker}", "worker": worker, "paths": [],
                     "generation": 0}
            doc["claims"].append(claim)
        else:
            prev_run = claim.get("runId")
            if (run_id and prev_run and prev_run != run_id
                    and claim.get("pid") and _owner_live(claim, now)):
                store.save(doc)
                return {"status": "conflict", "reason": "run-id-active-conflict",
                        "ownerRunId": prev_run,
                        "generation": int(claim.get("generation") or 1)}, 7
        from vibe_chat_autorefresh import scoped_postimages
        preimages = claim.setdefault("preimages", {})
        for path, sha in scoped_postimages(SCRIPT_DIR.parent, paths).items():
            preimages.setdefault(path, sha)
        prev_gen = int(claim.get("generation") or 0)
        claim.update(_entry(worker, pid, args.ttl_sec, now))
        claim["generation"] = prev_gen + 1
        if run_id:
            claim["runId"] = run_id
        claim["paths"] = sorted(set(claim["paths"]) | set(paths))
        store.save(doc)
        return {"status": "claimed", "claim": claim, "reaped": reaped}, 0


def cmd_release_edit(store, args):
    worker = require_id(args.worker, "worker")
    expected_gen = getattr(args, "claim_gen", None)
    expected_run = str(getattr(args, "run_id", None) or "").strip()[:80] or None
    paths = sorted({canon(p) for p in args.path}) if args.path else None
    with store.mutex():
        doc = store.load()
        reap_stale(doc)
        claim = next((c for c in doc["claims"] if c["worker"] == worker), None)
        if claim is not None:
            cur_gen = int(claim.get("generation") or 1)
            cur_run = claim.get("runId")
            if expected_gen is not None and int(expected_gen) != cur_gen:
                store.save(doc)
                return {"status": "denied", "reason": "claim-generation-mismatch",
                        "worker": worker, "expectedGen": int(expected_gen),
                        "currentGen": cur_gen}, 3
            if expected_run and cur_run and expected_run != cur_run:
                store.save(doc)
                return {"status": "denied", "reason": "claim-run-id-mismatch",
                        "worker": worker, "expectedRunId": expected_run,
                        "currentRunId": cur_run}, 3
        released = []
        if claim is not None:
            released = claim["paths"] if paths is None else \
                [p for p in claim["paths"] if p in paths]
            claim["paths"] = [p for p in claim["paths"]
                              if paths and p not in paths]
            if not claim["paths"]:
                doc["claims"].remove(claim)
        store.save(doc)
        return {"status": "released", "worker": worker,
                "released": released}, 0


def cmd_enqueue_verify(store, args):
    worker = require_id(args.worker, "worker")
    paths = sorted({canon(p) for p in args.path}) if args.path else []
    now = utc_now()
    ticket = {"id": f"vq-{int(now.timestamp() * 1000000)}-{os.getpid()}",
              "worker": worker, "pid": os.getpid(), "state": "pending",
              "note": str(args.note or "")[:400], "paths": paths,
              "enqueuedAt": now.isoformat()}
    with store.mutex():
        doc = store.load()
        reap_stale(doc, now)
        if args.completed_edit:
            # Only the existing claimant can publish a completed edit. Plain
            # tickets remain advisory and carry no authority over source bytes.
            claim = next((c for c in doc["claims"] if c["worker"] == worker), None)
            if not claim or not paths or any(p not in claim["paths"] for p in paths):
                return {"status": "denied", "reason": "completion-scope-unproven"}, 3
            from vibe_chat_autorefresh import scoped_postimages
            images = scoped_postimages(SCRIPT_DIR.parent, paths)
            before = claim.get("preimages", {})
            if any(path not in before for path in images):
                return {"status": "denied", "reason": "completion-preimage-unproven"}, 3
            images = {path: sha for path, sha in images.items() if sha != before[path]}
            if not images:
                return {"status": "ignored", "reason": "no-runtime-paths"}, 0
            ticket["postimages"] = images
            prior = next((t for t in doc["verifyQueue"] if t.get("state") == "pending" and t["worker"] == worker
                          and t.get("postimages") == images), None)
            if prior:
                return {"status": "enqueued", "ticket": prior}, 0
        doc["verifyQueue"].append(ticket)
        store.save(doc)
    return {"status": "enqueued", "ticket": ticket}, 0


def cmd_acquire_port_auth(store, args):
    worker = require_id(args.worker, "worker")
    role = str(args.role or "worker")
    if role != "coordinator":
        return {"status": "denied", "reason": "role-requires-coordinator",
                "role": role, "hint": "worker files enqueue-verify"}, 3
    pid = int(args.pid) if args.pid is not None else None
    now = utc_now()
    with store.mutex():
        doc = store.load()
        reaped = reap_stale(doc, now)
        auth = doc.get("portAuth")
        if auth and auth["worker"] != worker:
            store.save(doc)
            return {"status": "conflict", "reason": "port-auth-held",
                    "holder": auth}, 7
        doc["portAuth"] = _entry(worker, pid, args.ttl_sec, now)
        doc["portAuth"]["role"] = role
        doc["portAuth"]["fenceWriters"] = args.fence_writers
        store.save(doc)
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
                      "resolve-verify"):
            body["hint"] = "worker files enqueue-verify"
    return body, 0 if allowed else 3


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


def cmd_reap_stale(store, args):
    with store.mutex():
        doc = store.load()
        result = reap_stale(doc)
        store.save(doc)
    return {"status": "ok", **result}, 0


def read_status(store, *, read_only=False):
    with store.mutex(read_only=read_only):
        doc = store.load()
        changed = reap_stale(doc)
        if not read_only and (changed["claimsReaped"] or changed["portAuthReaped"]):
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
                       help="owner pid for stale reaping "
                            "(omit = entry lives by TTL only)")
        for flag, kw in options:
            p.add_argument(flag, **kw)
        p.set_defaults(func=func)
        return p

    add("claim-edit", cmd_claim_edit,
        [("--ttl-sec", {"type": int, "default": DEFAULT_TTL_SEC}),
         ("--run-id", {"default": None})])
    add("release-edit", cmd_release_edit,
        [("--run-id", {"default": None}),
         ("--claim-gen", {"type": int, "default": None})])
    add("enqueue-verify", cmd_enqueue_verify,
        [("--note", {"default": ""}),
         ("--completed-edit", {"action": "store_true"})])
    add("resolve-verify", cmd_resolve_verify,
        [("--role", {"default": "worker", "choices": list(ROLES)}),
         ("--ticket", {"action": "append"}),
         ("--verdict", {"default": "verified",
                        "choices": ("verified", "failed")}),
         ("--cycle-id", {"default": ""})])
    add("acquire-port-auth", cmd_acquire_port_auth,
        [("--role", {"default": "worker", "choices": list(ROLES)}),
         ("--ttl-sec", {"type": int, "default": DEFAULT_TTL_SEC}),
         ("--fence-writers", {"action": "store_true"})])
    add("release-port-auth", cmd_release_port_auth)
    add("check-role", cmd_check_role, [(f, {"required": True})
                                     for f in ("--role", "--action")])
    add("reap-stale", cmd_reap_stale)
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
