"""pex tree - parent/child process tree (Process Explorer left pane).

Public API:
  build_tree(snap) -> {"roots":[node], "orphans":[uid]}
      node = {"uid","pid","name","ppid","create_time","rss_mb","cpu_pct","children":[node]}.
      Orphan = ppid absent from snap, no non-self proc with that pid, or every parent
      candidate has create_time > child create_time (PID reuse). Orphans stay visible
      as roots. Cycle-safe: unvisited cycle members are surfaced as orphan roots.
  render_text(tree, max_depth=None) -> str
      ASCII pstree-style: "|-" mid child, "\\-" last child; line
      "<pid> <name> <rss_mb>MB [<cpu>%]" ("-" / "[-]" when the metric is null).
      Deterministic: children and roots sorted by (pid, create_time, uid).
      max_depth counts printed levels from 1 (1 = roots only); None = unlimited.
  subtree(snap, pid) -> {"roots":[node],"orphans":[uid]}
      The tree rooted at the newest proc with that pid; empty when pid absent.
  ancestors(snap, pid) -> [proc]  parent-first, every valid ancestor including the
      chain's orphan root (the proc whose own parent is unresolvable).
  filter_name(tree, substr) -> tree  keeps case-insensitive name matches + ancestors.

CLI: tree.py --from snap.json [--pid N] [--name X] [--depth D] [--json]
      (--from omitted -> live collect via the sibling collect lane when present)
Schema/malformed input prints {"ok":false,"error_class":"schema",...} and exits 0.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import sys


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _ct_key(proc):
    ct = proc.get("create_time")
    return float(ct) if _is_num(ct) else float("-inf")


def _procs(snap):
    if not isinstance(snap, dict):
        return []
    return [p for p in snap.get("procs") or []
            if isinstance(p, dict) and _is_int(p.get("pid"))]


def _by_pid(procs):
    out = {}
    for p in procs:
        out.setdefault(p["pid"], []).append(p)
    for group in out.values():
        group.sort(key=_ct_key)
    return out


def _resolve_parent(by_pid, proc):
    """Newest proc with pid==ppid that is not the child itself and whose
    create_time (when both known) is <= the child's; None -> orphan."""
    ppid = proc.get("ppid")
    if not _is_int(ppid) or ppid == 0:
        return None
    best = None
    for cand in by_pid.get(ppid, []):
        if cand is proc or cand.get("uid") == proc.get("uid"):
            continue
        c_ct, p_ct = proc.get("create_time"), cand.get("create_time")
        if _is_num(c_ct) and _is_num(p_ct) and p_ct > c_ct:
            continue  # PID reuse: this incarnation is younger than the child
        if best is None or _ct_key(cand) >= _ct_key(best):
            best = cand
    return best


def _node(proc):
    return {"uid": proc.get("uid"), "pid": proc["pid"], "name": proc.get("name"),
            "ppid": proc.get("ppid"), "create_time": proc.get("create_time"),
            "rss_mb": proc.get("rss_mb"), "cpu_pct": proc.get("cpu_pct"),
            "children": []}


def _sort_key(node):
    ct = node.get("create_time")
    return (node.get("pid") or 0, ct if _is_num(ct) else float("-inf"),
            str(node.get("uid") or ""))


def build_tree(snap) -> dict:
    procs = _procs(snap)
    by_pid = _by_pid(procs)
    nodes = [_node(p) for p in procs]
    node_of = {id(p): n for p, n in zip(procs, nodes)}
    roots, orphans = [], []
    for p in procs:
        parent = _resolve_parent(by_pid, p)
        if parent is None:
            roots.append(node_of[id(p)])
            orphans.append(p.get("uid"))
        else:
            node_of[id(parent)]["children"].append(node_of[id(p)])
    # Cycle safety: nodes unreachable from any root sit in parent cycles.
    seen = set()
    stack = list(roots)
    while stack:
        n = stack.pop()
        if id(n) in seen:
            continue
        seen.add(id(n))
        stack.extend(n["children"])
    for n in sorted(nodes, key=_sort_key):
        if id(n) not in seen:
            roots.append(n)
            orphans.append(n["uid"])
            stack = [n]
            while stack:
                m = stack.pop()
                if id(m) in seen:
                    continue
                seen.add(id(m))
                stack.extend(m["children"])
    roots.sort(key=_sort_key)
    orphans.sort(key=lambda u: str(u or ""))
    for n in nodes:
        n["children"].sort(key=_sort_key)
    return {"roots": roots, "orphans": orphans}


def _fmt(node) -> str:
    rss = node.get("rss_mb")
    cpu = node.get("cpu_pct")
    return "%s %s %s %s" % (
        node.get("pid"), node.get("name") or "?",
        ("%gMB" % rss) if _is_num(rss) else "-",
        ("[%g%%]" % cpu) if _is_num(cpu) else "[-]")


def render_text(tree, max_depth=None) -> str:
    lines = []
    roots = (tree or {}).get("roots") if isinstance(tree, dict) else None
    if not roots:
        return ""
    if max_depth is not None and (not _is_int(max_depth) or max_depth < 1):
        return ""
    seen = set()
    stack = [(n, "", True, 1) for n in reversed(roots)]
    while stack:
        node, prefix, is_last, depth = stack.pop()
        if id(node) in seen or (max_depth is not None and depth > max_depth):
            continue
        seen.add(id(node))
        if depth == 1:
            line, child_prefix = prefix + _fmt(node), prefix
        else:
            line = prefix + ("\\- " if is_last else "|- ") + _fmt(node)
            child_prefix = prefix + ("   " if is_last else "|  ")
        lines.append(line)
        for i, c in enumerate(reversed(node["children"])):
            stack.append((c, child_prefix, i == 0, depth + 1))
    return "\n".join(lines)


def _pick_proc(snap, pid):
    cands = _by_pid(_procs(snap)).get(pid)
    return cands[-1] if cands else None  # newest create_time


def _find_node(roots, proc):
    stack = list(roots or [])
    while stack:
        n = stack.pop()
        if n.get("uid") is not None and n["uid"] == proc.get("uid"):
            return n
        stack.extend(n["children"])
    return None


def subtree(snap, pid) -> dict:
    out = {"roots": [], "orphans": []}
    if not _is_int(pid):
        return out
    proc = _pick_proc(snap, pid)
    if proc is None:
        return out
    tree = build_tree(snap)
    node = _find_node(tree["roots"], proc)
    if node is None:
        return out
    out["roots"] = [node]
    if proc.get("uid") in (tree.get("orphans") or []):
        out["orphans"] = [proc.get("uid")]
    return out


def ancestors(snap, pid) -> list:
    proc = _pick_proc(snap, pid) if _is_int(pid) else None
    if proc is None:
        return []
    by_pid = _by_pid(_procs(snap))
    chain, seen = [], {proc.get("uid"), id(proc)}
    cur = proc
    while True:
        parent = _resolve_parent(by_pid, cur)
        if parent is None or id(parent) in seen:
            return chain
        chain.append(parent)
        seen.add(id(parent))
        cur = parent


def filter_name(tree, needle) -> dict:
    """Keep nodes whose name contains needle (case-insensitive) plus ancestors."""
    out = {"roots": [], "orphans": []}
    if not isinstance(tree, dict) or needle is None:
        return out
    keep = set()

    def visit(node):
        hit = str(needle).lower() in str(node.get("name") or "").lower()
        node["children"] = [c for c in node["children"] if visit(c)]
        if hit or node["children"]:
            keep.add(node.get("uid"))
            return True
        return False

    out["roots"] = [r for r in tree.get("roots") or [] if visit(r)]
    out["orphans"] = [u for u in tree.get("orphans") or [] if u in keep]
    return out


def _prune_depth(node, depth, max_depth):
    if max_depth is not None and depth >= max_depth:
        node["children"] = []
    else:
        for c in node["children"]:
            _prune_depth(c, depth + 1, max_depth)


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
        except Exception:  # noqa: BLE001 - broken sibling lane must not break tree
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
    if not isinstance(snap, dict) or not isinstance(snap.get("procs"), list):
        return snap, ["schema: expected pex.snapshot/1 object with procs list"]
    return snap, []


def _emit_error(klass, detail, errors=None):
    print(json.dumps({"ok": False, "error_class": str(klass),
                      "detail": str(detail)[:300],
                      "errors": list(errors or [])[:20]}, ensure_ascii=True))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--from", dest="from_path", metavar="F",
                        help="snapshot JSON to read (default: live collect via collect lane)")
    parser.add_argument("--pid", type=int, metavar="N",
                        help="show only the subtree rooted at pid N")
    parser.add_argument("--name", metavar="X",
                        help="keep processes whose name contains X plus their ancestors")
    parser.add_argument("--depth", type=int, metavar="D",
                        help="print at most D levels (1 = roots only)")
    parser.add_argument("--json", action="store_true",
                        help="emit the tree structure as JSON instead of text")
    args = parser.parse_args(argv)

    if args.from_path:
        snap, errs = _load_snapshot(args.from_path)
    else:
        if _COLLECT is None or not callable(getattr(_COLLECT, "collect", None)):
            _emit_error("schema", "no --from and collect lane unavailable")
            return 0
        try:
            snap, errs = _COLLECT.collect(scope="dev"), []
        except Exception as exc:  # noqa: BLE001
            _emit_error("crash", "collect failed (%s)" % type(exc).__name__)
            return 0
    if snap is None or errs:
        _emit_error("schema", "invalid snapshot input", errs)
        return 0

    tree = subtree(snap, args.pid) if args.pid is not None else build_tree(snap)
    if args.name is not None:
        tree = filter_name(tree, args.name)
    if args.depth is not None:
        for r in tree["roots"]:
            _prune_depth(r, 1, args.depth)
    if args.json:
        print(json.dumps(tree, ensure_ascii=True))
    else:
        out = render_text(tree, max_depth=args.depth)
        if out:
            print(out)
    if args.pid is not None and not tree["roots"]:
        print("tree: pid %s not found" % args.pid, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
