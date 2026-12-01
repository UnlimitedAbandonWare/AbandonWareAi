#!/usr/bin/env python3
"""codex_tool_roi_audit.py - rank Codex plugins/MCP/builtin tools by ROI.

Aggregates (stdlib only, read-only): session tool calls/failures/wait churn
from ~/.codex/sessions rollout JSONL (item_completed items + response_item
call names); DEMO1-ROUTING-TABLE.md section-B policy flags; ~/.codex/config.toml
plugin/MCP enablement - STRUCTURE ONLY (table names + `enabled`; env/args/keys
are never stored or printed).

Actions per row: KEEP_CORE / BATCH_CONSOLIDATE / OFFLOAD_DEVIN / DISABLE_UNUSED.
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Shared cp949/long-path helpers stay a soft dependency: importing this module
# must never mutate sys.stdout/sys.stderr (pytest capture teardown crashes on
# the old io.TextIOWrapper rebind). UTF-8 setup runs inside main() only.
try:
    _scripts_dir = str(Path(__file__).resolve().parent)
    if _scripts_dir not in sys.path:
        sys.path.append(_scripts_dir)
    import cp949_encoding_guard as _cp949_guard
except Exception:
    _cp949_guard = None

SCHEMA = "awx.codex-tool-roi-audit.v1"
WAIT_TOOLS = {"wait", "sleep", "wait_agent", "wait_threads"}
OFFLOAD_TOOLS = {"spawn_agent", "send_message", "send_message_to_user_async",
                 "followup_task"}
RESEARCH_OFFLOAD = {"deepwiki", "exa", "openaiDeveloperDocs",
                    "awx-control-tower"}
SESSION_NAME_RE = re.compile(r"rollout-(\d{4})-(\d{2})-(\d{2})T")
SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]")
ENABLED_RE = re.compile(r"^\s*enabled\s*=\s*(true|false)", re.I)


def norm(name: str) -> str:
    return re.sub(r"[\s\-]+", "_", str(name or "").strip().lower())


def load_config(path: Path) -> dict:
    """Parse [plugins."n@market"]/[mcp_servers.n] headers + enabled only."""
    out = {"plugins": [], "mcp": [], "path": str(path), "found": path.is_file()}
    if not path.is_file():
        return out
    section, entry = "", None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = SECTION_RE.match(line)
        if m:
            section, entry = m.group(1).strip(), None
            pm = re.match(r'^plugins\."?([^"@]+)(?:@([^"]+))?"?$', section)
            sm = re.match(r'^mcp_servers\."?([^".]+)"?$', section)
            if pm:
                entry = {"name": pm.group(1), "marketplace": pm.group(2) or "",
                         "enabled": True, "declared": False}
                out["plugins"].append(entry)
            elif sm:
                entry = {"name": sm.group(1), "marketplace": "mcp",
                         "enabled": True, "declared": False}
                out["mcp"].append(entry)
            continue
        em = ENABLED_RE.match(line)
        if entry is not None and em:
            entry["enabled"], entry["declared"] = (em.group(1).lower()
                                                   == "true"), True
    return out


def iter_rollout_files(sessions_dir: Path, days: int, max_files: int):
    """rollout-YYYY-MM-DD*.jsonl dated within `days`, newest first."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).date()
    files = []
    if sessions_dir.is_dir():
        # scandir-based walk survives >260-char trees (WinError 3 MAX_PATH).
        walker = (_cp949_guard.safe_walk(sessions_dir, "rollout-*.jsonl")
                  if _cp949_guard is not None
                  else sessions_dir.rglob("rollout-*.jsonl"))
        for p in walker:
            m = SESSION_NAME_RE.search(p.name)
            if not m:
                continue
            try:
                d = datetime(int(m.group(1)), int(m.group(2)),
                             int(m.group(3))).date()
            except ValueError:
                continue
            if d >= cutoff:
                files.append((d, p))
    files.sort(key=lambda t: (t[0], t[1].name), reverse=True)
    return [p for _d, p in files[:max(1, max_files)]]


def _item_key(item: dict):
    t = item.get("type")
    if t == "CommandExecution":
        return "exec"
    if t == "McpToolCall":
        return "mcp:" + norm(item.get("server"))
    if t == "CollabAgentToolCall":
        return norm(item.get("tool"))
    if t == "FileChange":
        return "file_change"
    return None


def _item_ms(item: dict, payload: dict) -> int:
    dur = item.get("duration") or {}
    if isinstance(dur, dict) and dur.get("secs") is not None:
        return int(dur.get("secs", 0)) * 1000 + int(dur.get("nanos", 0)) // 1_000_000
    s, e = payload.get("started_at_ms"), payload.get("completed_at_ms")
    return max(0, int(e) - int(s)) if isinstance(s, int) and isinstance(e, int) else 0


def scan_sessions(files) -> dict:
    """Per-tool counts; items carry status/duration, response_items carry names."""
    stats = collections.defaultdict(lambda: {
        "itemCalls": 0, "respCalls": 0, "failures": 0, "durationMs": 0,
        "mcpTools": collections.Counter()})
    scanned = 0
    for path in files:
        try:
            lines = path.read_text(encoding="utf-8",
                                   errors="replace").splitlines()
        except OSError:
            continue
        scanned += 1
        for line in lines:
            try:
                rec = json.loads(line)
            except (ValueError, TypeError):
                continue
            pay = rec.get("payload") or {}
            if rec.get("type") == "response_item" and pay.get("type") in (
                    "function_call", "custom_tool_call"):
                n = pay.get("name") or ""
                key = ("mcp:" + norm(n[5:].split("__")[0]) if n.startswith("mcp__")
                       else norm(n))
                stats[key]["respCalls"] += 1
            if rec.get("type") == "event_msg" and pay.get("type") == "item_completed":
                item = pay.get("item") or {}
                key = _item_key(item)
                if not key:
                    continue
                row = stats[key]
                row["itemCalls"] += 1
                row["durationMs"] += _item_ms(item, pay)
                if (item.get("status") == "failed"
                        or item.get("exit_code") not in (None, 0)):
                    row["failures"] += 1
                if key.startswith("mcp:"):
                    row["mcpTools"][item.get("tool") or "?"] += 1
    return {"tools": stats, "filesScanned": scanned}


def parse_routing_policy(path: Path, known_names) -> dict:
    """Section-B flags: off_default / mcp_disabled / duplicate pairs."""
    flags = {n: set() for n in known_names}
    pairs, found = [], False
    if not path.is_file():
        return {"flags": flags, "pairs": pairs, "found": False}
    text = path.read_text(encoding="utf-8", errors="replace")
    m = re.search(r"##\s*B\..*?(?=\n##\s|\Z)", text, re.S)
    if not m:
        return {"flags": flags, "pairs": pairs, "found": False}
    found = True
    for line in m.group(0).splitlines():
        names = [n for n in known_names
                 if re.search(r"(?<![\w@])" + re.escape(n) + r"(?![\w@])", line)]
        if not names:
            continue
        if "OFF" in line:
            for n in names:
                flags[n].add("off_default")
        if "\u2194" in line or "duplicate" in line.lower():
            for n in names:
                flags[n].add("duplicate")
            for chunk in line.split(","):
                pair = [n for n in names if n in chunk]
                if len(pair) == 2:
                    pair.sort(key=lambda n: chunk.find(n))
                    pairs.append(tuple(pair))
        for clause in re.split(r"[.。]", line):
            cn = [n for n in names
                  if re.search(r"(?<![\w@])" + re.escape(n) + r"(?![\w@])",
                               clause)]
            cn.sort(key=lambda n: clause.find(n))
            if "disabled" in clause:
                for n in cn:
                    flags[n].add("mcp_disabled")
            if re.search(r"(?<![비a-zA-Z])활성|통일|"
                         r"(?<![a-zA-Z])active(?![a-zA-Z])", clause) and cn:
                flags[cn[0]].add("designated")
                for n in cn[1:]:
                    flags[n].add("on_demand")
    return {"flags": flags, "pairs": pairs, "found": found}


def _usage(name: str, kind: str, stats: dict) -> dict:
    """Match a config entity to session tool keys (name or first token)."""
    n = norm(name)
    keys = {"mcp:" + n} if kind == "mcp" else set()
    t0 = next((t for t in re.split(r"[_:.\-]+", n) if len(t) >= 3), "")
    for key in stats["tools"]:
        if n in key or (t0 and t0 in key):
            keys.add(key)
    return keys


def build_rows(config: dict, stats: dict, policy: dict) -> list:
    rows = []
    known = {e["name"] for e in config["plugins"] + config["mcp"]}
    for kind, entries in (("plugin", config["plugins"]),
                          ("mcp", config["mcp"])):
        for e in entries:
            keys = _usage(e["name"], kind, stats)
            calls = sum(max(stats["tools"][k]["itemCalls"],
                            stats["tools"][k]["respCalls"]) for k in keys)
            fails = sum(stats["tools"][k]["failures"] for k in keys)
            waits = sum(max(stats["tools"][k]["itemCalls"],
                            stats["tools"][k]["respCalls"]) for k in keys
                        if k in WAIT_TOOLS or k.split(":")[-1] in WAIT_TOOLS)
            rows.append({"name": e["name"], "kind": kind,
                         "marketplace": e["marketplace"],
                         "enabled": e["enabled"], "configured": True,
                         "calls": calls, "failures": fails, "waitCalls": waits,
                         "policyFlags": sorted(policy["flags"].get(e["name"], [])),
                         "mcpTools": dict(stats["tools"].get(
                             "mcp:" + norm(e["name"]), {}).get("mcpTools", {}))})
    covered = {norm(e["name"]) for e in config["plugins"]}
    covered |= {"mcp:" + norm(e["name"]) for e in config["mcp"]}
    for key, s in stats["tools"].items():
        calls = max(s["itemCalls"], s["respCalls"])
        if calls == 0 or key in covered:
            continue
        rows.append({"name": key, "kind": "builtin" if not key.startswith("mcp:")
                     else "mcp-observed", "marketplace": "", "enabled": True,
                     "configured": False, "calls": calls,
                     "failures": s["failures"],
                     "waitCalls": calls if key in WAIT_TOOLS else 0,
                     "policyFlags": sorted(policy["flags"].get(key, [])),
                     "mcpTools": dict(s["mcpTools"])})
    return rows


def decide(row: dict, pairs: list):
    fl, n = set(row["policyFlags"]), row["name"]
    if fl & {"off_default", "mcp_disabled"}:
        note = "routing policy says off" if row["enabled"] else \
            "policy off; already disabled (compliant)"
        return "DISABLE_UNUSED", note
    if "designated" in fl:
        if row["enabled"]:
            return "KEEP_CORE", "policy-designated active tool"
        return "DISABLE_UNUSED", "policy-designated but disabled (drift)"
    if "duplicate" in fl:
        twin = next((b if a == n else a for a, b in pairs if n in (a, b)), "")
        return "BATCH_CONSOLIDATE", "duplicate pair; keep one of %s/%s" % (n, twin)
    if not row["enabled"]:
        return "DISABLE_UNUSED", "disabled or unconfigured"
    if row["calls"] == 0:
        return "REVIEW_IDLE", "enabled; no use observed in this sample"
    if n in RESEARCH_OFFLOAD:
        return "OFFLOAD_DEVIN", "research/delegation lane -> devin/glm route"
    if n in OFFLOAD_TOOLS:
        return "OFFLOAD_DEVIN", "collab/message churn -> devin_dispatch queue"
    if n in WAIT_TOOLS:
        return "BATCH_CONSOLIDATE", "wait-family churn; unify wait calls"
    if row["calls"] >= 5 and row["failures"] / row["calls"] > 0.4:
        return "BATCH_CONSOLIDATE", "high failure share; consolidate usage"
    return "KEEP_CORE", "in use" if row["calls"] else "core"


def score(row: dict, action: str) -> float:
    calls = row["calls"]
    failure_share = min(1.0, row["failures"] / calls) if calls else 0.0
    wait_share = min(1.0, row["waitCalls"] / calls) if calls else 0.0
    s = 50.0 - 25.0 * failure_share - 10.0 * wait_share
    s -= {"DISABLE_UNUSED": 25, "REVIEW_IDLE": 10, "BATCH_CONSOLIDATE": 10,
          "OFFLOAD_DEVIN": 5, "KEEP_CORE": 0}[action]
    if not row["enabled"]:
        s -= 5
    return round(max(0.0, min(100.0, s)), 1)


def build_report(args) -> dict:
    codex_home = Path(args.codex_home).expanduser()
    sessions_dir = Path(args.sessions_dir) if args.sessions_dir \
        else codex_home / "sessions"
    config = load_config(Path(args.config) if args.config
                         else codex_home / "config.toml")
    routing = Path(args.routing_table) if args.routing_table else \
        Path(__file__).resolve().parents[1] / "docs" / "agents-rules" / \
        "DEMO1-ROUTING-TABLE.md"
    files = iter_rollout_files(sessions_dir, args.days, args.max_files)
    stats = scan_sessions(files)
    known = {e["name"] for e in config["plugins"] + config["mcp"]}
    policy = parse_routing_policy(routing, known)
    rows = build_rows(config, stats, policy)
    for row in rows:
        row["action"], row["reason"] = decide(row, policy["pairs"])
        row["roiScore"] = score(row, row["action"])
    rows.sort(key=lambda r: (r["roiScore"], r["name"]))
    for i, row in enumerate(rows, 1):
        row["rank"] = i
    actions = collections.Counter(r["action"] for r in rows)
    return {"schema": SCHEMA, "meta": {
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "days": args.days, "maxFiles": args.max_files,
        "sessionsDir": str(sessions_dir), "filesScanned": stats["filesScanned"],
        "config": config["path"], "configFound": config["found"],
        "routingTable": str(routing), "policyFound": policy["found"]},
        "summary": {"rows": len(rows),
                    "totalCalls": sum(r["calls"] for r in rows),
                    "failures": sum(r["failures"] for r in rows),
                    "actions": dict(actions)},
        "rankings": rows}


def render_text(report: dict) -> str:
    lines = ["# codex tool ROI audit (%s)" % report["meta"]["generatedAt"],
             "files=%s calls=%s actions=%s" % (
                 report["meta"]["filesScanned"], report["summary"]["totalCalls"],
                 report["summary"]["actions"]), ""]
    for r in report["rankings"]:
        lines.append("%2d %-28s %-4s en=%s calls=%-4d fail=%-3d wait=%-3d "
                     "roi=%-5s %-18s %s" % (
                         r["rank"], r["name"][:28], r["kind"], r["enabled"],
                         r["calls"], r["failures"], r["waitCalls"],
                         r["roiScore"], r["action"],
                         ",".join(r["policyFlags"]) or r["reason"]))
    return "\n".join(lines)


def main(argv=None) -> int:
    if _cp949_guard is not None:
        _cp949_guard.ensure_utf8_streams()
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--max-files", type=int, default=40)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--codex-home", default=str(Path.home() / ".codex"))
    ap.add_argument("--sessions-dir", default="")
    ap.add_argument("--config", default="")
    ap.add_argument("--routing-table", default="")
    args = ap.parse_args(argv)
    report = build_report(args)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(render_text(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
