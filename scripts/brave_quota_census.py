#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Brave 쿼터/429·검색 불안정 실태 집계 도구 (devin-uaw-05).

- 입력: 로그 파일 또는 디렉터리 경로 (기본: logs\\ + var\\ 최근 7일 파일)
- NDJSON 라인({"ts","probe","message","data"})과 일반 텍스트 로그 라인 모두 파싱.
- 일자별·시간대별로 brave 429/quota/timeout/empty/failure/skip,
  Naver 대체, Gemini rescue 발생 수를 센다.
- 출력은 카운트/파일명뿐 — 로그 원문·쿼리 본문·키 값을 절대 출력하지 않는다(A3).
"""
import argparse
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone

CATEGORIES = [
    "brave_429",
    "brave_quota_exhausted",
    "brave_quota",
    "brave_timeout",
    "brave_empty",
    "brave_failure",
    "brave_skip",
    "brave_mentions",
    "web_search",
    "naver_fallback",
    "gemini_rescue",
]

TS_RE = re.compile(r"(\d{4}-\d{2}-\d{2})[T ](\d{2}):(\d{2}):(\d{2})")
ISO_Z_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")

# 분류 패턴: (카테고리, 브레이브 필요 여부, 정규식 목록 — 모두 대소문자 무시)
_RULES = [
    ("brave_429", True, re.compile(r"429|too many requests", re.I)),
    ("brave_quota_exhausted", True, re.compile(r"quota_exhausted|quota.{0,20}exhaust|exhaust.{0,20}quota|quotaExhausted", re.I)),
    ("brave_quota", True, re.compile(r"quota", re.I)),
    ("brave_timeout", True, re.compile(r"timeout|timed out|await_timeout", re.I)),
    ("brave_empty", True, re.compile(r"empty|zero result|returned 0|returnedCount=0|no results|0 results", re.I)),
    ("brave_failure", True, re.compile(r"provider failure|failureReason|api_fail|errorClass=(?!none)\w+|disabled|providerDisabled", re.I)),
    ("brave_skip", True, re.compile(r"breaker|cooldown|skipp", re.I)),
    ("naver_fallback", False, re.compile(r"falling back to naver|naver fallback|braveToNaver|naver-first|naver primary", re.I)),
    ("gemini_rescue", False, re.compile(r"gemini.{0,40}(rescue|expand|ground|worker|search)|searchRescue|gemini_search", re.I)),
]

BRAVE_RE = re.compile(r"brave", re.I)
WEB_SEARCH_PROBE = "WEB_SEARCH"


def iter_log_files(paths, include_globs, max_mb, min_mtime, exclude_dirs=None):
    """디렉터리는 재귀 순회, 파일은 그대로. realpath 중복 제거.
    exclude_dirs: 경로 세그먼트에 포함되면 제외할 디렉터리명 목록."""
    import fnmatch

    exclude_dirs = {d.lower() for d in (exclude_dirs or [])}
    seen = set()
    for base in paths:
        if not os.path.exists(base):
            continue
        if os.path.isfile(base):
            candidates = [base]
        else:
            candidates = []
            for root, dirs, names in os.walk(base):
                dirs[:] = [d for d in dirs if d.lower() not in exclude_dirs]
                for name in names:
                    candidates.append(os.path.join(root, name))
        for cand in candidates:
            rp = os.path.realpath(cand)
            if rp in seen:
                continue
            try:
                st = os.stat(rp)
            except OSError:
                continue
            if st.st_size == 0 or st.st_size > max_mb * 1024 * 1024:
                continue
            if include_globs and not any(
                fnmatch.fnmatch(os.path.basename(rp).lower(), g.lower()) for g in include_globs
            ):
                continue
            if min_mtime is not None and st.st_mtime < min_mtime:
                continue
            seen.add(rp)
            yield rp


def parse_ts(line, obj):
    """(UTC naive datetime, 'utc'|'local'|None) 반환."""
    if obj is not None:
        ts = obj.get("ts")
        if isinstance(ts, str) and ISO_Z_RE.match(ts):
            try:
                s = ts.replace("Z", "+00:00")
                dt = datetime.fromisoformat(s)
                return dt.replace(tzinfo=None), "utc"
            except ValueError:
                pass
    m = TS_RE.search(line)
    if m:
        try:
            y, mo, d = (int(x) for x in m.group(1).split("-"))
            hh = int(m.group(2))
            return datetime(y, mo, d, hh), "local" if obj is None else "utc"
        except ValueError:
            return None, None
    return None, None


def flatten_for_match(line, obj):
    """매칭용 문자열: message + where + data 직렬화(해시/라벨만, 출력엔 안 씀)."""
    if obj is None:
        return line
    parts = [str(obj.get("message") or ""), str(obj.get("where") or "")]
    data = obj.get("data")
    if data:
        try:
            parts.append(json.dumps(data, ensure_ascii=False))
        except (TypeError, ValueError):
            parts.append(str(data))
    return " ".join(parts)


def classify(line, obj):
    """한 줄 → 카테고리 집합."""
    cats = set()
    hay = flatten_for_match(line, obj)
    if obj is not None and obj.get("probe") == WEB_SEARCH_PROBE:
        cats.add("web_search")
    has_brave = bool(BRAVE_RE.search(hay))
    if has_brave:
        cats.add("brave_mentions")
    for name, needs_brave, rx in _RULES:
        if needs_brave and not has_brave:
            continue
        if rx.search(hay):
            cats.add(name)
    return cats


def census(paths, days=7, include_globs=None, max_mb=64, report_tz_offset=9,
           mtime_fallback=True, exclude_dirs=None):
    """로그 파일들을 집계해 결과 dict를 반환."""
    include_globs = include_globs or ["*.ndjson", "*.log", "*.out", "*.err", "*.jsonl"]
    if exclude_dirs is None:
        exclude_dirs = ["backup", ".git", "node_modules"]
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    cutoff = now - timedelta(days=days)
    min_mtime = (cutoff - timedelta(days=1)).timestamp()  # 경계 여유
    tz_delta = timedelta(hours=report_tz_offset)

    files_scanned = 0
    lines_scanned = 0
    events_seen = set()  # NDJSON (ts, fingerprint) 중복 제거
    undated_lines = 0
    out_of_window = 0
    file_stats = []  # {path, lines, classified} — 파일명만, 내용 없음

    per_day = {c: Counter() for c in CATEGORIES}
    per_hour = Counter()  # (date, hour) -> 총 이벤트 수 (카테고리 합산 아님, 분류된 라인 수)
    hour_hits = {c: Counter() for c in CATEGORIES}

    for path in iter_log_files(paths, include_globs, max_mb, min_mtime, exclude_dirs):
        files_scanned += 1
        file_lines = 0
        file_classified = 0
        file_mtime = datetime.fromtimestamp(os.path.getmtime(path))
        try:
            fh = open(path, "r", encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                file_lines += 1
                lines_scanned += 1
                line = line.rstrip("\n")
                if not line.strip():
                    continue
                obj = None
                if line.startswith("{"):
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        obj = None
                cats = classify(line, obj)
                if not cats:
                    continue
                dt, tzkind = parse_ts(line, obj)
                if obj is not None:
                    fp = obj.get("fingerprint") or ""
                    key = (str(obj.get("ts")), str(fp))
                    if fp and key in events_seen:
                        continue
                    events_seen.add(key)
                if dt is None:
                    undated_lines += 1
                    if not mtime_fallback:
                        continue
                    dt = file_mtime
                    tzkind = "local"
                # UTC 이벤트는 리포트 TZ로 변환, 로컬시간 라인은 그대로
                if tzkind == "utc":
                    local_dt = dt + tz_delta
                else:
                    local_dt = dt
                if local_dt < cutoff + tz_delta:
                    out_of_window += 1
                    continue
                day = local_dt.strftime("%Y-%m-%d")
                hour = local_dt.hour
                per_hour[(day, hour)] += 1
                for c in cats:
                    per_day[c][day] += 1
                    hour_hits[c][hour] += 1
                file_classified += 1
        file_stats.append({"path": os.path.relpath(path), "lines": file_lines,
                           "classified": file_classified})

    days_sorted = sorted({d for c in CATEGORIES for d in per_day[c]} | {d for (d, _h) in per_hour})
    return {
        "window_days": days,
        "report_tz": "UTC%+d" % report_tz_offset,
        "generated_at_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "files_scanned": files_scanned,
        "lines_scanned": lines_scanned,
        "undated_lines": undated_lines,
        "out_of_window": out_of_window,
        "days": days_sorted,
        "per_day": {c: dict(per_day[c]) for c in CATEGORIES},
        "per_hour_classified": {"%s %02d" % (d, h): n for (d, h), n in sorted(per_hour.items())},
        "hour_histogram": {c: {str(h): n for h, n in sorted(hour_hits[c].items())} for c in CATEGORIES},
        "totals": {c: sum(per_day[c].values()) for c in CATEGORIES},
        "files": sorted(file_stats, key=lambda f: -f["classified"]),
    }


def render_markdown(result):
    """일자별 표 + 시간대 히스토그램 (카운트만, 원문 없음)."""
    out = []
    out.append("# Brave quota/429 census")
    out.append("")
    out.append("- window: last %d days, report tz %s, generated %s"
              % (result["window_days"], result["report_tz"], result["generated_at_utc"]))
    out.append("- files_scanned=%d lines_scanned=%d undated=%d out_of_window=%d"
              % (result["files_scanned"], result["lines_scanned"],
                 result["undated_lines"], result["out_of_window"]))
    out.append("")
    header = ["date", "web_search", "brave_mentions", "b_429", "b_quota_exh",
              "b_quota_any", "b_timeout", "b_empty", "b_failure", "b_skip",
              "naver_fb", "gemini_rescue"]
    keys = ["web_search", "brave_mentions", "brave_429", "brave_quota_exhausted",
            "brave_quota", "brave_timeout", "brave_empty", "brave_failure",
            "brave_skip", "naver_fallback", "gemini_rescue"]
    out.append("| " + " | ".join(header) + " |")
    out.append("|" + "|".join(["---"] * len(header)) + "|")
    totals = {k: 0 for k in keys}
    for day in result["days"]:
        row = [day]
        for k in keys:
            n = result["per_day"].get(k, {}).get(day, 0)
            totals[k] += n
            row.append(str(n))
        out.append("| " + " | ".join(row) + " |")
    row = ["**TOTAL**"] + [str(totals[k]) for k in keys]
    out.append("| " + " | ".join(row) + " |")
    out.append("")
    out.append("## hour-of-day histogram (classified lines)")
    out.append("")
    hours = sorted({h for c in CATEGORIES for h in result["hour_histogram"][c]})
    out.append("| hour | " + " | ".join(k.replace("brave_", "b_") for k in keys) + " |")
    out.append("|" + "|".join(["---"] * (len(keys) + 1)) + "|")
    for h in hours:
        row = [h + ":00"]
        for k in keys:
            row.append(str(result["hour_histogram"].get(k, {}).get(h, 0)))
        out.append("| " + " | ".join(row) + " |")
    out.append("")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Brave quota/429 census over demo-1 logs")
    ap.add_argument("paths", nargs="*", default=None,
                    help="log files or dirs (default: logs\\ var\\ if present)")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--include-glob", action="append", default=None)
    ap.add_argument("--max-mb", type=int, default=64)
    ap.add_argument("--tz-offset-hours", type=int, default=9)
    ap.add_argument("--no-mtime-fallback", action="store_true")
    ap.add_argument("--exclude-dir", action="append", default=None,
                    help="path-segment dir names to skip (default: backup,.git,node_modules)")
    ap.add_argument("--json", dest="json_out", default=None)
    ap.add_argument("--md", dest="md_out", default=None)
    args = ap.parse_args(argv)

    paths = args.paths
    if not paths:
        # 기본: 제품 로그 — logs\ ndjson + var\rag-launcher\ 서버 콘솔 캡처
        paths = [p for p in ("logs", os.path.join("var", "rag-launcher"))
                 if os.path.isdir(p)] or ["logs"]

    result = census(
        paths,
        days=args.days,
        include_globs=args.include_glob,
        max_mb=args.max_mb,
        report_tz_offset=args.tz_offset_hours,
        mtime_fallback=not args.no_mtime_fallback,
        exclude_dirs=args.exclude_dir,
    )
    md = render_markdown(result)
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)
    if args.md_out:
        with open(args.md_out, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(md)
    sys.stdout.write(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
