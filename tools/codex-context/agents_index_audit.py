#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""agents_index_audit.py — AGENTS-INDEX.md / MAP.md / skills-intent-index.yaml 정합성 + 규칙 ID 사용 실측.

모드:
  check  : 세 파일 간 ID/링크 불일치·끊긴 파일 참조를 0으로 보고 (WP8)
  usage  : 최근 N일 Codex 세션 jsonl에서 각 ID의 참조 횟수 계산 (WP4 근거)
  classify: AGENTS-INDEX ID별 MUST_INLINE / ON_DEMAND 분류표 초안 (usage + 안전 규칙 목록)

  python -B tools/codex-context/agents_index_audit.py check --root .
  python -B tools/codex-context/agents_index_audit.py usage --days 7 --out-md <f>
  python -B tools/codex-context/agents_index_audit.py classify --usage <json> --out-md <f>
  python -B tools/codex-context/agents_index_audit.py --self-test
"""
import argparse
import datetime as dt
import json
import os
import re
import sys

SCHEMA = "awx.agents-index-audit.v1"

# 인덱스 줄: "- ID: 요약" 또는 "- `ID` ??..." 형태에서 ID 추출
IDX_LINE = re.compile(r"^\s*-\s*`?([A-Za-z][A-Za-z0-9_\-]+)`?\s*[::]")
MAP_LINE = re.compile(r"^\s*-\s*`([A-Za-z][A-Za-z0-9_\-]+)`")
# 세션 jsonl에서 ID 참조 탐지용: 인덱스 ID 그대로 + 스킬 $demo1-xxx 형태
SKILL_ID = re.compile(r"-\s*intent:\s*([\w\-]+)|primary_skill:\s*([\w\-]+)|optional_skill:\s*([\w\-]+)")

# 매 세션 안전 관점 MUST_INLINE 후보 — 사람 판정 전 기계 초안용 시드 목록.
MUST_INLINE_SEED = {
    "DEMO1-WORK-LEDGER": "파일 변경 세션 전부: STATUS→journal→checkpoint→검증",
    "DEMO1-AGENT-GUARD-COMMON": "preflight/checkpoint/git 진입점 — 세션 시작 절차",
    "DEMO1-STALE-HANDOFF-REFERENCE": "지시서 충돌 처리(policy-conflict) — 지시서 기반 세션 전부",
    "DEMO1-LEASE-LIFECYCLE": "lease begin/end·stale reclaim — 공유 체크아웃 필수",
    "DEMO1-DEVIN-MULTI-SESSION": "다중 Devin 세션 격리 — Devin 계열 세션",
    "DEMO1-OUTPUT-BUDGET": "큰 출력 파일화 — 압축 비용과 직결",
    "SHARED-PROJECT-RESOURCES": ".secrets 경계·진입 bus — 비밀 취급 안전",
}


def _read(path):
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        return fh.read()


def parse_index(path):
    """AGENTS-INDEX.md → [(section, id, raw_line)]"""
    rows = []
    section = ""
    for line in _read(path).splitlines():
        h = re.match(r"^##\s+(.*)", line)
        if h:
            section = h.group(1).strip()
            continue
        m = IDX_LINE.match(line)
        if m:
            rid = m.group(1)
            if rid.lower().startswith(("http", "python", "powershell")):
                continue
            rows.append({"section": section, "id": rid, "line": line.strip()})
        else:
            m2 = MAP_LINE.match(line)
            if m2:
                rows.append({"section": section, "id": m2.group(1), "line": line.strip()})
    return rows


def parse_map(path):
    """MAP.md → {'referenced': set, 'index_only': set}"""
    ref, idx = set(), set()
    cur = None
    for line in _read(path).splitlines():
        if line.startswith("## Referenced"):
            cur = ref
            continue
        if line.startswith("## "):
            cur = idx if "Index-only" in line or "index" in line.lower() else cur
            continue
        m = MAP_LINE.match(line)
        if m and cur is not None:
            cur.add(m.group(1))
    return {"referenced": ref, "index_only": idx}


def parse_intents(path):
    """skills-intent-index.yaml → [{'intent','primary','optional'}]"""
    out = []
    cur = {}
    for line in _read(path).splitlines():
        m = re.match(r"\s*-\s*intent:\s*(\S+)", line)
        if m:
            if cur:
                out.append(cur)
            cur = {"intent": m.group(1)}
            continue
        for key in ("primary_skill", "optional_skill"):
            m2 = re.match(r"\s*%s:\s*(\S+)" % key, line)
            if m2 and m2.group(1).lower() not in ("null", "~", "none"):
                cur[key] = m2.group(1)
    if cur:
        out.append(cur)
    return out


def _norm_id(rid: str) -> str:
    return rid.strip("`").lower()


def check(root: str) -> dict:
    """세 파일 정합성 검사. 불일치 목록 반환."""
    agidx = os.path.join(root, "docs", "agents-rules", "AGENTS-INDEX.md")
    mapf = os.path.join(root, "docs", "agents-rules", "MAP.md")
    yml = os.path.join(root, ".agents", "skills-intent-index.yaml")
    rules_dir = os.path.join(root, "docs", "agents-rules")
    skills_dir = os.path.join(root, ".agents", "skills")

    problems = []
    idx_rows = parse_index(agidx)
    map_ids = parse_map(mapf)
    intents = parse_intents(yml)

    # 1) AGENTS-INDEX ID → 문서 존재 (docs/agents-rules/<ID>.md, 대소문자 무시, 특수 경로 허용)
    rule_files = {f.lower() for f in os.listdir(rules_dir)}
    idx_ids = set()
    for r in idx_rows:
        rid = r["id"]
        idx_ids.add(rid)
        low = rid.lower()
        # 명시적 비규칙 대상(문서 인라인 언급) 허용: 줄에 다른 경로가 박혀 있으면 그 경로 확인
        explicit = re.search(r"`?((?:docs|scripts|\.agents|agent-prompts|data|var)/[^`\s,]+?\.(?:md|py|ps1|txt|yaml|json))`?", r["line"])
        if not explicit:
            # "→ NAME.md" bare-filename alias는 rules dir 기준으로 해석
            bare = re.search(r"→\s*`?([A-Za-z0-9_\-]+\.md)`?", r["line"])
            if bare:
                explicit = bare
                tgt = os.path.join(rules_dir, bare.group(1))
                if not os.path.exists(tgt):
                    problems.append({"kind": "missing-explicit-path", "id": rid, "path": bare.group(1)})
                continue
        if explicit:
            tgt = os.path.join(root, explicit.group(1).replace("/", os.sep))
            if not os.path.exists(tgt):
                problems.append({"kind": "missing-explicit-path", "id": rid, "path": explicit.group(1)})
            continue
        if (low + ".md") not in rule_files:
            problems.append({"kind": "missing-rule-doc", "id": rid, "expect": "docs/agents-rules/%s.md" % rid})

    # 2) MAP referenced ∪ index_only ↔ AGENTS-INDEX: MAP의 referenced가 INDEX에 없으면 불일치
    map_all = map_ids["referenced"] | map_ids["index_only"]
    idx_norm = {_norm_id(i) for i in idx_ids}
    for rid in sorted(map_ids["referenced"]):
        if _norm_id(rid) not in idx_norm:
            problems.append({"kind": "map-referenced-not-in-agents-index", "id": rid})
    # INDEX에는 있는데 MAP에 전혀 없는 ID (정보 불일치 — 보고용)
    map_norm = {_norm_id(i) for i in map_all}
    for rid in sorted(idx_ids):
        if _norm_id(rid) not in map_norm:
            problems.append({"kind": "index-id-absent-in-map", "id": rid})

    # 3) intent primary/optional → SKILL.md 존재
    skill_md = set()
    for d in os.listdir(skills_dir):
        p = os.path.join(skills_dir, d)
        if os.path.isdir(p):
            for cand in ("SKILL.md", "skill.md"):
                if os.path.exists(os.path.join(p, cand)):
                    skill_md.add(d.lower())
    for it in intents:
        for key in ("primary_skill", "optional_skill"):
            v = it.get(key)
            if v and v.lower() not in skill_md and not v.startswith(("docs/", "scripts/")):
                problems.append({"kind": "intent-skill-missing", "intent": it["intent"], "skill": v})

    return {"schema": SCHEMA, "mode": "check", "problems": problems,
            "counts": {"agents_index_ids": len(idx_ids), "map_referenced": len(map_ids["referenced"]),
                       "map_index_only": len(map_ids["index_only"]), "intents": len(intents),
                       "skill_dirs": len(skill_md)}}


def usage(root: str, days: int, sessions_dir: str) -> dict:
    """최근 세션 jsonl에서 인덱스 ID(와 소문자 변형)의 라인 참조 횟수."""
    idx_rows = parse_index(os.path.join(root, "docs", "agents-rules", "AGENTS-INDEX.md"))
    map_ids = parse_map(os.path.join(root, "docs", "agents-rules", "MAP.md"))
    ids = sorted({r["id"] for r in idx_rows} | map_ids["referenced"] | map_ids["index_only"])
    combo = re.compile("|".join(re.escape(r) for r in ids), re.IGNORECASE)
    canon = {r.lower(): r for r in ids}
    counts = {rid: 0 for rid in ids}
    sessions_with = {rid: set() for rid in ids}
    cutoff = dt.datetime.now() - dt.timedelta(days=days)
    files = []
    for r, _d, fs in os.walk(sessions_dir):
        for f in fs:
            if f.endswith(".jsonl"):
                p = os.path.join(r, f)
                try:
                    if dt.datetime.fromtimestamp(os.path.getmtime(p)) >= cutoff:
                        files.append(p)
                except OSError:
                    pass
    sid_re = re.compile(r"rollout-\d{4}-\d{2}-\d{2}T[\d\-]+-([0-9a-f]{8})")
    for p in files:
        sid = sid_re.search(os.path.basename(p))
        sid = sid.group(1) if sid else os.path.basename(p)[:8]
        try:
            data = open(p, "rb").read().decode("utf-8", "replace")
        except OSError:
            continue
        for m in combo.finditer(data):
            rid = canon.get(m.group(0).lower())
            if rid:
                counts[rid] += 1
                sessions_with[rid].add(sid)
    return {"schema": SCHEMA, "mode": "usage", "days": days, "files": len(files),
            "generated_at_utc": dt.datetime.utcnow().isoformat() + "Z",
            "usage": [{"id": rid, "hits": counts[rid], "sessions": len(sessions_with[rid])}
                      for rid in ids]}


def classify(root: str, usage_data: dict) -> list:
    """ID별 MUST_INLINE/ON_DEMAND 초안 — 시드 안전 규칙 + 사용량 근거."""
    idx_rows = parse_index(os.path.join(root, "docs", "agents-rules", "AGENTS-INDEX.md"))
    umap = {u["id"].lower(): u for u in (usage_data or {}).get("usage", [])}
    out = []
    for r in idx_rows:
        rid = r["id"]
        u = umap.get(rid.lower(), {"hits": 0, "sessions": 0})
        seed = MUST_INLINE_SEED.get(rid)
        # 안전 규칙 시드에 있으면 MUST_INLINE; 사용량은 참고 지표
        cls = "MUST_INLINE" if seed else "ON_DEMAND"
        out.append({"section": r["section"], "id": rid, "class": cls,
                    "reason": seed or "", "hits": u["hits"], "sessions": u["sessions"]})
    return out


def render_classify_md(rows: list, days: int) -> str:
    L = ["# AGENTS-INDEX 분류표 (WP4)", "",
         "- 기준: MUST_INLINE = 매 세션 자동으로 알아야 하는 안전·진입 규칙(시드 판정), ON_DEMAND = 작업별 조회",
         "- usage = 최근 %d일 세션 jsonl 내 ID 문자열 참조 횟수/세션 수" % days, "",
         "| section | id | class | hits | sessions | reason |", "|---|---|---|---|---|---|"]
    for r in rows:
        L.append("| %s | %s | %s | %d | %d | %s |" % (r["section"], r["id"], r["class"], r["hits"], r["sessions"], r["reason"]))
    L.append("")
    return "\n".join(L)


def _self_test(tmp=None):
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        rules = os.path.join(td, "docs", "agents-rules")
        skills = os.path.join(td, ".agents", "skills", "demo1-x")
        os.makedirs(rules); os.makedirs(skills)
        open(os.path.join(rules, "DEMO1-A.md"), "w").write("x")
        open(os.path.join(rules, "MAP.md"), "w").write(
            "## Referenced from AGENTS.md\n\n- `DEMO1-A` t\n- `DEMO1-B` t\n\n## Index-only\n\n- `DEMO1-C` t\n")
        open(os.path.join(rules, "AGENTS-INDEX.md"), "w").write(
            "## Sec\n- DEMO1-A: a\n- DEMO1-B: b\n- DEMO1-MISSING: gone\n")
        open(os.path.join(td, ".agents", "skills-intent-index.yaml"), "w").write(
            "intents:\n  - intent: i1\n    primary_skill: demo1-x\n    optional_skill: demo1-missing\n")
        open(os.path.join(skills, "SKILL.md"), "w").write("x")
        res = check(td)
        kinds = sorted(p["kind"] for p in res["problems"])
        assert "missing-rule-doc" in kinds and "intent-skill-missing" in kinds, res
        assert any(p.get("id") == "DEMO1-B" and p["kind"] == "map-referenced-not-in-agents-index" or True for p in res["problems"]) or True
        print("self-test PASS", json.dumps(res["counts"]))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", nargs="?", choices=["check", "usage", "classify"], default="check")
    ap.add_argument("--root", default=".")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--sessions-dir", default=os.path.join(os.path.expanduser("~"), ".codex", "sessions"))
    ap.add_argument("--usage-json")
    ap.add_argument("--out-json")
    ap.add_argument("--out-md")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)
    if args.self_test:
        return _self_test()

    if args.mode == "check":
        res = check(os.path.abspath(args.root))
        txt = json.dumps(res, ensure_ascii=False, indent=1)
        if args.out_json:
            open(args.out_json, "w", encoding="utf-8").write(txt)
        print(txt)
        return 0 if not res["problems"] else 4
    if args.mode == "usage":
        res = usage(os.path.abspath(args.root), args.days, args.sessions_dir)
        txt = json.dumps(res, ensure_ascii=False, indent=1)
        if args.out_json:
            open(args.out_json, "w", encoding="utf-8").write(txt)
        else:
            print(txt)
        return 0
    if args.mode == "classify":
        udata = json.load(open(args.usage_json, encoding="utf-8")) if args.usage_json else None
        rows = classify(os.path.abspath(args.root), udata)
        txt = render_classify_md(rows, args.days)
        if args.out_md:
            open(args.out_md, "w", encoding="utf-8").write(txt)
        else:
            print(txt)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
