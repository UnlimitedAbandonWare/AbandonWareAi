#!/usr/bin/env python3
"""doc_dupes.py - P3 dupes/conflicts/stale map over P1 inventory.json (offline, stdlib).

Usage: python -B tools/docopt/doc_dupes.py --root . --inv <P1/inventory.json> --outdir <P3>
Winner order: DOC-TIER tier (T0>T1>T2>T3>T4) > code anchor (refs desc) > newest mtime.
"""
import argparse, json, os, re, sys

TIER_RANK = {"T0": 0, "T1": 1, "T2": 2, "T3": 3, "T4": 4}
NEAR_TIERS = {"T1", "T2"}
NEAR_MAX_BYTES = 200_000
NEAR_JACCARD = 0.8
SHINGLE_N = 5

# ---- KEYS table: value-extraction regexes per fact key (W2d) ----
KEYS = {
    "devin_concurrent": [  # Devin 동시 실행 수 (1-2자리 캡; 큐/queue 줄은 devin_queue로 분리)
        re.compile(r"Devin\s*(?<!\d)(\d{1,2})\s*개", re.I),  # 'Devin N개' 직접 인접만 (브리핑/번째류 제외)
        re.compile(r"Devin[^\n]{0,15}?최대\s*(\d{1,2})", re.I),
        re.compile(r"MaxConcurrent\D{0,12}(\d{1,2})", re.I),
    ],
    "live_call_cap": [  # 라이브 호출 상한 (반드시 '회' 단위 캡만)
        re.compile(r"라이브[^\n]{0,25}?(\d{1,3})\s*회"),
        re.compile(r"live\s*call[^\n]{0,15}?(\d{1,3})", re.I),
        re.compile(r"(?:호출|call)\s*상한[^\n]{0,10}?(\d{1,3})\s*회", re.I),
        re.compile(r"최대\s*(\d{1,3})\s*회"),
        re.compile(r"(\d{1,3})\s*회\s*/\s*실행"),  # 'N회/실행' 캡 (원문 '츁대' 오타 대비)
    ],
    "daily_cost_krw": [  # 하루 유료 상한 (원)
        re.compile(r"(?:하루|일일|daily)[^\n]{0,20}?(\d[\d,]{2,})\s*원", re.I),
        re.compile(r"(\d[\d,]{2,})\s*원[^\n]{0,10}?(?:상한|cap|한도)", re.I),
        re.compile(r"(?:KRW|₩)\s*(\d[\d,]{2,})[^\n]{0,12}?(?:상한|cap|한도|캡)|(?:상한|cap|한도|캡)[^\n]{0,10}?(?:KRW|₩)\s*(\d[\d,]{2,})", re.I),
    ],
    "timebox_min": [  # TIMEBOX/25분 - dispatch/timebox 맥락 줄만
        re.compile(r"TimeboxMin?\D{0,10}(\d+)", re.I),
        re.compile(r"TIMEBOX\D{0,10}(\d+)"),
    ],
    "dispatch_model": [  # swe-2-max 계열만 (--model 잡값 제외)
        re.compile(r"\b(swe-\d[\w.-]*)\b", re.I),
    ],
    "restart_18180": [  # 18180 재시작 허용/금지
        re.compile(r"18180[^\n]{0,15}?(재시작|restart)[^\n]{0,12}?(금지|forbidden|허용|allowed|불가)", re.I),
        re.compile(r"18180[^\n]{0,15}?금지", re.I),
    ],
    "proto_open": [  # PROTO_OPEN (값 on/off로 정규화)
        re.compile(r"PROTO_?OPEN[^\n]{0,15}?(on|off|true|false|유지|유지함)", re.I),
        re.compile(r"proto-open[^\n]{0,15}?(on|off|true|false)", re.I),
    ],
    "free_deadline": [  # 2026-11-01 무료 기한
        re.compile(r"(20\d\d-\d\d-\d\d)[^\n]{0,15}?무료|무료[^\n]{0,15}?(20\d\d-\d\d-\d\d)"),
    ],
}
_PROTO_NORM = {"on": "on", "true": "on", "유지": "on", "유지함": "on",
               "off": "off", "false": "off"}
_QUEUE_WORD = re.compile(r"큐|queue", re.I)
# key별 맥락 게이트: 같은 줄에 맥락어가 없으면 값 추출 안 함(오탐 차단)
KEY_CTX = {
    "devin_concurrent": re.compile(r"한도|동시|실행|세션|concurrent|cap|limit|병렬|슬롯|slot", re.I),
}
# key별 부정 게이트: 이 맥락어가 있으면 다른 팩트(큐 개수·판정 재시도 등)라서 스킵
KEY_NEG = {
    "devin_concurrent": re.compile(r"브리핑|번째|개수|순번|번호"),
    "live_call_cap": re.compile(r"판정|재촉"),  # '재판정/재촉 최대 N회' 같은 판정 재시도 캡 제외
}
# cost_order: ordering of cost lanes on one line
_LANE = re.compile(r"Devin|데빈|외부\s*유료|유료|paid|Codex\s*크레딧|Codex|크레딧|credit|"
                   r"OAuth|oauth|무료|free|로컬|local|Ollama|ollama", re.I)
_COST_CTX = re.compile(r"비용.{0,6}순서|cost.{0,6}order|먼저|순으로|first.{0,10}then", re.I)

STALE_PHRASES = [
    ("Devin 1개", re.compile(r"Devin[^\n]{0,12}?1\s*개", re.I),
     re.compile(r"동시|concurrent|세션|실행")),
    ("MAX-PUSH", re.compile(r"MAX-PUSH", re.I),
     None),  # skip if line says it ended / forbids returning (neg filter below)
    ("paid 0", re.compile(r"paid\s*0|유료\s*0\s*회|유료\s*호출\s*0", re.I), None),
    ("AWX_AGENT_ALLOW_PAID_MODELS", re.compile(r"AWX_AGENT_ALLOW_PAID_MODELS\s*=\s*0"), None),
    ("자동 dispatch 중지", re.compile(r"(?:자동\s*)?dispatch[^\n]{0,10}중지|dispatch[^\n]{0,6}(?:정지|halt)", re.I), None),
]
_STALE_NEG = re.compile(r"종료|ended|폐기|중단됨|끝|no longer|superseded|되돌|금지|never|not to|"
                        r"kill|SSOT|guard|스위치", re.I)
_LEDGER_DOC = re.compile(r"SUPERSEDE-LEDGER|RULE-SUPERSEDE|supersede", re.I)
_HISTORICAL_DIR = re.compile(r"reports/|archive|diagnostics/|docs/codex/|agent-archive", re.I)

_SCOPE_A = re.compile(r"브라우저|자가|점검|체크|self.?check|selfcheck|dispatch|디스패치|테스트|test|격리|셀프", re.I)
_SCOPE_B = re.compile(r"기본|default|일반|평시|하루|일일|daily", re.I)


def normalize(text):
    return re.sub(r"\s+", " ", re.sub(r"[^\w가-힣]+", " ", text.lower())).strip()


def shingles(norm_text, n=SHINGLE_N):
    w = norm_text.split()
    if len(w) < n:
        return {" ".join(w)} if w else set()
    return {" ".join(w[i:i + n]) for i in range(len(w) - n + 1)}


def jaccard(a, b):
    if not a or not b:
        return 0.0
    inter = len(a & b)
    return inter / (len(a) + len(b) - inter)


def exact_dupes(files):
    by = {}
    for f in files:
        if f.get("sha12"):
            by.setdefault(f["sha12"], []).append(f["path"])
    return sorted((sorted(v) for v in by.values() if len(v) > 1), key=lambda g: g[0])


def bak_residue(files):
    hits = [f for f in files
            if "backup" in (f.get("flags") or []) or ".bak" in os.path.basename(f["path"])]
    return len(hits), sum(f.get("bytes", 0) for f in hits)


def bak_residue_disk(root, roots=("docs", ".agents", ".windsurf")):
    """inventory scan은 .bak를 제외하므로 디스크에서 직접 잔재 집계(이동/삭제 안 함)."""
    hits = []
    for r in roots:
        base = os.path.join(root, r)
        if not os.path.isdir(base):
            continue
        for dp, dn, fn in os.walk(base):
            dn[:] = [d for d in dn if d not in (".git", "node_modules")]
            for f in fn:
                if ".bak" in f:
                    p = os.path.join(dp, f)
                    try:
                        hits.append((os.path.relpath(p, root).replace("\\", "/"),
                                     os.path.getsize(p)))
                    except OSError:
                        pass
    return sorted(hits)


def extract_key_values(text):
    """Return {key: [(line_no, value, line_text), ...]}."""
    out = {}
    for i, line in enumerate(text.splitlines(), 1):
        for key, rxs in KEYS.items():
            for rx in rxs:
                m = rx.search(line)
                if m:
                    neg = KEY_NEG.get(key)
                    if neg is not None and neg.search(
                            line[max(0, m.start() - 15):m.end() + 15]):
                        continue  # 매치 근처(±15자)의 부정 맥락 -> 다른 팩트, 다음 rx 시도
                    ctx = KEY_CTX.get(key)
                    if ctx is not None and not ctx.search(line):
                        break
                    val = next((g for g in m.groups() if g), m.group(0))
                    val = re.sub(r"[,\s]+", "", str(val)).lower()
                    if key == "proto_open":
                        val = _PROTO_NORM.get(val, val)
                    if key == "devin_concurrent" and _QUEUE_WORD.search(line):
                        key = "devin_queue"  # 'Devin 큐 N개'는 동시실행 캡이 아니라 큐 개수
                    out.setdefault(key, []).append((i, val, line.strip()))
                    break
        if _COST_CTX.search(line) and ("Devin" in line or "데빈" in line):
            lanes = ">" .join(dict.fromkeys(x.group(0).lower().replace(" ", "")
                                          for x in _LANE.finditer(line)))
            if lanes.count(">") >= 1:
                out.setdefault("cost_order", []).append((i, lanes, line.strip()))
    return out


def pick_winner(entries):
    """entries -> highest tier, then refs(code anchor) desc, then newest mtime,
    then later line (같은 문서 안에서는 뒤쪽 개정 조항이 앞 조항을 대체하는 경우가 많음)."""
    ordered = sorted(entries, key=lambda e: e.get("line", 0), reverse=True)
    ordered = sorted(ordered, key=lambda e: e.get("mtime_kst", ""), reverse=True)
    ordered.sort(key=lambda e: (TIER_RANK.get(e.get("tier"), 5), -int(e.get("refs") or 0)))
    return ordered[0]


def is_scope_diff(line_a, line_b):
    return bool((_SCOPE_A.search(line_a) and _SCOPE_B.search(line_b)) or
                (_SCOPE_B.search(line_a) and _SCOPE_A.search(line_b)))


def find_conflicts(docs):
    """docs: {path: {"tier":..,"mtime":..,"refs":..,"kvs":{key:[(line,val,txt)]}}}.

    Returns (conflicts, scope_diffs). Each conflict:
    {key, winner{path,line,value}, losers[{path,line,value}], values}
    """
    conflicts, scope_diffs = [], []
    for key in list(KEYS) + ["cost_order", "devin_queue"]:
        entries = []
        for path, d in docs.items():
            for line, val, txt in d["kvs"].get(key, []):
                entries.append({"path": path, "line": line, "value": val, "text": txt,
                                "tier": d["tier"], "mtime_kst": d["mtime"], "refs": d["refs"]})
        vals = {e["value"] for e in entries}
        if len(vals) < 2:
            continue
        winner = pick_winner(entries)
        losers = [e for e in entries if e["value"] != winner["value"]]
        if not losers:
            continue
        moved = []
        for e in losers:
            if e["value"] != winner["value"] and is_scope_diff(e["text"], winner["text"]):
                scope_diffs.append({"key": key, "a": winner, "b": e,
                                    "reason": "different scope qualifiers on the two lines"})
                moved.append(e)
        losers = [e for e in losers if e not in moved]
        if losers:
            conflicts.append({"key": key, "winner": winner, "losers": losers,
                              "values": sorted(vals)})
    return conflicts, scope_diffs


def stale_phrase_hits(text, path):
    hits = []
    for i, line in enumerate(text.splitlines(), 1):
        for name, rx, ctx in STALE_PHRASES:
            if not rx.search(line):
                continue
            if ctx and not ctx.search(line):
                continue
            if _STALE_NEG.search(line):  # 종료/금지/메커니즘 설명(kill-switch·SSOT) 언급은 stale 아님
                continue
            hits.append({"path": path, "line": i, "phrase": name, "text": line.strip()[:200]})
    return hits


def frontmatter_ttl_expired(text, today="2026-10-18"):
    """docs/tri-agent-context style frontmatter TTL check. Returns expiry str or None."""
    head = "\n".join(text.splitlines()[:15])
    m = re.search(r"(?:expires|valid[-_]?until|fresh[-_]?until)\s*:\s*['\"]?(20\d\d-\d\d-\d\d)", head, re.I)
    if m and m.group(1) < today:
        return m.group(1)
    m = re.search(r"ttl[-_]?days\s*:\s*(\d+)", head, re.I)
    if m:
        d = re.search(r"(?:generated|date|created)\s*:\s*['\"]?(20\d\d-\d\d-\d\d)", head, re.I)
        if d:
            from datetime import date, timedelta
            exp = date.fromisoformat(d.group(1)) + timedelta(days=int(m.group(1)))
            if exp.isoformat() < today:
                return exp.isoformat()
    return None


def read_doc(root, path):
    try:
        with open(os.path.join(root, path), encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def near_dup_pairs(root, files):
    cands = [f for f in files if f["tier"] in NEAR_TIERS
             and f.get("bytes", 0) < NEAR_MAX_BYTES
             and f["path"].lower().endswith(".md")
             and "backup" not in (f.get("flags") or [])]
    docs = []
    for f in cands:
        t = read_doc(root, f["path"])
        if t is None:
            continue
        s = shingles(normalize(t))
        if s:
            docs.append((f["path"], s))
    docs.sort(key=lambda x: len(x[1]))
    pairs = []
    for i in range(len(docs)):
        pi, si = docs[i]
        for j in range(i + 1, len(docs)):
            pj, sj = docs[j]
            if len(sj) > len(si) / NEAR_JACCARD:
                break
            jac = jaccard(si, sj)
            if jac >= NEAR_JACCARD:
                pairs.append({"a": pi, "b": pj, "jaccard": round(jac, 3)})
    return pairs, len(docs)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    ap.add_argument("--inv", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--today", default="2026-10-18")
    a = ap.parse_args(argv)

    inv = json.load(open(a.inv, encoding="utf-8"))
    files = inv["files"]
    os.makedirs(a.outdir, exist_ok=True)

    # (a) exact dup
    groups = exact_dupes(files)
    # (b) near dup
    pairs, n_cand = near_dup_pairs(a.root, files)
    # (c) .bak residue (inventory는 .bak 제외 -> 디스크 직접 집계)
    n_bak, bak_bytes = bak_residue(files)
    bak_disk = bak_residue_disk(a.root)
    n_bak += len(bak_disk)
    bak_bytes += sum(s for _, s in bak_disk)

    # (d) key-value conflicts over T1/T2 + SKILL.md
    docs = {}
    meta = {}
    for f in files:
        p = f["path"]
        if f["tier"] not in NEAR_TIERS and os.path.basename(p) != "SKILL.md":
            continue
        if not p.lower().endswith(".md") or "backup" in (f.get("flags") or []):
            continue
        if f.get("bytes", 0) >= 300_000:
            continue
        t = read_doc(a.root, p)
        if t is None:
            continue
        kvs = extract_key_values(t)
        if kvs:
            docs[p] = {"tier": f["tier"], "mtime": f.get("mtime_kst", ""),
                       "refs": f.get("refs", 0), "kvs": kvs}
        meta[p] = f
    conflicts, scope_diffs = find_conflicts(docs)

    # (e) stale: superseded-decision phrases (T1/T2+SKILL scope) + TTL expired
    stale = []
    for p in sorted(meta):
        t = read_doc(a.root, p)
        if t is None:
            continue
        for h in stale_phrase_hits(t, p):
            reason, prop = f"superseded-term:{h['phrase']}", "append-superseded"
            if _LEDGER_DOC.search(p):
                reason, prop = reason + "-ledger-record", "none"
            elif _HISTORICAL_DIR.search(p):
                reason, prop = reason + "-historical-doc", "none"
            elif meta[p].get("tier") == "T4":
                reason, prop = reason + "-t4-report", "banner"
            stale.append({"path": p, "line": h["line"], "reason": reason,
                          "winner": "", "proposal": prop, "text": h["text"]})
        exp = frontmatter_ttl_expired(t, a.today)
        if exp:
            stale.append({"path": p, "line": 1, "reason": f"ttl-expired:{exp}",
                          "winner": "", "proposal": "banner", "text": "frontmatter expiry"})
    # attach winner refs from conflicts
    for s in stale:
        for c in conflicts:
            if c["key"] == "devin_concurrent" and "Devin 1개" in s["reason"]:
                s["winner"] = f"{c['winner']['path']}:{c['winner']['line']}"

    # ---- write outputs ----
    dup_md = [f"# DUPES (P3, inv={len(files)} files)",
              f"exact-dup groups: {len(groups)} | near-dup pairs: {len(pairs)} "
              f"(T1/T2 md <{NEAR_MAX_BYTES}B, scanned={n_cand}, J>={NEAR_JACCARD}) | "
              f".bak residue: {n_bak} files / {bak_bytes} B", "", "## exact dup (same sha12)"]
    dup_md += ["- " + " = ".join(g) for g in groups]
    dup_md += ["", "## near dup (5-gram shingle Jaccard>=0.8)"]
    dup_md += [f"- {p['a']} ~ {p['b']} (J={p['jaccard']})" for p in pairs]
    dup_md += ["", "## .bak residue (listed only, not moved)",
               f"- {n_bak} files, {bak_bytes} bytes total"]
    dup_md += [f"- {p} ({s} B)" for p, s in bak_disk]
    with open(os.path.join(a.outdir, "DUPES.md"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(dup_md) + "\n")

    con_md = ["# CONFLICTS (P3) - winner by DOC-TIER (tier > refs anchor > newest mtime)"]
    for c in conflicts:
        w = c["winner"]
        for l in c["losers"]:
            con_md.append(f"DOC-TIER CONFLICT {c['key']}:{w['value']}vs{l['value']} "
                          f"{w['path']}:{w['line']} > {l['path']}:{l['line']}")
    con_md += ["", "## scope-diff (NOT conflicts - different scope qualifiers)"]
    for s in scope_diffs:
        con_md.append(f"SCOPE-DIFF {s['key']} {s['a']['path']}:{s['a']['line']} vs "
                      f"{s['b']['path']}:{s['b']['line']} - {s['reason']}")
    with open(os.path.join(a.outdir, "CONFLICTS.md"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(con_md) + "\n")

    st_md = ["# STALE (P3) - superseded decisions / expired TTL (no doc edits made)", ""]
    st_md += [f"- {s['path']}:{s['line']} {s['reason']} winner={s['winner'] or '-'} "
              f"proposal={s['proposal']} :: {s['text'][:120]}" for s in stale]
    with open(os.path.join(a.outdir, "STALE.md"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(st_md) + "\n")
    with open(os.path.join(a.outdir, "stale.json"), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(stale, fh, ensure_ascii=False, indent=1)

    print(json.dumps({"exact_groups": len(groups), "near_pairs": len(pairs),
                      "near_scanned": n_cand, "bak_files": n_bak, "bak_bytes": bak_bytes,
                      "conflicts": len(conflicts), "scope_diffs": len(scope_diffs),
                      "stale": len(stale)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
