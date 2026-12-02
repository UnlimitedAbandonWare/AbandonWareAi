#!/usr/bin/env python3
"""vibe_db_tool.py - 바이브 코딩 원샷 DB 컨텍스트 도구 (읽기 전용).

scripts/db_agent.py 의 검증된 헬퍼(live HTTP 레인 / 파일 JDBC 자동 선택,
읽기 전용 SELECT 게이트, 민감 컬럼 마스킹)를 재사용해 에이전트가 단 1회
실행으로 lmsdb 스키마·최근 대화·rowCount diff 를 얻는다.

Subcommands (run from the Project Root):
    context [--markdown|--json]     프롬프트/핸드오프 주입용 압축 요약
    tail [chat|messages|nova] [--limit N]
                                    최근 세션/메시지(70자)/노바 턴·수용
    inspect <table> [--limit N]     컬럼 정의 + 최신 샘플 N건
    diff [--save-baseline|--compare]
                                    테이블별 rowCount baseline 저장/비교
    search <keyword> [--limit N]    chat_message 본문 + chat_session 제목 검색

Lane: --via auto(기본) 는 live HTTP 를 먼저 찔러 서버가 떠 있으면 JVM/JDBC
프로브 없이 즉시 응답하고, 서버가 없으면 파일 JDBC (잠금 시 db_agent 자동
폴백 포함)로 읽는다. --via file = JDBC 만, --via live = HTTP 만.
baseline 은 var/vibe-db-tool/rowcount-baseline.json 에 둔다.

Exit codes: 0 ok | 2 bad args | 3 locked/unreachable | 5 lane/sql error.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
# db_agent 가 live/file 레인 선택·읽기전용 게이트·마스킹 규칙을 이미 소유한다.
import db_agent  # noqa: E402
from meta_display_db_export import LIVE_API  # noqa: E402

BASELINE_FILE = ROOT / "var" / "vibe-db-tool" / "rowcount-baseline.json"
TABLE_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
CONTENT_PREVIEW = 70
CELL_PREVIEW = 80
_TOKENISH_RE = re.compile(
    r"(?i)(bearer\s+)[A-Za-z0-9._\-]+|"
    r"(sk|api|key|token|secret|passwd|password)[\-_:=\s]+[A-Za-z0-9._\-]{8,}|"
    r"[A-Za-z0-9+/=_\-]{40,}")

GROUPS = (
    ("chat", lambda n: n.startswith("chat_")),
    ("nova", lambda n: n.startswith(("nova_", "focus_"))),
    ("system", lambda n: n in ("administrators", "configuration_settings")
     or n.startswith(("awx_", "flyway_"))),
)

_LANE = {"via": None}


class LaneError(Exception):
    def __init__(self, err: dict):
        super().__init__((err or {}).get("reason") or "lane-error")
        self.err = err or {}


def sql_literal(value: str) -> str:
    return db_agent.sql_literal(value)


def quote_ident(name: str) -> str:
    return db_agent.quote_ident(name)


def mask_rows(columns: list, rows: list) -> list:
    """db_agent.mask_cells 와 동일 규칙 + 이미 마스킹된 값은 건드리지 않는다."""
    idx = [i for i, c in enumerate(columns)
           if db_agent.MASK_COLS_RE.search(str(c))]
    if not idx:
        return rows
    out = []
    for r in rows:
        r2 = list(r)
        for i in idx:
            if (i < len(r2) and isinstance(r2[i], str) and r2[i]
                    and not r2[i].endswith("...masked")):
                r2[i] = r2[i][:7] + "...masked"
        out.append(r2)
    return out


def scrub_text(value, limit: int = CONTENT_PREVIEW):
    """긴 토큰형 문자열·bearer/api-key 패턴을 preview 에서 지운다."""
    if value is None:
        return None
    s = str(value).replace("\r", " ").replace("\n", " ")
    s = _TOKENISH_RE.sub(lambda m: (m.group(1) or "") + "...masked", s)
    return s[:limit] + ("..." if len(s) > limit else "")


def _pick_lane(args) -> str:
    """live HTTP 우선(빠른 길) -> 서버 없으면 file JDBC."""
    if db_agent.via_mode(args) == "file":
        return "file"
    code, payload, _tsrc = db_agent.live_call(
        args, "GET", f"{LIVE_API}/tables")
    if code == 200 and (payload or {}).get("ok"):
        return "live-http"
    if db_agent.via_mode(args) == "live":
        return "live-http"  # 강제 live: 실패는 _live_select 가 보고
    return "file"


def select_rows(args, sql: str):
    """읽기 전용 SELECT -> (cols, rows, via). 실패 시 LaneError."""
    if _LANE["via"] is None:
        _LANE["via"] = _pick_lane(args)
    if _LANE["via"] == "live-http":
        cols, rows, via, err = db_agent._live_select(args, sql)
        if err and db_agent.via_mode(args) != "live":
            _LANE["via"] = "file"
            cols, rows, via, err = db_agent._select_rows(args, sql)
    else:
        cols, rows, via, err = db_agent._select_rows(args, sql)
    if err:
        raise LaneError(err)
    return cols, mask_rows(list(cols), rows), via


def table_counts(args):
    """-> (counts{name:n}, via). INFORMATION_SCHEMA + UNION ALL COUNT(*)."""
    cols, rows, via = select_rows(
        args,
        "SELECT TABLE_SCHEMA, TABLE_NAME, TABLE_TYPE FROM "
        "INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA <> 'INFORMATION_SCHEMA' "
        "ORDER BY TABLE_SCHEMA, TABLE_NAME")
    names = [r[1] for r in rows
             if len(r) > 2 and (r[2] or "").upper() in ("BASE TABLE", "TABLE")]
    counts = {r[1]: None for r in rows}
    if names:
        union = " UNION ALL ".join(
            f"SELECT {sql_literal(n)} AS T, COUNT(*) FROM {quote_ident(n)}"
            for n in names)
        c2, r2, _v2 = select_rows(args, union)
        got = {row[0]: int(row[1]) for row in r2 if len(row) >= 2}
        counts.update(got)
    return counts, via


def _group_of(name: str) -> str:
    n = (name or "").lower()
    for g, pred in GROUPS:
        if pred(n):
            return g
    return "other"


def _emit(args, payload: dict, text: str, code: int = 0) -> int:
    payload.setdefault("ok", code == 0)
    payload.setdefault("exitCode", code)
    if getattr(args, "json", False):
        print(json.dumps(payload,
                         ensure_ascii=bool(getattr(args, "ascii", False)),
                         separators=(",", ":")))
    else:
        print(text)
    return code


def _lane_error(args, cmd: str, e: LaneError) -> int:
    err = dict(e.err)
    err.pop("_exit", None)
    payload = {"cmd": cmd, "error": err}
    code = e.err.get("_exit") or (3 if e.err.get("reason") in (
        "locked", "live-unreachable") else 5)
    return _emit(args, payload, f"error: {json.dumps(err, ensure_ascii=False)}",
                 code)


# ------------------------------------------------------------------ commands

def cmd_context(args) -> int:
    try:
        counts, via = table_counts(args)
        cols, srows, _ = select_rows(
            args,
            "SELECT s.id, s.title, s.created_at, COUNT(m.id) AS MSG_COUNT "
            "FROM chat_session s LEFT JOIN chat_message m "
            "ON m.session_id = s.id GROUP BY s.id, s.title, s.created_at "
            "ORDER BY s.created_at DESC LIMIT 3")
        _c, prows, _ = select_rows(
            args, "SELECT channel, COUNT(*) FROM nova_focus_profile "
                  "GROUP BY channel ORDER BY channel")
        try:
            _c2, setrows, _ = select_rows(
                args, "SELECT setting_key, LEFT(setting_value, 120) FROM "
                      "configuration_settings ORDER BY setting_key LIMIT 20")
        except LaneError:
            setrows = []
    except LaneError as e:
        return _lane_error(args, "context", e)

    grouped: dict[str, dict] = {}
    for name, n in counts.items():
        g = grouped.setdefault(_group_of(name), {"tables": [], "rows": 0})
        g["tables"].append({"name": name, "rowCount": n})
        g["rows"] += n or 0
    sessions = [{"id": r[0], "title": scrub_text(r[1], 60),
                 "createdAt": r[2], "messageCount": int(r[3] or 0)}
                for r in srows]
    # test-* 채널은 한 칸으로 묶어 컨텍스트 폭주를 막는다 (preset 관례와 동일).
    test_total = sum(int(r[1]) for r in prows
                     if str(r[0]).startswith("test-"))
    profiles = [{"channel": r[0], "count": int(r[1])}
                for r in prows if not str(r[0]).startswith("test-")]
    if test_total:
        profiles.append({"channel": "test-*", "count": test_total})
    settings = [{"key": r[0], "value": scrub_text(r[1], 120)}
                for r in setrows]
    payload = {"cmd": "context", "via": via,
               "tableCount": len(counts),
               "groups": grouped, "recentSessions": sessions,
               "novaProfiles": profiles, "settings": settings}

    lines = ["## DB context (lmsdb)", f"- lane: {via}, tables: {len(counts)}"]
    for g in ("chat", "nova", "system", "other"):
        if g not in grouped:
            continue
        d = grouped[g]
        names = ", ".join(f"{t['name']}({t['rowCount']})" for t in d["tables"])
        lines.append(f"- {g}: {names}")
    lines.append("- recent sessions:")
    for s in sessions:
        lines.append(f"  - #{s['id']} {s['title']} ({s['createdAt']}, "
                     f"{s['messageCount']} msgs)")
    if profiles:
        lines.append("- nova profiles: " + ", ".join(
            f"{p['channel']}={p['count']}" for p in profiles))
    for st in settings:
        lines.append(f"- setting {st['key']}: {st['value']}")
    return _emit(args, payload, "\n".join(lines))


def cmd_tail(args) -> int:
    n = max(1, min(args.limit, 50))
    kind = args.kind
    try:
        if kind == "chat":
            cols, rows, via = select_rows(
                args,
                "SELECT s.id, s.title, s.created_at, COUNT(m.id) AS MSG_COUNT "
                "FROM chat_session s LEFT JOIN chat_message m "
                "ON m.session_id = s.id GROUP BY s.id, s.title, s.created_at "
                f"ORDER BY s.created_at DESC LIMIT {n}")
        elif kind == "messages":
            cols, rows, via = select_rows(
                args,
                "SELECT m.id, m.session_id, m.role, "
                f"LEFT(m.content, {CONTENT_PREVIEW}) AS content_preview, "
                "m.created_at FROM chat_message m "
                f"ORDER BY m.created_at DESC LIMIT {n}")
        else:  # nova
            cols, rows, via = select_rows(
                args,
                "SELECT 'turn' AS kind, t.id, t.activation_id, t.state, "
                "t.sequence_number, t.profile_id FROM nova_focus_turn t "
                "UNION ALL SELECT 'acceptance', a.id, a.activation_id, "
                "a.state, a.sequence_number, a.profile_id "
                "FROM nova_focus_acceptance a "
                f"ORDER BY id DESC LIMIT {n}")
    except LaneError as e:
        return _lane_error(args, "tail", e)
    items = [dict(zip([str(c) for c in cols], r)) for r in rows]
    for it in items:
        for k in ("title", "content_preview", "CONTENT_PREVIEW"):
            if k in it:
                it[k] = scrub_text(it[k], CONTENT_PREVIEW)
    payload = {"cmd": "tail", "kind": kind, "via": via,
               "columns": [str(c) for c in cols], "items": items}
    lines = [f"# tail {kind} (via {via}, {len(items)} rows)"]
    for it in items:
        lines.append("- " + json.dumps(it, ensure_ascii=False))
    return _emit(args, payload, "\n".join(lines))


def cmd_inspect(args) -> int:
    table = (args.table or "").strip()
    if not TABLE_NAME_RE.match(table):
        return _emit(args, {"cmd": "inspect", "table": table,
                            "reason": "bad-table-name"},
                     f"error: bad-table-name {table}", 2)
    n = max(1, min(args.limit, 50))
    try:
        ccols, crows, via = select_rows(
            args,
            "SELECT COLUMN_NAME, DATA_TYPE, CHARACTER_MAXIMUM_LENGTH, "
            "IS_NULLABLE FROM INFORMATION_SCHEMA.COLUMNS WHERE "
            f"UPPER(TABLE_NAME) = UPPER({sql_literal(table)}) "
            "ORDER BY ORDINAL_POSITION")
        if not crows:
            return _emit(args, {"cmd": "inspect", "table": table, "via": via,
                                "reason": "table-not-found"},
                         f"error: table-not-found {table}", 5)
        colnames = [r[0] for r in crows]
        order_col = next(
            (c for c in ("created_at", "recorded_at", "id") if c in colnames),
            colnames[0])
        scols, srows, _ = select_rows(
            args, f"SELECT * FROM {quote_ident(table)} "
                  f"ORDER BY {quote_ident(order_col)} DESC LIMIT {n}")
    except LaneError as e:
        return _lane_error(args, "inspect", e)
    columns = [{"name": r[0], "type": r[1] + (f"({r[2]})" if r[2] else ""),
                "nullable": str(r[3]).upper() == "YES"} for r in crows]
    samples = []
    for r in srows:
        samples.append({str(c): scrub_text(v, CELL_PREVIEW)
                        for c, v in zip(scols, r)})
    payload = {"cmd": "inspect", "table": table, "via": via,
               "columns": columns, "orderBy": order_col, "samples": samples}
    lines = [f"# inspect {table} (via {via})",
             "columns: " + ", ".join(
                 f"{c['name']} {c['type']}" for c in columns)]
    for s in samples:
        lines.append("- " + json.dumps(s, ensure_ascii=False))
    return _emit(args, payload, "\n".join(lines))


def cmd_diff(args) -> int:
    try:
        counts, via = table_counts(args)
    except LaneError as e:
        return _lane_error(args, "diff", e)
    counts = {k: (v or 0) for k, v in counts.items()}
    save = args.save_baseline or (
        not args.compare and not BASELINE_FILE.is_file())
    if save:
        BASELINE_FILE.parent.mkdir(parents=True, exist_ok=True)
        doc = {"savedAtUtc": int(time.time()), "counts": counts}
        BASELINE_FILE.write_text(
            json.dumps(doc, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        payload = {"cmd": "diff", "via": via, "mode": "save-baseline",
                   "baseline": str(BASELINE_FILE), "tableCount": len(counts)}
        return _emit(args, payload,
                     f"baseline saved: {len(counts)} tables -> {BASELINE_FILE}")
    try:
        doc = json.loads(BASELINE_FILE.read_text(encoding="utf-8"))
        base = doc.get("counts") or {}
    except (OSError, json.JSONDecodeError) as e:
        return _emit(args, {"cmd": "diff", "reason": f"baseline-unreadable:{e}"},
                     f"error: baseline-unreadable {e}", 2)
    delta = []
    for name in sorted(set(base) | set(counts)):
        b, c = base.get(name), counts.get(name)
        entry = {"table": name, "before": b, "after": c}
        if b is None:
            entry["delta"] = "new"
        elif c is None:
            entry["delta"] = "removed"
        else:
            entry["delta"] = c - b
        delta.append(entry)
    changed = [d for d in delta if d["delta"] not in (0,)]
    changed.sort(key=lambda d: (d["delta"] == "new", d["table"]))
    payload = {"cmd": "diff", "via": via, "mode": "compare",
               "baselineSavedAtUtc": doc.get("savedAtUtc"),
               "changed": changed, "unchanged": len(delta) - len(changed)}
    lines = [f"# diff vs baseline (via {via}, {len(changed)} changed)"]
    for d in changed:
        lines.append(f"- {d['table']}: {d['before']} -> {d['after']} "
                     f"(delta {d['delta']})")
    if not changed:
        lines.append("- (no changes)")
    return _emit(args, payload, "\n".join(lines))


def _like_escape(kw: str) -> str:
    return kw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def cmd_search(args) -> int:
    kw = (args.keyword or "").strip()
    if not kw:
        return _emit(args, {"cmd": "search", "reason": "empty-keyword"},
                     "error: empty-keyword", 2)
    n = max(1, min(args.limit, 50))
    pat = f"%{_like_escape(kw)}%"
    esc = " ESCAPE '\\'"
    try:
        mcols, mrows, via = select_rows(
            args,
            "SELECT m.id, m.session_id, m.role, "
            f"LEFT(m.content, {CONTENT_PREVIEW}) AS content_preview, "
            "m.created_at FROM chat_message m "
            f"WHERE LOWER(m.content) LIKE LOWER({sql_literal(pat)}){esc} "
            f"ORDER BY m.created_at DESC LIMIT {n}")
        scols, srows, _ = select_rows(
            args,
            "SELECT s.id, s.title, s.created_at FROM chat_session s "
            f"WHERE LOWER(s.title) LIKE LOWER({sql_literal(pat)}){esc} "
            f"ORDER BY s.created_at DESC LIMIT {n}")
    except LaneError as e:
        return _lane_error(args, "search", e)
    messages = [{"id": r[0], "sessionId": r[1], "role": r[2],
                 "preview": scrub_text(r[3]), "createdAt": r[4]}
                for r in mrows]
    sessions = [{"id": r[0], "title": scrub_text(r[1], 60), "createdAt": r[2]}
                for r in srows]
    payload = {"cmd": "search", "keyword": kw, "via": via,
               "messages": messages, "sessions": sessions}
    lines = [f"# search '{kw}' (via {via})",
             f"messages: {len(messages)}, sessions: {len(sessions)}"]
    for m in messages:
        lines.append(f"- msg#{m['id']} s{m['sessionId']} [{m['role']}] "
                     f"{m['preview']} ({m['createdAt']})")
    for s in sessions:
        lines.append(f"- session#{s['id']} {s['title']} ({s['createdAt']})")
    return _emit(args, payload, "\n".join(lines))


# ----------------------------------------------------------------------- cli

def _lane_args(args) -> SimpleNamespace:
    """db_agent 헬퍼가 기대하는 최소 namespace."""
    return SimpleNamespace(
        via=getattr(args, "via", None), db_path=getattr(args, "db_path", None),
        base_url=getattr(args, "base_url", None),
        timeout=getattr(args, "timeout", 15),
        vibe=getattr(args, "vibe", False),
        token=getattr(args, "token", None),
        pretty=getattr(args, "pretty", False),
        max_rows=db_agent.MAX_ROWS_HARD)


def main(argv=None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--via", choices=("auto", "file", "live"),
                        default=None,
                        help="auto=live-first->file fallback, file=JDBC only, "
                             "live=HTTP only (env AWX_DB_VIA)")
    common.add_argument("--db-path", default=None)
    common.add_argument("--base-url", default=None)
    common.add_argument("--timeout", type=int, default=15)
    common.add_argument("--vibe", action="store_true")
    common.add_argument("--token", default=None)
    common.add_argument("--json", action="store_true",
                        help="one-line JSON instead of markdown/text")
    common.add_argument("--markdown", action="store_true",
                        help="force markdown/text output (default)")
    common.add_argument("--ascii", action="store_true",
                        help="escape non-ASCII in JSON output (cp949-safe)")
    common.add_argument("--pretty", action="store_true")
    p = argparse.ArgumentParser(
        parents=[common],
        description="One-shot read-only DB context for vibe coding "
                    "(reuses db_agent lanes). One command = one answer.")
    sub = p.add_subparsers(dest="cmd")

    sub.add_parser("context", parents=[common],
                   help="compressed DB summary for prompt/handoff injection")
    t = sub.add_parser("tail", parents=[common],
                       help="recent chat sessions / messages / nova records")
    t.add_argument("kind", nargs="?", default="chat",
                   choices=("chat", "messages", "nova"))
    t.add_argument("--limit", "-n", type=int, default=5)
    i = sub.add_parser("inspect", parents=[common],
                       help="columns + newest N sample rows of one table")
    i.add_argument("table")
    i.add_argument("--limit", "-n", type=int, default=5)
    d = sub.add_parser("diff", parents=[common],
                       help="rowCount baseline save / compare")
    g = d.add_mutually_exclusive_group()
    g.add_argument("--save-baseline", action="store_true")
    g.add_argument("--compare", action="store_true")
    s = sub.add_parser("search", parents=[common],
                     help="keyword over chat_message body + chat_session title")
    s.add_argument("keyword")
    s.add_argument("--limit", "-n", type=int, default=5)

    args = p.parse_args(argv)
    try:
        # cp949 콘솔에서도 한글이 깨지지 않게 stdout 은 항상 UTF-8.
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    handlers = {"context": cmd_context, "tail": cmd_tail,
                "inspect": cmd_inspect, "diff": cmd_diff,
                "search": cmd_search}
    if args.cmd is None:
        p.error("a subcommand is required")
    la = _lane_args(args)
    for name in ("via", "db_path", "base_url", "timeout", "vibe", "token"):
        setattr(args, name, getattr(la, name))
    return handlers[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
