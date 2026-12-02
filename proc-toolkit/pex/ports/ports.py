"""pex ports - per-PID TCP/UDP endpoint view (Process Explorer TCP/IP tab).

Public API:
  ports(snap, listen_only=False) -> [ {pid,name,uid,proto,lport,laddr,state,raddr,rport} ]
      sorted by lport then pid. Connections whose pid is null/0 report owner name
      "System/unknown"; a pid absent from snap.procs reports "unknown".
  who_owns(snap, port) -> {"port":int,"owners":[{pid,uid,name,cmdline,ancestors:[name,...]}],
      "state":str|None}. Matches any conn with lport==port (all states); owners are deduped
      by pid and sorted by pid. ancestors = parent names walking the ppid chain, excluding
      the snapshot root (a proc whose own ppid is absent from the snapshot bounds the chain).
  conflicts(snap) -> [lport] where the same lport is held in LISTEN state by >1 distinct
      pid (any laddr; pid null counts as owner 0).

CLI: ports.py --from snap.json [--listen] | --who-owns PORT | --conflicts
      (--from omitted -> live collect via the sibling collect lane when present)
Exit codes: 0 ok; 2 finding (who-owns no owner, conflicts non-empty, schema errors);
      1 internal/unreadable input.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import sys

UNKNOWN_OWNER = "System/unknown"
LISTEN = "LISTEN"


# --- snapshot access ---------------------------------------------------------
def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _procs_by_pid(snap):
    out = {}
    for p in (snap.get("procs") or []):
        if isinstance(p, dict) and _is_int(p.get("pid")):
            out[p["pid"]] = p
    return out


def _owner_name(pid, proc):
    if pid is None or pid == 0:
        return UNKNOWN_OWNER
    if proc is None:
        return "unknown"
    return proc.get("name") or "unknown"


def _pid_sort(pid):
    return pid if _is_int(pid) else 0


def _port_sort(port):
    return port if _is_int(port) else (1 << 31)


def _has_parent(by_pid, proc):
    ppid = proc.get("ppid")
    return _is_int(ppid) and ppid != proc.get("pid") and ppid in by_pid


def _ancestor_names(by_pid, pid):
    chain = []
    seen = {pid}
    cur = by_pid.get(pid)
    while cur is not None:
        ppid = cur.get("ppid")
        parent = by_pid.get(ppid) if _is_int(ppid) else None
        if parent is None or parent["pid"] in seen:
            break
        chain.append(parent)
        seen.add(parent["pid"])
        cur = parent
    if chain and not _has_parent(by_pid, chain[-1]):
        chain.pop()  # the snapshot root is the chain boundary, not an ancestor
    return [str(p.get("name") or "") for p in chain]


# --- public API --------------------------------------------------------------
def ports(snap, listen_only: bool = False) -> list:
    """Flatten snap.conns joined to procs; sorted by lport then pid."""
    if not isinstance(snap, dict):
        return []
    by_pid = _procs_by_pid(snap)
    rows = []
    for c in snap.get("conns") or []:
        if not isinstance(c, dict):
            continue
        if listen_only and str(c.get("state") or "").upper() != LISTEN:
            continue
        pid = c.get("pid")
        proc = by_pid.get(pid) if _is_int(pid) else None
        rows.append({"pid": pid, "name": _owner_name(pid, proc),
                     "uid": proc.get("uid") if proc else None,
                     "proto": c.get("proto"), "lport": c.get("lport"),
                     "laddr": c.get("laddr"), "state": c.get("state"),
                     "raddr": c.get("raddr"), "rport": c.get("rport")})
    rows.sort(key=lambda r: (_port_sort(r["lport"]), _pid_sort(r["pid"]),
                             str(r["proto"] or ""), str(r["laddr"] or ""),
                             _port_sort(r["rport"])))
    return rows


def who_owns(snap, port) -> dict:
    """Return owners (distinct pids) holding any socket with lport==port."""
    result = {"port": port, "owners": [], "state": None}
    if not isinstance(snap, dict) or not _is_int(port):
        return result
    by_pid = _procs_by_pid(snap)
    matches = [c for c in snap.get("conns") or []
               if isinstance(c, dict) and c.get("lport") == port]
    states = {str(c.get("state") or "").upper() for c in matches} - {""}
    if LISTEN in states:
        result["state"] = LISTEN
    elif states:
        result["state"] = sorted(states)[0]
    by_key = {}
    for c in matches:
        pid = c.get("pid")
        key = pid if _is_int(pid) else 0
        by_key.setdefault(key, pid)
    owners = []
    for key in sorted(by_key):
        raw = by_key[key]
        if key == 0:
            owners.append({"pid": raw if _is_int(raw) else None, "uid": None,
                           "name": UNKNOWN_OWNER, "cmdline": [], "ancestors": []})
            continue
        proc = by_pid.get(key)
        if proc is None:
            owners.append({"pid": key, "uid": None, "name": "unknown",
                           "cmdline": [], "ancestors": []})
            continue
        owners.append({"pid": proc["pid"], "uid": proc.get("uid"),
                       "name": proc.get("name"),
                       "cmdline": proc.get("cmdline") or [],
                       "ancestors": _ancestor_names(by_pid, proc["pid"])})
    result["owners"] = owners
    return result


def conflicts(snap) -> list:
    """lports held in LISTEN by >1 distinct pid (null pid counts as owner 0)."""
    if not isinstance(snap, dict):
        return []
    groups = {}
    for c in snap.get("conns") or []:
        if not isinstance(c, dict):
            continue
        if str(c.get("state") or "").upper() != LISTEN:
            continue
        lport = c.get("lport")
        if not _is_int(lport):
            continue
        pid = c.get("pid")
        groups.setdefault(lport, set()).add(pid if _is_int(pid) else 0)
    return sorted(lp for lp, pids in groups.items() if len(pids) > 1)


# --- snapshot loading (sibling collect lane, with local fallback) -------------
def _load_collect():
    path = Path(__file__).resolve().parent.parent / "collect" / "collector.py"
    if path.is_file():
        try:
            spec = importlib.util.spec_from_file_location("pex_collector", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            if callable(getattr(mod, "load", None)):
                return mod
        except Exception:  # noqa: BLE001 - broken sibling lane must not break ports
            pass
    return None


_COLLECT = _load_collect()


def _load_snapshot(path):
    """Return (snap_or_None, errors:list[str])."""
    if _COLLECT is not None:
        try:
            snap = _COLLECT.load(path)
            errs = _COLLECT.validate(snap) if callable(getattr(_COLLECT, "validate", None)) else []
            return snap, list(errs or [])
        except OSError as exc:
            return None, ["cannot read %s (%s)" % (path, type(exc).__name__)]
        except Exception as exc:  # noqa: BLE001
            return None, ["load failed: %s" % type(exc).__name__]
    try:
        snap = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        return None, ["cannot load %s (%s)" % (path, type(exc).__name__)]
    if not isinstance(snap, dict) or not isinstance(snap.get("conns"), list):
        return snap, ["schema: expected pex.snapshot/1 object with conns list"]
    return snap, []


# --- CLI ----------------------------------------------------------------------
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--from", dest="from_path", metavar="F",
                        help="snapshot JSON to read (default: live collect via collect lane)")
    parser.add_argument("--listen", action="store_true",
                        help="only LISTEN-state endpoints")
    parser.add_argument("--who-owns", dest="who_owns", type=int, metavar="PORT",
                        help="report owner(s) of local PORT; exit 2 when none")
    parser.add_argument("--conflicts", action="store_true",
                        help="report lports LISTEN'd by >1 distinct pid; exit 2 when any")
    args = parser.parse_args(argv)

    if args.from_path:
        snap, errs = _load_snapshot(args.from_path)
    else:
        if _COLLECT is None or not callable(getattr(_COLLECT, "collect", None)):
            print("ports: no --from and collect lane unavailable", file=sys.stderr)
            return 1
        try:
            snap = _COLLECT.collect(scope="dev")
            errs = []
        except Exception as exc:  # noqa: BLE001
            print("ports: collect failed (%s)" % type(exc).__name__, file=sys.stderr)
            return 1
    if snap is None:
        for e in errs:
            print("ports: %s" % e, file=sys.stderr)
        return 1
    if errs:
        for e in errs[:20]:
            print("schema: %s" % e, file=sys.stderr)
        return 2

    if args.who_owns is not None:
        result = who_owns(snap, args.who_owns)
        print(json.dumps(result, ensure_ascii=False, indent=1))
        return 0 if result["owners"] else 2
    if args.conflicts:
        result = conflicts(snap)
        print(json.dumps(result, ensure_ascii=False, indent=1))
        return 2 if result else 0
    print(json.dumps(ports(snap, listen_only=args.listen), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
