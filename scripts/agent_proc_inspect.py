#!/usr/bin/env python3
"""agent_proc_inspect.py — Agent-optimized Process & Port Inspector.

Wraps proc-toolkit/pex and proc-toolkit/re-got to give agents (Codex, Devin, agy, GrokBot)
a high-speed, 1-command interface for Windows process, port, and diagnostic inspection.

Key Features for Agents:
1. One-shot port owner lookup: `who-owns <port>` (e.g., 18180, 18181, 18790).
2. Token blowout protection: Summarizes enormous classpath/arguments (e.g. 25KB Java args)
   into a clean compact view by default; full details available via `--verbose`.
3. Windows console cp949 safety: Forces UTF-8 with error replacement to prevent encoding crashes.
4. Clean JSON output (`--json`, default) or 5-line handoff markdown (`--md`).
5. Process tree, listening ports, restart loops, dead PIDs, and diagnostic doctor.

Usage:
  python -B scripts/agent_proc_inspect.py who-owns 18180 [--md]
  python -B scripts/agent_proc_inspect.py ports [--listen]
  python -B scripts/agent_proc_inspect.py tree [--pid <pid>] [--depth <d>]
  python -B scripts/agent_proc_inspect.py doctor
  python -B scripts/agent_proc_inspect.py loops [--min <n>]
  python -B scripts/agent_proc_inspect.py deadpid

Exit Codes:
  0: Success / Target found
  2: Target not found (e.g. port free) or finding detected
  1: Usage or runtime error
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Dict, List, Optional

from zombie_process_detector import load_process_lease_records, process_lease_tags

# Enforce UTF-8 on Windows cp949 consoles and patch subprocess for cp949 decoding safety
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

os.environ["PYTHONUTF8"] = "1"
os.environ["PYTHONIOENCODING"] = "utf-8"

_orig_subprocess_run = subprocess.run


def _safe_subprocess_run(*args, **kwargs):
    if kwargs.get("text") and "encoding" not in kwargs:
        kwargs["encoding"] = "utf-8"
        kwargs["errors"] = "replace"
    return _orig_subprocess_run(*args, **kwargs)


subprocess.run = _safe_subprocess_run

SCRIPTS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPTS_DIR.parent
PEX_ROOT = PROJECT_ROOT / "proc-toolkit" / "pex"
RE_GOT_ROOT = PROJECT_ROOT / "proc-toolkit" / "re-got"

# Sensitive pattern masking
SECRET_MASK_RE = re.compile(
    r"(?i)(api[_-]?key|token|secret|password|bearer\s+)[:=\s]*([A-Za-z0-9_\-\.]{8,})"
)


def mask_sensitive(text: str) -> str:
    """Masks secret tokens in commandline and text."""
    return SECRET_MASK_RE.sub(r"\1: ***MASKED***", text)


def compact_cmdline(cmdline: List[str], max_len: int = 160) -> str:
    """Truncates verbose classpath and java arguments to prevent token blowout."""
    if not cmdline:
        return ""
    joined = " ".join(cmdline)
    joined = mask_sensitive(joined)
    
    # Classpath compression
    if "-cp " in joined or "-classpath " in joined:
        joined = re.sub(r"(-cp|-classpath)\s+[^\s]+", r"\1 [classpath: compressed]", joined)
        
    if len(joined) > max_len:
        return joined[:max_len] + "..."
    return joined


def _load_pex_lane(lane_name: str) -> Any:
    """Dynamically loads a lane from proc-toolkit/pex."""
    import importlib.util
    
    lane_map = {
        "collect": ("collect", "collector.py"),
        "tree": ("tree", "tree.py"),
        "ports": ("ports", "ports.py"),
        "loops": ("loops", "loops.py"),
        "diff": ("diff", "diff.py"),
        "doctor": ("cli", "pex.py"),
    }
    if lane_name not in lane_map:
        raise ValueError(f"Unknown pex lane: {lane_name}")
        
    folder, mod_file = lane_map[lane_name]
    path = PEX_ROOT / folder / mod_file
    if not path.is_file():
        raise FileNotFoundError(f"Lane file missing: {path}")
        
    spec = importlib.util.spec_from_file_location(f"pex_{lane_name}", path)
    if not spec or not spec.loader:
        raise ImportError(f"Cannot load spec for {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def cmd_who_owns(port: int, verbose: bool = False, md: bool = False, *,
                 port_lease_dir=None, scope_lease_dir=None) -> int:
    """Finds which process is listening on the given port."""
    try:
        col = _load_pex_lane("collect")
        ports_lane = _load_pex_lane("ports")
        snap = col.collect(scope="all")
        result = ports_lane.who_owns(snap, port)
    except Exception as exc:
        err = {"ok": False, "port": port, "error": str(exc)}
        print(json.dumps(err, ensure_ascii=False))
        return 1

    owners = result.get("owners", [])
    lease_records = (load_process_lease_records(port_lease_dir, scope_lease_dir)
                     if owners else {"pids": {}, "ports": {}})
    cleaned_owners = []
    for o in owners:
        cmd = o.get("cmdline") or []
        cleaned = {
            "pid": o.get("pid"),
            "name": o.get("name"),
            "state": result.get("state", "LISTEN"),
            "ancestors": o.get("ancestors", []),
            **process_lease_tags(o.get("pid"), lease_records["pids"], port, lease_records["ports"]),
        }
        if verbose:
            cleaned["cmdline"] = [mask_sensitive(c) for c in cmd]
        else:
            cleaned["cmd_summary"] = compact_cmdline(cmd)
        cleaned_owners.append(cleaned)

    payload = {
        "ok": bool(cleaned_owners),
        "port": port,
        "owners": cleaned_owners,
        "count": len(cleaned_owners),
    }

    if md:
        lines = [f"### Port {port} Owner Check"]
        if cleaned_owners:
            for o in cleaned_owners:
                lines.append(f"- **PID {o['pid']}** (`{o['name']}`): {o.get('cmd_summary', '')}")
                if o.get("ancestors"):
                    lines.append(f"  - Ancestors: `{' -> '.join(o['ancestors'])}`")
        else:
            lines.append(f"- Port {port} is FREE (No active listeners found).")
        print("\n".join(lines))
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))

    return 0 if cleaned_owners else 2


def cmd_ports(listen_only: bool = True, md: bool = False, *,
              port_lease_dir=None, scope_lease_dir=None) -> int:
    """Lists active ports."""
    try:
        col = _load_pex_lane("collect")
        ports_lane = _load_pex_lane("ports")
        snap = col.collect(scope="all")
        rows = ports_lane.ports(snap, listen_only=listen_only)
        conflicts = ports_lane.conflicts(snap) if hasattr(ports_lane, "conflicts") else []
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1

    simplified = []
    lease_records = (load_process_lease_records(port_lease_dir, scope_lease_dir)
                     if rows else {"pids": {}, "ports": {}})
    for r in rows:
        simplified.append({
            "port": r.get("lport"),
            "proto": r.get("proto"),
            "pid": r.get("pid"),
            "name": r.get("name"),
            **process_lease_tags(r.get("pid"), lease_records["pids"], r.get("lport"), lease_records["ports"]),
        })

    payload = {
        "ok": not conflicts,
        "ports": simplified,
        "conflicts": conflicts,
        "total": len(simplified),
    }

    if md:
        lines = [f"### Active Ports ({'Listen' if listen_only else 'All'})"]
        for s in simplified[:15]:
            lines.append(f"- Port `{s['port']}` ({s['proto']}): PID {s['pid']} (`{s['name']}`)")
        if len(simplified) > 15:
            lines.append(f"- ... and {len(simplified) - 15} more ports")
        if conflicts:
            lines.append(f"- **Conflicts**: {len(conflicts)} detected!")
        print("\n".join(lines))
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))

    return 0 if not conflicts else 2


def cmd_tree(pid: Optional[int] = None, depth: Optional[int] = None, md: bool = False, *,
             port_lease_dir=None, scope_lease_dir=None) -> int:
    """Renders or emits process tree."""
    try:
        col = _load_pex_lane("collect")
        tree_lane = _load_pex_lane("tree")
        snap = col.collect(scope="dev")
        if pid is not None:
            tree = tree_lane.subtree(snap, pid)
        else:
            tree = tree_lane.build_tree(snap)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1

    if md or not pid:
        rendered = tree_lane.render_text(tree, max_depth=depth or 3)
        print(rendered)
        return 0
    else:
        lease_records = load_process_lease_records(port_lease_dir, scope_lease_dir)
        nodes = list(tree["roots"])
        while nodes:
            node = nodes.pop()
            node.update(process_lease_tags(node["pid"], lease_records["pids"]))
            nodes.extend(node["children"])
        print(json.dumps(tree, ensure_ascii=False, indent=2))
        return 0


def cmd_doctor() -> int:
    """Inspects underlying environment and pex lanes."""
    status = {
        "ok": True,
        "project_root": str(PROJECT_ROOT),
        "pex_root": str(PEX_ROOT),
        "re_got_root": str(RE_GOT_ROOT),
        "pex_present": PEX_ROOT.is_dir(),
        "re_got_present": RE_GOT_ROOT.is_dir(),
        "psutil": False,
    }
    try:
        import psutil
        status["psutil"] = True
        status["psutil_version"] = psutil.__version__
    except ImportError:
        status["psutil"] = False

    # Check key lanes
    lanes = {}
    for l in ("collect", "ports", "tree", "loops"):
        try:
            _load_pex_lane(l)
            lanes[l] = True
        except Exception:
            lanes[l] = False
    status["lanes"] = lanes
    status["ok"] = status["psutil"] and all(lanes.values())

    print(json.dumps(status, ensure_ascii=False, indent=2))
    return 0 if status["ok"] else 1


def cmd_loops(snapshot_dir: Optional[str] = None, window_s: float = 600.0,
              min_restarts: int = 3, md: bool = False) -> int:
    """Detects restart/crash loops and zombie residues over a snapshot series.

    With --dir, reads a pex snapshot series via loops.load_series. Without it,
    falls back to a single live collect (zombie/schema findings still apply).
    """
    try:
        loops_lane = _load_pex_lane("loops")
        snaps: List[Dict[str, Any]] = []
        source = "live"
        if snapshot_dir:
            dir_path = Path(snapshot_dir)
            if not dir_path.is_dir():
                print(json.dumps({"ok": False, "error": f"not a directory: {snapshot_dir}"},
                                 ensure_ascii=False))
                return 1
            snaps = loops_lane.load_series(str(dir_path))
            source = "dir"
        if not snaps:
            col = _load_pex_lane("collect")
            snaps = [col.collect(scope="all")]
        findings = loops_lane.detect(snaps, window_s=window_s, min_restarts=min_restarts)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1

    compact = [{
        "error_class": f.get("error_class"),
        "key": f.get("key"),
        "name": f.get("name"),
        "restarts": f.get("restarts"),
        "period_s": f.get("period_s"),
        "score": f.get("score"),
    } for f in findings]
    payload = {
        "ok": not findings,
        "source": source,
        "snaps_loaded": len(snaps),
        "window_s": window_s,
        "min_restarts": min_restarts,
        "findings": compact,
        "count": len(compact),
    }

    if md:
        lines = ["### Process Restart-Loop Check"]
        if compact:
            for f in compact[:10]:
                lines.append(
                    f"- **{f['error_class']}** `{f['name'] or f['key']}`: "
                    f"restarts={f['restarts']} score={f['score']}"
                )
            if len(compact) > 10:
                lines.append(f"- ... and {len(compact) - 10} more findings")
        else:
            lines.append("- No restart loops or zombie processes detected.")
        print("\n".join(lines))
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))

    return 0 if not findings else 2


def cmd_deadpid() -> int:
    """Checks for dead PIDs or orphan lock residues using re-got deadpid probe if available."""
    deadpid_script = RE_GOT_ROOT / "probes" / "deadpid" / "probe.py"
    if not deadpid_script.is_file():
        # Fallback inline deadpid check
        print(json.dumps({"ok": True, "probe": "deadpid", "status": "no_re_got_probe"}, ensure_ascii=False))
        return 0
    import subprocess
    cmd = [sys.executable, "-B", str(deadpid_script), "--live", "--out", str(PROJECT_ROOT / "var" / "tmp_deadpid")]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    out_file = PROJECT_ROOT / "var" / "tmp_deadpid" / "probe.json"
    if out_file.is_file():
        data = json.loads(out_file.read_text(encoding="utf-8", errors="ignore"))
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0 if data.get("ok", True) else 2
    print(json.dumps({"ok": False, "raw": proc.stdout or proc.stderr}, ensure_ascii=False))
    return 1


def cmd_eye(view: str, target_id: str, port: int, since_seq: int, refresh: bool, cap_bytes: int) -> int:
    """Query unified singleflight Agent Eye observation store (<10ms cached, zero redundant full scans)."""
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    from scripts.orch.eye import query_eye
    out = query_eye(
        view,
        target_id=target_id,
        port=port,
        since_seq=since_seq,
        force_refresh=refresh,
        cap_bytes=cap_bytes,
        repo_root=PROJECT_ROOT,
    )
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok", True) else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="agent_proc_inspect.py — Agent-optimized Process & Port Inspector"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # who-owns
    p_owns = sub.add_parser("who-owns", help="Check which process owns a port")
    p_owns.add_argument("port", type=int, help="Port number (e.g. 18180)")
    p_owns.add_argument("--verbose", action="store_true", help="Include full commandline arguments")
    p_owns.add_argument("--md", action="store_true", help="Print in markdown summary format")

    # ports
    p_ports = sub.add_parser("ports", help="List active ports and owners")
    p_ports.add_argument("--listen", action="store_true", default=True, help="List only LISTEN ports (default: true)")
    p_ports.add_argument("--all", dest="listen", action="store_false", help="List all connections")
    p_ports.add_argument("--md", action="store_true", help="Print in markdown summary format")

    # tree
    p_tree = sub.add_parser("tree", help="Render process tree")
    p_tree.add_argument("--pid", type=int, default=None, help="Root PID for subtree")
    p_tree.add_argument("--depth", type=int, default=3, help="Max depth (default: 3)")
    p_tree.add_argument("--md", action="store_true", help="Print in markdown format")

    # doctor
    sub.add_parser("doctor", help="Check process tools health and availability")

    # loops
    p_loops = sub.add_parser("loops", help="Detect process restart/crash loops")
    p_loops.add_argument("--dir", dest="snapshot_dir", default=None,
                         help="Directory of snapshot *.json/*.ndjson files (default: live collect)")
    p_loops.add_argument("--window", type=float, default=600.0,
                         help="Restart counting window in seconds (default: 600)")
    p_loops.add_argument("--min", dest="min_restarts", type=int, default=3,
                         help="Minimum restarts to flag (default: 3)")
    p_loops.add_argument("--md", action="store_true", help="Print in markdown summary format")

    # deadpid
    sub.add_parser("deadpid", help="Probe dead PID / orphan process leaks")

    # eye (unified singleflight observation store)
    p_eye = sub.add_parser("eye", help="Query shared singleflight Agent Eye store (summary/admission/agent/task/port/delta/server-guard)")
    p_eye.add_argument("view", nargs="?", default="summary",
                       choices=("summary", "admission", "agent", "task", "port", "delta", "server-guard"))
    p_eye.add_argument("--id", default="", help="Agent, worker, session, or run ID")
    p_eye.add_argument("--port", type=int, default=0, help="Port number")
    p_eye.add_argument("--since-seq", type=int, default=0, help="Baseline snapshotSeq for delta")
    p_eye.add_argument("--refresh", action="store_true", help="Force singleflight refresh")
    p_eye.add_argument("--cap-bytes", type=int, default=3200, help="UTF-8 byte budget")

    args = parser.parse_args()

    if args.command == "who-owns":
        return cmd_who_owns(args.port, verbose=args.verbose, md=args.md)
    elif args.command == "ports":
        return cmd_ports(listen_only=args.listen, md=args.md)
    elif args.command == "tree":
        return cmd_tree(pid=args.pid, depth=args.depth, md=args.md)
    elif args.command == "doctor":
        return cmd_doctor()
    elif args.command == "loops":
        return cmd_loops(snapshot_dir=args.snapshot_dir, window_s=args.window,
                         min_restarts=args.min_restarts, md=args.md)
    elif args.command == "deadpid":
        return cmd_deadpid()
    elif args.command == "eye":
        return cmd_eye(args.view, args.id, args.port, args.since_seq, args.refresh, args.cap_bytes)
    return 1


if __name__ == "__main__":
    sys.exit(main())
