#!/usr/bin/env python3
"""Unified 7-step Auto-Trigger & Synergy Engine for Codex Desktop and Antigravity Desktop.

Implements the end-to-end autonomous pipeline:
  1. intake         : Event / prompt sanitization, child-depth loop fence, credential short-circuit
  2. analyze        : Deterministic intent (demo1_vibe_skill_router) + EWMA friction rank
                      (uaw_dynamic_skill_bridge cache) + 0-API local BM25 (tool_learning_rag)
  3. select         : Optimal minimal tool/MCP/skill + SOL 6.2 / Devin / Codex / AGY lane pick
  4. preconditions  : Lease conflict check, 401/403/429 zero-retry fence, service hold check
  5. action         : Compact hook directive (<380B) or bounded read-only probe
  6. verify_plan    : Changed-path -> focused test & common_verifier command mapping
  7. follow_up      : Verified SHA-256 receipt reuse & session-end checkpoint continuity link

Stdlib-only, Python 3.11 `-B` safe, Windows UTF-8/cp949 safe, zero external API calls.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import time
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

SCHEMA = "awx.auto-trigger-engine.v1"
DEDUPE_TTL_SEC = 4.0
MAX_HOOK_BYTES = 379

CODE_FENCE_RE = re.compile(r"`{3,}.*?`{3,}|~{3,}.*?~{3,}|<<<REQUEST.*?REQUEST>>>", re.S)
SECRET_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bsk-[A-Za-z0-9_-]{16,}|\bAIza[0-9A-Za-z_-]{20,}|"
    r"\bgh[pousr]_[A-Za-z0-9]{16,}|(?i:authorization\s*:\s*bearer\s+[A-Za-z0-9._~+/=-]{8,})|"
    r"(?i:(?:api[_-]?key|secret|password|token|bearer))['\"]?\s*(?:[:=]|\s+)\s*['\"]?[A-Za-z0-9._~+/=-]{12,}"
)
HTTP_DENIAL_RE = re.compile(
    r"(?<!\d)(?:HTTP/\d(?:\.\d)?|HTTP(?:\s+status)?|httpStatus|status(?:\s*code)?|error|returned|provider_http_)['\"]?\s*[:=]?\s*['\"]?(401|403|429)(?!\d)|"
    r"\b(401|403|429)\s+(?:Unauthorized|Forbidden|Too Many Requests)\b",
    re.I,
)
BUILD_FAIL_RE = re.compile(
    r"\b(?:compileJava\s+FAILED|Execution failed for task|cannot find symbol|COMPILATION ERROR)\b|"
    r"(?:빌드|컴파일|Gradle).{0,18}(?:실패|에러|오류\s*로그)",
    re.I,
)
HARD_PORT_BIND_ERROR_RE = re.compile(
    r"\b(?:EADDRINUSE|BindException|Address already in use)\b",
    re.I,
)
LOCAL_NEG_BIND_PREFIX_RE = re.compile(
    r"\b(?:no|without|zero|not|never)\s+(?:(?:any|port|socket|bind)\s+){0,2}$",
    re.I,
)
LOCAL_NEG_BIND_SUFFIX_RE = re.compile(
    r"^\s*(?:[:=]?\s*(?:없음|없다|아님|없이|0\b|none\b|false\b)|observed\s+none\b)",
    re.I,
)
PORT_CONFLICT_RE = re.compile(
    r"\bport\s+(\d{2,5})\s+(?:is\s+(?!not\b)|does\s+(?!not\b)|has\s+(?!no\b))?(?:already\s+)?(?:in\s+use|busy|occupied|conflict(?:ing)?)\b"
    r"(?!\s*[:=]?\s*(?:none|free|clear|0\b|false\b))|"
    r"(?:포트|port)\s*(\d{2,5})?(?:(?!(?:포트|port)\b)[^\n.!?;,]){0,20}?"
    r"(?:충돌(?!\s*(?:[:=]?\s*(?:없음|없다|없고|없어|아님|아니다|없이|방지|0\b|none\b|false\b)|"
    r"하지\s*않|안\s*(?:남|나|생김|발생)|되지\s*않|발생하지\s*않))|"
    r"(?<!정상\s)(?<!정상적으로\s)사용\s*중(?!\s*(?:아님|아니다|이지\s*않|(?:이고|이며|,)?\s*(?:health\b|HTTP\s*200|정상)))|"
    r"이미\s*열려(?!\s*(?:있지\s*않|있고.{0,36}(?:200|정상|ok\b|healthy\b)|있음(?:\s*\(정상\))?$)))|"
    r"(?:포트|port)\s*(\d{2,5})\s*점유(?!\s*(?:없음|없다|없고|아님|하지\s*않|되지\s*않|도\s*구별))",
    re.I,
)
POLICY_PORT_GUARD_RE = re.compile(
    r"포트\s*점유도\s*구별|중복\s*실행하거나\s*재시작하지\s*마십시오|\b(?:not|never)\s+(?:in\s+use|busy|occupied|conflicting)\b|\bdoes\s+not\s+conflict\b",
    re.I,
)
_RISK_NEG_BARRIER = (
    r"(?!and\b|or\b|but\b|yet\b|so\b|nor\b|however\b|still\b|though\b|although\b|whereas\b|except\b|"
    r"because\b|due\b|after\b|before\b|when\b|while\b|if\b|unless\b|until\b|since\b|despite\b|during\b|"
    r"on\b|in\b|at\b|from\b|with\b|by\b|for\b|to\b|of\b|into\b|onto\b|over\b|under\b|through\b|about\b|against\b|between\b|among\b|"
    r"that\b|which\b|where\b|is\b|are\b|was\b|were\b|be\b|been\b|being\b|has\b|have\b|had\b|do\b|does\b|did\b|"
    r"can\b|could\b|will\b|would\b|shall\b|should\b|may\b|might\b|must\b|"
    r"restart\w*\b|retry\w*\b|change\w*\b|deploy\w*\b|patch\w*\b|action\w*\b|logs?\b|errors?\b|warnings?\b|failures?\b|crashes?\b|timeouts?\b)"
)
_RISK_MOD_WORDS = rf"(?:{_RISK_NEG_BARRIER}[a-z0-9_-]+\s+){{0,2}}"
_ABSENCE_HEADS = (
    rf"(?:{_RISK_MOD_WORDS}(?:evidence|signs?|indications?|traces?|records?|reports?|proof|symptoms?|"
    r"occurrences?|instances?|risks?|chances?|possibility|observations?|findings?|presence|signals?|hints?)"
    r"\s+of\s+(?:a\s+|an\s+|any\s+|the\s+)?)?"
)
NEGATED_RISK_PHRASE_RE = re.compile(
    rf"\b(?:no|without|zero|neither|lack\s+of|absence\s+of)\s+(?:any\s+)?{_ABSENCE_HEADS}"
    rf"{_RISK_MOD_WORDS}"
    r"(?:contradict\w*|conflict\w*|ambig\w*)\b|"
    r"\b(?:does|do|did|is|are|was|were|has|have|had|will|would|can|could|should)\s+not\s+(?:have\s+(?:any\s+)?)?"
    r"(?:contradict\w*|conflict\w*|ambig\w*)\b|"
    r"\bnot\s+(?:contradict\w*|conflict\w*|ambig\w*)\b|"
    r"\b(?:contradict\w*|conflict\w*|ambig\w*)\s*[:=]\s*(?:none|false|0|clear|free)\b|"
    r"안\s*(?:충돌|모순|상충)\w*|"
    r"(?:반례|모순|상충|충돌|회귀)(?:의\s*(?:명확한\s*|뚜렷한\s*)?(?:근거|징후|흔적|증거))?(?:이|가|은|는|도)?\s*[:=]?\s*"
    r"(?:없음|없다|없고|없어|아님|아니다|없이|방지|0\b|하지\s*않\w*|되지\s*않\w*|발생하지\s*않\w*|일어나지\s*않\w*|나타나지\s*않\w*|"
    r"안\s*(?:남|나|생김|발생\w*|함|해)|관측되지\s*않\w*|발견되지\s*않\w*|확인되지\s*않\w*)",
    re.I,
)
HIGH_CONFLICT_RISK_RE = re.compile(
    r"\b(?:contradict\w*|conflict\w*|ambig\w*)\b|반례|모순|상충|충돌|아키텍처|회귀|보안|overdrive|clamp|self-?ask",
    re.I,
)
SERVER_FAULT_RE = re.compile(
    r"\b(?:ECONNREFUSED|502 Bad Gateway|503 Service Unavailable|server\s+(?:down|crash\w*|unreachable|dead)|"
    r"actuator/health.{0,20}(?:down|fail))\b|"
    r"(?:서버|백엔드|18180|18190|11435|임베딩|Caddy).{0,24}(?:죽었|내려갔|다운|장애|연결\s*안\s*됨|복구|응답\s*없음)",
    re.I,
)
RAG_ERROR_RE = re.compile(
    r"\b(?:GraphRAG|BM25|hybrid\s+retrieval|vector\s+search|citation\s+(?:missing|drop\w*|broken)|"
    r"RagEvidenceAttribution|PromptBuilder|hop\s+trace)\b|"
    r"(?:RAG|그래프\s*RAG|인용|근거\s*전달|하이브리드\s*검색|벡터\s*검색).{0,24}(?:오류|누락|안\s*나옴|추적|실패|깨짐)",
    re.I,
)
AGENT_FAIL_RE = re.compile(
    r"\b(?:hot_loop|context_overflow|context_pollution|PID_GONE_NO_VERDICT|stale_pending_expired|"
    r"devin.{0,20}(?:stalled|failed|hung|timeout))\b|"
    r"(?:데빈|에이전트|워커|세션).{0,20}(?:멈춤|실패|타임아웃|무한\s*루프|오염|재시도|재배정)",
    re.I,
)
_HYPOTHETICAL_AGENT_CLAUSE_RE = re.compile(
    r"[^.!?\n;,]*(?:유동적으로\s*재배정|초기\s*구성.{0,30}재배정|(?:조사|확인)\s*후보|"
    r"연결되지\s*않는\s*경우)[^.!?\n;,]*",
    re.I,
)
CONTINUITY_RE = re.compile(
    r"\b(?:compaction|session\s+(?:end|handoff|resume)|checkpoint\s+resume|context\s+(?:rot|optimization|pollution))\b|"
    r"(?:(?:장기|장시간)\s*(?:작업|세션)|세션\s*(?:종료|인계|재개)|이어서\s*해줘|체크포인트\s*인계|"
    r"컨텍스트\s*(?:압축|최적화|오염|누적)|작업\s*연속성)",
    re.I,
)
REWARD_BUDGET_PIVOT_RE = re.compile(
    r"\b(?:reward[_ -]?time[_ -]?budget|marginal[_ -]?utility\s+pivot|sunk[_ -]?cost\s+pivot|budget\s+overrun\s+pivot)\b|"
    r"(?:보상.{0,12}시간\s*예산|한계\s*효용.{0,12}(?:피벗|전환|판단)|반복\s*실패.{0,14}예산\s*(?:확대|과투입)|매몰\s*비용.{0,12}(?:전환|피벗|차단))",
    re.I,
)
GIT_AUTOCOMMIT_RE = re.compile(
    r"\b(?:git[_ -]?auto[_ -]?commit(?:_risk|_orchestrator)?|AWX-DailyGitAutoCommit|pre_high_risk_backup)\b|"
    r"(?:조건부\s*자동\s*커밋|지능형\s*자동\s*커밋|위험도.{0,14}자동\s*커밋)",
    re.I,
)
SOURCE_EDIT_RE = re.compile(
    r"\b(?:patch|implement|fix|refactor|edit|modify|update)\b|"
    r"(?:소스|코드|함수|클래스|버그|기능).{0,18}(?:수정|패치|구현|개선|고쳐|변경)",
    re.I,
)
REPO_PATH_RE = re.compile(
    r"(?<![\w/\\.-])((?:main/java|main/resources|src/test/java|scripts|configs|tools|\.agents|\.codex)/[A-Za-z0-9_./-]+)"
)
RATIONALE_PATH_RE = re.compile(
    r"(?<![\w/\\.-])((?:main/java|main/resources|src/test/java|scripts|configs|tools|docs|var|\.agents|\.codex)/[A-Za-z0-9_./-]+)"
)
PORT_NUM_RE = re.compile(r"\b(18180|18181|18182|18190|11434|11435|11438|18290|18789|8765|443)\b")
OPT_OUT_RE = re.compile(r"\[(?:no-auto|no-trigger)\]|\bAWX_AUTO_TRIGGER_DISABLE\b", re.I)


def _strip_noise(text: str) -> str:
    cleaned = CODE_FENCE_RE.sub(" ", str(text or ""))
    return re.sub(r"\s+", " ", cleaned).strip()


def _has_port_conflict(raw_text: str) -> str | None:
    """Return conflicted port string (or 'default') when any sub-clause reports an actual port conflict."""
    unscoped = CODE_FENCE_RE.sub(" ", str(raw_text or ""))
    clauses = [
        re.sub(r"\s+", " ", c).strip()
        for c in re.split(
            r"[.!?\n;,]+|\s+(?:그리고|그러나|하지만|반면|한편|and|but|while|whereas|although|though)\s+",
            unscoped,
            flags=re.I,
        )
        if c.strip()
    ]
    for clause in clauses:
        for bm in HARD_PORT_BIND_ERROR_RE.finditer(clause):
            prefix = clause[max(0, bm.start() - 32):bm.start()]
            suffix = clause[bm.end():bm.end() + 24]
            next_neg = re.search(r"\b(?:no|without|zero|not|never)\b|(?:포트|port)\b", suffix, re.I)
            if next_neg:
                suffix = suffix[:next_neg.start()]
            if LOCAL_NEG_BIND_PREFIX_RE.search(prefix) or LOCAL_NEG_BIND_SUFFIX_RE.search(suffix):
                continue
            pm = PORT_NUM_RE.search(clause[bm.start():]) or PORT_NUM_RE.search(clause[:bm.start()])
            return pm.group(1) if pm else "default"
        for m in PORT_CONFLICT_RE.finditer(clause):
            tail = clause[m.end():m.end() + 24]
            next_port = re.search(r"(?:포트|port)\b", tail, re.I)
            if next_port:
                tail = tail[:next_port.start()]
            local_window = m.group(0) + tail
            if POLICY_PORT_GUARD_RE.search(local_window):
                continue
            for grp in m.groups():
                if grp and grp.isdigit():
                    return grp
            pm = PORT_NUM_RE.search(m.group(0)) or PORT_NUM_RE.search(clause[m.start():]) or PORT_NUM_RE.search(clause[:m.start()])
            return pm.group(1) if pm else "default"
    return None


def _is_child_worker(env: dict[str, str] | None = None) -> tuple[bool, str]:
    e = env if env is not None else os.environ
    if e.get("AWX_AUTO_TRIGGER_DISABLE") == "1":
        return True, "disabled_by_env"
    for key in ("AWX_AGY_WORKER_ORIGIN", "AWX_AUTO_ROUTE_DEPTH", "DEVIN_SUB_DEPTH", "CODEX_LOOP_ID"):
        val = str(e.get(key) or "").strip()
        if val and val != "0":
            return True, f"child_worker:{key}"
    return False, ""


def _current_head(root: Path) -> str:
    head_file = root / ".git" / "HEAD"
    try:
        raw = head_file.read_text(encoding="utf-8", errors="replace").strip()
        if raw.startswith("ref: "):
            ref_path = root / ".git" / raw[5:].strip()
            if ref_path.is_file():
                return ref_path.read_text(encoding="utf-8", errors="replace").strip()[:40]
        elif re.fullmatch(r"[0-9a-f]{40}", raw):
            return raw
    except OSError:
        pass
    return ""


def _file_sha256(path: Path) -> str | None:
    try:
        if not path.is_file() or path.is_symlink():
            return None
        with path.open("rb") as fh:
            return hashlib.file_digest(fh, "sha256").hexdigest()
    except OSError:
        return None


def _safe_repo_rel_path(root: Path, rel: str) -> tuple[str, Path] | None:
    norm = rel.replace("\\", "/").strip("/")
    parts = norm.split("/")
    if not norm or any(p in ("", ".", "..", ".git", ".secrets") or p.lower().startswith(".env") for p in parts):
        return None
    try:
        root_res = root.resolve()
        cur = root_res
        for part in parts:
            cur = cur / part
            if cur.exists() and cur.is_symlink():
                return None
        cand = cur.resolve()
        cand.relative_to(root_res)
    except (OSError, ValueError):
        return None
    return norm, cand


def _lookup_verified_receipt(root: Path, rel_paths: list[str]) -> dict[str, Any] | None:
    """Reuse verified postimage-bound receipts ONLY when ALL distinct repo-jailed paths match SHA-256."""
    if not rel_paths:
        return None
    validated: list[tuple[str, Path]] = []
    for p in rel_paths:
        checked = _safe_repo_rel_path(root, p)
        if checked is None:
            return None
        validated.append(checked)
    coord_state = root / "var" / "central-coord" / "state.json"
    try:
        doc = json.loads(coord_state.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    vqueue = doc.get("verifyQueue") if isinstance(doc, dict) else None
    if not isinstance(vqueue, list):
        return None
    required_exact = [n for n, _ in validated]
    required_low = {n.lower() for n in required_exact}
    for item in reversed(vqueue):
        if not isinstance(item, dict) or item.get("state") not in {"verified", "done", "PASS"}:
            continue
        item_paths_exact = {str(p).replace("\\", "/").strip("/") for p in (item.get("paths") or [])}
        item_paths_low = {p.lower() for p in item_paths_exact}
        if not required_low.issubset(item_paths_low):
            continue
        postimages = item.get("postimages") if isinstance(item.get("postimages"), dict) else {}
        if not postimages:
            continue
        exact_post = {str(k).replace("\\", "/").strip("/"): v for k, v in postimages.items()}
        lower_post = {k.lower(): v for k, v in exact_post.items()}
        all_match = True
        for norm_p, cand_path in validated:
            expected = exact_post.get(norm_p) if norm_p in exact_post else lower_post.get(norm_p.lower())
            actual = _file_sha256(cand_path)
            if not isinstance(expected, str) or not expected or expected != actual:
                all_match = False
                break
        if not all_match:
            continue
        return {
            "reusable": True,
            "ticketId": item.get("id"),
            "cycleId": item.get("cycleId"),
            "matchedPaths": required_exact,
            "note": str(item.get("note") or "")[:140],
        }
    return None


def _load_uaw_skill_boost(root: Path) -> dict[str, dict[str, Any]]:
    """Read warm uaw_skill_cache.json (<2ms, zero rollout rescan) for EWMA/circuit-breaker boosts."""
    cache_path = root / "data" / "agent-handoff" / "uaw_skill_cache.json"
    try:
        if not cache_path.is_file():
            return {}
        doc = json.loads(cache_path.read_text(encoding="utf-8-sig"))
        skills = doc.get("skills") if isinstance(doc, dict) else None
        if isinstance(skills, dict):
            return {str(k): v for k, v in skills.items() if isinstance(v, dict)}
        if isinstance(skills, list):
            return {str(row.get("skill") or row.get("name")): row for row in skills if isinstance(row, dict)}
    except (OSError, ValueError):
        pass
    return {}


def _query_tool_learning_rag_fast(root: Path, query_text: str) -> dict[str, Any] | None:
    """Fast stdlib BM25 lookup over docs/tool-learning-rag/lessons.json (0 API calls, <10ms)."""
    lessons_path = root / "docs" / "tool-learning-rag" / "lessons.json"
    try:
        if not lessons_path.is_file() or lessons_path.stat().st_size > 2 * 1024 * 1024:
            return None
        raw = json.loads(lessons_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    rows = raw.get("lessons") if isinstance(raw, dict) else (raw if isinstance(raw, list) else None)
    if not isinstance(rows, list) or not rows:
        return None
    tokens = {tok for tok in re.findall(r"[a-z0-9가-힣_-]{2,}", query_text.lower()) if len(tok) >= 2}
    if not tokens:
        return None
    best_score = 0.0
    best_row: dict[str, Any] | None = None
    n_docs = len(rows)
    for row in rows[:400]:
        if not isinstance(row, dict):
            continue
        hay = " ".join(str(row.get(k) or "") for k in ("situation", "tool", "command", "lesson", "taskType", "summary")).lower()
        hits = sum(1 for t in tokens if t in hay)
        if hits <= 0:
            continue
        conf = float(row.get("confidence") or 0.5)
        score = hits * (1.0 + 0.3 * min(conf, 2.0)) / math.log2(n_docs + 2.0)
        if score > best_score:
            best_score = score
            best_row = row
    if best_row is None or best_score < 0.25:
        return None
    return {
        "tool": str(best_row.get("tool") or best_row.get("taskType") or "")[:60],
        "command": str(best_row.get("command") or "")[:120],
        "score": round(best_score, 3),
    }


def map_focused_verification(root: Path, paths: list[str]) -> list[str]:
    """Map changed repository paths to narrowest verification commands (never blanket :test)."""
    cmds: list[str] = []
    for raw in paths[:6]:
        norm = raw.replace("\\", "/").strip("/")
        stem = Path(norm).stem
        if norm.startswith("main/java/") and norm.endswith(".java"):
            cmds.append(f".\\gradlew.bat test --tests \"*{stem}*Test\" --console=plain")
        elif norm.startswith("src/test/java/") and norm.endswith(".java"):
            cmds.append(f".\\gradlew.bat test --tests \"*{stem}\" --console=plain")
        elif norm.startswith("scripts/") and norm.endswith(".py"):
            if stem.startswith("test_"):
                cmds.append(f"python -B -m unittest scripts/{stem}.py")
            else:
                cand = root / "scripts" / f"test_{stem}.py"
                if cand.is_file():
                    cmds.append(f"python -B -m unittest scripts/test_{stem}.py")
                else:
                    cmds.append(f"python -B -m py_compile {norm}")
        elif norm.startswith("main/resources/static/meta/"):
            cmds.append("node tools\\lens_visual_check\\lens_visual_check.cjs")
        elif norm.startswith("main/resources/static/js/") and norm.endswith(".js"):
            cmds.append(f"node --check {norm}")
    deduped: list[str] = []
    for c in cmds:
        if c not in deduped:
            deduped.append(c)
    return deduped[:3]


def _select_agent_lane(text: str, paths: list[str], *, model_profile: str | None = None) -> dict[str, str]:
    """Classify optimal execution lane across Antigravity Direct, Codex Sub-Dealer, SOL 6.2, and Devin Free."""
    try:
        import subagent_router as sr
        complex_hit = bool(sr._SOL_COMPLEX_RE.search(text))
        protected_hit = any(sr._PROTECTED_EDIT_RE.search(p) for p in paths)
    except Exception:
        complex_hit = bool(re.search(r"아키텍처|근본\s*원인|반례|독립\s*검증|architect|root[ _-]cause", text, re.I))
        protected_hit = False

    multi_wave = bool(re.search(
        r"(?:데빈|devin)\s*(?:x\s*)?(?:1\d|20|[5-9])\s*(?:개|workers?|\b)|멀티\s*웨이브|multi[\s-]*wave|전체\s*생태계|대규모\s*병렬",
        text, re.I,
    ))
    prof = str(model_profile or "").strip().upper()
    if prof == "HYDROGEN_ORCHESTRATOR":
        if multi_wave:
            return {
                "owner": "hydrogen-orchestrator",
                "lane": "hydrogen-orch(summary) + sol62x5 + devin<=20",
                "reason": "hydrogen_orchestrator_multi_wave_delegation",
            }
        if complex_hit or protected_hit:
            return {
                "owner": "hydrogen-orchestrator -> sol-6.2",
                "lane": "sol62(analysis/design/verify) + devin(exec)",
                "reason": "hydrogen_delegate_hard_analysis_to_sol62",
            }
        return {
            "owner": "hydrogen-orchestrator -> devin",
            "lane": "devin(explore/impl/test) + compact-packet",
            "reason": "hydrogen_minimize_direct_compute_delegate_devin",
        }
    if multi_wave:
        return {
            "owner": "agy-main-orchestrator",
            "lane": "agy + sol62x5 + devin<=20",
            "reason": "multi_wave_parallel_campaign",
        }
    if complex_hit or protected_hit:
        return {
            "owner": "sol-6.2 + codex-subdealer",
            "lane": "gpt-6.2-sol(design/verify) + codex-subdealer(surgical-patch)",
            "reason": "high_complexity_or_protected_surface",
        }
    if len(paths) >= 3:
        return {
            "owner": "devin-free-fleet",
            "lane": "swe-2-1-max(file-disjoint) + sol-6.2(verify)",
            "reason": "multi_file_disjoint_parallel",
        }
    if len(paths) in (1, 2) and any(p.startswith("main/java/") for p in paths):
        return {
            "owner": "codex-subdealer",
            "lane": "codex-desktop-surgical(<1.6KB brief)",
            "reason": "localized_product_java_patch",
        }
    if prof == "CARBON_ACTIVE_DEV":
        return {
            "owner": "carbon-active-dev",
            "lane": "carbon(direct-analysis-dev) + parallel-sol-devin",
            "reason": "carbon_active_direct_dev",
        }
    return {
        "owner": "direct-local",
        "lane": "current-session-direct",
        "reason": "narrow_low_overhead_direct",
    }


def _check_lease_precondition(root: Path, paths: list[str]) -> dict[str, Any]:
    if not paths:
        return {"allowed": True, "conflicts": []}
    conflicts: list[str] = []
    seen_conflicts: set[str] = set()
    cand_low = {c.replace("\\", "/").lower(): c for c in paths}
    snap = root / "var" / "agent-leases" / "status-snapshot.json"
    try:
        if snap.is_file():
            doc = json.loads(snap.read_text(encoding="utf-8-sig"))
            for lease in (doc.get("leases") or []):
                if not isinstance(lease, dict) or lease.get("lifecycle") != "live":
                    continue
                leased = {str(p).replace("\\", "/").lower() for p in (lease.get("targetPaths") or [])}
                for clow, orig in cand_low.items():
                    if clow in leased:
                        msg = f"{orig} (leased:{lease.get('topic')})"
                        if msg not in seen_conflicts:
                            seen_conflicts.add(msg)
                            conflicts.append(msg)
    except (OSError, ValueError):
        pass
    locks_dir = root / "__patch_drop__" / "source-edit-locks"
    if locks_dir.is_dir():
        now_utc = datetime.now(timezone.utc)
        for lock_sub in sorted(locks_dir.glob("*.lock"))[:32]:
            lf = lock_sub / "lease.json"
            if not lf.is_file():
                continue
            try:
                lease = json.loads(lf.read_text(encoding="utf-8-sig"))
                exp = str(lease.get("expiresAtUtc") or "").strip()
                if exp:
                    dt_exp = datetime.fromisoformat(exp.replace("Z", "+00:00"))
                    if dt_exp.tzinfo is None:
                        dt_exp = dt_exp.replace(tzinfo=timezone.utc)
                    if dt_exp <= now_utc:
                        continue
                leased = {str(p).replace("\\", "/").lower() for p in (lease.get("targetPaths") or [])}
                topic = str(lease.get("topic") or lease.get("taskId") or lock_sub.stem)
                for clow, orig in cand_low.items():
                    if clow in leased:
                        msg = f"{orig} (leased:{topic})"
                        if msg not in seen_conflicts:
                            seen_conflicts.add(msg)
                            conflicts.append(msg)
            except (OSError, ValueError, TypeError):
                continue
    return {"allowed": len(conflicts) == 0, "conflicts": conflicts}


def evaluate_trigger(
    text: str,
    *,
    root: Path = REPO_ROOT,
    client: str = "agy",
    check_env: bool = False,
    env: dict[str, str] | None = None,
    model_profile: str | None = None,
) -> dict[str, Any]:
    """Execute the 7-step decision pipeline and return a structured redacted trigger plan."""
    t0 = time.perf_counter()
    raw_text = str(text or "")
    is_child, child_reason = _is_child_worker(env)
    if is_child:
        return {"schema": SCHEMA, "triggered": False, "reason": child_reason, "hookHint": ""}
    if OPT_OUT_RE.search(raw_text):
        return {"schema": SCHEMA, "triggered": False, "reason": "explicit_opt_out", "hookHint": ""}

    # Step 1 & 2: Credential / secret guard + HTTP 401/403/429 zero-retry fence (combined if both present; never suppressed by dedupe)
    try:
        from demo1_vibe_skill_router import credential_intake_context
        cred_ctx = credential_intake_context(raw_text)
    except Exception:
        cred_ctx = ""
    has_secret = bool(cred_ctx or SECRET_RE.search(raw_text))
    denial = HTTP_DENIAL_RE.search(raw_text)
    if has_secret and denial:
        code = denial.group(1) or denial.group(2) or "4xx"
        msg = (
            f"PRIVATE_INPUT + AUTO_GUARD(HTTP_{code}): Keep credentials out of logs/commands/delegation AND "
            "STOP_NO_RETRY (never replay 401/403/429 or switch accounts)."
        )
        return {
            "schema": SCHEMA,
            "triggered": True,
            "criticalGuard": True,
            "scenario": "credential_and_denial_fence",
            "httpCode": code,
            "hookHint": msg[:MAX_HOOK_BYTES],
            "elapsedMs": round((time.perf_counter() - t0) * 1000.0, 2),
        }
    if has_secret:
        # Fixed safe message when raw secret detected; credential_intake_context returns allowlisted env NAME only
        if SECRET_RE.search(raw_text):
            msg = "PRIVATE_INPUT: Keep credentials out of logs/commands/delegation; use local masked input."
        else:
            msg = cred_ctx or "PRIVATE_INPUT: Keep credentials out of logs/commands/delegation; use local masked input."
        return {
            "schema": SCHEMA,
            "triggered": True,
            "criticalGuard": True,
            "scenario": "credential_guard",
            "reason": "private_or_credential_input",
            "hookHint": msg[:MAX_HOOK_BYTES],
            "elapsedMs": round((time.perf_counter() - t0) * 1000.0, 2),
        }
    if denial:
        code = denial.group(1) or denial.group(2) or "4xx"
        hint = (
            f"AUTO_GUARD(HTTP_{code}): STOP_NO_RETRY — never replay 401/403/429 or switch accounts; "
            "preserve receipt and route non-blocked scope via subagent_router.py."
        )
        return {
            "schema": SCHEMA,
            "triggered": True,
            "criticalGuard": True,
            "scenario": "provider_denial_fence",
            "httpCode": code,
            "hookHint": hint[:MAX_HOOK_BYTES],
            "elapsedMs": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    clean = _strip_noise(raw_text)
    if not clean:
        return {"schema": SCHEMA, "triggered": False, "reason": "empty_input", "hookHint": ""}

    paths = [
        checked[0]
        for m in REPO_PATH_RE.finditer(clean)
        if (checked := _safe_repo_rel_path(root, m.group(1))) is not None
    ]
    paths = list(dict.fromkeys(paths))
    ports = list(dict.fromkeys(m.group(1) for m in PORT_NUM_RE.finditer(clean)))

    scenarios: list[str] = []
    commands: list[str] = []
    primary_skill = ""
    intent_id = "general"
    routed = {}

    # Deterministic skill router (supports test stubs exposing resolve_ask and live vsr.resolve)
    try:
        import demo1_vibe_skill_router as vsr
        index_path = root / vsr.DEFAULT_INDEX
        if hasattr(vsr, "resolve_ask"):
            if index_path.is_file():
                routed = vsr.resolve_ask(clean, root=root, index_path=index_path)
                intent_id = str(routed.get("intent") or "fallback")
                primary_skill = str(routed.get("primary") or "")
        elif index_path.is_file() and hasattr(vsr, "load_index") and hasattr(vsr, "resolve"):
            idx = vsr.load_index(root, vsr.DEFAULT_INDEX)
            routed = vsr.resolve(idx, clean, root=str(root), include_section=True)
            intent_id = str(routed.get("intent") or "fallback")
            rec_list = routed.get("recommended") if isinstance(routed.get("recommended"), list) else []
            primary_skill = str(routed.get("primary") or (rec_list[0] if rec_list else "") or "")
    except Exception:
        primary_skill = ""

    # UAW EWMA circuit-breaker check on selected skill
    uaw_boosts = _load_uaw_skill_boost(root)
    skill_health = "ok"
    if primary_skill and primary_skill in uaw_boosts:
        meta = uaw_boosts[primary_skill]
        if meta.get("circuitOpen") is True or meta.get("status") == "circuit_open":
            skill_health = "circuit_open_demoted"

    # Dormant gem: 0-API local BM25 tool lesson lookup
    bm25_hit = _query_tool_learning_rag_fast(root, clean)

    if BUILD_FAIL_RE.search(clean):
        scenarios.append("build_error_triage")
        commands.append("python -B tools/build_error_miner.py <gradle.log>")

    matched_conflict_port = _has_port_conflict(text)
    if matched_conflict_port is not None:
        scenarios.append("port_conflict")
        p_arg = matched_conflict_port if matched_conflict_port != "default" else (ports[0] if ports else "18180")
        commands.append(f"python -B scripts/codex_triage_cli.py ports who-owns {p_arg}")
        if client == "agy":
            commands.append(f"agy_turn_cockpit(focus='eye:server-guard:{p_arg}', check_live=True)")

    if SERVER_FAULT_RE.search(clean):
        scenarios.append("server_fault_recovery")
        commands.append("python -B scripts/pc_power_boot_doctor.py --quick-json")
        commands.append("python -B scripts/codex_triage_cli.py spring diagnose")

    if RAG_ERROR_RE.search(clean):
        scenarios.append("rag_graphrag_trace")
        primary_skill = primary_skill or "rag-evidence-tracer"
        commands.append("python -B scripts/chat_trace_ndjson_analyzer.py --help")

    lane = _select_agent_lane(clean, paths, model_profile=model_profile)
    agent_fail_text = _HYPOTHETICAL_AGENT_CLAUSE_RE.sub(" ", clean)
    if AGENT_FAIL_RE.search(agent_fail_text):
        scenarios.append("agent_failure_rebalance")
        commands.append("python -B scripts/subagent_router.py health")
        if client == "agy":
            commands.append("agy_fleet_rebalance(manifest_path=..., apply=False)")

    if REWARD_BUDGET_PIVOT_RE.search(clean):
        scenarios.append("reward_time_budget_pivot")
        commands.append("python -B scripts/deadline_scope_guard.py --json")
        if primary_skill in ("", "demo1-vibe-max-agency", "demo1-cross-subsystem-guard"):
            primary_skill = "demo1-reward-time-budget-pivot"

    if GIT_AUTOCOMMIT_RE.search(clean):
        scenarios.append("conditional_auto_commit")
        commands.append("python -B scripts/git_cycle_health.py --json")
        if primary_skill in ("", "demo1-vibe-max-agency", "demo1-cross-subsystem-guard", "demo1-devin-directive-loop"):
            primary_skill = "demo1-conditional-auto-commit"

    if CONTINUITY_RE.search(clean):
        scenarios.append("session_continuity_handoff")
        commands.append("python -B scripts/orch/intent/intent.py board")
        if (
            lane["owner"] != "agy-main-orchestrator"
            and not any(p.startswith("main/java/") for p in paths)
            and primary_skill in ("", "demo1-vibe-max-agency", "demo1-cross-subsystem-guard")
        ):
            primary_skill = "demo1-swe21-sol-orchestrator" if client == "agy" else "demo1-codex-context-compaction"

    if SOURCE_EDIT_RE.search(clean) or paths:
        scenarios.append("source_edit_and_verify")
        if len(paths) >= 2:
            commands.append("python -B scripts/codex_batch_exec.py --hashes " + " ".join(paths[:4]))
        elif client == "codex":
            commands.append("python -B scripts/codex_triage_cli.py search --pattern <re> --path main/java")

    # Optional fast socket check when explicitly requested
    env_down: list[str] = []
    if check_env:
        try:
            import env_session_ensure
            snap = env_session_ensure.ensure_environment(root=root, ensure=False, refresh_meta=False, timeout_sec=0.15)
            env_down = [str(x) for x in (snap.get("downServices") or [])[:3]]
            if env_down and "server_fault_recovery" not in scenarios:
                scenarios.append("degraded_env_detected")
        except Exception:
            pass

    # Step 4: Preconditions (lease conflict & verified receipt cache reuse)
    lease_check = _check_lease_precondition(root, paths)
    verified_reuse = _lookup_verified_receipt(root, paths)
    if verified_reuse:
        scenarios.append("verified_receipt_reuse")

    # Step 6: Focused verification commands
    verify_cmds = map_focused_verification(root, paths)

    # Step 3/7: Agent mix, conditional review/Self-Ask/guard gates & compact hook hint synthesis
    risk_scrubbed = NEGATED_RISK_PHRASE_RE.sub(" ", clean)
    high_conflict_or_risk = bool(
        HIGH_CONFLICT_RISK_RE.search(risk_scrubbed)
        or len(paths) >= 3
        or any(p.startswith("main/java/") for p in paths)
    )
    conditional_gates = {
        "selfAskMode": "BYPASS_REUSE_VERIFIED" if verified_reuse else ("CONDITIONAL_TRIAD" if high_conflict_or_risk else "SKIP_CLEAR_DIRECT"),
        "codeReviewMode": (
            "SKIP_NO_SOURCE_EDIT"
            if not (SOURCE_EDIT_RE.search(clean) or paths)
            else ("INDEPENDENT_SOL_VERIFIER" if high_conflict_or_risk else "FOCUSED_SELF_VERIFY")
        ),
        "overdriveClampMode": "CONDITIONAL_ON_SPARSE_OR_SKEW" if high_conflict_or_risk else "BYPASS_NORMAL_POOL",
    }
    if lane["owner"] in ("agy-main-orchestrator", "hydrogen-orchestrator"):
        if "multi_wave_campaign" not in scenarios:
            scenarios.insert(0, "multi_wave_campaign")
        if primary_skill in (
            "", "demo1-vibe-max-agency", "demo1-evidence-debugging",
            "demo1-codex-context-compaction", "demo1-cross-subsystem-guard",
        ):
            primary_skill = "demo1-agy-fleet-commander" if client == "agy" else "demo1-swe21-sol-orchestrator"
        if not any(s in scenarios for s in ("build_error_triage", "port_conflict", "server_fault_recovery", "agent_failure_rebalance")):
            mv_cmd = (
                "agy_turn_cockpit(focus='vision:mutual')"
                if client == "agy"
                else "python -B scripts/codex_turn_start_cli.py --mutual-vision --for-codemode"
            )
            if mv_cmd not in commands:
                commands.insert(0, mv_cmd)
    if not scenarios and intent_id in ("fallback", "general", "") and not bm25_hit:
        return {
            "schema": SCHEMA,
            "triggered": False,
            "reason": "no_high_signal_match",
            "intent": intent_id,
            "hookHint": "",
            "elapsedMs": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    parts: list[str] = []
    tag = ",".join(scenarios[:2]) if scenarios else intent_id
    parts.append(f"AUTO_TRIGGER[{tag}]")
    if primary_skill and primary_skill != "demo1-vibe-max-agency":
        parts.append(f"skill={primary_skill}" + ("(warn:cb)" if skill_health != "ok" else ""))
        if primary_skill == routed.get("primary") and routed.get("skillSection"):
            parts.append(f"section={routed['skillSection']}")
    parts.append(f"lane={lane['owner']}")
    if not lease_check["allowed"]:
        parts.append(f"LEASE_CONFLICT={lease_check['conflicts'][0]}")
    elif verified_reuse:
        parts.append(f"REUSE_VERIFIED={verified_reuse['ticketId']}")
    if commands:
        parts.append(f"cmd=`{commands[0]}`")
    elif bm25_hit and bm25_hit.get("command"):
        parts.append(f"ragCmd=`{bm25_hit['command']}`")
    if verify_cmds:
        parts.append(f"verify=`{verify_cmds[0]}`")
    if client == "codex" and not commands:
        parts.append("prefer `agy_fleet`/`devin_sub` MCP or `codex_triage_cli.py` over raw rg/ps")

    rationale = None
    knowledge_hit = None
    rat_paths = list(dict.fromkeys([*paths, *(m.group(1) for m in RATIONALE_PATH_RE.finditer(clean))]))[:8]
    if lease_check["allowed"] and not verified_reuse:
        try:
            try:
                from orch.know import match_rationale
            except ImportError:
                from scripts.orch.know import match_rationale
            routed_topic = intent_id if intent_id not in ("fallback", "general", "") else ""
            rationale = match_rationale(root, topic=routed_topic, paths=rat_paths)
        except Exception:
            rationale = None
        if rationale is None and (rat_paths or high_conflict_or_risk):
            try:
                import dev_knowledge_catalog as dkc
                ask_q = " ".join([*(Path(p).stem for p in rat_paths[:3]), clean[:120]]).strip()
                # A single clipped, ineligible hit used to hide valid path matches.
                # Only one accepted summary is ever admitted to the hook.
                kres = dkc.query_catalog(root, ask=ask_q, targets=rat_paths or None,
                                         max_bytes=5200 if rat_paths else 900, limit=6 if rat_paths else 3)
                k_items = kres.get("entries") or kres.get("matches") or []
                if rat_paths and not k_items:
                    kres = dkc.query_catalog(root, ask=ask_q, max_bytes=900, limit=3)
                    k_items = kres.get("entries") or kres.get("matches") or []
                for item in sorted((i for i in k_items if isinstance(i, dict)),
                                   key=lambda i: i.get("sourceFreshness") == "drifted"):
                    vclass = str(item.get("validityClass") or "")
                    if vclass not in {"FAILURE_LESSON_PRESERVE", "IMMEDIATE_REUSE", "ADAPT_FOR_CURRENT"}:
                        continue
                    score = int(item.get("score") or 0)
                    if score < 20:
                        continue
                    fresh = str(item.get("sourceFreshness") or "")
                    if fresh in {"current", "doc-only"} and (vclass != "ADAPT_FOR_CURRENT" or score >= 40):
                        knowledge_hit = {
                            "id": str(item.get("id") or "")[:28],
                            "summary": str(item.get("title") or item.get("summary") or "")[:80],
                            "source": "dev-knowledge",
                            "freshness": fresh,
                        }
                        break
                    if fresh == "drifted" and vclass != "ADAPT_FOR_CURRENT":
                        knowledge_hit = {
                            "id": str(item.get("id") or "")[:28] + "(reverify)",
                            "summary": str(item.get("title") or item.get("summary") or "")[:72],
                            "source": "dev-knowledge",
                            "freshness": "drifted",
                        }
                        break
            except Exception:
                knowledge_hit = None
            if knowledge_hit is None and rat_paths:
                try:
                    try:
                        from orch.trace_reuse_index import lookup_counterexample_guards
                    except ImportError:
                        from scripts.orch.trace_reuse_index import lookup_counterexample_guards
                    guards = lookup_counterexample_guards(rat_paths)
                    if guards:
                        g0 = guards[0]
                        knowledge_hit = {
                            "id": str(g0.get("id") or "")[:28],
                            "summary": str(g0.get("guard") or "")[:80],
                            "source": "counterexample-guard",
                        }
                except Exception:
                    knowledge_hit = None
    if rationale is not None:
        parts.append(f"why={rationale['id']} {rationale['summary']}")
    elif knowledge_hit is not None:
        parts.append(f"know={knowledge_hit['id']} {knowledge_hit['summary']}")

    # Assemble complete ` | `-delimited fields within MAX_HOOK_BYTES so backticks/UTF-8 never break mid-token
    kept_parts: list[str] = []
    for part in parts:
        cand = " | ".join([*kept_parts, part])
        if len(cand.encode("utf-8")) <= MAX_HOOK_BYTES:
            kept_parts.append(part)
        elif not kept_parts:
            clipped = part.encode("utf-8")[: MAX_HOOK_BYTES - 4].decode("utf-8", errors="ignore")
            if clipped.count("`") % 2 == 1:
                clipped += "`"
            kept_parts.append(clipped + "...")
            break
    hint = " | ".join(kept_parts)

    return {
        "schema": SCHEMA,
        "triggered": True,
        "headCommit": _current_head(root)[:12],
        "client": client,
        "intent": intent_id,
        "primarySkill": primary_skill,
        "skillHealth": skill_health,
        "scenarios": scenarios,
        "targetPaths": paths,
        "leasePrecondition": lease_check,
        "verifiedReceiptReuse": verified_reuse,
        "bm25ToolLesson": bm25_hit,
        "decisionRationale": rationale,
        "knowledgeHit": knowledge_hit,
        "agentAllocation": lane,
        "conditionalGates": conditional_gates,
        "recommendedCommands": commands,
        "focusedVerification": verify_cmds,
        "envDown": env_down,
        "hookHint": hint,
        "elapsedMs": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def _os_uptime_seconds() -> float:
    """System-wide 64-bit monotonic OS uptime in seconds (c_uint64 restype prevents 24.85-day 32-bit overflow)."""
    if os.name == "nt":
        import ctypes
        fn = ctypes.windll.kernel32.GetTickCount64
        fn.argtypes = ()
        fn.restype = ctypes.c_uint64
        return float(fn()) / 1000.0
    return time.clock_gettime(getattr(time, "CLOCK_MONOTONIC", 1))


def dedupe_hook_fire(
    root: Path,
    namespace: str,
    session_id: str,
    turn_key: str,
    ttl_sec: float = DEDUPE_TTL_SEC,
    now_fn=None,
) -> bool:
    """Serialized OS-locked cross-process monotonic-TTL dedupe (fail-closed True on lock contention/IO error)."""
    if not session_id or not turn_key:
        return True
    is_child, _ = _is_child_worker()
    if is_child:
        return True
    window = max(0.5, float(ttl_sec))
    digest = hashlib.sha256(f"{namespace}:{session_id}:{turn_key}".encode("utf-8", "ignore")).hexdigest()[:28]
    dedupe_dir = root / "var" / "agy-hook-dedupe"
    lock_file = dedupe_dir / ".dedupe.lock"
    stamp = dedupe_dir / f"{namespace}-{digest}.ts"
    try:
        dedupe_dir.mkdir(parents=True, exist_ok=True)
        with lock_file.open("a+b") as lf:
            if lf.tell() == 0:
                lf.write(b"0")
                lf.flush()
            deadline = time.monotonic() + 2.0
            while True:
                try:
                    lf.seek(0)
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(lf.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(lf.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        return True
                    time.sleep(0.005)
            try:
                now = float(now_fn() if now_fn is not None else _os_uptime_seconds())
                if not math.isfinite(now):
                    return True
                if stamp.is_file():
                    try:
                        prev = float(stamp.read_text(encoding="ascii").strip())
                    except (OSError, ValueError):
                        return True
                    if not math.isfinite(prev):
                        return True
                    if 0.0 <= (now - prev) < window:
                        return True
                stamp.write_text(f"{now:.6f}\n", encoding="ascii")
                return False
            finally:
                lf.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(lf.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
    except OSError:
        return True


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    ap = argparse.ArgumentParser(description="Unified 7-step Auto-Trigger & Synergy Engine")
    ap.add_argument("--root", type=Path, default=REPO_ROOT)
    ap.add_argument("--client", choices=("agy", "codex"), default="agy")
    ap.add_argument("--prompt", default="", help="Prompt or event text (reads UTF-8 stdin when --stdin)")
    ap.add_argument("--stdin", action="store_true", help="Read raw prompt or hook JSON from stdin")
    ap.add_argument("--hook", choices=("none", "codex-prompt", "agy-pre"), default="none")
    ap.add_argument("--check-env", action="store_true")
    ap.add_argument("--compact-hint", action="store_true", help="Print only hookHint string")
    args = ap.parse_args(argv)

    root = args.root.resolve()
    raw = args.prompt
    session_id = ""
    turn_key = ""
    if args.stdin or args.hook != "none":
        data = sys.stdin.buffer.read(512 * 1024) if not sys.stdin.isatty() else b""
        text_in = data.decode("utf-8", errors="replace").lstrip("\ufeff")
        if text_in.strip().startswith("{"):
            try:
                ev = json.loads(text_in)
                if isinstance(ev, dict):
                    for k in ("prompt", "user_prompt", "lastUserInput", "text", "message"):
                        if isinstance(ev.get(k), str) and ev[k].strip():
                            raw = ev[k]
                            break
                    for sk in ("status", "httpStatus", "statusCode", "error"):
                        sv = ev.get(sk)
                        if sv is not None and str(sv).strip():
                            raw = f"{raw}\n{sk}:{sv}" if raw else f"{sk}:{sv}"
                    if not raw:
                        raw = text_in
                    session_id = str(ev.get("session_id") or ev.get("conversationId") or "")
                    turn_key = str(ev.get("turn_id") or ev.get("invocationNum") or "")
            except ValueError:
                raw = text_in
        elif text_in.strip():
            raw = text_in

    client = "codex" if args.hook == "codex-prompt" else ("agy" if args.hook == "agy-pre" else args.client)
    res = evaluate_trigger(raw, root=root, client=client, check_env=args.check_env)
    hint = str(res.get("hookHint") or "")
    critical = bool(res.get("criticalGuard"))

    if args.hook == "codex-prompt":
        if not hint:
            return 0
        key = turn_key or hashlib.sha256(raw.encode("utf-8", "ignore")).hexdigest()[:16]
        if not critical and (not session_id or dedupe_hook_fire(root, "codex-autotrigger", session_id, key)):
            return 0
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": hint}}, ensure_ascii=False))
        return 0
    if args.hook == "agy-pre":
        if not hint:
            print("{}")
            return 0
        key = f"{turn_key}:{hashlib.sha256(raw.encode('utf-8', 'ignore')).hexdigest()[:16]}"
        if not critical and (not session_id or dedupe_hook_fire(root, "agy-autotrigger", session_id, key)):
            print("{}")
            return 0
        print(json.dumps({"injectSteps": [{"ephemeralMessage": hint}]}, ensure_ascii=False))
        return 0
    if args.compact_hint:
        if hint:
            print(hint)
        return 0
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
