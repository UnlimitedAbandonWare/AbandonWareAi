#!/usr/bin/env python3
# scripts/grokbot_trace_thumb.py
"""GrokBot 세션/지시서 고속 썸네일 스캐너 + 5대 로컬 흔적 폴백.

Tier 1 (app): `%APPDATA%/Grok Bot/sand-client-persistence/*.blob` —
    blob 파일명은 키를 RFC 4648 Base32(소문자·무패딩)로 인코딩한 것이다.
    이름이 최대 ~213자라 전체 경로가 MAX_PATH(260)를 넘으므로 `\\\\?\\`
    확장 경로 접두어로만 연다. 디코딩된 키 끝이 정확히
    `.roster.last-roster` / `.transcript.replicas.<uuid>` /
    `.composer-drafts.<uuid>` 인 blob만 open() 한다(엄격 화이트리스트).
    그 외 blob·비밀 파일(sand-secrets.json, auth.json, .env* 등)은
    SKIPPED_NON_ALLOWLIST로 즉시 건너뛰고 절대 열지 않는다.

Tier 2 (fallback): 앱 캐시가 없거나 `--no-app-cache`일 때 4대 로컬 흔적을
    스캔한다 — briefs(briefs.jsonl + Downloads PASTE_* + export briefs),
    episodes(bot_episodes.jsonl + MEMORY_LOG.md), cli(sessions_index.json),
    workspace(export part3 workspace + grokbot-tools).

표준 라이브러리 전용, 네트워크 0, 쓰기는 `--out` 지정 시에만.
계정 ID는 `user_<앞4>***<뒤4>` 마스킹, 모든 출력은 log_redact.redact_text 경유.
SSOT: docs/agents-rules/DEMO1-GROKBOT-THUMBNAIL-TRACE-HANDOFF.md
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from log_redact import redact_text
except ImportError:  # pragma: no cover - 단독 실행 방어
    def redact_text(text):
        return text, {}

SCHEMA = "awx.grokbot-trace-thumb.v1"
THUMB_MAX = 120
ALLOWED_KEY_RE = re.compile(
    r"(\.roster\.last-roster|\.transcript\.replicas\.[0-9a-f-]+"
    r"|\.composer-drafts\.[0-9a-f-]+)$")
ACCOUNT_RE = re.compile(r"grok%7C(user_[A-Za-z0-9]+)\.")
BLOB_NAME_RE = re.compile(r"^[a-z2-7]+\.blob$")
SOURCES_T2 = ("briefs", "episodes", "cli", "workspace")


def win_long(path) -> str:
    """Windows MAX_PATH 우회용 확장 경로 접두어."""
    s = os.path.abspath(str(path))
    if os.name == "nt" and not s.startswith("\\\\?\\"):
        return "\\\\?\\" + s
    return s


def redact(text) -> str:
    """출력 문자열 정제 — 비밀 토큰·홈 경로 마스킹."""
    out, _ = redact_text(str(text))
    return out


def thumb(text, limit=THUMB_MAX) -> str:
    """한 줄 썸네일 — 개행 붕괴 + 길이 절삭."""
    line = re.sub(r"\s+", " ", str(text or "")).strip()
    return line[: limit - 1] + "…" if len(line) > limit else line


def decode_blob_key(filename: str):
    """blob 파일명 → 원본 키. Base32(소문자·무패딩) 아니면 None."""
    if not filename.endswith(".blob"):
        return None
    stem = filename[:-5]
    if not re.fullmatch(r"[a-z2-7]+", stem):
        return None
    pad = "=" * ((8 - len(stem) % 8) % 8)
    try:
        return base64.b32decode((stem.upper() + pad).encode()).decode(
            "utf-8", "replace")
    except Exception:
        return None


def classify_key(key: str):
    """화이트리스트 판정 — 허용 키면 종류, 아니면 None."""
    m = ALLOWED_KEY_RE.search(key or "")
    if not m:
        return None
    suf = m.group(1)
    if suf.endswith(".roster.last-roster"):
        return "roster"
    if suf.startswith(".transcript.replicas."):
        return "replica"
    return "draft"


def mask_token(tok: str) -> str:
    """user_<id> → user_<앞4>***<뒤4>."""
    if len(tok) <= 9:
        return "user_***"
    return tok[:5] + tok[5:9] + "***" + tok[-4:]


def mask_account(key: str) -> str:
    m = ACCOUNT_RE.search(key or "")
    return mask_token(m.group(1)) if m else ""


def mask_key(key: str) -> str:
    """로그용 키 — 계정 부분만 마스킹한 채 유지."""
    return ACCOUNT_RE.sub(lambda m: "grok%7C" + mask_token(m.group(1)) + ".",
                          key or "")


def epoch_ms_to_min(value) -> str:
    """epoch ms → 'YYYY-MM-DD HH:MM' (로컬)."""
    try:
        return datetime.fromtimestamp(int(value) / 1000).strftime(
            "%Y-%m-%d %H:%M")
    except Exception:
        return ""


def epoch_ms_to_sort(value) -> float:
    try:
        return int(value) / 1000.0
    except Exception:
        return 0.0


def iso_to_min(text) -> str:
    s = str(text or "").replace("T", " ")
    return s[:16]


def iso_to_sort(text) -> float:
    s = str(text or "").strip()
    if not s:
        return 0.0
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        pass
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:19], fmt).timestamp()
        except Exception:
            continue
    return 0.0


def file_sort(path) -> float:
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


def mtime_to_min(path) -> str:
    try:
        return datetime.fromtimestamp(os.path.getmtime(path)).strftime(
            "%Y-%m-%d %H:%M")
    except OSError:
        return ""


def rec(source, kind, rid, title, thumbnail, when="", when_sort=0.0,
        ref="", account="", extra=None):
    """정규화된 썸네일 레코드 — 문자열 필드는 생성 시점에 정제."""
    return {
        "source": source, "kind": kind, "id": str(rid or "")[:64],
        "title": redact(thumb(title, 80)),
        "thumb": redact(thumb(thumbnail)),
        "when": when, "whenSort": float(when_sort or 0.0),
        "ref": redact(ref), "account": account,
        "extra": extra or {},
    }


# ---------- Tier 1: Grok Bot 앱 로컬 캐시 ----------

def read_blob_json(path, stats):
    """화이트리스트 통과 blob만 여기서 연다(읽기 전용, IO 오류는 카운트)."""
    try:
        with open(win_long(path), "rb") as f:
            raw = f.read()
    except OSError:
        stats["ioErrors"] += 1
        return None
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        stats["parseErrors"] += 1
        return None


def scan_app_cache(app_dir, stats):
    """Tier 1 스캔 — roster 행 + 레플리카 + 초안을 썸네일 레코드로."""
    records = []
    if not app_dir:
        return records
    try:
        names = [n for n in os.listdir(win_long(app_dir))
                 if n.endswith(".blob")]
    except OSError:
        stats["appDirErrors"] += 1
        return records
    stats["appBlobs"] += len(names)
    allow, replica_ids = [], set()
    for name in names:
        key = decode_blob_key(name)
        if key is None:
            stats["skippedUndecodable"] += 1
            continue
        kind = classify_key(key)
        if kind is None:
            stats["skippedNonAllowlist"] += 1  # 열지 않고 즉시 스킵
            continue
        allow.append((name, key, kind))
        if kind == "replica":
            replica_ids.add(key.rsplit(".", 1)[-1])
    for name, key, kind in allow:
        obj = read_blob_json(os.path.join(str(app_dir), name), stats)
        if not isinstance(obj, dict):
            continue
        value = obj.get("value")
        if not isinstance(value, dict):
            value = {}
        account = mask_account(key)
        key_masked = mask_key(key)
        if kind == "roster":
            for row in value.get("rows") or []:
                if not isinstance(row, dict):
                    continue
                rid = str(row.get("id") or "")
                entry = row.get("lastEntry") or {}
                when_sort = epoch_ms_to_sort(row.get("updatedAt"))
                records.append(rec(
                    "app", "roster", rid,
                    row.get("name") or row.get("title") or rid[:12],
                    (entry.get("text") if isinstance(entry, dict) else "")
                    or row.get("description") or "",
                    when=epoch_ms_to_min(row.get("updatedAt")),
                    when_sort=when_sort, ref=key_masked, account=account,
                    extra={
                        "awaitingUserResponse": bool(
                            row.get("awaitingUserResponse")),
                        "hasReplica": rid in replica_ids,
                        "unreadCount": row.get("unreadCount") or 0,
                    }))
        elif kind == "replica":
            rid = key.rsplit(".", 1)[-1]
            entries = value.get("entries") or []
            last_user = last_bot = ""
            last_ts = 0
            for e in entries:
                if not isinstance(e, dict):
                    continue
                last_ts = max(last_ts, epoch_ms_to_sort(e.get("timestampMs")))
                content = e.get("content") or e.get("message") or ""
                if e.get("role") == "user" and not last_user:
                    last_user = content
                if e.get("role") != "user":
                    last_bot = content
            records.append(rec(
                "app", "replica", rid,
                f"transcript {rid[:8]} ({len(entries)} entries)",
                last_user or last_bot,
                when=epoch_ms_to_min(last_ts * 1000),
                when_sort=last_ts, ref=key_masked, account=account,
                extra={"entries": len(entries),
                       "lastUser": thumb(last_user, 200),
                       "lastAssistant": thumb(last_bot, 200)}))
        else:  # draft
            rid = key.rsplit(".", 1)[-1]
            draft = value.get("draft") or {}
            prompt = draft.get("prompt") if isinstance(draft, dict) else ""
            records.append(rec(
                "app", "draft", rid, f"draft {rid[:8]}",
                prompt or "(empty draft)",
                when=mtime_to_min(win_long(os.path.join(str(app_dir), name))),
                when_sort=file_sort(win_long(
                    os.path.join(str(app_dir), name))),
                ref=key_masked, account=account,
                extra={"attachments": len(draft.get("attachments") or [])
                       if isinstance(draft, dict) else 0}))
    return records


# ---------- Tier 2: 4대 로컬 흔적 ----------

def _iter_jsonl(path, stats, bucket):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    yield json.loads(line)
                except ValueError:
                    stats[bucket + "ParseErrors"] += 1
    except OSError:
        stats[bucket + "Missing"] += 1
        return


def scan_briefs(roots, stats):
    """지시서 원장 + Downloads PASTE_* + export briefs 디렉터리."""
    out = []
    for row in _iter_jsonl(roots.get("briefs_jsonl"), stats, "briefs"):
        if not isinstance(row, dict):
            continue
        topic = row.get("topic") or ""
        agent = row.get("agent") or ""
        sha = row.get("sha12") or ""
        when = iso_to_min(row.get("atKst"))
        ref = row.get("repoPath") or row.get("downloadsPath") or ""
        out.append(rec("briefs", "brief", sha or topic,
                       f"{agent} {topic}".strip() or "(brief)",
                       row.get("summaryKo") or "",
                       when=when, when_sort=iso_to_sort(row.get("atKst")),
                       ref=ref or "data/agent-handoff/brief-registry/briefs.jsonl"))
    dl = roots.get("downloads")
    if dl:
        try:
            names = os.listdir(str(dl))
        except OSError:
            names = []
            stats["downloadsMissing"] += 1
        for name in names:
            if not name.startswith("PASTE_"):
                continue
            p = os.path.join(str(dl), name)
            if not os.path.isfile(p):
                continue
            m = re.match(r"PASTE_([A-Za-z]+)_(.+?)_(\d{8})", name)
            title = (m.group(1) + " " + m.group(2)) if m else name
            out.append(rec("briefs", "brief-file", name[:32], title, name,
                           when=mtime_to_min(p), when_sort=file_sort(p),
                           ref=p))
    ex = roots.get("export_dir")
    for sub in ("part1/briefs-recent", "part2/briefs-all"):
        d = os.path.join(str(ex), sub) if ex else None
        if not d or not os.path.isdir(d):
            continue
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for name in names:
            p = os.path.join(d, name)
            if not os.path.isfile(p):
                continue
            out.append(rec("briefs", "brief-export", name[:32], name, "",
                           when=mtime_to_min(p), when_sort=file_sort(p),
                           ref=p))
    return out


def scan_episodes(roots, stats):
    """Grok Bot 에피소드 원장 + 이식 번들 MEMORY_LOG."""
    out = []
    for row in _iter_jsonl(roots.get("episodes_jsonl"), stats, "episodes"):
        if not isinstance(row, dict):
            continue
        when = " ".join(x for x in (str(row.get("date") or ""),
                                    str(row.get("kst") or "")) if x)
        out.append(rec("episodes", "episode",
                       row.get("sha12") or row.get("file") or "",
                       row.get("file") or "(episode)",
                       row.get("summary") or "",
                       when=when, when_sort=iso_to_sort(
                           (row.get("date") or "") + "T" +
                           (row.get("kst") or "00:00")),
                       ref="data/agent-handoff/grokbot/bot_episodes.jsonl"))
    ml = roots.get("memory_log")
    if ml and os.path.isfile(str(ml)):
        first = ""
        try:
            with open(str(ml), "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if line.strip():
                        first = line
                        break
        except OSError:
            stats["episodesMissing"] += 1
        out.append(rec("episodes", "memory-log", "MEMORY_LOG",
                       "v2-import MEMORY_LOG.md", first,
                       when=mtime_to_min(str(ml)), when_sort=file_sort(str(ml)),
                       ref=str(ml)))
    return out


def scan_cli(roots, stats):
    """~/.grok/sessions 요약 인덱스(bridge sync 산출물)."""
    out = []
    idx = roots.get("cli_index")
    if not idx or not os.path.isfile(str(idx)):
        stats["cliMissing"] += 1
        return out
    try:
        with open(str(idx), "r", encoding="utf-8", errors="replace") as f:
            data = json.load(f)
    except Exception:
        stats["cliParseErrors"] += 1
        return out
    for s in data.get("sessions") or []:
        if not isinstance(s, dict):
            continue
        when = s.get("updated_at") or s.get("last_active_at") \
            or s.get("created_at")
        out.append(rec("cli", "cli-session", s.get("id") or "",
                       s.get("title") or "(session)",
                       s.get("first_prompt") or s.get("summary") or "",
                       when=iso_to_min(when), when_sort=iso_to_sort(when),
                       ref="data/agent-handoff/grokbot/sessions_index.json",
                       extra={"messages": s.get("messages") or 0,
                              "model": s.get("model") or "",
                              "last_user_prompt": thumb(
                                  s.get("last_user_prompt"), 200),
                              "last_assistant_resp": thumb(
                                  s.get("last_assistant_resp"), 200)}))
    stats["cliSessions"] = len(data.get("sessions") or [])
    return out


def scan_workspace(roots, stats):
    """export part3 workspace 폴더 + grokbot-tools 최근 스크립트."""
    out = []
    ws = roots.get("workspace_dir")
    if ws and os.path.isdir(str(ws)):
        try:
            names = sorted(os.listdir(str(ws)))
        except OSError:
            names = []
        for name in names:
            p = os.path.join(str(ws), name)
            if not os.path.isdir(p):
                continue
            out.append(rec("workspace", "ws-dir", name[:40], name,
                           "grokbot box workspace",
                           when=mtime_to_min(p), when_sort=file_sort(p),
                           ref=p))
    gt = roots.get("grokbot_tools")
    if gt and os.path.isdir(str(gt)):
        try:
            names = sorted(os.listdir(str(gt)))
        except OSError:
            names = []
        for name in names:
            p = os.path.join(str(gt), name)
            newest, newest_t = "", 0.0
            if os.path.isdir(p):
                try:
                    for sub in os.listdir(p):
                        sp = os.path.join(p, sub)
                        if os.path.isfile(sp) and file_sort(sp) > newest_t:
                            newest, newest_t = sub, file_sort(sp)
                except OSError:
                    pass
            ws_sort = newest_t or file_sort(p)
            out.append(rec("workspace", "tool", name[:40],
                           f"grokbot-tools/{name}", newest,
                           when=epoch_ms_to_min(ws_sort * 1000),
                           when_sort=ws_sort, ref=p))
    return out


# ---------- 수집·질의·출력 ----------

def default_roots(root=None):
    root = Path(root) if root else Path(__file__).resolve().parent.parent
    appdata = os.environ.get("APPDATA") or ""
    home = os.path.expanduser("~")
    export = root / "var" / "grokbot-export-20261011"
    return {
        "root": root,
        "app_cache": (Path(appdata) / "Grok Bot" / "sand-client-persistence"
                      if appdata else None),
        "briefs_jsonl": root / "data" / "agent-handoff" / "brief-registry"
        / "briefs.jsonl",
        "episodes_jsonl": root / "data" / "agent-handoff" / "grokbot"
        / "bot_episodes.jsonl",
        "memory_log": export / "v2-import" / "memory" / "MEMORY_LOG.md",
        "cli_index": root / "data" / "agent-handoff" / "grokbot"
        / "sessions_index.json",
        "workspace_dir": export / "part3" / "workspace",
        "export_dir": export,
        "downloads": Path(home) / "Downloads",
        "grokbot_tools": Path(home) / "grokbot-tools",
    }


def collect(roots, source="all", no_app_cache=False, stats=None):
    stats = stats if stats is not None else {}
    records = []
    if source in ("all", "app") and not no_app_cache:
        records += scan_app_cache(roots.get("app_cache"), stats)
    if source in ("all", "briefs"):
        records += scan_briefs(roots, stats)
    if source in ("all", "episodes"):
        records += scan_episodes(roots, stats)
    if source in ("all", "cli"):
        records += scan_cli(roots, stats)
    if source in ("all", "workspace"):
        records += scan_workspace(roots, stats)
    return records


def query_score(r, query):
    hay = (r["title"] + " " + r["thumb"] + " " + r["id"] + " "
           + r["ref"]).lower()
    return sum(hay.count(t) for t in query.lower().split() if t)


def order(records, query=None, limit=20):
    if query:
        scored = [(query_score(r, query), r) for r in records]
        scored = [x for x in scored if x[0] > 0]
        scored.sort(key=lambda x: (-x[0], -x[1]["whenSort"]))
        return [r for _, r in scored[:limit]]
    records = sorted(records, key=lambda r: -r["whenSort"])
    return records[:limit]


def short_id(r):
    sid = r["id"]
    return sid[:12] if sid else "-"


def fmt_line(r):
    acct = f" ({r['account']})" if r.get("account") else ""
    return (f"[{r['when'] or '----'}] [{r['source']}/{r['kind']}] "
            f"[{short_id(r)}] {r['title']}{acct} | {r['thumb']}")


def emit(text):
    sys.stdout.write(redact(text) + "\n")


# ---------- 에러 핑거프린트·중복 압축 ----------

ERROR_RE = re.compile(
    r"(traceback|exception|error|errno|failed|failure|fatal|caused by"
    r"|stack ?trace|at\s+[\w.$]+\(|panic:|unhandled)", re.I)
_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}"
    r"-[0-9a-fA-F]{12}\b")
_TS_RE = re.compile(
    r"\b\d{4}[-/]\d{2}[-/]\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?"
    r"(Z|[+-]\d{2}:?\d{2})?)?\b")
_WINPATH_RE = re.compile(r"\b[A-Za-z]:\\[^\s'\"]+")
_UNIXPATH_RE = re.compile(r"(?<![\w.])(?:/[\w.\-~]+){2,}/?")
_HEXADDR_RE = re.compile(r"\b0x[0-9a-fA-F]+\b")
_LONGHEX_RE = re.compile(r"\b[0-9a-fA-F]{16,}\b")
_QUOTED_RE = re.compile(r"(['\"])(?:(?!\1).){0,80}?\1")
_NUM_RE = re.compile(r"\b\d+\b")
_WS_RE = re.compile(r"\s+")


def normalize_trace(text) -> str:
    """에러/스택트레이스 정규화 — 변동부 마스킹 후 소문자 한 줄.

    UUID·시각·경로·16진을 숫자보다 먼저 지워야 남은 자릿수만 `#`으로
    뭉개진다. 인용 문자열은 `'?'`/`"?"`로 통일해 값 차이를 지운다.
    """
    s = _WS_RE.sub(" ", str(text or "")).strip()
    s = _UUID_RE.sub("<uuid>", s)
    s = _TS_RE.sub("<ts>", s)
    s = _WINPATH_RE.sub("<path>", s)
    s = _UNIXPATH_RE.sub("<path>", s)
    s = _HEXADDR_RE.sub("0x#", s)
    s = _LONGHEX_RE.sub("<hex>", s)
    s = _QUOTED_RE.sub(lambda m: m.group(1) + "?" + m.group(1), s)
    s = _NUM_RE.sub("#", s)
    return s.lower()


def trace_fingerprint(text) -> str:
    """정규화 트레이스의 sha256 앞 12hex — 중복 에러 그룹 키."""
    return hashlib.sha256(
        normalize_trace(text).encode("utf-8")).hexdigest()[:12]


def is_errorish(r) -> bool:
    """레코드(title+thumb)가 에러·예외 흔적인지 휴리스틱 판정."""
    return bool(ERROR_RE.search(
        (r.get("title") or "") + " " + (r.get("thumb") or "")))


def compress_errors(items, key=None):
    """항목 목록 → 핑거프린트 그룹 [{fingerprint,count,items}] (첫 등장 순)."""
    keyfn = key or (lambda x: x)
    groups, seq = {}, []
    for it in items:
        fp = trace_fingerprint(keyfn(it))
        g = groups.get(fp)
        if g is None:
            g = groups[fp] = {"fingerprint": fp, "count": 0, "items": []}
            seq.append(fp)
        g["count"] += 1
        g["items"].append(it)
    return [groups[fp] for fp in seq]


def _stats_default():
    return {"appBlobs": 0, "skippedUndecodable": 0, "skippedNonAllowlist": 0,
            "ioErrors": 0, "parseErrors": 0, "appDirErrors": 0,
            "briefsMissing": 0, "episodesMissing": 0, "cliMissing": 0,
            "cliSessions": 0}


def cmd_thumbs(args):
    roots = default_roots(args.root)
    stats = _stats_default()
    records = collect(roots, source=args.source,
                      no_app_cache=args.no_app_cache, stats=stats)
    picked = order(records, query=args.query, limit=args.limit)
    if args.json:
        payload = {"schemaVersion": SCHEMA, "query": args.query,
                   "noAppCache": args.no_app_cache, "count": len(picked),
                   "total": len(records), "stats": stats,
                   "records": picked}
        emit(json.dumps(payload, ensure_ascii=False, indent=1))
        return 0
    for r in picked:
        emit(fmt_line(r))
    by_src = {}
    for r in records:
        by_src[r["source"]] = by_src.get(r["source"], 0) + 1
    emit("-- %d/%d shown | sources=%s | blobs=%d skipNonAllow=%d ioErr=%d"
         % (len(picked), len(records), json.dumps(by_src, sort_keys=True),
            stats["appBlobs"], stats["skippedNonAllowlist"],
            stats["ioErrors"]))
    return 0


def find_by_id(records, needle):
    needle_l = needle.lower()
    exact = [r for r in records
             if r["id"].lower() == needle_l
             or r["id"].lower().endswith(needle_l)]
    if exact:
        return exact
    return [r for r in records if needle_l in r["id"].lower()
            or needle_l in r["title"].lower()]


def cmd_inspect(args):
    roots = default_roots(args.root)
    stats = _stats_default()
    records = collect(roots, source="all",
                      no_app_cache=args.no_app_cache, stats=stats)
    hits = find_by_id(records, args.id)
    if args.json:
        emit(json.dumps({"schemaVersion": SCHEMA, "id": args.id,
                         "count": len(hits), "records": hits},
                        ensure_ascii=False, indent=1))
        return 0 if hits else 1
    if not hits:
        emit(f"NOT_FOUND id={args.id} (records={len(records)})")
        return 1
    for r in hits[:10]:
        emit(f"== {r['source']}/{r['kind']} [{short_id(r)}] {r['title']}")
        emit(f"   when={r['when']} ref={r['ref']}"
             + (f" account={r['account']}" if r.get("account") else ""))
        emit(f"   thumb={r['thumb']}")
        for k in ("lastUser", "lastAssistant", "last_user_prompt",
                  "last_assistant_resp", "entries", "messages",
                  "hasReplica", "awaitingUserResponse"):
            if k in r["extra"]:
                emit(f"   {k}={r['extra'][k]}")
    return 0


def build_pack(query, picked, total, stats):
    """에이전트 인계 3-Pack — 총 20줄 이내 강제."""
    counts = {}
    for r in picked:
        counts[r["source"]] = counts.get(r["source"], 0) + 1
    lines = ["## 결론"]
    if not picked:
        lines.append("- 매칭 흔적 0건 — 키워드 변경 또는 "
                     "`--no-app-cache` 조합으로 재시도.")
    else:
        lines.append(
            f"- GrokBot 흔적 '{query}' 매칭 {len(picked)}/{total}건 "
            f"({', '.join(f'{k}={v}' for k, v in sorted(counts.items()))}).")
        top = picked[0]
        lines.append(f"- 최신 매칭: {top['title']} "
                     f"({top['when']}, {top['source']}/{top['kind']}).")
    lines.append("## 근거")
    budget = 20 - len(lines) - 6  # 헤더 2 + 방향 3 + 여유 1
    for r in picked[: max(1, budget)]:
        lines.append(f"- {r['source']}/{r['kind']} `{short_id(r)}` "
                     f"{r['when']} — {r['ref']}")
    lines.append("## 실행 방향")
    lines.append(f"- `python -B scripts/grokbot_trace_thumb.py thumbs "
                 f"--query \"{query}\" --limit 10` 재확인")
    if picked:
        lines.append(f"- `python -B scripts/grokbot_trace_thumb.py inspect "
                     f"--id {picked[0]['id']}` 턴/본문 확인")
    lines.append("- 지시서 저장: `python -B scripts/brief_save.py save "
                 "--draft <파일> --agent <X> --topic <kebab>`")
    non_empty = [l for l in lines if l.strip()]
    if len(non_empty) > 20:  # 하드 캡 — 근거 줄부터 절삭
        head = [l for l in lines if l.strip()][:17]
        lines = head + ["- (근거 추가분 절삭 — thumbs --json 참조)",
                        "## 실행 방향",
                        f"- `thumbs --query \"{query}\"` 재확인"]
    return "\n".join(lines)


def cmd_devin_pack(args):
    roots = default_roots(args.root)
    stats = _stats_default()
    records = collect(roots, source="all",
                      no_app_cache=args.no_app_cache, stats=stats)
    if args.id:
        picked = find_by_id(records, args.id)
        query = args.id
    else:
        picked = order(records, query=args.query, limit=8)
        query = args.query
    pack = build_pack(query, picked, len(records), stats)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(pack + "\n", encoding="utf-8", newline="\n")
        emit(pack)
        emit(f"-- wrote {args.out}")
    else:
        emit(pack)
    return 0


def cmd_errors(args):
    """에러성 레코드만 골라 핑거프린트별로 중복 압축해 보고."""
    roots = default_roots(args.root)
    stats = _stats_default()
    records = collect(roots, source="all",
                      no_app_cache=args.no_app_cache, stats=stats)
    errs = [r for r in records if is_errorish(r)]
    groups = compress_errors(
        errs, key=lambda r: (r["title"] or "") + " | " + (r["thumb"] or ""))
    groups.sort(key=lambda g: (-g["count"], g["fingerprint"]))
    if args.json:
        payload = {"schemaVersion": SCHEMA, "errors": len(errs),
                   "unique": len(groups),
                   "groups": [{"fingerprint": g["fingerprint"],
                               "count": g["count"],
                               "ids": [x["id"] for x in g["items"][:8]],
                               "sample": redact(thumb(
                                   g["items"][0]["title"] + " | "
                                   + g["items"][0]["thumb"], 200))}
                              for g in groups[: args.limit]]}
        emit(json.dumps(payload, ensure_ascii=False, indent=1))
        return 0
    for g in groups[: args.limit]:
        top = g["items"][0]
        emit(f"[{g['fingerprint']}] x{g['count']} "
             f"[{top['source']}/{top['kind']}] {top['title']} "
             f"| {top['thumb']}")
    emit(f"-- errors={len(errs)} unique={len(groups)} "
         f"records={len(records)}")
    return 0


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(
        description="GrokBot 썸네일 스캐너 + 5대 흔적 폴백 (read-only)")
    ap.add_argument("--root", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)

    t = sub.add_parser("thumbs", help="1줄 썸네일 표")
    t.add_argument("--query", default=None)
    t.add_argument("--limit", type=int, default=20)
    t.add_argument("--source", default="all",
                   choices=("all", "app") + SOURCES_T2)
    t.add_argument("--no-app-cache", action="store_true")
    t.add_argument("--json", action="store_true")
    t.set_defaults(fn=cmd_thumbs)

    i = sub.add_parser("inspect", help="특정 세션/지시서 상세")
    i.add_argument("--id", required=True)
    i.add_argument("--no-app-cache", action="store_true")
    i.add_argument("--json", action="store_true")
    i.set_defaults(fn=cmd_inspect)

    d = sub.add_parser("devin-pack", help="Devin 인계 3-Pack (≤20줄)")
    g = d.add_mutually_exclusive_group(required=True)
    g.add_argument("--query", default=None)
    g.add_argument("--id", default=None)
    d.add_argument("--no-app-cache", action="store_true")
    d.add_argument("--out", default=None)
    d.set_defaults(fn=cmd_devin_pack)

    e = sub.add_parser("errors", help="에러 핑거프린트 중복 압축 표")
    e.add_argument("--limit", type=int, default=20)
    e.add_argument("--no-app-cache", action="store_true")
    e.add_argument("--json", action="store_true")
    e.set_defaults(fn=cmd_errors)

    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
