#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""analyze_devin_timeouts - Devin dispatch run 의 TIMEOUT(exit 124) 비율을
지시서 크기(PROMPT 글자수)·단계 수·admission.files 수·owner 별로 집계하는 읽기 전용 도구.

입력: devin-dispatch runs 폴더(읽기만). 출력: <out>/devin_timeouts.json + .md.
원칙(D4): 숫자와 run 폴더 이름만 출력한다. PROMPT 원문·비밀은 절대 출력하지 않는다.

  python -B scripts/rationale_hub/analyze_devin_timeouts.py \
      [--runs <dir>] [--hours 48] [--out <dir>] [--now <iso>]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
UTC = timezone.utc
ROOT = Path(os.environ.get("RAT_ROOT") or Path(__file__).resolve().parents[2])
DEFAULT_RUNS = Path(os.environ.get(
    "RAT_DEVIN_RUNS", r"C:\Users\nninn\grokbot-tools\devin-dispatch\runs"))
DEFAULT_OUT = ROOT / "var" / "rationale-hub" / "analysis"

TS_RE = re.compile(r"(\d{8})-(\d{6})_")            # search: 'dispatch-' 접두도 허용
OWNER_RE = re.compile(r"PASTE_DEVIN_([A-Za-z0-9]+)")  # collect.py 와 동일 규칙
STEP_RE = re.compile(r"(?m)^\s*(?:[A-Za-z]{1,4}\d+|\d+)\s*[:.)]\s")  # D1: / 1. / 3) 형태
TIMEOUT_EXIT = "124"

# (하한 inclusive, 상한 exclusive, 라벨). 상한 None = 무제한 버킷.
CHAR_BUCKETS = [(0, 4000, "<4k"), (4000, 8000, "4-8k"), (8000, 16000, "8-16k"),
                (16000, 32000, "16-32k"), (32000, None, ">=32k")]
FILE_BUCKETS = [(0, 1, "0"), (1, 3, "1-2"), (3, 6, "3-5"), (6, 11, "6-10"), (11, None, ">10")]
STEP_BUCKETS = [(0, 4, "<=3"), (4, 7, "4-6"), (7, 11, "7-10"), (11, None, ">10")]

# 권장 분할 크기 휴리스틱: timeout_pct <= SAFE_PCT 이고 표본 finished >= MIN_N 인
# 가장 큰 버킷의 상한을 권장 상한으로 쓴다. 전부 불안전하면 최소 버킷 상한(보수적).
SAFE_PCT = 30.0
MIN_N = 3


def parse_owner(name: str) -> str:
    m = OWNER_RE.search(name)
    return (m.group(1).lower() if m else "other")[:14]


def started_from_name(name: str):
    m = TS_RE.search(name)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S").replace(tzinfo=KST)
    except ValueError:
        return None


def _parse_iso(s: str):
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=UTC)
    except (ValueError, TypeError):
        return None


def count_steps(text: str) -> int:
    return len(STEP_RE.findall(text or ""))


def bucket_of(value, buckets) -> str:
    if value is None:
        return "unknown"
    for lo, hi, label in buckets:
        if value >= lo and (hi is None or value < hi):
            return label
    return "unknown"


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def scan_run(d: Path) -> dict:
    """run 폴더 1개 → 행(row). 모든 읽기는 실패해도 None/기본값으로 둔다."""
    row = {"run": d.name, "owner": parse_owner(d.name), "started": started_from_name(d.name),
           "exit_code": None, "verdict": "", "finished": False, "timeout": False,
           "prompt_chars": None, "files": None, "steps": 0, "minutes": None}
    mp = d / "meta.json"
    if mp.exists():
        try:
            meta = json.loads(_read(mp))
        except ValueError:
            meta = {}
        st = _parse_iso(meta.get("startedAt", ""))  # UTC → KST 변환, dirname 보다 우선
        if st:
            row["started"] = st.astimezone(KST)
        files = (meta.get("admission") or {}).get("files")
        if isinstance(files, list):
            row["files"] = len(files)
        elif isinstance(files, int):
            row["files"] = files
    pp = d / "PROMPT.txt"
    if pp.exists():
        txt = _read(pp)
        row["prompt_chars"] = len(txt)
        row["steps"] = count_steps(txt)
    ec = d / "exit_code.txt"
    if ec.exists():
        code = _read(ec).strip()[:6]
        row["exit_code"] = code
        row["finished"] = True
        row["timeout"] = code == TIMEOUT_EXIT
        if row["started"]:
            try:
                fin = datetime.fromtimestamp(ec.stat().st_mtime, KST)
                row["minutes"] = round((fin - row["started"]).total_seconds() / 60.0, 2)
            except OSError:
                pass
    vt = d / "verdict.txt"
    if vt.exists():
        row["verdict"] = _read(vt).strip().splitlines()[0][:40] if _read(vt).strip() else ""
    return row


def scan_runs(runs_dir: Path, now: datetime, hours: float) -> list[dict]:
    """시작 시각이 now-hours 이후인 run 만 수집, 최신순 정렬."""
    rows: list[dict] = []
    cut = now - timedelta(hours=hours)
    try:
        dirs = [p for p in Path(runs_dir).iterdir() if p.is_dir()]
    except OSError:
        return rows
    for d in dirs:
        row = scan_run(d)
        if row["started"] is None or row["started"] < cut:
            continue  # 시작 시각 불명/창 밖 → 집계 제외
        row["prompt_bucket"] = bucket_of(row["prompt_chars"], CHAR_BUCKETS)
        row["files_bucket"] = bucket_of(row["files"], FILE_BUCKETS)
        row["steps_bucket"] = bucket_of(row["steps"], STEP_BUCKETS)
        rows.append(row)
    rows.sort(key=lambda r: r["started"], reverse=True)
    return rows


def _pct(n: int, d: int):
    return round(100.0 * n / d, 1) if d else None


def _group(rows: list[dict], key: str, buckets=None) -> list[dict]:
    acc: dict[str, dict] = {}
    for r in rows:
        g = acc.setdefault(r.get(key) or "unknown", {"n": 0, "finished": 0, "timeouts": 0})
        g["n"] += 1
        g["finished"] += 1 if r["finished"] else 0
        g["timeouts"] += 1 if r["timeout"] else 0
    out = []
    order = {label: i for i, (_, _, label) in enumerate(buckets or [])}
    for name, g in acc.items():
        out.append({"bucket": name, "n": g["n"], "finished": g["finished"],
                    "timeouts": g["timeouts"], "timeout_pct": _pct(g["timeouts"], g["finished"])})
    out.sort(key=lambda x: (order.get(x["bucket"], len(order)), x["bucket"]))
    return out


def _recommend(dim: list[dict], buckets) -> int | None:
    """마지막 안전 버킷의 상한(= '이 값 미만으로 쪼개라' 는 뜻). 안전 버킷 없으면 최소 상한."""
    last_hi = None
    for lo, hi, label in buckets:
        g = next((b for b in dim if b["bucket"] == label), None)
        if g and g["finished"] >= MIN_N and (g["timeout_pct"] or 0.0) <= SAFE_PCT:
            last_hi = hi  # hi=None(무제한 버킷)이면 '상한 불필요'로 기록
    if last_hi is None and not any(b["finished"] >= MIN_N and (b["timeout_pct"] or 0.0) <= SAFE_PCT
                                   for b in dim):
        first = next((hi for _, hi, _ in buckets if hi is not None), None)
        return first
    return last_hi


def build_report(rows: list[dict], hours: float) -> dict:
    fin = [r for r in rows if r["finished"]]
    tos = [r for r in rows if r["timeout"]]
    durs = [r["minutes"] for r in fin if r["minutes"] is not None]
    owners: dict[str, dict] = {}
    for r in rows:
        o = owners.setdefault(r["owner"], {"owner": r["owner"], "runs": 0, "finished": 0,
                                           "timeouts": 0, "evidence_runs": []})
        o["runs"] += 1
        o["finished"] += 1 if r["finished"] else 0
        if r["timeout"]:
            o["timeouts"] += 1
            if len(o["evidence_runs"]) < 8:
                o["evidence_runs"].append(r["run"])  # 근거는 run 이름뿐
    top = sorted(owners.values(), key=lambda o: (-o["timeouts"], -o["runs"], o["owner"]))[:5]
    for o in top:
        o["timeout_pct"] = _pct(o["timeouts"], o["finished"])
    ps, fs, ss = _group(rows, "prompt_bucket", CHAR_BUCKETS), \
        _group(rows, "files_bucket", FILE_BUCKETS), _group(rows, "steps_bucket", STEP_BUCKETS)
    verdicts: dict[str, int] = {}
    for r in fin:
        verdicts[r["verdict"] or "?"] = verdicts.get(r["verdict"] or "?", 0) + 1
    return {
        "schema": "awx.rationale.devin-timeouts.v1", "generated": datetime.now(KST).isoformat(timespec="seconds"),
        "window_hours": hours, "runs": [r["run"] for r in rows],
        "overall": {"runs": len(rows), "finished": len(fin), "timeouts": len(tos),
                    "timeout_pct": _pct(len(tos), len(fin)),
                    "avg_minutes": round(sum(durs) / len(durs), 1) if durs else None},
        "prompt_size": ps, "file_count": fs, "step_count": ss,
        "verdicts": verdicts, "top_owners": top,
        "recommendation": {
            "rule": f"timeout_pct<={SAFE_PCT}% 이고 finished>={MIN_N} 인 가장 큰 버킷의 상한 "
                    f"(없으면 최소 버킷 상한; 무제한 안전이면 null)",
            "max_prompt_chars": _recommend(ps, CHAR_BUCKETS),
            "max_files": _recommend(fs, FILE_BUCKETS),
            "max_steps": _recommend(ss, STEP_BUCKETS)},
        "detail_rows": [{"run": r["run"], "owner": r["owner"], "exit": r["exit_code"],
                         "verdict": r["verdict"], "timeout": r["timeout"], "minutes": r["minutes"],
                         "prompt_chars": r["prompt_chars"], "files": r["files"], "steps": r["steps"]}
                        for r in rows],
    }


def _tbl(rows, label):
    L = [f"| {label} | n | finished | timeout | timeout% |", "|---|---|---|---|---|"]
    for b in rows:
        L.append(f"| {b['bucket']} | {b['n']} | {b['finished']} | {b['timeouts']} | {b['timeout_pct']} |")
    return L


def render_md(rep: dict) -> str:
    o, rec = rep["overall"], rep["recommendation"]
    L = [f"# Devin TIMEOUT 분석 (최근 {rep['window_hours']:g}h, 생성 {rep['generated']} KST)", "",
         f"- run {o['runs']}건 / 종료 {o['finished']}건 / TIMEOUT {o['timeouts']}건 "
         f"(종료분의 {o['timeout_pct']}%) / 평균 {o['avg_minutes']}분",
         f"- 권장 분할 크기(휴리스틱): PROMPT <{rec['max_prompt_chars']}자, "
         f"admission.files <{rec['max_files']}개, 단계 <{rec['max_steps']}개 — {rec['rule']}", "",
         "## PROMPT 글자수 vs timeout"]
    L += _tbl(rep["prompt_size"], "chars") + ["", "## admission.files 수 vs timeout"]
    L += _tbl(rep["file_count"], "files") + ["", "## 단계 수 vs timeout"]
    L += _tbl(rep["step_count"], "steps") + ["", "## owner 상위 (timeout 수)",
                                           "| owner | runs | finished | timeout | timeout% | 근거 run |", "|---|---|---|---|---|---|"]
    for t in rep["top_owners"]:
        L.append(f"| {t['owner']} | {t['runs']} | {t['finished']} | {t['timeouts']} | "
                 f"{t.get('timeout_pct')} | {', '.join(t['evidence_runs'])} |")
    L += ["", f"- verdict 분포: {rep['verdicts']}", "",
          "- 근거는 run 폴더 이름뿐이며 PROMPT 원문·비밀은 포함하지 않는다 (D4)."]
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Devin run TIMEOUT 원인 분석 (읽기 전용)")
    ap.add_argument("--runs", default=str(DEFAULT_RUNS), help="devin-dispatch runs 폴더")
    ap.add_argument("--hours", type=float, default=48.0, help="분석 창(시간, 기본 48)")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="출력 폴더")
    ap.add_argument("--now", default=None, help="기준 시각 ISO(테스트용)")
    a = ap.parse_args(argv)
    now = _parse_iso(a.now) if a.now else None
    now = (now.astimezone(KST) if now else datetime.now(KST))
    rep = build_report(scan_runs(Path(a.runs), now, a.hours), a.hours)
    rep["now"] = now.isoformat(timespec="seconds")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "devin_timeouts.json").write_text(
        json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "devin_timeouts.md").write_text(render_md(rep), encoding="utf-8")
    o = rep["overall"]
    print(f"runs={o['runs']} finished={o['finished']} timeouts={o['timeouts']} "
          f"({o['timeout_pct']}%) -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
