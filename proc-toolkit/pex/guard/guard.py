"""pex guard - ownership ledger + kill-own-only (lane 8).

Public API (pex CONTRACT):
  own_add(pid, note="", ledger=None) -> entry|{"ok":False,...}  ledger JSON, locked r-m-w
  own_list(ledger=None) -> [entry]
  can_kill(snap, pid, ledger=None, agent_id=None) -> (bool, reason)
  kill(pid, execute=False, tree=False, snap=None, ledger=None, agent_id=None) -> dict

A pid is killable only when ALL hold: alive, not self/ancestor of this
process, not a protected name, present in the ownership ledger, same owner
(when both sides set PEX_AGENT_ID) and identical uid (pid@create_time) so
PID reuse refuses with "uid-mismatch". Dry-run never signals; execute
re-validates identity right before each terminate, deepest descendants
first. Every decision is appended to guard/audit.ndjson.

Ledger path: ``PEX_LEDGER`` env or ``<guard>/ledger.json`` (param wins).
Audit path: ``PEX_AUDIT`` env or ``<guard>/audit.ndjson``.
CLI: ``guard.py own-add PID [--note s] | own-list | can-kill PID | kill PID [--execute] [--tree]``
Exit codes: 0 ok, 2 refused, 1 internal/usage.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime
import hashlib
import json
import os
from pathlib import Path
import sys
import time

try:
    import psutil  # type: ignore
except Exception:  # noqa: BLE001 - psutil optional per contract
    psutil = None

LANE_DIR = Path(__file__).resolve().parent
DEFAULT_LEDGER = LANE_DIR / "ledger.json"
DEFAULT_AUDIT = LANE_DIR / "audit.ndjson"
LEDGER_SCHEMA = "pex.guard-ledger/1"
LOCK_STALE_S = 60.0
WAIT_S = 5.0

PROTECTED_EXACT = frozenset(
    "system smss csrss wininit winlogon services lsass svchost "
    "explorer code cursor".split())
PROTECTED_PREFIX = ("devin", "codex")


def _norm_name(name):
    n = str(name or "").strip().lower()
    return n[:-4] if n.endswith(".exe") else n


def _is_protected(name):
    n = _norm_name(name)
    return n in PROTECTED_EXACT or n.startswith(PROTECTED_PREFIX)


def _now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _agent_id(agent_id=None):
    a = agent_id if agent_id is not None else os.environ.get("PEX_AGENT_ID")
    return a if a else "unknown"


def _ledger_path(ledger=None):
    if ledger:
        return Path(ledger)
    env = os.environ.get("PEX_LEDGER")
    return Path(env) if env else DEFAULT_LEDGER


def _audit_path():
    env = os.environ.get("PEX_AUDIT")
    return Path(env) if env else DEFAULT_AUDIT


def _audit(event, **kw):
    rec = {"ts": _now(), "event": event}
    rec.update(kw)
    try:
        p = _audit_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(str(p), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=True) + "\n")
    except OSError:
        pass  # audit must never break the guard


def _cmd_hash(argv):
    """cmd_hash per contract; prefer pex redact.cmd_hash when importable."""
    argv = ["" if a is None else str(a) for a in (argv or [])]
    try:
        import importlib.util
        rpath = LANE_DIR.parent / "redact" / "redact.py"
        spec = importlib.util.spec_from_file_location("pex_redact", rpath)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.cmd_hash(argv)
    except Exception:  # noqa: BLE001 - fallback: hash raw argv (hash only, safe)
        return hashlib.sha1(
            "\x00".join(argv).encode("utf-8", "replace")).hexdigest()[:12]


@contextlib.contextmanager
def _locked(path):
    """Cross-process r-m-w mutex: O_EXCL lockfile next to the ledger."""
    lock = Path(str(path) + ".lock")
    fd = None
    for _ in range(200):
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > LOCK_STALE_S:
                    lock.unlink()
                    continue
            except FileNotFoundError:
                continue
            time.sleep(0.02)
    try:
        yield fd is not None
    finally:
        if fd is not None:
            os.close(fd)
            try:
                lock.unlink()
            except OSError:
                pass


def _load_ledger(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("entries"), list):
            return data
    except (OSError, ValueError):
        pass
    return {"schema": LEDGER_SCHEMA, "entries": []}


def _save_ledger(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=True, indent=1) + "\n",
                   encoding="utf-8")
    os.replace(str(tmp), str(path))


def _entry_for(data, pid):
    found = None
    for e in data.get("entries", []):
        if e.get("pid") == pid:
            found = e  # keep last wins
    return found


def _live_info(pid):
    """{"name","create_time","ppid"} via psutil; None when dead/unusable."""
    if psutil is None:
        return None
    try:
        p = psutil.Process(int(pid))
        ct = p.create_time()
        try:
            name = p.name()
        except Exception:  # noqa: BLE001 - AccessDenied etc.
            name = None
        try:
            ppid = p.ppid()
        except Exception:  # noqa: BLE001
            ppid = None
        return {"name": name, "create_time": ct, "ppid": ppid}
    except Exception:  # noqa: BLE001 - NoSuchProcess/AccessDenied on open
        return None


def _self_and_ancestors():
    """Pids of this process and its live ancestors (never killable)."""
    out = {os.getpid()}
    if psutil is not None:
        try:
            cur = psutil.Process()
            while True:
                par = cur.parent()
                if par is None or par.pid in out:
                    break
                out.add(par.pid)
                cur = par
        except Exception:  # noqa: BLE001
            pass
    return out


def _snap_proc(snap, pid):
    for p in (snap or {}).get("procs", []) or []:
        if p.get("pid") == pid:
            return p
    return None


def _resolve(snap, pid):
    """Return {"name","create_time","ppid","alive"} from snap or live."""
    if snap is not None:
        p = _snap_proc(snap, pid)
        if p is None:
            return {"name": None, "create_time": None, "ppid": None,
                    "alive": False}
        return {"name": p.get("name"), "create_time": p.get("create_time"),
                "ppid": p.get("ppid"),
                "alive": p.get("status") not in ("zombie", "dead")}
    info = _live_info(pid)
    if info is None:
        return {"name": None, "create_time": None, "ppid": None,
                "alive": False}
    info["alive"] = True
    return info


def _uid(pid, create_time):
    return "%d@%d" % (int(pid), int(create_time))


def _decide(pid, info, entry, agent_id, selfset):
    """Shared can_kill predicate -> (bool, reason)."""
    if pid in selfset:
        return False, "self-or-ancestor"
    if info.get("name") is not None and _is_protected(info["name"]):
        return False, "protected"
    if not info.get("alive") or info.get("create_time") is None:
        return False, "not-alive"
    if info.get("name") is None:
        return False, "unverifiable"
    if entry is None:
        return False, "not-owned"
    eby = entry.get("by") or "unknown"
    if (eby != "unknown" and agent_id != "unknown" and eby != agent_id):
        return False, "owner-mismatch"
    if entry.get("uid") != _uid(pid, info["create_time"]):
        return False, "uid-mismatch"
    return True, "ok"


def own_add(pid, note="", ledger=None):
    """Record {pid,uid,create_time,cmd_hash,by,at} for a live owned pid."""
    by = _agent_id()
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        _audit("own-add-refused", pid=str(pid), by=by, reason="bad-pid")
        return {"ok": False, "pid": pid, "reason": "bad-pid"}
    info = _live_info(pid)
    if info is None or info["create_time"] is None:
        _audit("own-add-refused", pid=pid, by=by, reason="not-alive")
        return {"ok": False, "pid": pid, "reason": "not-alive"}
    argv = []
    if psutil is not None:
        try:
            argv = psutil.Process(pid).cmdline()
        except Exception:  # noqa: BLE001
            argv = []
    entry = {"pid": pid, "uid": _uid(pid, info["create_time"]),
             "create_time": info["create_time"], "name": info.get("name"),
             "cmd_hash": _cmd_hash(argv), "by": by, "at": _now(),
             "note": str(note or "")}
    path = _ledger_path(ledger)
    with _locked(path):
        data = _load_ledger(path)
        data["schema"] = LEDGER_SCHEMA
        data["entries"] = [e for e in data.get("entries", [])
                           if e.get("pid") != pid]
        data["entries"].append(entry)
        _save_ledger(path, data)
    _audit("own-add", pid=pid, uid=entry["uid"], by=by)
    return entry


def own_list(ledger=None):
    return list(_load_ledger(_ledger_path(ledger)).get("entries", []))


def can_kill(snap, pid, ledger=None, agent_id=None):
    """(bool, reason): owned + uid match + not protected + not self/ancestor."""
    aid = _agent_id(agent_id)
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        _audit("can-kill", pid=str(pid), by=aid, ok=False, reason="bad-pid")
        return False, "bad-pid"
    info = _resolve(snap, pid)
    entry = _entry_for(_load_ledger(_ledger_path(ledger)), pid)
    ok, reason = _decide(pid, info, entry, aid, _self_and_ancestors())
    _audit("can-kill", pid=pid, by=aid, ok=ok, reason=reason)
    return ok, reason


def _descendants(snap, root_pid):
    """{pid: depth} of all descendants of root (snap ppid map or live)."""
    out = {}
    if snap is not None:
        kids = {}
        for p in snap.get("procs", []) or []:
            kids.setdefault(p.get("ppid"), []).append(p.get("pid"))
        frontier, depth = list(kids.get(root_pid, [])), 1
        while frontier:
            nxt = []
            for c in frontier:
                if c in out or c == root_pid:
                    continue
                out[c] = depth
                nxt.extend(kids.get(c, []))
            frontier, depth = nxt, depth + 1
        return out
    if psutil is None:
        return out
    try:
        root = psutil.Process(int(root_pid))
    except Exception:  # noqa: BLE001
        return out
    frontier, depth = [(root, 1)], 1
    while frontier:
        nxt = []
        for node, d in frontier:
            try:
                children = node.children(recursive=False)
            except Exception:  # noqa: BLE001
                children = []
            for ch in children:
                if ch.pid in out or ch.pid == root_pid:
                    continue
                out[ch.pid] = d
                nxt.append((ch, d + 1))
        frontier = nxt
    return out


def kill(pid, execute=False, tree=False, snap=None, ledger=None,
         agent_id=None):
    """Plan (default) or execute a guarded kill. Never signals a refusal."""
    aid = _agent_id(agent_id)
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        _audit("kill-plan", pid=str(pid), by=aid, reason="bad-pid")
        return {"pid": pid, "tree": bool(tree), "execute": bool(execute),
                "targets": [], "refused": [{"pid": pid, "reason": "bad-pid"}],
                "killed": [], "failed": []}
    ledger_data = _load_ledger(_ledger_path(ledger))
    selfset = _self_and_ancestors()
    cand = {pid: 0}
    if tree:
        cand.update(_descendants(snap, pid))
    targets, refused = [], []
    for c, depth in cand.items():
        info = _resolve(snap, c)
        entry = _entry_for(ledger_data, c)
        ok, reason = _decide(c, info, entry, aid, selfset)
        if ok:
            targets.append({"pid": c, "uid": _uid(c, info["create_time"]),
                            "name": info.get("name"), "depth": depth})
        else:
            refused.append({"pid": c, "name": info.get("name"),
                            "reason": reason})
    targets.sort(key=lambda t: -t["depth"])  # deepest first
    plan = {"pid": pid, "tree": bool(tree), "execute": bool(execute),
            "targets": targets, "refused": refused, "killed": [],
            "failed": []}
    _audit("kill-plan", pid=pid, tree=bool(tree), execute=bool(execute),
           by=aid, targets=[t["pid"] for t in targets],
           refused=[{"pid": r["pid"], "reason": r["reason"]} for r in refused])
    if not execute:
        return plan
    procs = []
    for t in targets:  # re-validate identity right before each signal
        tp, expect = t["pid"], t["uid"]
        info = _live_info(tp)
        if info is None or _uid(tp, info.get("create_time") or 0) != expect:
            refused.append({"pid": tp, "name": t.get("name"),
                            "reason": "uid-mismatch"})
            _audit("signal-refused", pid=tp, by=aid, reason="uid-mismatch")
            continue
        try:
            p = psutil.Process(tp)
            p.terminate()
            procs.append(p)
            _audit("signal", pid=tp, uid=expect, by=aid, sig="terminate")
        except Exception as e:  # noqa: BLE001
            refused.append({"pid": tp, "name": t.get("name"),
                            "reason": "signal-failed",
                            "error_class": "permission"
                            if getattr(e, "name", "") == "AccessDenied"
                            else "crash"})
            _audit("signal-refused", pid=tp, by=aid, reason="signal-failed")
    plan["refused"] = refused
    plan["targets"] = [t for t in targets
                       if all(r["pid"] != t["pid"] for r in refused)]
    if procs:
        gone, alive = psutil.wait_procs(procs, timeout=WAIT_S)
        for p in alive:
            try:
                p.kill()
                _audit("signal", pid=p.pid, by=aid, sig="kill")
            except Exception:  # noqa: BLE001
                pass
        gone2, alive = psutil.wait_procs(alive, timeout=2.0)
        gone = gone + gone2
        plan["killed"] = sorted(p.pid for p in gone)
        plan["failed"] = sorted(p.pid for p in alive)
    _audit("kill-done", pid=pid, by=aid, killed=plan["killed"],
           failed=plan["failed"], refused=len(refused))
    return plan


def _print(obj):
    print(json.dumps(obj, ensure_ascii=True))


def _main(argv=None):
    ap = argparse.ArgumentParser(
        prog="guard",
        description="pex guard: ownership ledger + kill-own-only (lane 8).")
    sub = ap.add_subparsers(dest="verb", required=True)
    p = sub.add_parser("own-add", help="record a live pid as owned")
    p.add_argument("pid", type=int)
    p.add_argument("--note", default="")
    sub.add_parser("own-list", help="list owned pids")
    p = sub.add_parser("can-kill", help="check live pid against guard rules")
    p.add_argument("pid", type=int)
    p = sub.add_parser("kill", help="plan or execute a guarded kill")
    p.add_argument("pid", type=int)
    p.add_argument("--execute", action="store_true",
                   help="actually signal (default: dry-run plan)")
    p.add_argument("--tree", action="store_true",
                   help="include descendants (each must pass can_kill)")
    ns = ap.parse_args(argv)
    if ns.verb == "own-add":
        out = own_add(ns.pid, note=ns.note)
        _print(out)
        return 0 if out.get("uid") else 2
    if ns.verb == "own-list":
        _print(own_list())
        return 0
    if ns.verb == "can-kill":
        ok, reason = can_kill(None, ns.pid)
        _print({"pid": ns.pid, "ok": ok, "reason": reason})
        return 0 if ok else 2
    plan = kill(ns.pid, execute=ns.execute, tree=ns.tree)
    _print(plan)
    return 2 if plan["refused"] else 0


if __name__ == "__main__":
    sys.exit(_main())
