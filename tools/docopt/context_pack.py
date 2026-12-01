#!/usr/bin/env python3
"""context_pack.py - docopt P5: DOC-PRIORITY-INDEX.md + role context packs.

입력: P1 inventory.json(점수·tier·sha12) + P3 CONFLICTS.md(승자) + P3 stale.json(패자).
출력: docs/agent-context-packs/{DOC-PRIORITY-INDEX.md, PACK-devin.md,
PACK-codex.md, PACK-grokbot.md, packs.json}. 원문 대체 아님 — file:line 포인터
+ 승자 값 1줄 요약만. loser/stale 문서는 목록에서 제외. 비밀값 0.

Usage:
  python -B tools/docopt/context_pack.py --root . --inv <P1/inventory.json> \
      --conflicts <P3/CONFLICTS.md> --stale <P3/stale.json> \
      --outdir docs/agent-context-packs [--sizes <P5/SIZES.md>]
  python -B tools/docopt/context_pack.py --root . \
      --outdir docs/agent-context-packs --check   # 소스 sha12 drift -> exit 1
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import sys

KST = datetime.timezone(datetime.timedelta(hours=9))
PACK_DIR = "docs/agent-context-packs"
CONFLICT_RE = re.compile(
    r"^DOC-TIER CONFLICT\s+(\S+?):(\S+?)(?:vs\S*)?\s+(\S+?:\d+)\s+>\s+(\S+?:\d+)\s*$")

# 카테고리: (id, 한글 표제, [path regex], [heading keywords]) — 앞쪽이 먼저 배정.
# entry-rules는 agents-rules/ catch-all 이라 맨 뒤(주제 카테고리가 먼저 가져감).
CATEGORIES = [
    ("doc-tier", "문서 등급",
     [r"DOC-TIER", r"doc-tier", r"DOC_TIER"],
     ["tier", "등급"]),
    ("mrbd-display", "MRBD 표시",
     [r"MRBD", r"meta-display", r"META-DISPLAY", r"DISPLAY", r"volatile-knobs",
      r"nova-focus", r"LENS", r"receiver"],
     ["600", "geometry", "display", "knob", "표시"]),
    ("dispatch-queue", "디스패치·큐",
     [r"ROLE-OPT", r"dispatch", r"DISPATCH", r"agent-queue", r"BRIEF",
      r"SEQUENCER"],
     ["dispatch", "queue", "role", "큐", "역할"]),
    ("cost-api", "비용·API",
     [r"ECONOMY", r"api-routing", r"API_ROUTING", r"SPEND", r"spend",
      r"cost", r"COST"],
     ["cost", "비용", "spend", "api"]),
    ("rag-search", "RAG·검색",
     [r"^configs/.*rag", r"^docs/wiki/(rerank|retrieval)\.md$"],
     ["search", "검색", "rag", "retrieval"]),
    ("git-lease", "git·lease",
     [r"GIT", r"[Gg]it", r"lease", r"LEASE", r"scope-claim", r"source_edit",
      r"patch.drop", r"PATCH"],
     ["git", "lease", "commit"]),
    ("verify-test", "검증·테스트",
     [r"VERIFY", r"[Vv]erif", r"EVIDENCE", r"[Ee]vidence", r"regression",
      r"TEST", r"visual"],
     ["verif", "검증", "evidence", "test"]),
    ("entry-rules", "진입·규칙",
     [r"^AGENTS\.md$", r"agents-rules/(AGENTS-INDEX|MAP|DEMO1-ENTRY-CARD)",
      r"\.agents/skills/INDEX\.md", r"docs/wiki/index\.md",
      r"^docs/[A-Z][A-Z0-9_-]*\.md$",
      r"agents-rules/"],
     ["entry", "index", "map", "rule", "규칙", "진입"]),
]
MAX_PER_CAT = 5
MAX_PACK_BYTES = 6000

# 추가 등재 규칙 (membership extension — 점수 가중치 아님, 규칙 기반):
#  (a) inventory flag 'unclassified' 문서 — 분류기 미편입 신규/루트 문서
#  (b) 고권위 문서 — P1 score >= MIN_AUTH_SCORE 이고 non-hub 문서 >=MIN_INBOUND_CITE
#      곳에서 stem(basename 무확장자, SKILL.md 는 부모 디렉터리명)으로 인용된 문서
# hub = 순수 색인/큐/기록물(목록 전용)은 인용으로 세지 않는다.
MIN_AUTH_SCORE = 90
MIN_INBOUND_CITE = 7
CITE_STEM_MIN = 6
HUB_PATH_HINTS = (
    "AGENTS-INDEX", "MAP.md", "/INDEX.md", "index.md", "SEMANTIC_INDEX",
    "PROJECT_STATUS", "agent-queue/", "MULTI_AGENT", "/STATUS", "/WINNER",
    "reports/", "diagnostics/", "agent-handoff/", "agent-archive/")
EXTRA_SECTION_TITLE = "extra — 추가 등재 (unclassified·고인용 권위)"

# 역할별 큐레이션 사실 — (label, 값 요약, repo path, line). 외부 파일은 ext=True.
ROLE_FACTS = {
    "devin": [
        ("실행 폭", "1~3파일·file:line 고정 수정, RED→GREEN + 채널 DONE 1줄",
         "docs/agents-rules/DEMO1-ROLE-OPT-20261018.md", 24, False),
        ("동시 실행", "Devin 동시 최대 3 (파일 무겹침 브리프, run별 lock)",
         "docs/agents-rules/DEMO1-ROLE-OPT-20261018.md", 79, False),
        ("타임박스", "dispatch TimeboxMin 25, 초과 시 강제 종료",
         "grokbot-tools/devin-dispatch/devin_dispatch.ps1", 32, True),
        ("git", "커밋은 agent_git_vibe_commit.py 단일 경로; push·add -A 금지",
         "docs/agents-rules/DEMO1-GIT-LOCAL-FIRST.md", 9, False),
        ("라이브 호출", "기본 상한 10회(지시서 값 우선), 401/403/429 재시도 0",
         "docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md", 14, False),
        ("검증 등급", "tools/ 변경 = T-M: focused unittest + sha12",
         "docs/agents-rules/DEMO1-VERIFY-TIER-20261018.md", 10, False),
        ("읽기", "지도 먼저 → 필요 구간만 file:line, 파일 전체 펼치기 금지",
         "docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md", 11, False),
        ("채널", "보고 1줄 ≤300자 KIND 표",
         "docs/agents-rules/DEMO1-ROLE-OPT-20261018.md", 39, False),
        ("상태 문서", "journal=work_journal.py open|note|close(dispatched는 --no-status-doc)",
         "docs/agents-rules/DEMO1-WORK-LEDGER.md", 6, False),
    ],
    "codex": [
        ("판정 큐", "Downloads\\PASTE_CODEX_role-opt-judge_<date>.txt 에 모음, ASK 금지",
         "docs/agents-rules/DEMO1-ROLE-OPT-20261018.md", 34, False),
        ("판정 SLA", "세션 오픈 후 60분 내 VERIFIED|BLOCKED|DECIDE 한 줄",
         "docs/agents-rules/DEMO1-ROLE-OPT-20261018.md", 35, False),
        ("침묵 절단", "CLAIM 90분 무결과 → 좁은 조각 Devin 이관",
         "docs/agents-rules/DEMO1-ROLE-OPT-20261018.md", 36, False),
        ("CLAIM", "쓰기 전 채널 CLAIM 1줄(파일 목록) → Grok은 RETIRE",
         "docs/agents-rules/DEMO1-ROLE-OPT-20261018.md", 34, False),
        ("VERIFIED", "독립 판정은 Codex/dot만; Grok 1차는 REVIEWED",
         "docs/agents-rules/DEMO1-ROLE-OPT-20261018.md", 37, False),
        ("T-H", "제품 코드 = 묶음 VERIFIED 필수, 하향 금지",
         "docs/agents-rules/DEMO1-ROLE-OPT-20261018.md", 38, False),
        ("effort", "기본 high, judge·deep 원인추적만 ultra",
         "docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md", 16, False),
        ("DOC-TIER", "충돌 시 T0>T1>T2>T3>T4, 같은 등급이면 코드 앵커>날짜",
         "docs/agents-rules/DEMO1-DOC-TIER.md", 25, False),
    ],
    "grokbot": [
        ("다음 일", "(a)판정 BLOCKED→(b)dot PLAN→(c)결함→(d)HANDOFF→(e)새 브리프",
         "docs/agents-rules/DEMO1-ROLE-OPT-20261018.md", 30, False),
        ("준비 큐", "빈 slot 수 이상 최대 3, lint PASS된 브리프만",
         "docs/agents-rules/DEMO1-ROLE-OPT-20261018.md", 80, False),
        ("발행 게이트", "열린 CLAIM/lease와 파일 겹치면 브리프 발행 금지",
         "docs/agents-rules/DEMO1-ROLE-OPT-20261018.md", 33, False),
        ("검수 한계", "1차 검수=REVIEWED, 자기 브리프 최종 VERIFIED 선언 금지",
         "docs/agents-rules/DEMO1-ROLE-OPT-20261018.md", 26, False),
        ("비용", "유료 상한 하루 약 1,000원(cap, not target)",
         "docs/agents-rules/DEMO1-ROLE-OPT-20261018.md", 40, False),
        ("공유 도구", "dispatch·chan·crosscheck 수정 전 CLAIM + 최근 10분 mtime 확인",
         "docs/agents-rules/DEMO1-ROLE-OPT-20261018.md", 82, False),
        ("채널", "한 줄 ≤300자, 변화 없는 정기 보고 금지",
         "docs/agents-rules/DEMO1-ROLE-OPT-20261018.md", 39, False),
    ],
}
PACK_TITLES = {
    "devin": "PACK-devin (실행자: 수정 범위·RED→GREEN·채널 DONE·금지선·도구 명령)",
    "codex": "PACK-codex (판정자: 판정 큐·SLA·DOC-TIER·heavy)",
    "grokbot": "PACK-grokbot (조율자: 큐·dispatch·검수·비용)",
}


def _sha12(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:12]


def _now_kst():
    return datetime.datetime.now(KST).strftime("%Y-%m-%d %H:%M KST")


def parse_conflicts(text):
    """CONFLICTS.md -> {key: {value, winner 'path:line', losers []}} (첫 승자 우선)."""
    out = {}
    for ln in text.splitlines():
        m = CONFLICT_RE.match(ln.strip())
        if not m:
            continue
        key, val, win, lose = m.group(1), m.group(2), m.group(3), m.group(4)
        e = out.setdefault(key, {"value": val, "winner": win, "losers": []})
        e["losers"].append(lose)
    return out


def loser_paths(conflicts, stale_rows):
    """pack 배제 대상: stale.json 경로 + CONFLICT 패자 경로(승자 경로 제외)."""
    winners = {c["winner"].rsplit(":", 1)[0] for c in conflicts.values()}
    out = {r["path"] for r in stale_rows if r.get("path")}
    for c in conflicts.values():
        for l in c["losers"]:
            out.add(l.rsplit(":", 1)[0])
    return out - winners


def _headings(lines):
    return [(i + 1, ln) for i, ln in enumerate(lines)
            if re.match(r"^#{1,4}\s", ln)]


def _read_range(root, rel, keywords, total_lines):
    """제목 줄 범위 L#–L#: 키워드가 맞는 제목~다음 제목 직전, 없으면 첫 제목~끝."""
    p = os.path.join(root, rel.replace("/", os.sep))
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return (1, max(1, total_lines))
    if not lines:
        return (1, 1)
    heads = _headings(lines)
    if not heads:
        return (1, len(lines))
    pick = None
    for ln_no, text in heads:
        low = text.lower()
        if any(k.lower() in low for k in keywords):
            pick = ln_no
            break
    start = pick or heads[0][0]
    end = len(lines)
    for ln_no, _ in heads:
        if ln_no > start:
            end = ln_no - 1
            break
    return (start, end)


def pick_categories(files, excluded):
    """{cat_id: [item,...≤5]} — 파일은 첫 매칭 카테고리에만, sha12 dup·flag 제외."""
    cats = {c[0]: [] for c in CATEGORIES}
    used, seen_sha = set(), set()
    order = sorted(files, key=lambda x: (-x.get("score", 0), x["path"]))
    for it in order:
        p = it["path"]
        flags = set(it.get("flags", []))
        if p in excluded or flags & {"backup", "archive"}:
            continue
        sha = it.get("sha12", "")
        if "dup" in flags and sha in seen_sha:
            continue
        for cid, _title, pats, _kw in CATEGORIES:
            if p in used:
                break
            if any(re.search(pt, p) for pt in pats):
                cats[cid].append(it)
                used.add(p)
                seen_sha.add(sha)
                break
    for cid in cats:
        cats[cid] = cats[cid][:MAX_PER_CAT]
    return cats


def _stem_of(path):
    """인용 단위: basename 무확장자, SKILL.md 는 부모 디렉터리명."""
    base = path.rsplit("/", 1)[-1]
    if base == "SKILL.md":
        return path.rsplit("/", 2)[-2]
    return base.rsplit(".", 1)[0] if "." in base else base


def inbound_cite_counts(paths, root):
    """stem -> 인용 문서 수. hub 경로와 자기 자신은 제외 (파일 내용 1회 스캔)."""
    stems = {}
    for p in paths:
        s = _stem_of(p)
        if len(s) >= CITE_STEM_MIN:
            stems.setdefault(s, set()).add(p)
    rx = re.compile(r"(?<![A-Za-z0-9_-])(?:" + "|".join(
        sorted((re.escape(s) for s in stems), key=len, reverse=True)) +
        r")(?![A-Za-z0-9_-])")
    counts = {s: 0 for s in stems}
    for p in paths:
        if any(h in p for h in HUB_PATH_HINTS):
            continue
        ap = os.path.join(root, p.replace("/", os.sep))
        try:
            with open(ap, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        for s in set(rx.findall(text)):
            if p not in stems[s]:
                counts[s] += 1
    return counts, stems


def extra_members(files, excluded, root):
    """추가 등재 대상 경로 집합: (a) unclassified flag, (b) 고인용·고점수 권위 문서.
    제외/백업/아카이브는 기존 규칙과 동일하게 건너뛴다."""
    cands = {}
    for it in files:
        p = it["path"]
        flags = set(it.get("flags", []))
        if p in excluded or flags & {"backup", "archive"}:
            continue
        cands[p] = it
    counts, stems = inbound_cite_counts(
        sorted({it["path"] for it in files}), root)
    cited = {}
    for s, ps in stems.items():
        if counts.get(s, 0) >= MIN_INBOUND_CITE:
            for p in ps:
                cited[p] = True
    out = set()
    for p, it in cands.items():
        if "unclassified" in set(it.get("flags", [])):
            out.add(p)
        elif p in cited and it.get("score", 0) >= MIN_AUTH_SCORE:
            out.add(p)
    return out


def _verify_fact(root, fact):
    """사실의 path:line 이 살아 있으면 인용 문자열, 아니면 None(팩 생략)."""
    _label, _val, path, line, ext = fact
    base = r"C:\Users\nninn" if ext else root
    p = path if os.path.isabs(path) else os.path.join(
        base, path.replace("/", os.sep))
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            n = sum(1 for _ in f)
    except OSError:
        return None
    if not (1 <= line <= n):
        return None
    return "%s:%d" % (path, line)


def _header(tool_ts):
    return [
        "> generated by tools/docopt/context_pack.py · %s · 소스 sha12는 packs.json 참조" % tool_ts,
        "> regen: python -B tools\\docopt\\context_pack.py --root . --inv <P1\\inventory.json> --conflicts <P3\\CONFLICTS.md> --stale <P3\\stale.json> --outdir %s · stale 신호: --check exit 1" % PACK_DIR.replace("/", "\\"),
        "> 원문(SSOT file:line)이 이 요약보다 항상 이김 — 요약이 다르면 포인터만 따를 것",
    ]


def _winner_rows(conflicts):
    rows = ["| key | 현재 유효 값 | 근거 file:line |", "|---|---|---|"]
    for key in sorted(conflicts):
        c = conflicts[key]
        rows.append("| %s | %s | %s |" % (key, c["value"], c["winner"]))
    return rows


def render_index(cats, conflicts, root, inv_paths, extras=None, by_path=None):
    out = ["# DOC-PRIORITY-INDEX — 작업 종류별 읽기 우선순위",
           *_header(_now_kst()), "",
           "## 승자 값 (P3 CONFLICTS winner — 패자 문서는 미수록)"]
    out += _winner_rows(conflicts)
    kw = {cid: k for cid, _t, _p, k in CATEGORIES}
    for cid, title, _p, _k in CATEGORIES:
        out += ["", "## %s — %s" % (cid, title),
                "| score | tier | ~tok | 읽을 구간 | path | flag |",
                "|---|---|---|---|---|---|"]
        if not cats[cid]:
            out.append("| - | - | - | - | (inventory에 해당 문서 없음) | - |")
        for it in cats[cid]:
            s, e = _read_range(root, it["path"], kw[cid], it.get("lines", 1))
            fl = ",".join(it.get("flags", [])) or "-"
            out.append("| %d | %s | %d | L%d-L%d | %s | %s |" % (
                it.get("score", 0), it.get("tier", "?"), it.get("est_tokens", 0),
                s, e, it["path"], fl))
    if extras:
        by_path = by_path or {}
        listed = {it["path"] for items in cats.values() for it in items}
        extra_items = sorted(
            (by_path[p] for p in extras if p in by_path and p not in listed),
            key=lambda x: (-x.get("score", 0), x["path"]))
        out += ["", "## %s" % EXTRA_SECTION_TITLE,
                "| score | tier | ~tok | 읽을 구간 | path | flag |",
                "|---|---|---|---|---|---|"]
        for it in extra_items:
            s, e = _read_range(root, it["path"], [], it.get("lines", 1))
            fl = ",".join(it.get("flags", [])) or "-"
            out.append("| %d | %s | %d | L%d-L%d | %s | %s |" % (
                it.get("score", 0), it.get("tier", "?"), it.get("est_tokens", 0),
                s, e, it["path"], fl))
    return "\n".join(out) + "\n"


def render_pack(role, conflicts, root):
    lines = ["# %s" % PACK_TITLES[role], *_header(_now_kst()), "",
             "## 승자 값 (P3 winner)"]
    lines += _winner_rows(conflicts)
    lines += ["", "## 역할 사실 (file:line — 요약이 원문과 다르면 원문이 이김)"]
    warn = []
    for fact in ROLE_FACTS[role]:
        cite = _verify_fact(root, fact)
        if cite is None:
            warn.append("SKIP %s:%d (missing/out-of-range)" % (fact[2], fact[3]))
            continue
        lines.append("- %s: %s — %s" % (fact[0], fact[1], cite))
    return "\n".join(lines) + "\n", warn


def build(root, inv_path, conflicts_path, stale_path, outdir, sizes_path=None):
    root = os.path.abspath(root)
    with open(inv_path, encoding="utf-8") as f:
        inv = json.load(f)
    with open(conflicts_path, encoding="utf-8") as f:
        conf_text = f.read()
    with open(stale_path, encoding="utf-8") as f:
        stale_rows = json.load(f)
    conflicts = parse_conflicts(conf_text)
    excluded = loser_paths(conflicts, stale_rows)
    cats = pick_categories(inv.get("files", []), excluded)
    extras = extra_members(inv.get("files", []), excluded, root)
    by_path = {it["path"]: it for it in inv.get("files", [])}
    os.makedirs(outdir, exist_ok=True)

    outputs, warns = {}, []
    outputs["DOC-PRIORITY-INDEX.md"] = render_index(
        cats, conflicts, root, inv.get("files", []), extras, by_path)
    for role in ("devin", "codex", "grokbot"):
        txt, w = render_pack(role, conflicts, root)
        warns += w
        # ≤6000B 보장: 사실 줄을 뒤에서부터 자른다(헤더·승자 표는 유지)
        while len(txt.encode("utf-8")) > MAX_PACK_BYTES:
            lines = txt.rstrip("\n").splitlines()
            cut = max(i for i, l in enumerate(lines) if l.startswith("- "))
            lines = lines[:cut] + ["- (크기 상한으로 나머지 사실 생략 — 인덱스 참조)"]
            txt = "\n".join(lines) + "\n"
        outputs["PACK-%s.md" % role] = txt

    sources = {}
    def track(rel):
        p = os.path.join(root, rel.replace("/", os.sep))
        if os.path.isfile(p):
            sources[rel] = _sha12(p)
    for items in cats.values():
        for it in items:
            track(it["path"])
    for p in extras:
        track(p)
    for c in conflicts.values():
        track(c["winner"].rsplit(":", 1)[0])
    for role_facts in ROLE_FACTS.values():
        for _l, _v, path, _ln, ext in role_facts:
            if not ext:
                track(path)

    manifest = {"generated_kst": _now_kst(),
                "tool": "tools/docopt/context_pack.py",
                "inputs": {},
                "sources": dict(sorted(sources.items())),
                "outputs": {}}
    for name, p in (("inventory", inv_path), ("conflicts", conflicts_path),
                    ("stale", stale_path)):
        if os.path.isfile(p):
            manifest["inputs"][os.path.basename(p)] = _sha12(p)
    for name, txt in outputs.items():
        rel = "%s/%s" % (PACK_DIR, name)
        manifest["outputs"][rel] = hashlib.sha1(txt.encode("utf-8")).hexdigest()[:12]
        with open(os.path.join(outdir, name), "w", encoding="utf-8", newline="") as f:
            f.write(txt)
    with open(os.path.join(outdir, "packs.json"), "w", encoding="utf-8",
              newline="") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1)

    if sizes_path:
        base_b = base_t = 0
        rows = []
        for name in ("PACK-devin.md", "PACK-codex.md", "PACK-grokbot.md",
                     "DOC-PRIORITY-INDEX.md"):
            b = len(outputs[name].encode("utf-8"))
            rows.append("| %s | %d | %d |" % (name, b, b // 3))
        # P1 baseline 묶음 대비(있으면)
        note = "P1 BASELINE 미발견"
        base_md = os.path.join(os.path.dirname(inv_path), "BASELINE.md")
        if os.path.isfile(base_md):
            m = re.search(r"\*\*합계\*\* \| \*\*(\d+)\*\* \| \*\*(\d+)\*\*",
                          open(base_md, encoding="utf-8").read())
            if m:
                base_b, base_t = int(m.group(1)), int(m.group(2))
                note = None
        pack_b = sum(len(outputs[n].encode("utf-8"))
                     for n in outputs if n.startswith("PACK-"))
        txt = ["# SIZES — 기본 읽기 묶음 vs 역할 pack (%s)" % _now_kst(), ""]
        if note is None:
            red = 100.0 * (1 - (pack_b / 3.0) / base_t) if base_t else 0
            txt += ["- 기본 읽기 묶음 (P1 BASELINE): %d B ≈ %d est_tokens" % (base_b, base_t),
                    "- 역할 pack 3개 합: %d B ≈ %d est_tokens (1개 평균 ≈ %d)" % (
                        pack_b, pack_b // 3, pack_b // 9),
                    "- 감소: pack 3개 합쳐도 기본 묶음의 %.1f%%만 소비 (≈%.0f%% 절감)" % (
                        100.0 * (pack_b / 3.0) / base_t, red)]
        else:
            txt.append("- " + note)
        txt += ["", "| file | bytes | ~tokens |", "|---|---|---|", *rows, ""]
        with open(sizes_path, "w", encoding="utf-8", newline="") as f:
            f.write("\n".join(txt))
    return {"outputs": list(outputs), "warnings": warns,
            "excluded": sorted(excluded), "manifest": manifest}


def check(root, outdir):
    """packs.json 소스 sha12 vs 현재 파일 — drift 목록(빈 리스트=OK)."""
    man_p = os.path.join(outdir, "packs.json")
    if not os.path.isfile(man_p):
        return ["packs.json missing"]
    with open(man_p, encoding="utf-8") as f:
        man = json.load(f)
    drift = []
    for rel, sha in man.get("sources", {}).items():
        p = os.path.join(os.path.abspath(root), rel.replace("/", os.sep))
        if not os.path.isfile(p):
            drift.append("%s missing" % rel)
        elif _sha12(p) != sha:
            drift.append("%s sha12 %s->%s" % (rel, sha, _sha12(p)))
    for rel in man.get("outputs", {}):
        if not os.path.isfile(os.path.join(outdir, os.path.basename(rel))):
            drift.append("%s output missing" % rel)
    return drift


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    ap.add_argument("--inv", default=None)
    ap.add_argument("--conflicts", default=None)
    ap.add_argument("--stale", default=None)
    ap.add_argument("--outdir", default=PACK_DIR)
    ap.add_argument("--sizes", default=None)
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    if a.check:
        drift = check(a.root, a.outdir)
        for d in drift:
            print("DRIFT " + d)
        print("context_pack --check: %s (%d drifted)" % (
            "STALE" if drift else "OK", len(drift)))
        return 1 if drift else 0
    if not (a.inv and a.conflicts and a.stale):
        ap.error("--inv/--conflicts/--stale required (or use --check)")
    res = build(a.root, a.inv, a.conflicts, a.stale, a.outdir, a.sizes)
    print("context_pack: outputs=%d excluded=%d warnings=%d" % (
        len(res["outputs"]), len(res["excluded"]), len(res["warnings"])))
    for w in res["warnings"]:
        print("WARN " + w)
    return 0


if __name__ == "__main__":
    sys.exit(main())
