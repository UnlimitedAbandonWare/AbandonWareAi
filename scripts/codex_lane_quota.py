#!/usr/bin/env python3
"""Shared-resource quota tokens for one parallel-lane plan.

Contract DEMO1-DEVIN-CODEX-PARALLEL-LANES-20261002 (DV8). Mutex + counted
quotas so parallel Codex chats share the heavy resources without colliding:
server-restart (mutex), chat-smoke (plan total counter, default cap 2),
gradle (concurrent cap 2, buildHostId unique), ollama-gpu-load (mutex),
project-status-append (INTEGRATOR lane only). Tokens carry TTL + heartbeat +
owner pid; dead owners show as `stale` in status, are auto-reclaimed on the
next acquire, and can still be reclaimed explicitly. Advisory only: it
composes agent_port_lease / coop_verify style records, never a new lock on
files.

Store (per plan): data/agent-handoff/parallel-lanes/<planId>/quota.json
                  .quota.lock  xb-create mutex, dead-pid reclaim

  python -B scripts/codex_lane_quota.py acquire --plan p --lane A --resource server-restart --owner t1
  python -B scripts/codex_lane_quota.py consume --plan p --lane INT --resource chat-smoke --request-id r1
  python -B scripts/codex_lane_quota.py status --plan p

Exit 0 ok · 2 usage · 7 quota exhausted/conflict · 6 store error.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import socket
import sys
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_parallel_lib as lib
import codex_work_checkpoint as ck

SCHEMA = "awx.lane-quota.v1"
MUTEX_RESOURCES = {"server-restart", "ollama-gpu-load"}
COUNTED_RESOURCES = {"chat-smoke"}
CONCURRENT_RESOURCES = {"gradle"}
ROLE_RESOURCES = {"project-status-append"}
ALL_RESOURCES = MUTEX_RESOURCES | COUNTED_RESOURCES | CONCURRENT_RESOURCES | ROLE_RESOURCES
DEFAULT_CAPS = {"chat-smoke": 2, "gradle": 2}
DEFAULT_TTL_MINUTES = 120
# A live lock holder is waited out briefly instead of refused instantly:
# the budget must cover several queued contenders on a slow shared tree,
# not just one swap (each critical section rewrites quota.json). It still
# fails bounded. A pid-less lock file older than LOCK_ORPHAN_SECONDS is a
# crashed writer.
LOCK_WAIT_SECONDS = 0.05
LOCK_WAIT_ATTEMPTS = 40
LOCK_ORPHAN_SECONDS = 30.0
# Consecutive unlink() failures on a dead holder's lock before giving up;
# each failure retries the xb-create first, so a racing reclaimer can win.
LOCK_DEAD_UNLINK_ATTEMPTS = 3
# os.replace can transiently fail while a lock-free `status` reader holds
# quota.json open (Windows share mode) - retry briefly before giving up.
SAVE_REPLACE_ATTEMPTS = 6
SAVE_REPLACE_WAIT_SECONDS = 0.05


class QuotaError(Exception):
    def __init__(self, reason, code=2):
        super().__init__(reason)
        self.reason, self.code = reason, code


_LOCAL_HOST = socket.gethostname()


def _lock_bytes(lock):
    """Current lock-file content; None when it vanished (or is unreadable)."""
    try:
        return lock.read_bytes()
    except OSError:
        return None


def _lock_signature(lock):
    """(content, mtime_ns, ctime_ns, size) identity; None when unreadable.

    The stat fields catch a delete+recreate between observations, which a
    bytes-only compare misses when a recycled generation ends up with a
    colliding payload.
    """
    try:
        stat = lock.stat()
        return (lock.read_bytes(), stat.st_mtime_ns, stat.st_ctime_ns,
                stat.st_size)
    except OSError:
        return None


def _holder_pid(raw):
    if raw is None:
        return None
    try:
        pid = json.loads(raw or b"{}").get("pid")
        return pid if isinstance(pid, int) else None
    except (ValueError, AttributeError):
        return None


def _lock_age_seconds(lock):
    """Lock file age; 0.0 when it vanished between the checks."""
    try:
        return max(0.0, time.time() - lock.stat().st_mtime)
    except OSError:
        return 0.0


@contextmanager
def exclusive_lock(directory):
    """xb-create mutex; reclaim only a provably-dead holder's file.

    A live holder gets a bounded wait (LOCK_WAIT_* constants) instead of an
    instant refusal. A lock file that never recorded a pid is reclaimed once
    it outlives LOCK_ORPHAN_SECONDS - its writer died between create/write.

    Reclaim is atomic-safe across processes: the file signature observed at
    the dead-check (content + timestamps + size) is re-read right before
    unlink() and the delete only runs when the whole signature is identical,
    so a lock path recycled by a racing live holder is never removed out
    from under it. A pid-less orphan additionally gets a second spaced
    observation, so a writer stalled between create and payload-write is
    never unlinked mid-write.

    Release is generation-checked the same way: the holder's exact payload
    bytes (pid + nonce) must still be at the path or unlink() is skipped, so
    a recycled path's newer lock file is never removed by the older holder.
    """
    directory.mkdir(parents=True, exist_ok=True)
    lock = directory / ".quota.lock"
    handle = None
    payload = b""
    deadline = time.monotonic() + LOCK_WAIT_ATTEMPTS * LOCK_WAIT_SECONDS
    unlink_failures = 0
    while handle is None:
        try:
            handle = lock.open("xb")
            payload = json.dumps({"pid": os.getpid(), "at": lib.utcnow(),
                                  "nonce": uuid.uuid4().hex[:12]}
                                 ).encode("utf-8")
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        except FileExistsError:
            observed = _lock_signature(lock)
            pid = _holder_pid(observed[0] if observed else None)
            dead = (isinstance(pid, int) and not ck.pid_alive(pid)) or \
                (pid is None and _lock_age_seconds(lock) > LOCK_ORPHAN_SECONDS)
            if dead:
                # Identical signature = same dead generation; a changed or
                # absent file means a racing process recycled the path - do
                # not unlink it. The pid-less orphan waits one extra beat so
                # a payload write landing between the two observations is
                # seen before we delete anything.
                if pid is None:
                    time.sleep(LOCK_WAIT_SECONDS)
                if observed is not None \
                        and _lock_signature(lock) == observed:
                    try:
                        lock.unlink()
                    except OSError:
                        unlink_failures += 1
                if unlink_failures >= LOCK_DEAD_UNLINK_ATTEMPTS:
                    raise QuotaError("quota-store-locked", 6)
                continue
            if time.monotonic() < deadline:
                time.sleep(LOCK_WAIT_SECONDS)
                continue
            raise QuotaError("quota-store-locked", 6)
        except OSError:
            # Write/fsync failed after create: drop only this generation's
            # bytes, never whatever a racing process may have put there.
            if handle is not None:
                handle.close()
                handle = None
                try:
                    if _lock_bytes(lock) == payload:
                        lock.unlink()
                except OSError:
                    pass
            raise
    try:
        yield handle
    finally:
        if handle is not None:
            handle.close()
        try:
            if _lock_bytes(lock) == payload:
                lock.unlink()
        except OSError:
            pass


def quota_dir(root, plan_id):
    return Path(root) / lib.PLAN_BASE / str(plan_id)


def quota_path(root, plan_id):
    return quota_dir(root, plan_id) / "quota.json"


def load_state(root, plan_id):
    path = quota_path(root, plan_id)
    if not path.is_file():
        return {"schemaVersion": SCHEMA, "planId": plan_id,
                "tokens": {}, "consumption": {}}
    doc = lib._read_json(path)
    if not isinstance(doc, dict) or doc.get("schemaVersion") != SCHEMA:
        raise QuotaError("quota-state-corrupt", 6)
    return doc


def save_state(root, plan_id, state):
    directory = quota_dir(root, plan_id)
    directory.mkdir(parents=True, exist_ok=True)
    tmp = directory / "quota.json.tmp"
    with tmp.open("w", encoding="utf-8") as fh:
        fh.write(json.dumps(state, ensure_ascii=True, indent=2) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    for attempt in range(SAVE_REPLACE_ATTEMPTS):
        try:
            os.replace(tmp, directory / "quota.json")
            break
        except OSError:
            if attempt + 1 >= SAVE_REPLACE_ATTEMPTS:
                raise
            time.sleep(SAVE_REPLACE_WAIT_SECONDS)


@contextmanager
def _critical_state(root, plan_id):
    """exclusive_lock + load + orphan sweep as one critical section.

    Yields (state, save, reclaimed). save() persists mutations and marks
    the state flushed. When the guarded operation raises (quota-exhausted,
    token-missing, ...) the sweep marks are still persisted once, so a
    failing caller cannot roll the auto-reclaim back in memory and leave
    dead slots oscillating `stale` forever.
    """
    with exclusive_lock(quota_dir(root, plan_id)):
        now = datetime.now(timezone.utc)
        state = load_state(root, plan_id)
        reclaimed = sweep_stale_tokens(state, now)
        saved = [False]

        def save():
            save_state(root, plan_id, state)
            saved[0] = True

        try:
            yield state, save, reclaimed
        finally:
            if reclaimed and not saved[0]:
                try:
                    save_state(root, plan_id, state)
                except OSError:
                    pass


def token_state(token, now):
    if token.get("state") != "live":
        return token.get("state", "released")
    expiry = lib.parse_iso(token.get("expiresAtUtc"))
    if expiry is None:
        # Missing/corrupt TTL: bound the token by its last recorded activity
        # so a malformed slot is still reclaimable as an orphan instead of
        # pinning the resource forever.
        base = lib.parse_iso(token.get("heartbeatAtUtc")) or \
            lib.parse_iso(token.get("acquiredAtUtc"))
        if base is not None:
            expiry = base + timedelta(minutes=DEFAULT_TTL_MINUTES)
    if expiry is not None and expiry <= now:
        return "stale"
    pid = token.get("pid")
    # pid is optional owner-process evidence; 0/absent = TTL-only token.
    # It is only probed on the host that recorded it: a plan dir shared
    # across machines (SMB workspace) must not reclaim a token whose owner
    # is alive on another host but invisible to the local pid probe.
    if isinstance(pid, int) and pid > 0 and pid != os.getpid():
        host = token.get("pidHost") or ""
        if (not host or host == _LOCAL_HOST) and not ck.pid_alive(pid):
            return "stale"
    return "live"


def sweep_stale_tokens(state, now):
    """Auto-reclaim provably-stale tokens in place; returns reclaimed ids.

    Persisted by the caller's save_state so orphans stop re-appearing as
    `stale` forever. Token liveness itself never depends on this mark.
    """
    reclaimed = []
    for token in (state.get("tokens") or {}).values():
        if token_state(token, now) == "stale":
            token["state"] = "reclaimed"
            token["reclaimedAtUtc"] = now.isoformat()
            token["reclaimReason"] = "auto-stale"
            reclaimed.append(token.get("tokenId"))
    return reclaimed


def live_tokens(state, now, resource=None):
    return [t for t in (state.get("tokens") or {}).values()
            if token_state(t, now) == "live"
            and (resource is None or t.get("resource") == resource)]


def lane_of(plan, lane_id):
    lane = lib.plan_lane(plan, lane_id)
    return lane


def cmd_acquire(root, args):
    plan = lib.load_plan(root, args.plan)
    # Validate advisory identity before creating a lock or quota state.
    if (plan is None or plan.get("planId") != args.plan
            or not isinstance(plan.get("lanes"), list)
            or not all(isinstance(lane, dict) for lane in plan["lanes"])):
        raise QuotaError(f"plan-invalid:{args.plan}")
    lane = lane_of(plan, args.lane)
    if (not args.lane.strip() or args.lane != args.lane.strip() or lane is None
            or not isinstance(lane.get("role"), str)
            or lane["role"] not in
            {"OWNER", "TAKEOVER", "INTEGRATOR", "VERIFIER", "WAIT"}):
        raise QuotaError(f"lane-invalid:{args.lane}")
    if args.resource in ROLE_RESOURCES and lane["role"] != "INTEGRATOR":
        raise QuotaError("role-resource-requires-integrator", 7)
    if args.resource == "gradle" and not args.build_host_id.strip():
        raise QuotaError("build-host-id-required")
    with _critical_state(root, args.plan) as (state, save, _reclaimed):
        now = datetime.now(timezone.utc)
        if args.resource in COUNTED_RESOURCES:
            raise QuotaError(f"use-consume-for:{args.resource}")
        if args.resource not in ALL_RESOURCES:
            raise QuotaError(f"unknown-resource:{args.resource}")
        live = live_tokens(state, now, args.resource)
        cap = (plan or {}).get("quotaPolicy", {}).get(
            "gradleConcurrent", DEFAULT_CAPS["gradle"]) \
            if args.resource == "gradle" else 1
        if args.resource == "gradle" and args.build_host_id:
            dup = [t for t in live if t.get("buildHostId") == args.build_host_id]
            if dup:
                raise QuotaError(f"buildHostId-in-use:{args.build_host_id}", 7)
        if len(live) >= cap:
            raise QuotaError(f"quota-exhausted:{args.resource}", 7)
        ttl = max(1, int(args.ttl_minutes or DEFAULT_TTL_MINUTES))
        pid = args.pid if isinstance(args.pid, int) else 0
        token = {"tokenId": "lq-" + uuid.uuid4().hex[:12],
                 "resource": args.resource, "lane": args.lane,
                 "owner": args.owner or "", "taskId": args.task or "",
                 "buildHostId": args.build_host_id or "",
                 "pid": pid,
                 "pidHost": _LOCAL_HOST if pid > 0 else "",
                 "state": "live", "acquiredAtUtc": now.isoformat(),
                 "heartbeatAtUtc": now.isoformat(),
                 "expiresAtUtc": (now + timedelta(minutes=ttl)).isoformat()}
        state["tokens"][token["tokenId"]] = token
        save()
    print(json.dumps({"schemaVersion": SCHEMA, "ok": True, "token": token},
                     ensure_ascii=True))
    return 0


def cmd_release(root, args):
    with _critical_state(root, args.plan) as (state, save, reclaimed):
        token = (state.get("tokens") or {}).get(args.token)
        if token is None:
            raise QuotaError("token-missing")
        if args.owner and token.get("owner") != args.owner \
                and token.get("taskId") != args.owner:
            raise QuotaError("token-owner-mismatch", 7)
        if token.get("state") != "live":
            if reclaimed:
                save()
            print(json.dumps({"schemaVersion": SCHEMA, "ok": True,
                              "dedup": True, "tokenId": args.token,
                              "state": token.get("state")},
                             ensure_ascii=True))
            return 0
        token["state"] = "released"
        token["releasedAtUtc"] = lib.utcnow()
        save()
    print(json.dumps({"schemaVersion": SCHEMA, "ok": True,
                      "tokenId": args.token, "state": "released"},
                     ensure_ascii=True))
    return 0


def cmd_heartbeat(root, args):
    with _critical_state(root, args.plan) as (state, save, _reclaimed):
        now = datetime.now(timezone.utc)
        token = (state.get("tokens") or {}).get(args.token)
        if token is None:
            raise QuotaError("token-missing")
        if token_state(token, now) != "live":
            raise QuotaError("token-not-live", 7)
        ttl = max(1, int(args.ttl_minutes or DEFAULT_TTL_MINUTES))
        token["heartbeatAtUtc"] = now.isoformat()
        token["expiresAtUtc"] = (now + timedelta(minutes=ttl)).isoformat()
        save()
    print(json.dumps({"schemaVersion": SCHEMA, "ok": True,
                      "tokenId": args.token, "heartbeatAtUtc": now.isoformat()},
                     ensure_ascii=True))
    return 0


def cmd_consume(root, args):
    if args.resource not in COUNTED_RESOURCES:
        raise QuotaError(f"not-counted-resource:{args.resource}")
    plan = lib.load_plan(root, args.plan)
    cap = (plan or {}).get("quotaPolicy", {}).get(
        "chatSmokePlanTotal", DEFAULT_CAPS["chat-smoke"])
    cap = int(args.cap or cap)
    with _critical_state(root, args.plan) as (state, save, _reclaimed):
        used = state["consumption"].setdefault(args.resource, [])
        if args.request_id and any(u.get("requestId") == args.request_id
                                   for u in used):
            print(json.dumps({"schemaVersion": SCHEMA, "ok": True,
                              "dedup": True, "used": len(used), "cap": cap},
                             ensure_ascii=True))
            return 0
        if len(used) >= cap:
            raise QuotaError(f"quota-exhausted:{args.resource}", 7)
        used.append({"requestId": args.request_id or uuid.uuid4().hex[:12],
                     "lane": args.lane, "owner": args.owner or "",
                     "taskId": args.task or "", "atUtc": lib.utcnow()})
        save()
    print(json.dumps({"schemaVersion": SCHEMA, "ok": True,
                      "used": len(used), "cap": cap}, ensure_ascii=True))
    return 0


def cmd_reclaim(root, args):
    """Explicit reclaim of a proven-stale token only; live is never touched."""
    with _critical_state(root, args.plan) as (state, save, _reclaimed):
        now = datetime.now(timezone.utc)
        token = (state.get("tokens") or {}).get(args.token)
        if token is None:
            raise QuotaError("token-missing")
        if token.get("state") == "reclaimed":
            print(json.dumps({"schemaVersion": SCHEMA, "ok": True,
                              "dedup": True, "tokenId": args.token,
                              "state": "reclaimed"},
                             ensure_ascii=True))
            return 0
        if token_state(token, now) != "stale":
            raise QuotaError("token-not-stale", 7)
        token["state"] = "reclaimed"
        token["reclaimedAtUtc"] = now.isoformat()
        save()
    print(json.dumps({"schemaVersion": SCHEMA, "ok": True,
                      "tokenId": args.token, "state": "reclaimed"},
                     ensure_ascii=True))
    return 0


def cmd_status(root, args):
    now = datetime.now(timezone.utc)
    state = load_state(root, args.plan)
    tokens = []
    for token in (state.get("tokens") or {}).values():
        row = dict(token)
        row["computedState"] = token_state(token, now)
        tokens.append(row)
    plan = lib.load_plan(root, args.plan)
    consumption = {k: {"used": len(v),
                       "cap": (plan or {}).get("quotaPolicy", {})
                              .get("chatSmokePlanTotal", DEFAULT_CAPS["chat-smoke"])
                       if k == "chat-smoke" else None}
                   for k, v in (state.get("consumption") or {}).items()}
    print(json.dumps({"schemaVersion": SCHEMA, "ok": True,
                      "planId": args.plan, "tokens": tokens,
                      "consumption": consumption,
                      "caps": (plan or {}).get("quotaPolicy") or DEFAULT_CAPS},
                     ensure_ascii=True))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", default=".")
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("acquire", "release", "heartbeat", "consume", "reclaim", "status"):
        p = sub.add_parser(name)
        p.add_argument("--plan", required=True)
        p.add_argument("--lane", default="")
        p.add_argument("--owner", default="")
        p.add_argument("--task", default="")
        if name in ("acquire", "consume"):
            p.add_argument("--resource", required=True, choices=sorted(ALL_RESOURCES))
        if name == "acquire":
            p.add_argument("--build-host-id", default="")
            p.add_argument("--pid", type=int, default=None)
            p.add_argument("--ttl-minutes", type=int, default=DEFAULT_TTL_MINUTES)
        if name == "heartbeat":
            p.add_argument("--ttl-minutes", type=int, default=DEFAULT_TTL_MINUTES)
        if name in ("release", "heartbeat", "reclaim"):
            p.add_argument("--token", required=True)
        if name == "consume":
            p.add_argument("--request-id", default="")
            p.add_argument("--cap", type=int, default=0)
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    try:
        return {"acquire": cmd_acquire, "release": cmd_release,
                "heartbeat": cmd_heartbeat, "consume": cmd_consume,
                "reclaim": cmd_reclaim, "status": cmd_status}[args.action](root, args)
    except QuotaError as exc:
        print(json.dumps({"schemaVersion": SCHEMA, "ok": False,
                          "reason": exc.reason}, ensure_ascii=True))
        return exc.code


if __name__ == "__main__":
    sys.exit(main())
