#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PASTE_CODEX_* 지시서 품질 vs 결과 상관 계량기.

입력(읽기 전용):
  - <brief-dir>/PASTE_CODEX_*.txt   DOT가 Codex에 배달한 지시서 본문
  - 채널 파일(GROK_DOT_CHANNEL.md)   CLAIM/DONE/PARTIAL/BLOCKED/FAILED 라인

지시서별 추출 특징:
  bytes/chars/lines, 수정허용 파일 수(allowed_edit_count), ANTI-STOP 유무,
  Acceptance 섹션 유무, 발행 시각(파일 mtime, KST 로컬).

결과 조인:
  파일명 slug(PASTE_CODEX_ 접두·_YYYYMMDD·_해시 꼬리 제거)를 소문자 alnum으로
  정규화해 채널 라인 본문의 동일 정규화 문자열에서 부분일치 검색.
  첫 terminal 판정(DONE/PARTIAL/BLOCKED/FAILED; CHANNEL_DONE→DONE 환산)을
  그 지시서의 결과로 채택, 발행→판정 분을 지연으로 기록.

집계:
  크기 버킷(<2KB/2-6KB/>6KB)·수정허용 버킷(0/1-3/>=4)·ANTI-STOP 유무별
  DONE율·판정지연 중앙값 + Spearman(bytes↔done, bytes↔분).

재현성: 파일명·라인 정렬, 고정 임계값, wall-clock 미사용(mtime은 파일 속성).
--selftest: 임시 fixture로 조인·버킷·지연 계산을 검증하고 PASS/FAIL 출력.
"""
import argparse
import datetime as dt
import io
import json
import os
import re
import sys
import tempfile

CHANNEL_RE = re.compile(
    r"^\[(\d{4}-\d{2}-\d{2}) (\d{2}):(\d{2}) KST\] (\S+) -> (\S+) \| ([A-Z_]+) \| (.*)$"
)
TERMINAL = ("DONE", "PARTIAL", "BLOCKED", "FAILED")
VERDICT_MAP = {"CHANNEL_DONE": "DONE"}
DONE_LIKE = ("DONE",)

BRIEF_PREFIX = "PASTE_CODEX_"
SIZE_BUCKETS = [(0, 2047, "small<2KB"), (2048, 6144, "mid2-6KB"), (6145, None, "large>6KB")]
ALLOW_BUCKETS = [(0, 0, "0"), (1, 3, "1-3"), (4, None, ">=4")]

ALLOW_LINE_RE = re.compile(r"(수정\s*허용|수정허용|변경\s*허용|allowed\s*edit|edit\s*allow)", re.IGNORECASE)
PATH_TOKEN_RE = re.compile(r"[A-Za-z0-9_.~\-]+(?:[\\/][A-Za-z0-9_.~\-]+)+|[A-Za-z0-9_.~\-]+\.(?:py|md|java|js|cjs|ts|txt|yaml|yml|json|ps1|bat|cmd|html|css)\b")
HANDOFF_RE = re.compile(r"data[\\/]agent-handoff[\\/]([A-Za-z0-9_.~\-]+)")
MIN_SLUG_NORM = 6


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


BRIEF_STEM_RE = re.compile(r"^PASTE_[A-Z]+_")


def _stem(name):
    return name[:-4] if name.lower().endswith(".txt") else name


def _slug_from_name(name):
    stem = _stem(name)
    stem = BRIEF_STEM_RE.sub("", stem, count=1)
    while True:  # 꼬리 _YYYYMMDD[-HHMM]·_8hex 는 몇 개든 반복 제거
        new = re.sub(r"_(?:\d{8}(?:-\d{4})?|[0-9a-fA-F]{8})$", "", stem)
        if new == stem:
            return stem
        stem = new


def _median(xs):
    xs = sorted(xs)
    n = len(xs)
    if not n:
        return None
    m = n // 2
    return xs[m] if n % 2 else (xs[m - 1] + xs[m]) / 2.0


def _bucket(v, spec):
    for lo, hi, label in spec:
        if v >= lo and (hi is None or v <= hi):
            return label
    return "?"


def _spearman(xs, ys):
    """동점 평균순위 Spearman. n<3 또는 한쪽 분산 0이면 None."""
    n = len(xs)
    if n < 3 or len(set(xs)) < 2 or len(set(ys)) < 2:
        return None

    def ranks(v):
        order = sorted(range(n), key=lambda i: v[i])
        r = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j + 1 < n and v[order[j + 1]] == v[order[i]]:
                j += 1
            avg = (i + j) / 2.0 + 1.0
            for k in range(i, j + 1):
                r[order[k]] = avg
            i = j + 1
        return r

    rx, ry = ranks(xs), ranks(ys)
    mx, my = sum(rx) / n, sum(ry) / n
    cov = sum((rx[i] - mx) * (ry[i] - my) for i in range(n))
    vx = sum((v - mx) ** 2 for v in rx)
    vy = sum((v - my) ** 2 for v in ry)
    if not vx or not vy:
        return None
    return round(cov / (vx * vy) ** 0.5, 4)


def extract_brief(path):
    st = os.stat(path)
    with io.open(path, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    allowed = set()
    for line in text.splitlines():
        if ALLOW_LINE_RE.search(line):
            allowed.update(t.lower() for t in PATH_TOKEN_RE.findall(line))
    return {
        "file": os.path.basename(path),
        "slug": _slug_from_name(os.path.basename(path)),
        "bytes": st.st_size,
        "chars": len(text),
        "lines": text.count("\n") + (1 if text and not text.endswith("\n") else 0),
        "allowed_edit_count": len(allowed),
        "antistop": "ANTI-STOP" in text.upper(),
        "has_acceptance": ("Acceptance" in text) or ("완료 조건" in text),
        "issued_minute": dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
        # 조인 후보: [0] 파일명 전체 stem(날짜 포함, dispatch 에코 정밀 매칭)
        # [1..] slug + 본문 handoff-dir 이름(느슨 매칭)
        "candidates": [_stem(os.path.basename(path)),
                       _slug_from_name(os.path.basename(path))]
        + sorted(set(HANDOFF_RE.findall(text))),
    }


def scan_channel(channel_paths):
    """terminal 판정 라인을 (정규화 본문, 분, verdict) 목록으로. 다중 파일 허용."""
    rows = []
    for channel_path in channel_paths:
        if not os.path.isfile(channel_path):
            continue
        with io.open(channel_path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                m = CHANNEL_RE.match(line.rstrip("\n"))
                if not m:
                    continue
                d, hh, mm, _s, _t, verdict, rest = m.groups()
                verdict = VERDICT_MAP.get(verdict, verdict)
                if verdict not in TERMINAL:
                    continue
                minute = dt.datetime.strptime(
                    d + " " + hh + ":" + mm, "%Y-%m-%d %H:%M")
                rows.append((_norm(rest), minute, verdict))
    rows.sort(key=lambda r: r[1])
    return rows


def join_outcome(brief, term_rows):
    """분 순으로 정렬된 채널 행에서 slug + handoff-dir 후보를 검색.

    발행 시각(mtime) 이후의 첫 terminal 판정만 채택 — 이전 언급은 선행 사이클
    잡음으로 간주해 unmatched 처리."""
    issued = dt.datetime.strptime(brief["issued_minute"], "%Y-%m-%d %H:%M")
    # Lower bound on the existing sorted rows, including the issuance minute.
    lo, hi = 0, len(term_rows)
    while lo < hi:
        mid = (lo + hi) // 2
        if term_rows[mid][1] < issued:
            lo = mid + 1
        else:
            hi = mid

    best = None  # (minute, verdict, matched_token)
    for cand in brief.get("candidates") or [brief["slug"]]:
        sn = _norm(cand)
        if len(sn) < MIN_SLUG_NORM:
            continue
        for i in range(lo, len(term_rows)):
            text, minute, verdict = term_rows[i]
            if sn in text and (best is None or minute < best[0]):
                best = (minute, verdict, cand)
                break
    if best is None:
        return None, None, None
    minute, verdict, token = best
    return verdict, round((minute - issued).total_seconds() / 60.0, 1), token


def compute(brief_dir, channel_paths, pattern="PASTE_CODEX_*.txt"):
    import glob as _g
    if isinstance(channel_paths, str):
        channel_paths = [channel_paths]
    if isinstance(pattern, str):
        pattern = [pattern]
    paths = sorted({p for pat in pattern
                    for p in _g.glob(os.path.join(brief_dir, pat))})
    briefs = []
    for p in paths:
        try:
            briefs.append(extract_brief(p))
        except OSError:
            continue
    term_rows = scan_channel(channel_paths)
    for b in briefs:
        verdict, mins, token = join_outcome(b, term_rows)
        b["outcome"] = verdict
        b["minutes_to_terminal"] = mins
        b["matched_token"] = token
        b["size_bucket"] = _bucket(b["bytes"], SIZE_BUCKETS)
        b["allow_bucket"] = _bucket(b["allowed_edit_count"], ALLOW_BUCKETS)

    def group(keyfn):
        out = {}
        for b in briefs:
            g = out.setdefault(keyfn(b), {"n": 0, "matched": 0, "done": 0,
                                          "verdicts": {}, "minutes": []})
            g["n"] += 1
            if b["outcome"]:
                g["matched"] += 1
                g["verdicts"][b["outcome"]] = g["verdicts"].get(b["outcome"], 0) + 1
                if b["outcome"] in DONE_LIKE:
                    g["done"] += 1
                if b["minutes_to_terminal"] is not None:
                    g["minutes"].append(b["minutes_to_terminal"])
        for g in out.values():
            g["done_rate_over_matched"] = (round(g["done"] / g["matched"], 4)
                                         if g["matched"] else None)
            g["minutes_median"] = (round(_median(g["minutes"]), 1)
                                   if g["minutes"] else None)
            del g["minutes"]
        return out

    matched = [b for b in briefs if b["outcome"]]
    return {
        "schema": "dotperf-briefq-v1",
        "inputs": {"brief_dir": brief_dir, "channels": list(channel_paths),
                   "pattern": pattern},
        "n_briefs": len(briefs),
        "n_matched": len(matched),
        "join_coverage": round(len(matched) / len(briefs), 4) if briefs else None,
        "done_rate_over_matched": (round(
            sum(1 for b in matched if b["outcome"] in DONE_LIKE) / len(matched), 4)
            if matched else None),
        "minutes_to_terminal_median": (round(_median(
            [b["minutes_to_terminal"] for b in matched
             if b["minutes_to_terminal"] is not None]), 1)
            if matched else None),
        "by_size_bucket": group(lambda b: b["size_bucket"]),
        "by_allow_bucket": group(lambda b: b["allow_bucket"]),
        "by_antistop": group(lambda b: "antistop" if b["antistop"] else "no-antistop"),
        "spearman_bytes_vs_done": _spearman(
            [b["bytes"] for b in matched],
            [1.0 if b["outcome"] in DONE_LIKE else 0.0 for b in matched]),
        "spearman_bytes_vs_minutes": _spearman(
            [b["bytes"] for b in matched if b["minutes_to_terminal"] is not None],
            [b["minutes_to_terminal"] for b in matched
             if b["minutes_to_terminal"] is not None]),
        "briefs": briefs,
    }


def _selftest():
    checks = []

    def ck(name, cond):
        checks.append((name, bool(cond)))

    with tempfile.TemporaryDirectory() as td:
        bdir = os.path.join(td, "briefs")
        os.makedirs(bdir)
        chan = os.path.join(td, "chan.md")

        def wbrief(name, body):
            p = os.path.join(bdir, name)
            with io.open(p, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(body)
            t = dt.datetime(2026, 11, 4, 9, 0).timestamp()  # 채널 10:0x 이전
            os.utime(p, (t, t))

        wbrief("PASTE_CODEX_alpha-small_20261104.txt",
               "목표: a\n수정 허용: scripts\\a.py\n[ANTI-STOP]\nAcceptance: ok\n")
        wbrief("PASTE_CODEX_beta-large_20261104.txt",
               "목표: b\n수정 허용: scripts\\b1.py, scripts\\b2.py, "
               "scripts\\b3.py, scripts\\b4.py, docs\\b.md\n" + ("x" * 7000))
        wbrief("PASTE_CODEX_gamma-nomatch_20261104.txt", "목표: g\n" + "y" * 3000)
        with io.open(chan, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("[2026-11-04 10:00 KST] dot -> grok | DONE | alpha-small: ok\n")
            fh.write("[2026-11-04 10:05 KST] dot -> grok | PARTIAL | beta-large: half\n")
            fh.write("[2026-11-04 10:06 KST] dot -> grok | INFO | ignored\n")

        ck("slug", _slug_from_name("PASTE_CODEX_display-answer-final_R4_20261015_cf73f264.txt")
           == "display-answer-final_R4")
        r = compute(bdir, chan)
        ck("n_briefs", r["n_briefs"] == 3)
        ck("matched", r["n_matched"] == 2)
        ck("outcomes", {b["slug"]: b["outcome"] for b in r["briefs"]}
           == {"alpha-small": "DONE", "beta-large": "PARTIAL",
               "gamma-nomatch": None})
        by_slug = {b["slug"]: b for b in r["briefs"]}
        ck("allow_count_beta", by_slug["beta-large"]["allowed_edit_count"] == 5)
        ck("allow_count_alpha", by_slug["alpha-small"]["allowed_edit_count"] == 1)
        ck("antistop", by_slug["alpha-small"]["antistop"] is True
           and by_slug["beta-large"]["antistop"] is False)
        ck("buckets", by_slug["beta-large"]["size_bucket"] == "large>6KB"
           and by_slug["beta-large"]["allow_bucket"] == ">=4"
           and by_slug["alpha-small"]["size_bucket"] == "small<2KB")
        ck("group_rates",
           r["by_antistop"]["antistop"]["done_rate_over_matched"] == 1.0
           and r["by_antistop"]["no-antistop"]["done_rate_over_matched"] == 0.0)
        ck("spearman_none_smalln", r["spearman_bytes_vs_done"] is None)
        # 4건 fixture — Spearman 산출 경로 검증
        wbrief("PASTE_CODEX_delta-mid_20261104.txt", "목표: d\n" + "z" * 3000)
        wbrief("PASTE_CODEX_epsilon-mid_20261104.txt", "목표: e\n" + "w" * 3100)
        with io.open(chan, "a", encoding="utf-8", newline="\n") as fh:
            fh.write("[2026-11-04 10:07 KST] dot -> grok | DONE | delta-mid: ok\n")
            fh.write("[2026-11-04 10:08 KST] dot -> grok | FAILED | epsilon-mid: x\n")
        r2 = compute(bdir, chan)
        ck("spearman_runs", r2["spearman_bytes_vs_done"] is not None)
        ck("coverage", r2["join_coverage"] == 0.8)
        ck("minutes_nonneg",
           all(b["minutes_to_terminal"] >= -60 * 24 * 365 for b in r2["briefs"]
               if b["minutes_to_terminal"] is not None))

    bad = [n for n, ok in checks if not ok]
    if bad:
        print("FAIL %s" % ", ".join(bad))
        return 1
    print("PASS (%d checks)" % len(checks))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="PASTE_CODEX 지시서 품질-결과 상관 (읽기 전용)")
    home = os.path.expanduser("~")
    ap.add_argument("--brief-dir", default=os.path.join(home, "Downloads"))
    ap.add_argument("--channel", action="append", default=None,
                    help="채널 md 경로 (반복 가능). 기본: Downloads 의 "
                         "GROK_DOT_CHANNEL* 전부(현재본+아카이브+bak)")
    ap.add_argument("--pattern", action="append", default=None,
                    help="지시서 glob (반복 가능). 기본 PASTE_CODEX_*.txt")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out", default=None)
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return _selftest()
    if args.channel:
        channels = args.channel
    else:
        import glob as _g
        channels = sorted(set(_g.glob(os.path.join(
            args.brief_dir, "GROK_DOT_CHANNEL*"))))
    m = compute(args.brief_dir, channels,
                args.pattern or ["PASTE_CODEX_*.txt"])
    if args.out:
        payload = json.dumps(m, ensure_ascii=False, sort_keys=True, indent=2)
        with io.open(args.out, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(payload + "\n")
    if args.json:
        print(json.dumps(m, ensure_ascii=False, sort_keys=True, indent=2))
    else:
        print("briefq: n=%d matched=%d coverage=%s done_rate=%s med_min=%s"
              % (m["n_briefs"], m["n_matched"], m["join_coverage"],
                 m["done_rate_over_matched"], m["minutes_to_terminal_median"]))
        for label, g in (("size", "by_size_bucket"), ("allow", "by_allow_bucket"),
                         ("antistop", "by_antistop")):
            for k in sorted(m[g]):
                v = m[g][k]
                print("%s %-14s n=%d matched=%d done_rate=%s med_min=%s verdicts=%s"
                      % (label, k, v["n"], v["matched"],
                         v["done_rate_over_matched"], v["minutes_median"],
                         v["verdicts"]))
        print("spearman bytes~done=%s bytes~min=%s"
              % (m["spearman_bytes_vs_done"], m["spearman_bytes_vs_minutes"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
