"""pex - agent-facing Process Explorer CLI. Thin dispatcher over pex lanes.

Lanes are loaded by file path from the pex root (parent of this cli folder);
PEX_ROOT env overrides the root (used by tests with stub lanes). A missing
lane file prints {"ok":false,"error_class":"crash","detail":"lane <x> missing"}
and exits 1 - never a traceback.

Every verb prints ONE JSON document to stdout by default (ASCII-safe);
--format text|md uses a lane renderer where one exists.

Exit codes (CONTRACT): 0 ok; 2 finding (loops found, port conflict, who-owns
no owner, kill refused); 3 timeout; 4 permission; 1 internal/missing-lane/
bad-input.

Usage: python -B cli/pex.py <verb> ... (see --help / CONTRACT.md CLI section)
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

PEX_ROOT = Path(__file__).resolve().parent.parent
LANES = {
    "collect": ("collect", "collector.py"),
    "tree": ("tree", "tree.py"),
    "ports": ("ports", "ports.py"),
    "loops": ("loops", "loops.py"),
    "diff": ("diff", "diff.py"),
    "gitstate": ("gitstate", "gitstate.py"),
    "redact": ("redact", "redact.py"),
    "guard": ("guard", "guard.py"),
    "modules": ("modules", "modules.py"),
}
ERR_EXIT = {"timeout": 3, "permission": 4}
ERR_CLASSES = {"crash", "zombie", "timeout", "permission", "schema"}


class LaneMissing(Exception):
    pass


def _pex_root():
    return Path(os.environ.get("PEX_ROOT") or str(PEX_ROOT))


def _try_lane(name):
    folder, mod_name = LANES[name]
    path = _pex_root() / folder / mod_name
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location("pex_%s" % name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _lane(name):
    mod = _try_lane(name)
    if mod is None:
        raise LaneMissing(name)
    return mod


def _emit(obj):
    print(json.dumps(obj, ensure_ascii=True))


def _err(klass, detail):
    _emit({"ok": False, "error_class": str(klass),
           "detail": str(detail)[:300]})


def _repo_top():
    try:
        cp = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                            capture_output=True, text=True, timeout=10)
        if cp.returncode == 0 and cp.stdout.strip():
            return cp.stdout.strip().replace("/", os.sep)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return str(Path.cwd())


def _default_store(repo):
    return (os.environ.get("PEX_STATE_DIR")
            or str(Path(repo) / ".." / ".." / "worktrees" / "pex-proc-state"))


def _load_snap_file(path):
    col = _lane("collect")
    try:
        snap = col.load(path)
        errs = col.validate(snap) if callable(getattr(col, "validate", None)) else []
    except Exception as exc:  # noqa: BLE001
        raise ValueError("invalid snapshot input (%s)" % type(exc).__name__)
    if errs:
        raise ValueError("invalid snapshot input: %s" % (list(errs)[:3]))
    return snap


def _live_snap(scope="dev"):
    return _lane("collect").collect(scope=scope)


def _snap_arg(arg, store):
    """Resolve a snapshot operand: file path | 'live' | gitstate rev."""
    if arg == "live":
        return _live_snap()
    if Path(arg).is_file():
        return _load_snap_file(arg)
    gs = _lane("gitstate")
    return gs.show(store, arg)


def _snap_from(args):
    if getattr(args, "from_path", None):
        return _load_snap_file(args.from_path)
    return _live_snap(getattr(args, "scope", "dev"))


def _store(args):
    return getattr(args, "store", None) or _default_store(_repo_top())


def _prune(node, depth, max_depth):
    if max_depth is None or depth >= max_depth:
        node["children"] = []
        return
    for c in node.get("children", []):
        _prune(c, depth + 1, max_depth)


def _finding_exit(findings):
    return 2 if findings else 0


# --- verbs ------------------------------------------------------------------
def cmd_snapshot(a):
    snap = _live_snap(a.scope)
    if a.out:
        Path(a.out).write_text(json.dumps(snap, ensure_ascii=True, indent=1),
                               encoding="utf-8")
        _emit({"ok": True, "out": str(Path(a.out).resolve()),
               "count": (snap.get("meta") or {}).get("count"),
               "errors": len(snap.get("errors") or [])})
    else:
        _emit(snap)
    return 0


def cmd_tree(a):
    t = _lane("tree")
    snap = _snap_from(a)
    tree = t.subtree(snap, a.pid) if a.pid is not None else t.build_tree(snap)
    if a.name is not None:
        tree = t.filter_name(tree, a.name)
    if a.depth is not None:
        for r in tree.get("roots", []):
            _prune(r, 1, a.depth)
    if a.pid is not None and not tree.get("roots"):
        _err("schema", "pid %s not found" % a.pid)
        return 2
    if a.format in ("text", "md"):
        print(t.render_text(tree, max_depth=a.depth))
    else:
        _emit(tree)
    return 0


def cmd_ports(a):
    p = _lane("ports")
    snap = _snap_from(a)
    rows = p.ports(snap, listen_only=a.listen)
    conf = p.conflicts(snap) if callable(getattr(p, "conflicts", None)) else []
    if a.format in ("text", "md"):
        for r in rows:
            print("%s %-5s %-8s %s" % (r.get("lport"), r.get("proto"),
                                       r.get("pid"), r.get("name")))
        for c in conf:
            print("CONFLICT %s" % c)
    else:
        _emit({"ok": not conf, "ports": rows, "conflicts": conf})
    return _finding_exit(conf)


def cmd_who_owns(a):
    p = _lane("ports")
    snap = _snap_from(a)
    out = p.who_owns(snap, a.port)
    _emit({"ok": bool(out.get("owners")), **out} if isinstance(out, dict) else out)
    return 0 if out.get("owners") else 2


def cmd_diff(a):
    d = _lane("diff")
    store = _store(a)
    sa = _snap_arg(a.a, store)
    sb = _snap_arg(a.b, store)
    res = d.diff(sa, sb)
    if a.format in ("md", "text"):
        print(d.render_md(res) if a.format == "md"
              else res.get("summary", ""))
    else:
        _emit({"ok": True, **res})
    return 0


def _state_snaps(gs, store, n):
    return [gs.show(store, e["commit"]) for e in gs.log(store, n=n)]


def cmd_loops(a):
    lp = _lane("loops")
    if a.dir:
        if not Path(a.dir).is_dir():
            _err("schema", "not a directory: %s" % a.dir)
            return 1
        snaps = lp.load_series(a.dir)
        src = "dir"
    else:
        gs = _lane("gitstate")
        store = a.state or _default_store(_repo_top())
        snaps = _state_snaps(gs, store, 50)
        src = "state"
    findings = lp.detect(snaps, window_s=a.window, min_restarts=a.min)
    if a.format in ("text", "md"):
        for f in findings:
            print("%s %s restarts=%s" % (f.get("error_class", "?").upper(),
                                         f.get("key"), f.get("restarts")))
    else:
        _emit({"ok": not findings, "source": src, "snaps_loaded": len(snaps),
               "findings": findings})
    return _finding_exit(findings)


def cmd_inspect(a):
    m = _lane("modules")
    _emit(m.inspect(a.pid))
    return 0


def cmd_commit_state(a):
    col, gs = _lane("collect"), _lane("gitstate")
    snap = col.collect(scope=a.scope)
    repo = a.repo or _repo_top()
    store = a.store or _default_store(repo)
    prev = []
    if Path(store).is_dir():
        try:
            prev = _state_snaps(gs, store, 20)
        except Exception:  # noqa: BLE001 - store unreadable: treat as no history
            prev = []
    dmod, lmod = _try_lane("diff"), _try_lane("loops")
    d = dmod.diff(prev[0], snap) if (prev and dmod) else None
    findings = lmod.detect(prev + [snap]) if lmod else []
    res = gs.commit_state(snap, repo, store_dir=store, message=a.message,
                          diff_summary=(d or {}).get("summary"))
    _emit({"ok": True, "commit": res.get("commit"),
           "unchanged": res.get("unchanged"), "files": res.get("files"),
           "branch": res.get("branch"), "diff": d, "loops": findings})
    return _finding_exit(findings)


def cmd_state_log(a):
    gs = _lane("gitstate")
    _emit({"ok": True, "store": _store(a), "entries": gs.log(_store(a), n=a.n)})
    return 0


def cmd_state_show(a):
    gs = _lane("gitstate")
    _emit(gs.show(_store(a), a.rev))
    return 0


def cmd_own(a):
    g = _lane("guard")
    if a.own_cmd == "add":
        out = g.own_add(a.pid, note=a.note or "")
        _emit(out if isinstance(out, dict) else {"ok": True, "entry": out})
        return 0 if (not isinstance(out, dict) or out.get("ok", True)) else 2
    _emit({"ok": True, "entries": g.own_list()})
    return 0


def cmd_kill(a):
    g = _lane("guard")
    plan = g.kill(a.pid, execute=a.execute, tree=a.tree)
    refused = plan.get("refused") or []
    _emit({"ok": not refused, **plan})
    return 2 if refused else 0


def cmd_doctor(a):
    try:
        import psutil  # noqa: F401
        has_psutil = True
    except Exception:  # noqa: BLE001
        has_psutil = False
    try:
        cp = subprocess.run(["git", "--version"], capture_output=True,
                            text=True, timeout=10)
        git_ok = cp.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        git_ok = False
    store = _store(a)
    lanes = {n: ((_pex_root() / f / m).is_file()) for n, (f, m) in LANES.items()}
    admin = None
    try:
        import ctypes
        admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        pass
    ok = has_psutil and git_ok
    _emit({"ok": ok, "psutil": has_psutil, "git": git_ok,
           "store": store, "store_present": Path(store).is_dir(),
           "lanes": lanes, "admin": admin})
    return 0 if ok else 2


# --- parser -----------------------------------------------------------------
def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--format", choices=("json", "text", "md"),
                        default=None, help="stdout format (default json)")
    p = argparse.ArgumentParser(
        prog="pex", description=__doc__, parents=[common],
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="verb")

    def _fmt_args(args):
        if getattr(args, "format", None) is None:
            args.format = "json"
        return args

    s = sub.add_parser("snapshot", parents=[common], help="collect a live snapshot")
    s.add_argument("--scope", choices=("dev", "all"), default="dev")
    s.add_argument("--out", metavar="F", help="also write snapshot JSON to F")
    s.set_defaults(func=cmd_snapshot)

    s = sub.add_parser("tree", parents=[common], help="process tree")
    s.add_argument("--pid", type=int, metavar="N", help="subtree rooted at pid N")
    s.add_argument("--name", metavar="X", help="keep names containing X + ancestors")
    s.add_argument("--depth", type=int, metavar="D", help="print at most D levels")
    s.add_argument("--from", dest="from_path", metavar="F", help="snapshot JSON (default live)")
    s.add_argument("--scope", choices=("dev", "all"), default="dev")
    s.set_defaults(func=cmd_tree)

    s = sub.add_parser("ports", parents=[common], help="port usage")
    s.add_argument("--listen", action="store_true", help="listening sockets only")
    s.add_argument("--from", dest="from_path", metavar="F")
    s.add_argument("--scope", choices=("dev", "all"), default="dev")
    s.set_defaults(func=cmd_ports)

    s = sub.add_parser("who-owns", parents=[common], help="who owns a port")
    s.add_argument("port", type=int)
    s.add_argument("--from", dest="from_path", metavar="F")
    s.add_argument("--scope", choices=("dev", "all"), default="dev")
    s.set_defaults(func=cmd_who_owns)

    s = sub.add_parser("diff", parents=[common], help="diff two snapshots")
    s.add_argument("a", help="a.json | rev | live")
    s.add_argument("b", help="b.json | rev | live")
    s.add_argument("--store", metavar="S", help="state store dir for revs")
    s.set_defaults(func=cmd_diff)

    s = sub.add_parser("loops", parents=[common], help="restart-loop / zombie detection")
    src = s.add_mutually_exclusive_group()
    src.add_argument("--dir", metavar="D", help="dir of snapshot *.json/*.ndjson")
    src.add_argument("--state", metavar="S", nargs="?", const="",
                     help="read snapshots from state store (default store if bare)")
    s.add_argument("--window", type=float, default=600.0)
    s.add_argument("--min", dest="min", type=int, default=3)
    s.set_defaults(func=cmd_loops)

    s = sub.add_parser("inspect", parents=[common], help="inspect one pid (modules lane)")
    s.add_argument("pid", type=int)
    s.set_defaults(func=cmd_inspect)

    s = sub.add_parser("commit-state", parents=[common],
                       help="snapshot + diff vs last + commit to state store")
    s.add_argument("--scope", choices=("dev", "all"), default="dev")
    s.add_argument("--repo", metavar="R")
    s.add_argument("--store", metavar="S")
    s.add_argument("-m", dest="message", metavar="MSG")
    s.set_defaults(func=cmd_commit_state)

    s = sub.add_parser("state-log", parents=[common], help="state store log")
    s.add_argument("-n", type=int, default=20)
    s.add_argument("--store", metavar="S")
    s.set_defaults(func=cmd_state_log)

    s = sub.add_parser("state-show", parents=[common], help="snapshot at rev")
    s.add_argument("rev")
    s.add_argument("--store", metavar="S")
    s.set_defaults(func=cmd_state_show)

    s = sub.add_parser("own", parents=[common], help="ownership ledger")
    osub = s.add_subparsers(dest="own_cmd")
    oa = osub.add_parser("add", parents=[common], help="record an owned pid")
    oa.add_argument("pid", type=int)
    oa.add_argument("--note", metavar="X", default="")
    ol = osub.add_parser("list", parents=[common], help="list owned pids")
    ol.set_defaults(_own_list=True)
    s.set_defaults(func=cmd_own)

    s = sub.add_parser("kill", parents=[common], help="guarded kill (dry-run default)")
    s.add_argument("pid", type=int)
    s.add_argument("--execute", action="store_true")
    s.add_argument("--tree", action="store_true")
    s.set_defaults(func=cmd_kill)

    s = sub.add_parser("doctor", parents=[common], help="environment check")
    s.add_argument("--store", metavar="S")
    s.set_defaults(func=cmd_doctor)

    p.set_defaults(_fmt=_fmt_args)
    return p


def main(argv=None):
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:  # noqa: BLE001
        pass
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "verb", None):
        parser.print_help()
        return 0
    if getattr(args, "format", None) is None:
        args.format = "json"
    try:
        return args.func(args)
    except LaneMissing as exc:
        _err("crash", "lane %s missing" % exc)
        return 1
    except ValueError as exc:
        _err("schema", exc)
        return 1
    except Exception as exc:  # noqa: BLE001
        klass = getattr(exc, "error_class", "crash")
        if klass not in ERR_CLASSES:
            klass = "crash"
        detail = str(exc) if hasattr(exc, "error_class") else type(exc).__name__
        _err(klass, detail)
        return ERR_EXIT.get(klass, 1)


if __name__ == "__main__":
    raise SystemExit(main())
