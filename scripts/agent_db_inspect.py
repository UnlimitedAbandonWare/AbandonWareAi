#!/usr/bin/env python3
"""agent_db_inspect.py - one-stop lightweight lmsdb/H2 diagnostic for agents.

A Codex/Devin/GrokBot/agy session runs this before/after work to answer
"is the DB there, who holds it, can I read it, how many rows" without
reading .env or spawning Gradle:

    status    db file exists/size/mtime, JVM lock probe, live HTTP reachability
    summary   row counts for agent-interest tables (administrators, users,
              lens_settings, nova_focus_profile, ...) via the best lane
    --md      either command prints a <=5-line markdown digest for handoff
              pastes instead of the default one-line JSON

Lanes (delegates to scripts/db_agent.py internals - no duplicated JDBC code):
    live-http : POST /api/internal/db/meta/query on the running server; the
                admin token is resolved by db_agent from env/var file only,
                never from argv, never printed
    file-jdbc : direct H2 open while the store is unlocked
    snapshot  : read-only copy of the locked store (--snapshot, default on;
                db_agent vibe-snapshot path)

Masking: every emitted payload passes mask_sensitive() - keys matching
password|secret|token|credential|api_key|apikey|rrn become "<7>...masked"
unless the key is metadata (tokenSource, passwordEnvSet, hashPrefix, ...).

stdlib only. Exit 0 = diagnosis completed (health lives in the fields);
2 = usage error; 5 = internal failure. Coexists with db_agent.py which
stays the SSOT for reads/writes; this script only inspects.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import socket
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import db_agent as da  # noqa: E402
from meta_display_db_export import (  # noqa: E402
    DEFAULT_BASE_URL, LIVE_API, check_sql, quote_ident)

# Agent-facing tables of interest: exact names + prefix families.
INTEREST_EXACT = {"administrators", "users", "lens_settings",
                  "nova_focus_profile", "focus_memory_fact"}
INTEREST_PREFIXES = ("conversate_", "chat_", "focus_", "nova_", "lens_",
                     "meta_", "durable_", "trace_", "rag_", "interview_")

# Masking: same column convention as db_agent.MASK_COLS_RE, but generic
# payload keys also carry metadata fields (tokenSource, passwordEnvSet,
# hashPrefix) that must NOT be masked - the META_SUFFIX_RE allowlist keeps them.
SENSITIVE_KEY_RE = da.MASK_COLS_RE
META_SUFFIX_RE = re.compile(
    r"(source|env|file|path|hint|reason|set|count|names?|prefix|status|"
    r"state|ok|exists|masked|type|list|check(?:ed)?|via|lane|url|table)$",
    re.IGNORECASE)

HTTP_TIMEOUT = 3
TCP_TIMEOUT = 1.5


def is_interest(name: str) -> bool:
    n = (name or "").lower()
    return n in INTEREST_EXACT or n.startswith(INTEREST_PREFIXES)


def human_size(n: int) -> str:
    f = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if f < 1024 or unit == "GB":
            return f"{f:.0f}B" if unit == "B" else f"{f:.1f}{unit}"
        f /= 1024.0
    return f"{f:.1f}GB"


def utc_iso(ts) -> str | None:
    if ts is None:
        return None
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def rel(p: str | Path) -> str:
    try:
        return Path(p).resolve().relative_to(ROOT).as_posix()
    except (OSError, ValueError):
        return str(p)


# ------------------------------------------------------------------ masking

def mask_sensitive(obj):
    """Recursively mask secret-looking values. Metadata keys (tokenSource,
    passwordEnvSet, hashPrefix, ...) are provenance, not secrets - kept."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            ks = str(k)
            if (SENSITIVE_KEY_RE.search(ks) and not META_SUFFIX_RE.search(ks)
                    and v is not None):
                s = str(v)
                out[k] = (s[:7] + "...masked") if s else ""
            else:
                out[k] = mask_sensitive(v)
        return out
    if isinstance(obj, list):
        return [mask_sensitive(v) for v in obj]
    return obj


# ------------------------------------------------------------- live probing

def base_url(args) -> str:
    return (getattr(args, "base_url", None)
            or DEFAULT_BASE_URL).rstrip("/")


def probe_tcp(url: str, timeout: float = TCP_TIMEOUT) -> dict:
    host = urllib.parse.urlparse(url).hostname or "127.0.0.1"
    port = urllib.parse.urlparse(url).port or 80
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return {"tcp": True, "host": host, "port": port}
    except OSError as e:
        return {"tcp": False, "host": host, "port": port,
                "reason": str(e)[:120]}


def probe_http_root(url: str, timeout: float = HTTP_TIMEOUT) -> dict:
    req = urllib.request.Request(url + "/", method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return {"httpStatus": res.status}
    except urllib.error.HTTPError as e:
        return {"httpStatus": e.code}
    except (urllib.error.URLError, OSError) as e:
        return {"httpStatus": None, "reason": str(e)[:160]}


def live_db_lane(args) -> dict:
    """GET /api/internal/db/meta/tables via db_agent's token resolver."""
    shim = SimpleNamespace(token=None, base_url=base_url(args),
                           timeout=HTTP_TIMEOUT)
    code, payload, tsrc = da.live_call(shim, "GET", f"{LIVE_API}/tables")
    out = {"httpStatus": code, "ok": bool((payload or {}).get("ok")),
           "tokenSource": tsrc or "none"}
    if isinstance(payload, dict) and payload.get("tableCount") is not None:
        out["tableCount"] = payload.get("tableCount")
    if code in (401, 403):
        out["reason"] = "auth-blocked"
    elif code is None:
        out["reason"] = "unreachable"
    elif code != 200:
        out["reason"] = (payload or {}).get("reason") or f"http-{code}"
    return out


def live_select(args, sql: str):
    """POST /query over the live lane -> (cols, rows, err|None)."""
    shim = SimpleNamespace(token=None, base_url=base_url(args),
                           timeout=max(HTTP_TIMEOUT, getattr(args, "timeout", 15)))
    code, payload, tsrc = da.live_call(
        shim, "POST", f"{LIVE_API}/query",
        {"sql": sql, "maxRows": da.MAX_ROWS_HARD})
    if code != 200 or not (payload or {}).get("ok"):
        reason = ("auth-blocked" if code in (401, 403)
                  else "unreachable" if code is None
                  else (payload or {}).get("reason") or f"http-{code}")
        return None, None, {"reason": reason, "httpStatus": code,
                            "tokenSource": tsrc or "none"}
    cols = [str(c) for c in (payload.get("columns") or [])]
    rows = [[r.get(c) for c in cols] if isinstance(r, dict) else list(r)
            for r in (payload.get("rows") or [])]
    return cols, da.mask_cells(cols, rows), None


def file_select(args, sql: str):
    """JDBC SELECT; locked store falls back to a vibe snapshot copy.
    -> (cols, rows, via, err|None)"""
    info, jar, err = da.require_ready(args, "query")
    if err:
        return None, None, "file", err
    res, qerr = da.query_via_csvwrite(info, jar, sql)
    if qerr:
        return None, None, "file", qerr
    via = ("snapshot" if (info or {}).get("urlSource") == "vibe-snapshot"
           else "file-jdbc")
    return res["columns"], res["rows"], via, None


def select_rows(args, sql: str):
    """Best-lane SELECT -> (cols, rows, via, err). Live first when usable."""
    via = da.via_mode(args)
    info, rerr = da.resolve_db(args)
    live_err = None
    if via in ("auto", "live") and info and da._is_default_store(info):
        cols, rows, lerr = live_select(args, sql)
        if not lerr:
            return cols, rows, "live-http", None
        live_err = lerr
        if via == "live":
            return None, None, "live-http", live_err
    if via == "live":
        return None, None, "live-http", {
            "reason": "live-lane-targets-default-store",
            "hint": "--db-path copies need --via file"}
    cols, rows, fvia, ferr = file_select(args, sql)
    if not ferr:
        return cols, rows, fvia, None
    err = ferr or {"reason": "query-failed"}
    if live_err:
        err = dict(err)
        err["live"] = live_err
    return None, None, fvia, err


# ------------------------------------------------------------- status cmd

def classify(p: dict) -> tuple[str, str | None, str | None]:
    """-> (verdict, readVia, reason) from a status payload."""
    lane = ((p.get("live") or {}).get("dbLane") or {})
    jdbc = p.get("jdbc") or {}
    if lane.get("ok"):
        return "ok", "live-http", None
    if not p.get("exists"):
        return "down", None, "db-file-missing"
    if jdbc.get("locked") is False and jdbc.get("jdbcExit") == 0:
        return "ok", "file-jdbc", None
    if jdbc.get("locked"):
        if lane.get("reason") == "auth-blocked":
            return "degraded", None, "locked+auth-blocked"
        if (p.get("live") or {}).get("tcp"):
            return "degraded", None, "locked+live-not-ready"
        return "degraded", None, "locked+live-down"
    if jdbc.get("state") == "skipped":
        return ("degraded" if not lane.get("ok") else "ok"), None, "probe-skipped"
    if jdbc.get("state") == "unprobed":
        return "degraded", None, jdbc.get("reason") or "unprobed"
    if jdbc:
        return "down", None, "db-open-failed"
    return "degraded", None, "no-lane"


def collect_status(args) -> dict:
    p: dict = {"cmd": "status"}
    info, err = da.resolve_db(args)
    if err:
        p.update(exists=False, verdict="down",
                 reason=err.get("reason") or err.get("error"))
        return p
    mv = Path(info["mvDb"])
    p["dbFile"] = rel(mv)
    p["exists"] = mv.is_file()
    if p["exists"]:
        st = mv.stat()
        p["sizeBytes"] = st.st_size
        p["sizeHuman"] = human_size(st.st_size)
        p["mtimeUtc"] = utc_iso(st.st_mtime)
        p["mtimeAgeSec"] = max(0, int(time.time() - st.st_mtime))
    base = base_url(args)
    p["live"] = {"baseUrl": base}
    p["live"].update(probe_tcp(base))
    p["live"].update(probe_http_root(base))
    p["live"]["dbLane"] = live_db_lane(args)
    if not p["exists"]:
        p["lock"] = "file-missing"
        p["verdict"], _, p["reason"] = classify(p)
        return p
    if getattr(args, "no_probe", False):
        p["jdbc"] = {"state": "skipped"}
    elif not shutil.which("java") or not da.find_h2_jar():
        p["jdbc"] = {"state": "unprobed", "reason": "toolchain-missing",
                     "java": bool(shutil.which("java")),
                     "h2Jar": bool(da.find_h2_jar())}
    else:
        probe = da.jdbc_probe(info, da.find_h2_jar())
        p["jdbc"] = {"state": "probed", "locked": probe["locked"],
                     "jdbcExit": probe["jdbcExit"]}
        if probe.get("detail") and probe["locked"]:
            p["jdbc"]["detail"] = probe["detail"][:160]
    p["verdict"], p["readVia"], p["reason"] = classify(p)
    return p


def cmd_status(args) -> int:
    p = collect_status(args)
    p["ok"] = p.get("verdict") != "down"
    return emit(p, args)


# ------------------------------------------------------------ summary cmd

TABLES_SQL = ("SELECT TABLE_SCHEMA, TABLE_NAME, TABLE_TYPE FROM "
              "INFORMATION_SCHEMA.TABLES "
              "WHERE TABLE_SCHEMA <> 'INFORMATION_SCHEMA' "
              "ORDER BY TABLE_SCHEMA, TABLE_NAME")


def collect_summary(args) -> dict:
    p: dict = {"cmd": "summary"}
    info, rerr = da.resolve_db(args)
    if not rerr:
        mv = Path(info["mvDb"])
        p["dbFile"] = rel(mv)
        p["exists"] = mv.is_file()
    cols, rows, via, err = select_rows(args, TABLES_SQL)
    p["via"] = via
    if err:
        p.update(verdict="unreadable",
                 reason=err.get("reason") or "select-failed", tables=[],
                 interest={}, missing=sorted(INTEREST_EXACT))
        return p
    tables = [{"schema": r[0], "name": r[1],
               "type": r[2] if len(r) > 2 else ""} for r in rows]
    bases = [t for t in tables
             if (t["type"] or "").upper() in ("BASE TABLE", "TABLE")]
    interest = [t for t in bases if is_interest(t["name"])]
    p["tableCount"] = len(tables)
    p["baseTableCount"] = len(bases)
    counts: dict = {}
    if interest:
        union = " UNION ALL ".join(
            f"SELECT {da.sql_literal(t['name'])} AS T, COUNT(*) FROM "
            f"{quote_ident(t['schema'])}.{quote_ident(t['name'])}"
            for t in interest)
        assert check_sql(union) is None  # generated SELECT is read-only
        c2, r2, via2, cerr = select_rows(args, union)
        if not cerr:
            via = via2
            counts = {row[0]: int(row[1]) for row in r2 if len(row) >= 2}
        else:
            p["countError"] = cerr.get("reason") or "count-failed"
    found = {t["name"].lower() for t in interest}
    p["via"] = via
    p["interest"] = {t["name"]: counts.get(t["name"]) for t in interest}
    p["missing"] = sorted(INTEREST_EXACT - found)
    p["verdict"] = "ok" if interest or bases else "empty"
    p["reason"] = None if p["verdict"] == "ok" else "no-tables-found"
    return p


def cmd_summary(args) -> int:
    p = collect_summary(args)
    p["ok"] = p.get("verdict") == "ok"
    return emit(p, args)


# ------------------------------------------------------------------- output

def md_status(p: dict) -> list[str]:
    live = p.get("live") or {}
    lane = live.get("dbLane") or {}
    jdbc = p.get("jdbc") or {}
    lock = jdbc.get("locked")
    lock_s = ("skipped" if jdbc.get("state") == "skipped"
              else jdbc.get("reason", "unprobed")
              if jdbc.get("state") == "unprobed"
              else p.get("lock") or ("locked" if lock else "free"))
    tables = (f"{lane['tableCount']} (live)" if lane.get("tableCount") is not None
              else "n/a")
    return [
        f"- db: {p.get('dbFile', '?')} exists={int(bool(p.get('exists')))} "
        f"{p.get('sizeHuman', '-')} mtime={p.get('mtimeUtc')}",
        f"- lock: {lock_s}",
        f"- live: tcp={int(bool(live.get('tcp')))} "
        f"http={live.get('httpStatus')} dblane={lane.get('httpStatus')} "
        f"ok={int(bool(lane.get('ok')))} token={lane.get('tokenSource', 'none')}",
        f"- tables: {tables}",
        f"- verdict: {p.get('verdict')}"
        + (f" via={p['readVia']}" if p.get("readVia") else "")
        + (f" reason={p['reason']}" if p.get("reason") else ""),
    ]


def md_summary(p: dict) -> list[str]:
    interest = p.get("interest") or {}
    counts = " ".join(f"{k}={v}" for k, v in sorted(interest.items())) or "none"
    missing = ",".join(p.get("missing") or []) or "-"
    return [
        f"- db: {p.get('dbFile', '?')} exists={int(bool(p.get('exists')))}",
        f"- via: {p.get('via')}"
        + (f" countError={p['countError']}" if p.get("countError") else ""),
        f"- tables: base={p.get('baseTableCount', 0)} total={p.get('tableCount', 0)}",
        f"- interest: {counts} (missing: {missing})",
        f"- verdict: {p.get('verdict')}"
        + (f" reason={p['reason']}" if p.get("reason") else ""),
    ]


def emit(payload: dict, args) -> int:
    """Masked output: --md prints <=5 lines, else one-line JSON. Always 0."""
    masked = mask_sensitive(payload)
    if getattr(args, "md", False):
        lines = (md_summary(masked) if payload.get("cmd") == "summary"
                 else md_status(masked))
        print("\n".join(lines[:5]))
    else:
        print(json.dumps(masked, ensure_ascii=False, separators=(",", ":")))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="agent_db_inspect - lightweight lmsdb/H2 diagnostic "
                    "(delegates JDBC/live lanes to scripts/db_agent.py)")
    ap.add_argument("--db-path", dest="db_path",
                    help="alternate lmsdb base or .mv.db path")
    ap.add_argument("--via", choices=["auto", "file", "live"], default=None,
                    help="lane override (env AWX_DB_VIA also honored)")
    ap.add_argument("--base-url", dest="base_url",
                    help=f"live server base (default {DEFAULT_BASE_URL})")
    ap.add_argument("--timeout", type=int, default=15)
    ap.add_argument("--no-snapshot", dest="snapshot", action="store_false",
                    default=True,
                    help="do not read a locked store via snapshot copy")
    ap.add_argument("--md", action="store_true",
                    help="print a <=5-line markdown digest instead of JSON")
    sub = ap.add_subparsers(dest="command", required=True)
    st = sub.add_parser("status", help="file/lock/live one-stop diagnosis")
    st.add_argument("--no-probe", action="store_true",
                    help="skip the JDBC lock probe (fastest; lock unprobed)")
    st.add_argument("--md", action="store_true",
                    help="markdown digest (same as top-level --md)")
    sm = sub.add_parser("summary", help="agent-interest table row counts")
    sm.add_argument("--md", action="store_true",
                    help="markdown digest (same as top-level --md)")
    args = ap.parse_args()
    args.vibe = bool(getattr(args, "snapshot", True))
    args.pretty = False
    args.out = None
    args.ascii = False
    args.no_save = True
    args.max_rows = da.MAX_ROWS_HARD
    try:
        if args.command == "status":
            return cmd_status(args)
        return cmd_summary(args)
    except Exception as e:  # a diagnostic must never crash-opaque
        print(json.dumps({"ok": False, "cmd": args.command,
                          "reason": "internal-error",
                          "detail": str(e)[:300]},
                         ensure_ascii=False, separators=(",", ":")))
        return 5


if __name__ == "__main__":
    sys.exit(main())
