#!/usr/bin/env python3
# scripts/dot_memory_thinking_boost.py
"""dot/GrokBot 8-Tier memory recall + T0 deep-thinking scaffold (read-only, $0).

recall: synonym-expanded keyword search across the standing/episodic memory
ladder, shared/context packs, session summaries and recent handoff
artifacts, ranked by tier weight + recency:
  T1 data/agent-handoff/DOT_MEMORY_PACK.md        standing decisions (w 4.0)
  T2 data/agent-handoff/DOT_MEMORY_LOG.md         dated decision log (w 3.0)
  T3 data/agent-handoff/brief-registry/briefs.jsonl  directive ledger (w 2.5)
  T4 data/agent-handoff/grokbot/sessions_index.json  GrokBot sessions (w 2.0)
  T5 data/agent-handoff/*/REPORT.md (40 newest)   task reports (w 1.5)
  T6 CONTEXT_PACK.md (handoff root or toolopt1101-context-pack/)  (w 3.5)
  T7 data/agent-handoff/SHARED_MEMORY.md          memsync top-3 lines (w 2.8)
  T8 data/agent-handoff/codex-session-summary.json  Codex sessions (w 2.2)

think: emits the DOT-THINKING-PROTOCOL T0 scaffold (Intent / Delta /
Hypothesis+Falsification / Alternatives) plus a gpt-6.2-sol ultra directive
and up to three matching decisions from the current operational snapshot.

Usage:
  python -B scripts/dot_memory_thinking_boost.py recall "<query>" [--limit N] [--json]
  python -B scripts/dot_memory_thinking_boost.py think --task "<task>" [--json]

Exit codes: 0 ok / 2 usage-or-no-hits. Never raises on missing sources.
"""
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
HANDOFF = os.path.join("data", "agent-handoff")
OUT_BUDGET = 1500          # recall text 출력 상한 (bytes, utf-8)
REPORT_SCAN = 40           # T5: 최신 REPORT.md 스캔 수
LINE_MAX = 140

_WS_RE = re.compile(r"\s+")          # _oneline / expand_terms 공용
_DATE_RE = re.compile(r"(20\d\d-\d\d-\d\d)")  # T2 선두 날짜
_MDATE_RE = re.compile(r"\[(\d\d)-(\d\d)\s+\d\d:\d\d\]")  # [MM-DD HH:MM] (T7)
_LIVE_GENERATED = re.compile(r"^- Generated: \*\*(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) KST\*\*(?: |$)")
_LIVE_SECTIONS = {
    "1. Devin": ("- model in dispatcher:", "- Real limits today:", "- Ordinary new Devin admission:"),
    "2. Codex / SOL": ("- pc_codex_gate ", "- ~/.codex/config.toml:"),
}
_INACTIVE_DECISION = re.compile(
    r"\bSUPERSEDED\b|\[(?:HISTORICAL|REVOKED|EXPIRED|UNVERIFIED|RESOLVED)\]"
    r"|(?<![\w-])swe[ -]2[ -](?:flash(?:[ -]max)?|max)(?![\w-])",
    re.IGNORECASE,
)

_USAGE = """usage: dot_memory_thinking_boost.py [-h] {recall,think} ...

dot/GrokBot 8-Tier memory recall + T0 deep-thinking scaffold (read-only, $0).

positional arguments:
  {recall,think}  recall: 8-Tier 메모리 다이나믹 회상
                  think: T0 딥 띵킹 스캐폴드 + 메모리 주입

options:
  -h, --help      show this help message and exit

recall: dot_memory_thinking_boost.py recall <query> [--limit N] [--json]
think:  dot_memory_thinking_boost.py think --task <task> [--json]"""

# 한<->영 동의어 확장표 (직접 term 가중 1.0, 확장 term 가중 0.6)
SYNONYMS = {
    "메모리": ["memory", "recall"], "기억": ["memory", "remember", "recall"],
    "회상": ["recall", "memory"],
    "memory": ["메모리", "기억", "회상", "recall"],
    "recall": ["메모리", "기억", "회상", "memory"],
    "띵킹": ["thinking", "reasoning", "think"],
    "사고": ["thinking", "reasoning"], "추론": ["reasoning", "inference"],
    "가설": ["hypothesis", "falsify"],
    "thinking": ["띵킹", "추론", "사고", "reasoning"],
    "reasoning": ["추론", "띵킹", "thinking"],
    "falsify": ["가설", "반증"], "반증": ["falsify", "hypothesis"],
    "재시작": ["restart", "18180", "재기동"], "재기동": ["restart", "18180", "재시작"],
    "restart": ["재시작", "재기동", "18180"], "18180": ["restart", "재시작"],
    "g2": ["576x288", "even", "even realities"],
    "576x288": ["g2", "even"], "even": ["g2", "576x288"],
    "devin": ["swe-2-1-max", "dispatch", "데빈"], "데빈": ["devin", "swe-2-1-max", "dispatch"],
    "swe-2-1-max": ["devin", "데빈"], "dispatch": ["devin", "데빈"],
    # vibe/codex 작업 한<->영 확장
    "코덱스": ["codex"], "codex": ["코덱스"],
    "바이브": ["vibe"], "vibe": ["바이브"],
    "그록": ["grok", "grokbot"], "grok": ["그록", "grokbot"],
    "grokbot": ["그록", "grok"],
    "최적화": ["optimization", "optimize", "tuning"],
    "optimization": ["최적화", "optimize"], "optimize": ["최적화", "optimization"],
    "세션": ["session"], "session": ["세션"],
    "핸드오프": ["handoff"], "handoff": ["핸드오프"],
    "요약": ["summary"], "summary": ["요약"],
    "컨텍스트": ["context"], "context": ["컨텍스트"],
    "스킬": ["skill"], "skill": ["스킬"],
    "프롬프트": ["prompt"], "prompt": ["프롬프트"],
    "동기화": ["sync", "memsync"], "sync": ["동기화", "memsync"],
    "memsync": ["동기화", "sync"],
    "판정": ["verdict", "judge"], "verdict": ["판정", "judge"],
    "리스": ["lease"], "lease": ["리스"],
    "bm25": ["sparse", "rrf", "희소검색", "cdr-01"],
    "sparse": ["bm25", "희소검색", "rrf"],
    "희소검색": ["bm25", "sparse"],
    "rrf": ["weighted", "bm25", "융합"],
    "융합": ["fusion", "rrf", "hybrid"],
    "인용": ["citation", "lineage", "출처"],
    "citation": ["인용", "lineage"],
    "그래프": ["graphrag", "neo4j", "witness"],
    "graphrag": ["그래프", "neo4j", "witness"],
    "면접": ["interview", "portfolio"],
    "interview": ["면접", "portfolio"],
    "포트폴리오": ["portfolio", "interview"],
    "portfolio": ["포트폴리오", "interview"],
    "보류": ["defer", "conditional-off"],
    "회귀": ["regression", "jaccard"],
}


def _read_text(path, cap=200000):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read(cap)
    except OSError:
        return ""


def _read_json(path):
    try:
        return json.loads(_read_text(path, cap=2000000))
    except (ValueError, OSError):
        return {}


def _iter_jsonl(path):
    for line in _read_text(path).splitlines():
        line = line.strip()
        if line:
            try:
                yield json.loads(line)
            except ValueError:
                continue


def _to_dt(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


def _oneline(text, n=LINE_MAX):
    text = _WS_RE.sub(" ", str(text or "")).strip()
    return text if len(text) <= n else text[: n - 1].rstrip() + "~"


def _recency_bonus(dt, now=None):
    if not dt:
        return 0.0
    now = now or datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    days = (now - dt).total_seconds() / 86400.0
    if days < 0:
        return 0.0
    if days <= 1:
        return 2.0
    if days <= 7:
        return 1.0
    if days <= 30:
        return 0.5
    return 0.0


def expand_terms(query):
    """[(term, weight)] — 직접 term 1.0, 동의어 확장 0.6."""
    terms = [t for t in _WS_RE.split(str(query or "").lower()) if t]
    out, seen = [], set()
    for t in terms:
        if t not in seen:
            seen.add(t)
            out.append((t, 1.0))
        for syn in SYNONYMS.get(t, []):
            if syn not in seen:
                seen.add(syn)
                out.append((syn, 0.6))
    return out


def _match_score(text, terms):
    f = str(text or "").lower()
    return sum(w for t, w in terms if t and t in f)


def _short_md_date(line, now=None):
    """[MM-DD HH:MM] 선두 날짜 -> datetime (연도=now 기준, 미래면 작년)."""
    m = _MDATE_RE.search(line)
    if not m:
        return None
    now = now or datetime.now(timezone.utc)
    month, day = int(m.group(1)), int(m.group(2))
    for yr in (now.year, now.year - 1):
        try:
            dt = datetime(yr, month, day, tzinfo=timezone.utc)
        except ValueError:
            continue
        if dt <= now:
            return dt
    if month == 2 and day == 29:
        return datetime(now.year - 1, 2, 28, tzinfo=timezone.utc)
    return None


def _line_records(text, tier, kind, ref, weight, terms, now,
                  date_re=None, min_len=8, date_fn=None):
    hits = []
    for line in text.splitlines():
        s = line.strip()
        if len(s) < min_len:
            continue
        sc = _match_score(s, terms)
        if sc <= 0:
            continue
        when = None
        if date_fn:
            when = date_fn(s, now)
        elif date_re:
            m = date_re.search(s)
            if m:
                when = _to_dt(m.group(1))
        base_score = weight * sc + _recency_bonus(when, now)
        if _INACTIVE_DECISION.search(s):
            base_score *= 0.4
        hits.append({"tier": tier, "kind": kind, "ref": ref,
                     "when": (when.date().isoformat() if when else ""),
                     "line": _oneline(s),
                     "score": round(base_score, 2)})
    return hits


def _ctx_records(base, terms, now):
    """T6 CONTEXT_PACK.md — 부재 시 조용히 스킵 (optional source)."""
    hits = []
    for rel in ("CONTEXT_PACK.md",
                os.path.join("toolopt1101-context-pack", "CONTEXT_PACK.md")):
        text = _read_text(os.path.join(base, rel), cap=80000)
        ref = "agent-handoff/" + rel.replace("\\", "/")
        hits += _line_records(text, 6, "ctx", ref, 3.5, terms, now,
                              date_re=_DATE_RE)
    return hits


def _shared_records(base, terms, now, top_n=3):
    """T7 SHARED_MEMORY.md (memsync 자동재생성) — 상위 top_n 줄만."""
    text = _read_text(os.path.join(base, "SHARED_MEMORY.md"), cap=300000)
    hits = _line_records(text, 7, "shared", "SHARED_MEMORY.md", 2.8,
                         terms, now, date_fn=_short_md_date)
    hits.sort(key=lambda h: -h["score"])
    return hits[:top_n]


def _codex_session_records(base, terms, now):
    """T8 codex-session-summary.json — sessions[] 를 회상 소스로."""
    css = _read_json(os.path.join(base, "codex-session-summary.json"))
    sessions = css.get("sessions") if isinstance(css, dict) else None
    if isinstance(sessions, dict):
        sessions = list(sessions.values())
    elif not isinstance(sessions, list):
        return []
    hits = []
    for s in sessions:
        if not isinstance(s, dict):
            continue
        lur = s.get("latestUserRequest")
        if isinstance(lur, dict):
            lur = lur.get("excerpt") or lur.get("text") or ""
        text = "%s %s %s %s %s" % (s.get("file"), s.get("sessionId"),
                                 s.get("modelProvider"),
                                 s.get("originator"), lur)
        sc = _match_score(text, terms)
        if sc <= 0:
            continue
        when = _to_dt(s.get("lastTsUtc") or s.get("firstTsUtc"))
        hits.append({"tier": 8, "kind": "codex-session",
                     "ref": str(s.get("sessionId") or s.get("file") or "")[:12],
                     "when": str(s.get("lastTsUtc") or "")[:10],
                     "line": _oneline(lur or s.get("file") or s.get("sessionId")),
                     "score": round(2.2 * sc + _recency_bonus(when, now), 2)})
    return hits


def _brief_records(base, terms, now):
    hits = []
    for b in _iter_jsonl(os.path.join(base, "brief-registry", "briefs.jsonl")):
        if not isinstance(b, dict):
            continue
        text = "%s %s %s" % (b.get("topic"), b.get("summaryKo"), b.get("agent"))
        sc = _match_score(text, terms)
        if sc <= 0:
            continue
        when = _to_dt(b.get("atKst"))
        hits.append({"tier": 3, "kind": "brief",
                     "ref": b.get("topic") or "",
                     "when": (b.get("atKst") or "")[:10],
                     "line": _oneline("%s/%s: %s" % (b.get("agent", "?"),
                                      b.get("topic", "?"),
                                      b.get("summaryKo") or "")),
                     "score": round(2.5 * sc + _recency_bonus(when, now), 2)})
    return hits


def _grok_records(base, terms, now):
    hits = []
    index = _read_json(os.path.join(base, "grokbot", "sessions_index.json"))
    if not isinstance(index, dict):
        return hits
    sessions = index.get("sessions")
    if isinstance(sessions, list):
        for s in sessions:
            if not isinstance(s, dict):
                continue
            text = "%s %s %s %s" % (s.get("title"), s.get("summary"),
                                    s.get("last_turn_summary"), s.get("first_prompt"))
            sc = _match_score(text, terms)
            if sc <= 0:
                continue
            when = _to_dt(s.get("updated_at") or s.get("created_at"))
            hits.append({"tier": 4, "kind": "session",
                         "ref": (s.get("id") or "")[:12],
                         "when": (s.get("updated_at") or "")[:10],
                         "line": _oneline(s.get("title") or s.get("summary")
                                          or s.get("first_prompt")),
                         "score": round(2.0 * sc + _recency_bonus(when, now), 2)})
    prompts = index.get("recentPrompts")
    if isinstance(prompts, list):
        for p in prompts:
            if not isinstance(p, dict):
                continue
            sc = _match_score(p.get("prompt"), terms)
            if sc <= 0:
                continue
            when = _to_dt(p.get("timestamp"))
            hits.append({"tier": 4, "kind": "prompt",
                         "ref": (p.get("session_id") or "")[:12],
                         "when": (p.get("timestamp") or "")[:10],
                         "line": _oneline(p.get("prompt")),
                         "score": round(2.0 * sc + _recency_bonus(when, now), 2)})
    return hits


def _report_records(base, root, terms, now):
    hits, reports = [], []
    try:
        for name in os.listdir(base):
            rp = os.path.join(base, name, "REPORT.md")
            if os.path.isfile(rp):
                reports.append((os.path.getmtime(rp), rp))
    except OSError:
        reports = []
    for mtime, rp in sorted(reports, reverse=True)[:REPORT_SCAN]:
        best, best_line = None, ""
        for line in _read_text(rp, cap=30000).splitlines()[:80]:
            sc = _match_score(line, terms)
            if sc > 0 and (best is None or sc > best):
                best, best_line = sc, line
        if best:
            dt = datetime.fromtimestamp(mtime, tz=timezone.utc)
            hits.append({"tier": 5, "kind": "report",
                         "ref": os.path.relpath(rp, root).replace("\\", "/"),
                         "when": dt.date().isoformat(),
                         "line": _oneline(best_line),
                         "score": round(1.5 * best + _recency_bonus(dt, now), 2)})
    return hits


def _live_prompt_records(base, terms, now):
    """Use only the current fields owned by Get-LiveState.ps1."""
    name = "LIVE_STATE.md"
    cap = 20000
    snapshot = _read_text(os.path.join(base, name), cap=cap)
    if len(snapshot) == cap or not snapshot.endswith("\n"):
        return []
    lines = snapshot.splitlines()
    if (len(lines) < 5 or not lines[0].startswith("# LIVE_STATE (demo-1)")
            or lines[1] or lines[-2] != "## 7. Switch-time checklist"
            or not lines[-1].startswith("1. ")):
        return []
    match = _LIVE_GENERATED.match(lines[2])
    if not match or sum(line.startswith("- Generated:") for line in lines) != 1:
        return []
    try:
        observed = datetime.strptime(match[1], "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=timezone(timedelta(hours=9))
        )
    except ValueError:
        return []
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    if not timedelta() <= now - observed <= timedelta(minutes=30):
        return []

    fields = {}
    conflicts = set()
    prefixes = ()
    for number, line in enumerate(lines, 1):
        if line.startswith("## "):
            heading = line[3:].split(" (", 1)[0] if line.startswith("## 1. Devin (") else line[3:]
            prefixes = _LIVE_SECTIONS.get(heading, ())
        field = next((prefix for prefix in prefixes if line.startswith(prefix)), None)
        if field is None or len(line) > 400 or _INACTIVE_DECISION.search(line):
            continue
        first = fields.setdefault(field, (number, line))
        if first[1] != line:
            conflicts.add(field)

    hits = []
    for field, (number, line) in fields.items():
        score = _match_score(line, terms)
        if score > 0 and field not in conflicts:
            hits.append({"tier": 1, "kind": "live", "ref": f"{name}#L{number}",
                         "when": observed.isoformat(), "line": line, "score": round(score, 2)})
    return hits


_TIER_ONE_TERM_WEIGHT = 4.0


def _github_knowledge_records(root, query, now):
    """Recall verified GitHub catalog + CDR records cleanly without importing argparse."""
    cat_path = os.path.join(root, "docs", "kb", "historical-dev-knowledge-catalog.json")
    if not os.path.isfile(cat_path):
        return []
    scripts_dir = os.path.dirname(os.path.abspath(__file__))
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    try:
        import dev_knowledge_catalog as dkc
    except Exception:
        return []
    res = dkc.query_catalog(root, ask=query, limit=4, max_bytes=2000, include_obsolete=True)
    hits = []
    terms = expand_terms(query)
    for w in res.get("warnings") or []:
        wid = str(w.get("id") or "")
        if not wid:
            continue
        hits.append({
            "tier": 1,
            "kind": "github-memory",
            "ref": f"docs/kb/historical-dev-knowledge-catalog.json#{wid}",
            "when": "",
            "line": _oneline(f"[{w.get('validityClass')}] {wid}: {w.get('warning')}"),
            "score": 8.5,
        })
    for e in res.get("entries") or []:
        eid = str(e.get("id") or "")
        if not eid:
            continue
        fresh = str(e.get("sourceFreshness") or "")
        is_current = fresh in ("current", "doc-only")
        raw_score = float(e.get("score") or 0.0)
        rank_score = round(6.0 + min(raw_score / 35.0, 3.5), 2) if is_current else 2.0
        tag = f"{e.get('validityClass')}/{fresh}"
        if not is_current:
            tag = f"DRIFTED/{tag}"
            # A documented historical match can answer "why" without giving
            # it current-code status or the pack's visible-term bonus.
            if (fresh == "drifted" and raw_score >= 35
                    and (e.get("reports") or e.get("commits"))
                    and e.get("validityClass") not in ("CONFLICT_OR_OBSOLETE", "NEEDS_VERIFICATION")):
                rank_score = round(5.5 + min(raw_score / 35.0, 3.5), 2)
        line = _oneline(f"[{tag}] {eid}: {e.get('summary')}")
        # Compare visible matches on the same scale as tier-one pack lines.
        if fresh == "current" and e.get("validityClass") == "IMMEDIATE_REUSE":
            visible = line.removeprefix(f"[{tag}] ")
            rank_score = max(rank_score, round(_TIER_ONE_TERM_WEIGHT * _match_score(visible, terms), 2))
        when = str(e.get("lastVerifiedAt") or "")
        period = str(e.get("period") or "")
        if not when and re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])", period):
            when = period
            line = f"[record period {period}] {line}"
        hits.append({
            "tier": 1,
            "kind": "github-memory",
            "ref": f"docs/kb/historical-dev-knowledge-catalog.json#{eid}",
            "when": when,
            "line": line,
            "score": rank_score,
        })
    return hits


def recall(query, limit=5, root=ROOT, now=None, *, for_prompt=False):
    """Rank eight historical search tiers, or fresh live fields for automatic prompts."""
    terms = expand_terms(query)
    if not terms:
        return []
    base = os.path.join(root, HANDOFF)
    if for_prompt:
        hits = _live_prompt_records(base, terms, now or datetime.now(timezone.utc))
        hits.sort(key=lambda hit: -hit["score"])
        return hits[: max(1, int(limit))]

    pack = _read_text(os.path.join(base, "DOT_MEMORY_PACK.md"))
    log = _read_text(os.path.join(base, "DOT_MEMORY_LOG.md"), cap=400000)
    hits = _github_knowledge_records(root, query, now)
    hits += _line_records(pack, 1, "pack", "DOT_MEMORY_PACK.md", _TIER_ONE_TERM_WEIGHT, terms, now)
    hits += _line_records(log, 2, "log", "DOT_MEMORY_LOG.md", 3.0, terms, now,
                          date_re=_DATE_RE)
    hits += _brief_records(base, terms, now)
    hits += _grok_records(base, terms, now)
    hits += _report_records(base, root, terms, now)
    hits += _ctx_records(base, terms, now)
    hits += _shared_records(base, terms, now)
    hits += _codex_session_records(base, terms, now)
    hits.sort(key=lambda h: (-h["score"], h["when"]))
    return hits[: max(1, int(limit))]


def _falsify_check(task):
    t = str(task or "").lower()
    if any(k in t for k in ("18180", "restart", "재시작", "재기동", "서버", "server")):
        return ".\\Verify-Meta-Display.bat (18180 라이브 헬스 1회 — 가설 반증 최소비용)"
    if any(k in t for k in ("test", "테스트", "실패", "fail", "unittest")):
        return "python -B -m unittest <focused_test_file> (가장 좁은 스코프 테스트 1회)"
    if any(k in t for k in ("lease", "리스", "scope")):
        return "python -B scripts/agent_scope_lease.py who (리스 실측 1회)"
    if any(k in t for k in ("db", "lmsdb", "sql", "row")):
        return "python -B scripts/db_agent.py preset counts (SELECT-only 1회)"
    return "python -B scripts/dot_memory_thinking_boost.py recall \"<task>\" + 대상 파일 1회 read (증거 없이 수정 금지)"


def think(task, root=ROOT, now=None):
    """T0 사고 스캐폴드 + 상위 3건 메모리 주입. 빈 task -> None."""
    task = str(task or "").strip()
    if not task:
        return None
    mem = recall(task, limit=3, root=root, now=now, for_prompt=True)
    return {
        "task": task,
        "t0_intent": ("이번 턴 종료 후 참이어야 할 상태: '%s' — 사용자 문장을 "
                      "그대로 읽고 목표 1줄을 확정한다" % task),
        "t0_delta": ("직전 턴 대비 새 증거가 없으면 같은 상태 보고를 반복하지 "
                     "않는다 — 새 행동 1개 또는 'same blocker; next I will X' 1줄"),
        "t0_hypothesis": ("가설 1줄: <%s의 가장 그럴듯한 원인/정답을 여기에 기록> "
                          "/ 반증 최소비용 체크: %s" % (_oneline(task, 60),
                                                      _falsify_check(task))),
        "t0_alternatives": [
            "A) 가장 좁은 가역 수정 + focused verify (기본)",
            "B) 차단 시 합법 우회: 다른 도구/새 세션/Devin 티켓/범위 축소",
        ],
        "model_directive": ("gpt-6.2-sol + effort ultra (판정·근본원인 작업 기본; "
                            "docs/agents-rules/DEMO1-SOL-ULTRA-PREFERRED-20261106.md)"),
        "memory_injection": mem,
    }


def _fmt_hit(h):
    return "[T%d/%s] %s score=%s %s" % (h["tier"], h["kind"],
                                      h["when"] or "-", h["score"], h["line"])


def _cap_out(lines, budget=OUT_BUDGET):
    out, used = [], 0
    for ln in lines:
        n = len(ln.encode("utf-8")) + 1
        if used + n > budget:
            out.append("... (+%d more, --json for full)" % (len(lines) - len(out)))
            break
        out.append(ln)
        used += n
    return out


def _cli_recall(args):
    if not str(args.query or "").strip():
        print("error: recall query 가 비어있다", file=sys.stderr)
        return 2
    hits = recall(args.query, limit=args.limit)
    if args.as_json:
        print(json.dumps({"schemaVersion": "awx.dot-memory-boost.v1",
                          "action": "recall", "query": args.query,
                          "count": len(hits), "hits": hits},
                         ensure_ascii=False, indent=1))
        return 0
    if not hits:
        print("(no recall hits for '%s')" % args.query)
        return 2
    lines = ["recall \"%s\" -> %d hits" % (args.query, len(hits))]
    lines += [_fmt_hit(h) for h in hits]
    print("\n".join(_cap_out(lines)))
    return 0


def _cli_think(args):
    scaffold = think(args.task)
    if scaffold is None:
        print("error: --task 가 비어있다", file=sys.stderr)
        return 2
    if args.as_json:
        print(json.dumps({"schemaVersion": "awx.dot-memory-boost.v1",
                          "action": "think", **scaffold,
                          "executionStatus": "NOT_RUN"},
                         ensure_ascii=False, indent=1))
        return 0
    print("[Think Scaffold] task=\"%s\"" % scaffold["task"])
    print("[T0 Intent] %s" % scaffold["t0_intent"])
    print("[T0 Delta] %s" % scaffold["t0_delta"])
    print("[T0 Hypothesis & Falsification] %s" % scaffold["t0_hypothesis"])
    print("[T0 Alternatives]")
    for a in scaffold["t0_alternatives"]:
        print("  %s" % a)
    print("[Model Directive] %s" % scaffold["model_directive"])
    print("[Memory Injection] top-%d" % len(scaffold["memory_injection"]))
    for h in scaffold["memory_injection"]:
        print("  %s" % _fmt_hit(h))
    return 0


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv in (["-h"], ["--help"]):
        print(_USAGE)
        return 0
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    pr = sub.add_parser("recall", help="8-Tier 메모리 다이나믹 회상")
    pr.add_argument("query")
    pr.add_argument("--limit", type=int, default=5)
    pr.add_argument("--json", action="store_true", dest="as_json")
    pt = sub.add_parser("think", help="T0 딥 띵킹 스캐폴드 + 메모리 주입")
    pt.add_argument("--task", required=True)
    pt.add_argument("--json", action="store_true", dest="as_json")
    args = ap.parse_args(argv)
    return _cli_recall(args) if args.cmd == "recall" else _cli_think(args)


if __name__ == "__main__":
    sys.exit(main())
