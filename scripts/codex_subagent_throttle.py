#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
codex_subagent_throttle.py: File-backed subagent concurrency gate.
Enforces:
  1. Verifier subagents capped at <= 2.
  2. Shared slot cap defaults to 3 and can be raised on a healthy host.
  3. Automatic reaping of stale slot files whose process has terminated.
  4. 180s hard timeout on slot acquisition.
"""

import os
import sys
import time
import json
import psutil
import argparse
from contextlib import contextmanager

if os.name == "nt":
    import msvcrt
else:
    import fcntl

THROTTLE_BASE_DIR = os.path.join("var", "subagent-throttle")

MAX_VERIFIERS = 2
MAX_SUBAGENTS_TOTAL = 3
DEFAULT_TIMEOUT_SEC = 180
TOTAL_CAP_ENV = "CODEX_SUBAGENT_MAX_TOTAL"


def effective_total_cap():
    """Use the requested cap when CPU and available RAM can support it."""
    try:
        configured = int(os.environ.get(TOTAL_CAP_ENV, MAX_SUBAGENTS_TOTAL))
    except ValueError:
        return MAX_SUBAGENTS_TOTAL
    if configured <= MAX_SUBAGENTS_TOTAL:
        return MAX_SUBAGENTS_TOTAL
    try:
        if psutil.virtual_memory().available >= 8 * 1024**3 and psutil.cpu_percent(interval=0.1) < 75:
            return configured
    except (OSError, psutil.Error):
        pass
    return MAX_SUBAGENTS_TOTAL


def recommended_session_subagent_cap(
    active_model=None,
    *,
    free_ram_gb=None,
    cpu_pct=None,
    requested_pool=None,
):
    """Recommend non-stifling subagent slot cap based on active model and host headroom."""
    slug = str(active_model or "").strip().lower()
    if free_ram_gb is None or cpu_pct is None:
        try:
            if free_ram_gb is None:
                free_ram_gb = psutil.virtual_memory().available / (1024**3)
            if cpu_pct is None:
                cpu_pct = psutil.cpu_percent(interval=0.05)
        except (OSError, psutil.Error):
            free_ram_gb = 16.0 if free_ram_gb is None else free_ram_gb
            cpu_pct = 30.0 if cpu_pct is None else cpu_pct
    ram_slots = max(1, int(float(free_ram_gb) // 4.0))
    cpu_cap = 2 if float(cpu_pct) >= 85.0 else (4 if float(cpu_pct) >= 75.0 else 20)
    host_cap = max(1, min(ram_slots, cpu_cap))
    if "sol" in slug:
        desired = int(requested_pool or 20)
        return max(MAX_SUBAGENTS_TOTAL, min(20, desired, host_cap))
    if "astra" in slug:
        desired = int(requested_pool or 8)
        return max(MAX_SUBAGENTS_TOTAL, min(10, desired, host_cap))
    return min(effective_total_cap(), host_cap) if requested_pool is None else max(1, min(int(requested_pool), host_cap))


def _is_verifier(role):
    return "verif" in role.lower() or "check" in role.lower()


@contextmanager
def _admission_lock():
    """Serialize the count and claim across processes and roles."""
    with open(os.path.join(THROTTLE_BASE_DIR, ".admission.lock"), "a+b") as lock:
        try:
            if os.name == "nt":
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
        else:
            yield True

def ensure_dirs(role="default"):
    role_dir = os.path.join(THROTTLE_BASE_DIR, role)
    os.makedirs(role_dir, exist_ok=True)
    return role_dir

def reap_stale_slots(role_dir):
    """Remove slots where owning PID is no longer alive."""
    reaped = 0
    if not os.path.exists(role_dir):
        return 0
    for fname in os.listdir(role_dir):
        if not fname.endswith(".slot"):
            continue
        fpath = os.path.join(role_dir, fname)
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                info = json.load(f)
                pid = info.get("pid")
                if pid and not psutil.pid_exists(pid):
                    os.remove(fpath)
                    reaped += 1
        except:
            try:
                os.remove(fpath)
                reaped += 1
            except:
                pass
    return reaped

def count_active_slots(role=None, *, verifiers_only=False):
    """Count active slots globally or for a specific role."""
    total = 0
    if role:
        role_dir = os.path.join(THROTTLE_BASE_DIR, role)
        reap_stale_slots(role_dir)
        return len([f for f in os.listdir(role_dir) if f.endswith(".slot")]) if os.path.exists(role_dir) else 0

    if not os.path.exists(THROTTLE_BASE_DIR):
        return 0
    for r in os.listdir(THROTTLE_BASE_DIR):
        r_dir = os.path.join(THROTTLE_BASE_DIR, r)
        if os.path.isdir(r_dir) and (not verifiers_only or _is_verifier(r)):
            reap_stale_slots(r_dir)
            total += len([f for f in os.listdir(r_dir) if f.endswith(".slot")])
    return total

def acquire_slot(role, pid=None, timeout_sec=DEFAULT_TIMEOUT_SEC):
    if pid is None:
        pid = os.getpid()

    role_dir = ensure_dirs(role)
    deadline = time.monotonic() + timeout_sec
    verifier = _is_verifier(role)
    slot_file = os.path.join(role_dir, f"slot_{pid}.slot")
    while time.monotonic() < deadline:
        cap = effective_total_cap()
        with _admission_lock() as locked:
            if locked:
                total = count_active_slots()
                if os.path.isfile(slot_file):
                    return True, slot_file
                if total < cap and (not verifier or count_active_slots(verifiers_only=True) < MAX_VERIFIERS):
                    temp_file = slot_file + ".tmp"
                    try:
                        with open(temp_file, "w", encoding="utf-8") as f:
                            json.dump({"pid": pid, "role": role, "claimed_at": time.time(), "slot_file": slot_file}, f)
                        os.replace(temp_file, slot_file)
                        return True, slot_file
                    except OSError:
                        if os.path.isfile(temp_file):
                            os.remove(temp_file)
        time.sleep(max(0, min(1, deadline - time.monotonic())))
    return False, f"Timeout after {timeout_sec}s (role_active={count_active_slots(role)}, total={count_active_slots()})"

def release_slot(slot_file_or_pid, role="default"):
    if isinstance(slot_file_or_pid, int):
        slot_file = os.path.join(THROTTLE_BASE_DIR, role, f"slot_{slot_file_or_pid}.slot")
    else:
        slot_file = slot_file_or_pid

    if os.path.exists(slot_file):
        try:
            os.remove(slot_file)
            return True
        except:
            return False
    return True

def main():
    parser = argparse.ArgumentParser(description="Subagent throttle gate")
    parser.add_argument("action", choices=["acquire", "release", "status", "reap"])
    parser.add_argument("--role", default="general")
    parser.add_argument("--pid", type=int, default=None)
    parser.add_argument("--timeout", type=int, default=10)
    parser.add_argument("--active-model", default=None)
    parser.add_argument("--requested-pool", type=int, default=None)
    args = parser.parse_args()

    if args.action == "status":
        print(f"Total active: {count_active_slots()} / {effective_total_cap()}")
        if args.active_model:
            rec = recommended_session_subagent_cap(args.active_model, requested_pool=args.requested_pool)
            print(f"Model-aware recommended cap ({args.active_model}): {rec}")
        print(f"Role '{args.role}' active: {count_active_slots(args.role)}")
        sys.exit(0)
    elif args.action == "reap":
        reaped = reap_stale_slots(os.path.join(THROTTLE_BASE_DIR, args.role))
        print(f"Reaped {reaped} stale slots")
        sys.exit(0)
    elif args.action == "acquire":
        ok, res = acquire_slot(args.role, pid=args.pid, timeout_sec=args.timeout)
        print("ACQUIRED" if ok else f"DENIED: {res}")
        sys.exit(0 if ok else 1)
    elif args.action == "release":
        ok = release_slot(args.pid or os.getpid(), role=args.role)
        print("RELEASED" if ok else "FAILED")
        sys.exit(0 if ok else 1)

if __name__ == "__main__":
    main()
