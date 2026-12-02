"""pex diff - snapshot-vs-snapshot diff keyed by uid (a git-diff of process state).

Public API:
  diff(a, b, cpu_delta=20.0, rss_delta_mb=200.0, all_conns=False) -> {
      "started":[proc], "exited":[proc],
      "changed":[{"uid","pid","name","field","old","new"}],
      "ports_opened":[conn_row], "ports_closed":[conn_row],
      "summary":"+N -M ~K ports +x -y"}
    Keyed by uid (pid + create_time), so a restarted process with the same
    pid but a new create_time counts as exited + started. Changed fields:
    cpu_pct beyond cpu_delta, rss_mb beyond rss_delta_mb, status value,
    threads +-50%, handles +-50%. Ports are keyed (pid,proto,lport,raddr,
    rport,state); only state=LISTEN rows are compared unless all_conns=True.
  render_md(d) -> str : markdown report (summary + tables).

CLI: diff.py A.json B.json [--md] [--all-conns] [--cpu-delta F] [--rss-delta-mb F]
Exit codes: 0 ok; 2 malformed input (error_class schema); 1 unreadable input.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

LISTEN = "LISTEN"


# --- snapshot access ---------------------------------------------------------
def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _procs_by_uid(snap):
    out = {}
    if isinstance(snap, dict):
        for p in snap.get("procs") or []:
            if not isinstance(p, dict):
                continue
            uid = p.get("uid")
            if not uid and _is_int(p.get("pid")):
                uid = "%s@" % p["pid"]
            if uid:
                out.setdefault(str(uid), p)
    return out


def _procs_by_pid(snap):
    out = {}
    if isinstance(snap, dict):
        for p in snap.get("procs") or []:
            if isinstance(p, dict) and _is_int(p.get("pid")):
                out[p["pid"]] = p
    return out


def _pid_sort(pid):
    return pid if _is_int(pid) else (1 << 31)


def _proc_sort(p):
    return (_pid_sort(p.get("pid")), str(p.get("uid") or ""))


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# --- change predicates -------------------------------------------------------
def _delta_changed(old, new, delta):
    """True when |new-old| exceeds delta; a one-sided null also counts."""
    o, n = _num(old), _num(new)
    if o is None or n is None:
        return old != new
    return abs(n - o) > delta


def _half_changed(old, new):
    """True when new moves beyond +-50% of old (threads/handles)."""
    o, n = _num(old), _num(new)
    if o is None or n is None:
        return old != new
    if o == 0:
        return n != 0
    return n > o * 1.5 or n < o * 0.5


def _chg(proc, field, old, new):
    return {"uid": proc.get("uid"), "pid": proc.get("pid"),
            "name": proc.get("name"), "field": field,
            "old": old, "new": new}


# --- ports -------------------------------------------------------------------
def _conn_key(c):
    return (c.get("pid") if _is_int(c.get("pid")) else 0,
            str(c.get("proto") or ""),
            c.get("lport") if _is_int(c.get("lport")) else -1,
            str(c.get("raddr") or ""),
            c.get("rport") if _is_int(c.get("rport")) else -1,
            str(c.get("state") or "").upper())


def _conn_map(snap, all_conns):
    out = {}
    if isinstance(snap, dict):
        for c in snap.get("conns") or []:
            if not isinstance(c, dict):
                continue
            if not all_conns and str(c.get("state") or "").upper() != LISTEN:
                continue
            out.setdefault(_conn_key(c), c)
    return out


def _conn_row(c, by_pid):
    pid = c.get("pid")
    proc = by_pid.get(pid) if _is_int(pid) else None
    if proc is None:
        name = "unknown" if _is_int(pid) and pid != 0 else "System/unknown"
        uid = None
    else:
        name = proc.get("name") or "unknown"
        uid = proc.get("uid")
    return {"pid": pid, "uid": uid, "name": name,
            "proto": c.get("proto"), "lport": c.get("lport"),
            "laddr": c.get("laddr"), "state": c.get("state"),
            "raddr": c.get("raddr"), "rport": c.get("rport")}


def _conn_sort(row):
    return (row["lport"] if _is_int(row["lport"]) else (1 << 31),
            _pid_sort(row["pid"]), str(row["proto"] or ""))


# --- public API --------------------------------------------------------------
def diff(a, b, cpu_delta: float = 20.0, rss_delta_mb: float = 200.0,
         all_conns: bool = False) -> dict:
    """Diff two pex.snapshot/1 dicts, keyed by uid. See module docstring."""
    pa, pb = _procs_by_uid(a), _procs_by_uid(b)
    started = sorted((p for uid, p in pb.items() if uid not in pa), key=_proc_sort)
    exited = sorted((p for uid, p in pa.items() if uid not in pb), key=_proc_sort)

    changed = []
    for uid in sorted(set(pa) & set(pb), key=lambda u: _proc_sort(pb[u])):
        old, new = pa[uid], pb[uid]
        for field, pred in (
                ("cpu_pct", lambda o, n: _delta_changed(o, n, cpu_delta)),
                ("rss_mb", lambda o, n: _delta_changed(o, n, rss_delta_mb)),
                ("status", lambda o, n: o != n),
                ("threads", _half_changed),
                ("handles", _half_changed)):
            if pred(old.get(field), new.get(field)):
                changed.append(_chg(new, field, old.get(field), new.get(field)))

    ca, cb = _conn_map(a, all_conns), _conn_map(b, all_conns)
    a_by_pid, b_by_pid = _procs_by_pid(a), _procs_by_pid(b)
    ports_opened = sorted((_conn_row(cb[k], b_by_pid) for k in cb if k not in ca),
                          key=_conn_sort)
    ports_closed = sorted((_conn_row(ca[k], a_by_pid) for k in ca if k not in cb),
                          key=_conn_sort)

    return {"started": started, "exited": exited, "changed": changed,
            "ports_opened": ports_opened, "ports_closed": ports_closed,
            "summary": "+%d -%d ~%d ports +%d -%d" % (
                len(started), len(exited), len(changed),
                len(ports_opened), len(ports_closed))}


def _fmt(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _proc_table(title, procs):
    procs = procs or []
    out = ["### %s (%d)" % (title, len(procs)), ""]
    if procs:
        out += ["| pid | name | uid | status | cpu_pct | rss_mb |",
                "|---|---|---|---|---|---|"]
        for p in procs:
            out.append("| %s | %s | %s | %s | %s | %s |" % (
                _fmt(p.get("pid")), p.get("name") or "", p.get("uid") or "",
                _fmt(p.get("status")), _fmt(p.get("cpu_pct")),
                _fmt(p.get("rss_mb"))))
    else:
        out.append("_(none)_")
    out.append("")
    return out


def _conn_table(title, rows):
    rows = rows or []
    out = ["### %s (%d)" % (title, len(rows)), ""]
    if rows:
        out += ["| proto | laddr | lport | state | pid | name |",
                "|---|---|---|---|---|---|"]
        for r in rows:
            out.append("| %s | %s | %s | %s | %s | %s |" % (
                r["proto"] or "", r["laddr"] or "", _fmt(r["lport"]),
                r["state"] or "", _fmt(r["pid"]), r["name"] or ""))
    else:
        out.append("_(none)_")
    out.append("")
    return out


def render_md(d) -> str:
    """Render a diff() result as a markdown report."""
    d = d or {}
    lines = ["## pex diff", "", "`%s`" % (d.get("summary") or ""), ""]
    lines += _proc_table("Started", d.get("started"))
    lines += _proc_table("Exited", d.get("exited"))
    ch = d.get("changed") or []
    lines += ["### Changed (%d)" % len(ch), ""]
    if ch:
        lines += ["| uid | name | field | old | new |", "|---|---|---|---|---|"]
        for c in ch:
            lines.append("| %s | %s | %s | %s | %s |" % (
                c.get("uid") or "", c.get("name") or "", c.get("field") or "",
                _fmt(c.get("old")), _fmt(c.get("new"))))
    else:
        lines.append("_(none)_")
    lines.append("")
    lines += _conn_table("Ports opened", d.get("ports_opened"))
    lines += _conn_table("Ports closed", d.get("ports_closed"))
    return "\n".join(lines).rstrip() + "\n"


# --- loading / validation ----------------------------------------------------
def validate(snap) -> list:
    """Minimal pex.snapshot/1 structural check -> list[str] error messages."""
    if not isinstance(snap, dict):
        return ["schema: expected pex.snapshot/1 object"]
    errs = []
    if snap.get("schema") not in (None, "pex.snapshot/1"):
        errs.append("schema: unexpected schema %r" % (snap.get("schema"),))
    procs = snap.get("procs")
    if not isinstance(procs, list):
        errs.append("schema: procs must be a list")
    else:
        for i, p in enumerate(procs[:200]):
            if not isinstance(p, dict) or not _is_int(p.get("pid")):
                errs.append("schema: procs[%d] missing int pid" % i)
                break
    conns = snap.get("conns")
    if conns is not None and not isinstance(conns, list):
        errs.append("schema: conns must be a list")
    return errs


def _load(path):
    """Return (snap_or_None, kind, errors). kind: ok|schema|unreadable."""
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except OSError as exc:
        return None, "unreadable", ["cannot read %s (%s)" % (path, type(exc).__name__)]
    try:
        snap = json.loads(text)
    except ValueError:
        return None, "schema", ["malformed JSON in %s" % path]
    errs = validate(snap)
    return snap, ("schema" if errs else "ok"), errs


# --- CLI ----------------------------------------------------------------------
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("a", help="older snapshot JSON path")
    parser.add_argument("b", help="newer snapshot JSON path")
    parser.add_argument("--md", action="store_true",
                        help="render a Markdown report instead of JSON")
    parser.add_argument("--all-conns", action="store_true",
                        help="diff all connections (default: LISTEN only)")
    parser.add_argument("--cpu-delta", type=float, default=20.0, metavar="F",
                        help="cpu_pct change threshold (default 20.0)")
    parser.add_argument("--rss-delta-mb", type=float, default=200.0, metavar="F",
                        help="rss_mb change threshold (default 200.0)")
    args = parser.parse_args(argv)

    snaps = []
    for path in (args.a, args.b):
        snap, kind, errs = _load(path)
        if kind == "unreadable":
            for e in errs:
                print("diff: %s" % e, file=sys.stderr)
            return 1
        if errs:
            for e in errs[:20]:
                print("schema: %s" % e, file=sys.stderr)
            return 2
        snaps.append(snap)

    d = diff(snaps[0], snaps[1], cpu_delta=args.cpu_delta,
             rss_delta_mb=args.rss_delta_mb, all_conns=args.all_conns)
    if args.md:
        sys.stdout.write(render_md(d))
    else:
        print(json.dumps(d, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
