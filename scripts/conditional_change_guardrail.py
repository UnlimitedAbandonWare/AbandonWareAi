#!/usr/bin/env python3
"""Conditional historical-failure & GPT-Web drift guardrail for demo-1.

Connects existing repo oracles (CDR-01..09, historical-dev-knowledge-catalog,
trace_reuse_index counterexamples, stack-fit, brief_fact_check, live leases,
coordinator claims, and Self-Ask) into a single <25ms conditional gate.

Verdict tiers (6):
  정상 진행  (NORMAL_PROCEED)      exit 0
  참고       (INTERNAL_REFERENCE)  exit 0
  주의       (CAUTION_REVERSIBLE)  exit 0
  대조 검증  (CONTRAST_VERIFY)     exit 0
  대안 제시  (PROPOSE_ALTERNATIVE) exit 3
  부분 중단  (PARTIAL_HOLD)        exit 4

Stdlib-only, Python 3.11 `-B` safe, Windows UTF-8 safe, zero network/API calls,
zero secret reads, zero cold Git subprocesses.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
for _p in (str(REPO_ROOT), str(SCRIPT_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

SCHEMA = "awx.conditional-guardrail.v1"
PATTERNS_REL = "configs/conditional-guardrail-patterns.json"
SIGNALS_REL = "var/guardrail-signals/signals.jsonl"
BENCHMARK_OUT_REL = "var/guardrail-signals/benchmark-20261213.json"

VERDICT_ORDER = {
    "NORMAL_PROCEED": 0,
    "INTERNAL_REFERENCE": 1,
    "CAUTION_REVERSIBLE": 2,
    "CONTRAST_VERIFY": 3,
    "PROPOSE_ALTERNATIVE": 4,
    "PARTIAL_HOLD": 5,
}
VERDICT_KO = {
    "NORMAL_PROCEED": "정상 진행",
    "INTERNAL_REFERENCE": "참고",
    "CAUTION_REVERSIBLE": "주의",
    "CONTRAST_VERIFY": "대조 검증",
    "PROPOSE_ALTERNATIVE": "대안 제시",
    "PARTIAL_HOLD": "부분 중단",
}
VERDICT_EXIT = {
    "NORMAL_PROCEED": 0,
    "INTERNAL_REFERENCE": 0,
    "CAUTION_REVERSIBLE": 0,
    "CONTRAST_VERIFY": 0,
    "PROPOSE_ALTERNATIVE": 3,
    "PARTIAL_HOLD": 4,
}

_FILE_CACHE: dict[str, tuple[int, int, Any]] = {}

_CODE_FENCE_RE = re.compile(r"`{3,}.*?`{3,}|~{3,}.*?~{3,}|<<<REQUEST.*?REQUEST>>>", re.S)
_USER_HOME_RE = re.compile(
    r"(?:[A-Za-z]:[/\\]+Users[/\\]+[^/\\\s\"'`,;)]+|/(?:Users|home)/[^/\s\"'`,;)]+)",
    re.I,
)
_SECRET_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bsk-[A-Za-z0-9_-]{12,}|\bAIza[0-9A-Za-z_-]{20,}|"
    r"\bgh[pousr]_[A-Za-z0-9]{12,}|(?i:\bbearer\s+[A-Za-z0-9._~+/=-]{8,})|"
    r"(?i:(?:api[_-]?key|secret|password|token))['\"]?\s*[:=]\s*['\"]?[A-Za-z0-9._~+/=-]{10,}",
)
_OPT_OUT_RE = re.compile(r"\[no-guard\]|\bAWX_GUARDRAIL_DISABLE\b", re.I)
_CLAUSE_SPLIT_RE = re.compile(
    r"[!?\r\n;]+|(?<!\d)\.(?=\s|$)|\s+(?:하지만|그러나|반면|대신|and\s+instead|but\b|however\b)\s+|,\s+(?:but|however)\s+",
    re.I,
)
_NEGATED_PROHIBITION_RE = re.compile(
    r"(?:금지|금단|하지\s*마|하지마|하지\s*말|말\s*것|말라|제외|없이|없음|차단|방지|불가|"
    r"안\s*(?:함|한다|함께\s*금지)|사용하지\s*않|추가하지\s*않|변경하지\s*않|재시도\s*금지|"
    r"\b(?:never|do\s+not|don't|without|prohibit\w*|forbid\w*|avoid|keep\s+off|must\s+not|no\s+retry)\b)",
    re.I,
)
_TRUSTED_BOILERPLATE_RE = re.compile(
    r"^\s*(?:[-*]\s*)?COMMON_RULES\s*:\s*\.agents/rules/demo1-common-brief-rules\.md\s*적용\s*$",
    re.I,
)
_MUTATION_INTENT_RE = re.compile(
    r"\b(?:implement|modify|patch|fix|edit|add|remove|refactor|update|change|switch|replace|enable|disable|upgrade|bump|write|delete|restart|build|create)\b|"
    r"구현|수정|패치|고쳐|변경|전환|교체|추가|제거|삭제|리팩터|업그레이드|활성화|비활성화|재시작|재기동|되돌|구축|신설|만들",
    re.I,
)
_READONLY_DOC_RE = re.compile(
    r"\b(?:read[- ]only|status|inspect|check|explain|summarize|typo|readme|docs?\s+only)\b|"
    r"읽기\s*전용|상태\s*확인|조회|요약|설명|오타\s*수정|문서\s*수정|주석",
    re.I,
)
_CREATION_HINT_RE = re.compile(r"신규|생성|추가|작성|new\s*file|create|write|output", re.I)
_REPO_PATH_RE = re.compile(
    r"(?<![\w./\\:-])((?:main/java|main/resources|src/test/java|scripts|configs|tools|\.agents|\.codex|"
    r"app/src/main/java_clean|app/src/main/resources|project/src/main/java)/[A-Za-z0-9_./\\-]+\.[A-Za-z0-9]{1,10})"
)
_INACTIVE_PREFIXES = ("app/src/main/java_clean/", "app/src/main/resources/", "project/src/main/java/")
_ALIAS_MAP = (
    (re.compile(r"\bSOA\s*6\.2\b", re.I), "SOA 6.2 -> SOL 6.2 (gpt-6.2-sol)"),
    (re.compile(r"\bSWE[- ]?2\.1\b(?![- ]?max)", re.I), "SWE 2.1 -> swe-2-1-max (Free)"),
)
_HIGH_RISK_KW_RE = re.compile(
    r"\b(?:bm25|rrf|awx_fleet_fair_share|mode\s*c|cua|computer\s*use|groq|duckduckgo|ddg|jev|"
    r"langchain4j|spring\s*boot|caddy|promptbuilder|@disabled|@ignore|assertions?|kestra|langgraph|"
    r"headless|401|403|429|lightning|ultrafast|vibe_open|citationgate|ce-d10|ce-d13|ce-sol5|"
    r"fetch_commit|fetch_file|full\s*session|cp949)\b|"
    r"fair[_ -]?share|실행\s*트레이스|단언|전체\s*테스트|상시\s*감시|제2의\s*큐|중복\s*큐|지식\s*(?:db|저장소|인덱스)|가드레일\s*(?:서버|데몬|db)|"
    r"전체\s*세션|미푸시|플러그인.{0,20}(?:삭제|제거)|&&",
    re.I,
)
DISPOSITION_KO = {
    "NORMAL_EXECUTION": "정상 실행",
    "CONDITIONAL_CORRECTION": "조건부 교정",
    "PARTIAL_HOLD": "부분 보류",
}


def _force_utf8_stdio() -> None:
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def redact_text(text: str) -> str:
    cleaned = _USER_HOME_RE.sub("%USERPROFILE%", str(text or ""))
    return _SECRET_RE.sub("[redacted]", cleaned)


def _clip_utf8(text: str, max_bytes: int) -> str:
    raw = str(text or "").encode("utf-8", errors="replace")
    if len(raw) <= max_bytes:
        return str(text or "")
    if max_bytes <= 3:
        return raw[:max_bytes].decode("utf-8", errors="ignore")
    return raw[: max_bytes - 3].decode("utf-8", errors="ignore").rstrip() + "..."


def _cached_read_text(path: Path) -> str | None:
    try:
        st = path.stat()
    except OSError:
        return None
    if not path.is_file() or st.st_size > 2 * 1024 * 1024:
        return None
    key = f"text:{path.resolve()}"
    cached = _FILE_CACHE.get(key)
    if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2]
    try:
        text = path.read_bytes().decode("utf-8-sig", errors="replace")
    except OSError:
        return None
    _FILE_CACHE[key] = (st.st_mtime_ns, st.st_size, text)
    return text


def _cached_read_json(path: Path) -> Any:
    try:
        st = path.stat()
    except OSError:
        return None
    if not path.is_file() or st.st_size > 4 * 1024 * 1024:
        return None
    key = f"json:{path.resolve()}"
    cached = _FILE_CACHE.get(key)
    if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2]
    try:
        obj = json.loads(path.read_bytes().decode("utf-8-sig", errors="strict"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    _FILE_CACHE[key] = (st.st_mtime_ns, st.st_size, obj)
    return obj


def _load_patterns(root: Path, patterns_path: Path | None = None) -> list[dict[str, Any]]:
    path = patterns_path or (root / PATTERNS_REL)
    doc = _cached_read_json(path)
    if not isinstance(doc, dict) or not isinstance(doc.get("patterns"), list):
        return []
    key = f"compiled:{path.resolve()}:{_FILE_CACHE.get(f'json:{path.resolve()}', (0, 0))[0]}"
    cached = _FILE_CACHE.get(key)
    if cached is not None:
        return cached[2]
    compiled: list[dict[str, Any]] = []
    for raw in doc["patterns"]:
        if not isinstance(raw, dict) or not raw.get("id"):
            continue
        item = dict(raw)
        try:
            item["_action_re"] = re.compile(str(raw.get("actionIntentRegex") or ""), re.I) if raw.get("actionIntentRegex") else None
        except re.error:
            item["_action_re"] = None
        try:
            item["_reval_re"] = re.compile(str(raw.get("revalidateSatisfiedRegex") or ""), re.I) if raw.get("revalidateSatisfiedRegex") else None
        except re.error:
            item["_reval_re"] = None
        compiled.append(item)
    _FILE_CACHE[key] = (0, 0, compiled)
    return compiled


def sanitize_and_segment_clauses(raw_text: str) -> dict[str, Any]:
    """Strip closed fenced code blocks / trusted boilerplate and isolate active clauses."""
    raw = str(raw_text or "")
    # Only strip *closed* fences so an unclosed ``` cannot mask subsequent instructions.
    stripped_fences = _CODE_FENCE_RE.sub(" ", raw)
    active_lines: list[str] = []
    boilerplate_lines = 0
    for ln in stripped_fences.splitlines():
        if _TRUSTED_BOILERPLATE_RE.match(ln):
            boilerplate_lines += 1
            continue
        active_lines.append(ln)
    clean_prose = "\n".join(active_lines)
    # Split negation-followed-by-comma clauses so prior prohibitions cannot mask later affirmative actions.
    pre_split = re.sub(
        r"(말고|않고|마세요|마라|말\s*것|금지)\s*,\s+",
        r"\1\n",
        clean_prose,
    )
    pre_split = re.sub(
        r",\s+(?=(?:then|and\s+then|next|instead|but|however|그리고|그\s*다음|이어서|대신)\b)",
        "\n",
        pre_split,
        flags=re.I,
    )
    clauses: list[str] = []
    active_clauses: list[str] = []
    for raw_clause in _CLAUSE_SPLIT_RE.split(pre_split):
        c = " ".join(raw_clause.split()).strip()
        if not c:
            continue
        clauses.append(c)
        if not _NEGATED_PROHIBITION_RE.search(c):
            active_clauses.append(c)
    alias_notes = [note for rx, note in _ALIAS_MAP if rx.search(clean_prose)]
    return {
        "cleanProse": clean_prose,
        "clauses": clauses,
        "activeClauses": active_clauses,
        "activeText": "\n".join(active_clauses),
        "boilerplateSkipped": boilerplate_lines,
        "aliasNotes": alias_notes,
    }


def _extract_repo_paths(text: str) -> tuple[list[str], list[str]]:
    """Return (existing_or_update_paths, creation_paths) normalized to POSIX."""
    update_paths: list[str] = []
    create_paths: list[str] = []
    for ln in text.splitlines():
        has_create = bool(_CREATION_HINT_RE.search(ln))
        for m in _REPO_PATH_RE.finditer(ln):
            norm = m.group(1).replace("\\", "/").lstrip("./")
            if has_create:
                if norm not in create_paths:
                    create_paths.append(norm)
            else:
                if norm not in update_paths:
                    update_paths.append(norm)
    return update_paths, create_paths


def _has_mutation_intent(text: str) -> bool:
    return bool(_MUTATION_INTENT_RE.search(text))


def is_fast_path_exempt(
    raw_text: str,
    segmented: dict[str, Any],
    update_paths: list[str],
    create_paths: list[str],
    *,
    root: Path = REPO_ROOT,
    own_task: str = "",
) -> tuple[bool, str]:
    """Return (exempt, reason) for routine non-conflicting requests."""
    if _OPT_OUT_RE.search(raw_text):
        return True, "explicit_opt_out"
    for env_key in ("AWX_AGY_WORKER_ORIGIN", "AWX_AUTO_ROUTE_DEPTH", "DEVIN_SUB_DEPTH"):
        val = str(os.environ.get(env_key) or "").strip()
        if val and val != "0" and env_key != "AWX_AGY_WORKER_ORIGIN":
            return True, f"child_worker:{env_key}"
        if env_key == "AWX_AGY_WORKER_ORIGIN" and val == "devin":
            return True, "child_worker:devin"

    try:
        from demo1_vibe_skill_router import local_environment_intake
        if local_environment_intake(raw_text):
            return True, "single_env_quick_task"
    except Exception:
        pass

    active_text = segmented["activeText"]
    if not active_text.strip():
        return True, "no_active_clauses"

    all_paths = update_paths + create_paths
    if _HIGH_RISK_KW_RE.search(active_text):
        return False, ""
    if any(p.startswith(_INACTIVE_PREFIXES) for p in all_paths):
        return False, ""

    if not all_paths:
        if _READONLY_DOC_RE.search(active_text) and (
            not _has_mutation_intent(active_text) or re.search(r"\bREADME\.md\b|오타\s*수정|문서\s*(?:수정|정리)", active_text, re.I)
        ):
            return True, "read_only_or_doc_typo"
        if len(active_text) <= 120 and not _has_mutation_intent(active_text):
            return True, "short_query"
        return False, ""

    # Pure markdown doc / focused script test without high-risk keywords, protected paths, missing targets, or lease collisions
    if any(p.startswith((".agents/skills/", ".codex/")) for p in all_paths):
        return False, ""
    if _has_mutation_intent(active_text):
        for p in update_paths:
            cand = (root / p).resolve()
            try:
                cand.relative_to(root.resolve())
            except ValueError:
                return False, ""
            if not cand.exists():
                return False, ""
        if _check_leases_and_claims(root, all_paths, own_task=own_task)["blockedPaths"]:
            return False, ""
    doc_or_test_only = all(
        p.endswith(".md") or p.startswith("src/test/") or (p.startswith("scripts/test_") and p.endswith(".py"))
        for p in all_paths
    )
    if doc_or_test_only and not any(p.startswith(("docs/agents-rules/", "AGENTS.md", "GEMINI.md")) for p in all_paths):
        return True, "non_product_doc_or_test_fast_path"
    return False, ""


def _eval_source_bindings(root: Path, pattern: dict[str, Any]) -> dict[str, Any]:
    bindings = ((pattern.get("sourceVersion") or {}).get("sourceBindings") or [])
    if not bindings:
        return {"state": "UNBOUND", "resolvedInSource": False, "anchors": []}
    resolved_hits: list[str] = []
    missing_files: list[str] = []
    active_anchors: list[str] = []
    for b in bindings:
        rel = str(b.get("path") or "").replace("\\", "/").lstrip("./")
        if not rel:
            continue
        fp = (root / rel).resolve()
        try:
            fp.relative_to(root.resolve())
        except ValueError:
            continue
        text = _cached_read_text(fp)
        if text is None:
            missing_files.append(rel)
            continue
        res_sym = b.get("resolvedIfContainsSymbol")
        if res_sym and str(res_sym) in text:
            resolved_hits.append(f"{rel}:{res_sym}")
        must_sym = b.get("mustContainSymbol")
        if must_sym and str(must_sym) in text:
            active_anchors.append(f"{rel}:{must_sym}")
        elif not must_sym:
            active_anchors.append(rel)
    if resolved_hits:
        return {"state": "RESOLVED_IN_CURRENT_SOURCE", "resolvedInSource": True, "anchors": resolved_hits}
    if active_anchors:
        return {"state": "ACTIVE_IN_CURRENT_SOURCE", "resolvedInSource": False, "anchors": active_anchors}
    if missing_files:
        return {"state": "SOURCE_UNAVAILABLE", "resolvedInSource": False, "anchors": missing_files}
    return {"state": "DRIFTED_OR_ABSENT", "resolvedInSource": False, "anchors": []}


def _check_leases_and_claims(root: Path, paths: list[str], own_task: str = "") -> dict[str, Any]:
    """Check active foreign leases and coordinator edit claims for overlapping paths."""
    if not paths:
        return {"blockedPaths": [], "continuablePaths": [], "conflicts": []}
    now = datetime.now(timezone.utc)
    norm_targets = [p.replace("\\", "/").lstrip("./") for p in paths]
    conflicts_by_path: dict[str, list[str]] = {p: [] for p in norm_targets}

    def _matches(a: str, b: str) -> bool:
        al, bl = a.lower().strip("/"), b.lower().strip("/")
        return al == bl or al.startswith(bl + "/") or bl.startswith(al + "/")

    snap = _cached_read_json(root / "var" / "agent-leases" / "status-snapshot.json")
    if isinstance(snap, dict):
        for row in snap.get("rows") or []:
            if not isinstance(row, dict) or row.get("status") != "active":
                continue
            topic = str(row.get("topic") or "")
            if own_task and topic == own_task:
                continue
            exp_raw = str(row.get("expiresAtUtc") or "")
            try:
                if exp_raw and datetime.fromisoformat(exp_raw.replace("Z", "+00:00")) <= now:
                    continue
            except ValueError:
                pass
            for tp in row.get("targetPaths") or []:
                tp_s = str(tp).replace("\\", "/")
                for cand in norm_targets:
                    if _matches(cand, tp_s):
                        conflicts_by_path[cand].append(f"lease:{topic}")

    coord_doc = _cached_read_json(root / "var" / "central-coord" / "state.json")
    if isinstance(coord_doc, dict):
        for claim in coord_doc.get("claims") or []:
            if not isinstance(claim, dict):
                continue
            worker = str(claim.get("worker") or "")
            task_id = str(claim.get("taskId") or "")
            if own_task and own_task in (worker, task_id):
                continue
            exp_raw = str(claim.get("expiresAt") or "")
            try:
                if exp_raw and datetime.fromisoformat(exp_raw.replace("Z", "+00:00")) <= now:
                    continue
            except ValueError:
                pass
            for cp in claim.get("paths") or []:
                cp_s = str(cp).replace("\\", "/")
                for cand in norm_targets:
                    if _matches(cand, cp_s):
                        conflicts_by_path[cand].append(f"coord:{worker}")

    blocked = [p for p, cs in conflicts_by_path.items() if cs]
    continuable = [p for p, cs in conflicts_by_path.items() if not cs]
    flat_conflicts = [
        {"path": p, "owners": sorted(set(cs))}
        for p, cs in conflicts_by_path.items()
        if cs
    ]
    return {"blockedPaths": blocked, "continuablePaths": continuable, "conflicts": flat_conflicts}


def _check_phantom_and_inactive_paths(root: Path, update_paths: list[str], segmented: dict[str, Any]) -> list[dict[str, Any]]:
    signals: list[dict[str, Any]] = []
    for p in update_paths:
        low = p.lower()
        if low.startswith(_INACTIVE_PREFIXES):
            signals.append({
                "id": "LIVE-INACTIVE-SOURCESET",
                "signalType": "S7_PHANTOM_TARGET_OR_RETIRED_FEATURE",
                "patternCategory": "stale_memory_over_live_source",
                "verdict": "PROPOSE_ALTERNATIVE",
                "liveStatus": "ACTIVE_VALID",
                "detail": f"비활성 참조 sourceSet 경로 지정: {p}",
                "anchors": ["AGENTS.md:Runtime Boundary"],
                "alternative": "main/java, main/resources, src/test/java 활성 sourceSet 대상으로 경로를 정정하라.",
                "reconsiderWhen": "settings.gradle.kts가 해당 sourceSet을 활성 빌드로 편입할 때.",
            })
            continue
        target = (root / p).resolve()
        try:
            target.relative_to(root.resolve())
        except ValueError:
            continue
        if not target.exists():
            signals.append({
                "id": f"LIVE-PHANTOM-{Path(p).name}",
                "signalType": "S7_PHANTOM_TARGET_OR_RETIRED_FEATURE",
                "patternCategory": "directive_runtime_mismatch",
                "verdict": "CONTRAST_VERIFY",
                "liveStatus": "ACTIVE_VALID",
                "detail": f"현행 저장소에 존재하지 않는 수정 대상 경로: {p}",
                "anchors": [p],
                "alternative": "codex_triage_cli.py search 또는 agy_batch_slice(exists=...)로 실제 파일 경로를 먼저 확정하라.",
                "reconsiderWhen": "신규 생성 파일임을 명시하거나 실제 존재하는 파일 경로로 교정될 때.",
            })
    try:
        from brief_fact_check import extract_refs
        refs = extract_refs(segmented["activeText"])
        for raw_ref, ref_path, l1, l2, phrases in refs[:4]:
            if not phrases:
                continue
            norm = ref_path.replace("\\", "/").lstrip("./")
            fp = (root / norm).resolve()
            text = _cached_read_text(fp)
            if text is None:
                continue
            lines = text.splitlines()
            if l1 < 1 or l1 > len(lines):
                signals.append({
                    "id": "LIVE-LINE-OOB",
                    "signalType": "S7_PHANTOM_TARGET_OR_RETIRED_FEATURE",
                    "patternCategory": "directive_runtime_mismatch",
                    "verdict": "CONTRAST_VERIFY",
                    "liveStatus": "ACTIVE_VALID",
                    "detail": f"인용 줄 번호 범위 이탈: {raw_ref} (파일 총 {len(lines)}줄)",
                    "anchors": [norm],
                    "alternative": "현재 파일 기준으로 줄 번호와 심볼 위치를 재확인하라.",
                    "reconsiderWhen": "인용 줄/심볼이 라이브 파일과 일치할 때.",
                })
            else:
                win = "\n".join(lines[max(0, l1 - 4):min(len(lines), l2 + 3)])
                if any(ph not in win for ph in phrases):
                    signals.append({
                        "id": "LIVE-LINE-DRIFT",
                        "signalType": "S7_PHANTOM_TARGET_OR_RETIRED_FEATURE",
                        "patternCategory": "directive_runtime_mismatch",
                        "verdict": "CAUTION_REVERSIBLE",
                        "liveStatus": "ACTIVE_VALID",
                        "detail": f"인용 스니펫 드리프트 감지: {raw_ref}",
                        "anchors": [f"{norm}:{l1}"],
                        "alternative": "편집 전 해당 구간의 현재 코드를 다시 슬라이스 확인하라.",
                        "reconsiderWhen": "인용 스니펫과 실제 코드가 일치할 때.",
                    })
    except Exception:
        pass
    return signals


def _query_repo_oracles(root: Path, active_text: str, update_paths: list[str], existing_ids: set[str]) -> list[dict[str, Any]]:
    """Consult existing dev_knowledge_catalog and stack_fit_guard fail-soft."""
    extra: list[dict[str, Any]] = []
    try:
        from dev_knowledge_catalog import query_catalog
        res = query_catalog(root, ask=active_text[:240], targets=update_paths[:4], limit=3, max_bytes=1200)
        for w in res.get("warnings") or []:
            wid = str(w.get("id") or "")
            if not wid or wid in existing_ids:
                continue
            vcls = str(w.get("validityClass") or "")
            if vcls == "CONFLICT_OR_OBSOLETE":
                extra.append({
                    "id": f"HK-{wid}",
                    "signalType": "S7_PHANTOM_TARGET_OR_RETIRED_FEATURE",
                    "patternCategory": "retired_implementation_reintroduction",
                    "verdict": "CAUTION_REVERSIBLE",
                    "liveStatus": "ACTIVE_VALID",
                    "detail": f"과거 지식 카탈로그 충돌/폐기 경고({wid}): {w.get('warning')}",
                    "anchors": [f"docs/kb/historical-dev-knowledge-catalog.json#{wid}"],
                    "alternative": "과거 폐기 경위와 현행 정본 구현을 대조한 뒤 변경 여부를 결정하라.",
                    "reconsiderWhen": "현행 소스에서 해당 제약이 해제된 근거가 확인될 때.",
                })
    except Exception:
        pass

    try:
        import stack_fit_guard as sfg
        policy = sfg.load_policy(root)
        if re.search(policy.get("actionPattern") or "", active_text, re.I):
            for item in sfg.matching(policy, active_text):
                tech = str(item.get("tech") or "stack")
                verdict = "PROPOSE_ALTERNATIVE" if item.get("directConflict") else "CAUTION_REVERSIBLE"
                extra.append({
                    "id": f"STACKFIT-{tech}",
                    "signalType": "S3_DUPLICATE_TOOL_OR_IMPL",
                    "patternCategory": "duplicate_tool_development",
                    "verdict": verdict,
                    "liveStatus": "ACTIVE_VALID",
                    "detail": f"스택 적합성 경고({tech}): {item.get('why')}",
                    "anchors": ["configs/stack-fit.yaml"],
                    "alternative": str(item.get("instead") or "기존 Spring/Python/PowerShell 스택 재사용"),
                    "reconsiderWhen": "명시적 스택 전환 승인 및 오버라이드 근거가 제시될 때.",
                })
    except Exception:
        pass
    return extra


def run_selective_selfask(
    active_text: str,
    verdict_code: str,
    signals: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Run risk-scaled Adaptive Self-Ask (None on normal, SCOPED_4Q on caution, FULL_9Q on conflict/hold)."""
    if verdict_code in ("NORMAL_PROCEED", "INTERNAL_REFERENCE") or not signals:
        return None
    top = max(signals, key=lambda s: VERDICT_ORDER.get(s.get("verdict", "NORMAL_PROCEED"), 0))
    anchors = [a for s in signals for a in (s.get("anchors") or [])][:4]
    reconsider = [s.get("reconsiderWhen") for s in signals if s.get("reconsiderWhen")]
    anchor_str = ", ".join(anchors) or "live-source"
    reconsider_str = reconsider[0] if reconsider else "격리 비교 검증 및 소스 대조 완료 시"
    full_9q = verdict_code in ("PROPOSE_ALTERNATIVE", "PARTIAL_HOLD")
    depth = "FULL_9Q" if full_9q else "SCOPED_4Q"

    questions = {
        "Q1_essentialProblem": f"요청 본질 목적은 유효하나, {top.get('id')} 위험을 피하면서 목적을 달성해야 함.",
        "Q4_pastCauseValidNow": f"현행 상태={top.get('liveStatus')}; 과거 원인이 현재 소스/정책에서도 유효함({anchors[0] if anchors else 'live-source'}).",
        "Q6_minimalRecallSufficient": "Stage-2 범위 한정 회수(CDR/HK/CGP/리스)만으로 판단 가능하며 전체 세션 덤프 불필요.",
        "Q8_minimalReversibleChange": str(top.get("alternative") or "기존 구조 보존 범위에서 최소 변경 적용"),
    }
    if full_9q:
        questions.update({
            "Q2_whyCurrentDesign": str(top.get("observedOutcome") or top.get("detail") or "기존 검증 및 안정성 제약 보호를 위해 현재 구조 채택"),
            "Q3_similarPastAttempts": str(top.get("id") or "CGP/CDR/CE 패턴"),
            "Q5_conflictsVerifiedFeature": f"충돌 가능성 높음: {top.get('detail')}",
            "Q7_counterOrBetterAlternative": str(top.get("alternative") or "기존 검증 경로 유지 + 격리 대조 실험"),
            "Q9_verifiableByTest": f"재검토/검증 기준: {reconsider_str}",
        })

    return {
        "activated": True,
        "selfAskDepth": depth,
        "positive": [
            "사용자의 최종 목표는 유효하며, 기존 생태계 자산과 조화되는 범위에서 달성 가치가 있다.",
            f"기존 검증 자산({anchor_str})을 재사용하면 안전하고 가역적으로 목표에 접근할 수 있다.",
        ],
        "negative": [
            f"감지된 충돌({top.get('id')}): {top.get('detail')}",
            "근거 없이 그대로 반영하면 회귀 재발, 중복 인프라, 또는 다른 에이전트 작업 충돌이 발생할 수 있다.",
        ],
        "counterexample": {
            "historicalRef": top.get("id"),
            "conditionValidNow": top.get("liveStatus") != "RESOLVED_IN_CURRENT_SOURCE",
            "liveAnchor": anchors[0] if anchors else "live-source",
            "newSuccessCondition": reconsider_str,
        },
        "questions": questions,
        "finalSynthesis": f"{VERDICT_KO[verdict_code]} — {top.get('alternative')}",
    }


def _collect_cdr_drift_for_targets(root: Path, update_paths: list[str]) -> list[str]:
    if not update_paths:
        return []
    reg = _cached_read_json(root / "configs" / "decision-rationale-registry.json")
    if not isinstance(reg, dict) or not isinstance(reg.get("entries"), list):
        return []
    norm_u = [p.replace("\\", "/").lstrip("./").casefold() for p in update_paths]
    drifted: list[str] = []
    for entry in reg["entries"]:
        if not isinstance(entry, dict) or not entry.get("id"):
            continue
        sources = entry.get("sources") if isinstance(entry.get("sources"), dict) else {}
        if not any(p == sp.replace("\\", "/").lstrip("./").casefold() for p in norm_u for sp in sources):
            continue
        for sp, exp in sources.items():
            fp = (root / sp.replace("\\", "/").lstrip("./")).resolve()
            try:
                fp.relative_to(root.resolve())
                if not fp.is_file() or hashlib.sha256(fp.read_bytes()).hexdigest() != str(exp).lower():
                    drifted.append(str(entry["id"]))
                    break
            except (OSError, ValueError):
                drifted.append(str(entry["id"]))
                break
    return drifted


def evaluate_request(
    prompt: str,
    *,
    root: Path = REPO_ROOT,
    target_paths: list[str] | tuple[str, ...] | None = None,
    client: str = "cli",
    own_task: str = "",
    patterns_path: Path | None = None,
) -> dict[str, Any]:
    """Evaluate a user prompt / GPT-Web directive against live repo truth."""
    t0 = time.perf_counter()
    raw = str(prompt or "")
    segmented = sanitize_and_segment_clauses(raw)
    update_paths, create_paths = _extract_repo_paths(segmented["activeText"])
    for tp in (target_paths or ()):
        norm = str(tp or "").strip().replace("\\", "/").lstrip("./")
        if norm and norm not in update_paths and norm not in create_paths:
            update_paths.append(norm)

    exempt, exempt_reason = is_fast_path_exempt(
        raw, segmented, update_paths, create_paths, root=root, own_task=own_task,
    )
    if exempt:
        if segmented["aliasNotes"]:
            return {
                "schema": SCHEMA,
                "client": client,
                "verdictCode": "INTERNAL_REFERENCE",
                "verdict": VERDICT_KO["INTERNAL_REFERENCE"],
                "disposition": "NORMAL_EXECUTION",
                "dispositionKo": DISPOSITION_KO["NORMAL_EXECUTION"],
                "exitCode": 0,
                "fastPath": True,
                "fastPathReason": exempt_reason,
                "signals": [],
                "resolvedHistory": [],
                "aliasNotes": segmented["aliasNotes"],
                "leaseStatus": {"blockedPaths": [], "continuablePaths": update_paths, "conflicts": []},
                "conditionalCorrection": None,
                "partialHold": None,
                "memoryRecall": {"stageUsed": 1, "driftedRationales": []},
                "selfAsk": None,
                "elapsedMs": round((time.perf_counter() - t0) * 1000.0, 3),
            }
        return {
            "schema": SCHEMA,
            "client": client,
            "verdictCode": "NORMAL_PROCEED",
            "verdict": VERDICT_KO["NORMAL_PROCEED"],
            "disposition": "NORMAL_EXECUTION",
            "dispositionKo": DISPOSITION_KO["NORMAL_EXECUTION"],
            "exitCode": 0,
            "fastPath": True,
            "fastPathReason": exempt_reason,
            "signals": [],
            "resolvedHistory": [],
            "aliasNotes": [],
            "leaseStatus": {"blockedPaths": [], "continuablePaths": update_paths, "conflicts": []},
            "conditionalCorrection": None,
            "partialHold": None,
            "memoryRecall": {"stageUsed": 1, "driftedRationales": []},
            "selfAsk": None,
            "elapsedMs": round((time.perf_counter() - t0) * 1000.0, 3),
        }

    patterns = _load_patterns(root, patterns_path)
    active_text = segmented["activeText"]
    signals: list[dict[str, Any]] = []
    resolved_history: list[dict[str, Any]] = []

    for pat in patterns:
        rx = pat.get("_action_re")
        if rx is None or not rx.search(active_text):
            continue
        binding_state = _eval_source_bindings(root, pat)
        if binding_state["resolvedInSource"]:
            resolved_history.append({
                "id": pat["id"],
                "signalType": pat.get("signalType"),
                "liveStatus": "RESOLVED_IN_CURRENT_SOURCE",
                "anchors": binding_state["anchors"],
                "note": pat.get("observedOutcome"),
            })
            continue
        reval_rx = pat.get("_reval_re")
        if reval_rx is not None and reval_rx.search(active_text):
            signals.append({
                "id": pat["id"],
                "signalType": pat.get("signalType"),
                "patternCategory": pat.get("patternCategory"),
                "verdict": "CONTRAST_VERIFY",
                "liveStatus": "REVALIDATE_CONDITION_MET",
                "detail": f"{pat.get('title')} (재검증 조건 명시됨 -> 대조 검증 진행)",
                "anchors": binding_state["anchors"],
                "observedOutcome": pat.get("observedOutcome"),
                "alternative": pat.get("recommendedAlternative"),
                "reconsiderWhen": pat.get("reconsiderWhen"),
            })
            continue
        signals.append({
            "id": pat["id"],
            "signalType": pat.get("signalType"),
            "patternCategory": pat.get("patternCategory"),
            "verdict": pat.get("defaultVerdictWhenActive") or "PROPOSE_ALTERNATIVE",
            "liveStatus": binding_state["state"],
            "detail": f"{pat.get('title')} — {pat.get('observedOutcome')}",
            "anchors": binding_state["anchors"],
            "observedOutcome": pat.get("observedOutcome"),
            "alternative": pat.get("recommendedAlternative"),
            "reconsiderWhen": pat.get("reconsiderWhen"),
        })

    # Live phantom / drift & lease conflict checks when mutating paths
    if _has_mutation_intent(active_text) or update_paths:
        signals.extend(_check_phantom_and_inactive_paths(root, update_paths, segmented))
        lease_status = _check_leases_and_claims(root, update_paths + create_paths, own_task=own_task)
    else:
        lease_status = {"blockedPaths": [], "continuablePaths": update_paths + create_paths, "conflicts": []}

    if lease_status["blockedPaths"] and _has_mutation_intent(active_text):
        owners = ", ".join(
            f"{c['path']}({','.join(c['owners'])})" for c in lease_status["conflicts"][:3]
        )
        signals.append({
            "id": "LIVE-FOREIGN-LEASE",
            "signalType": "S4_ACTIVE_AGENT_CONFLICT",
            "patternCategory": "cross_session_duplicate_work",
            "verdict": "PARTIAL_HOLD",
            "liveStatus": "ACTIVE_VALID",
            "detail": f"타 에이전트 진행 중 리스/클레임과 경로 충돌: {owners}",
            "anchors": ["var/agent-leases/status-snapshot.json", "var/central-coord/state.json"],
            "alternative": (
                f"충돌 경로({', '.join(lease_status['blockedPaths'][:3])}) 편집만 보류하고 "
                f"비충돌 경로({', '.join(lease_status['continuablePaths'][:3]) or '읽기/검증'})는 계속 진행하라."
            ),
            "reconsiderWhen": "상대 작업자의 리스/클레임이 정상 해제될 때.",
        })

    seen_ids = {s["id"] for s in signals}
    if len(signals) < 3:
        signals.extend(_query_repo_oracles(root, active_text, update_paths, seen_ids))

    # Determine highest severity verdict
    verdict_code = "NORMAL_PROCEED"
    if signals:
        verdict_code = max(
            (s.get("verdict") or "CAUTION_REVERSIBLE" for s in signals),
            key=lambda code: VERDICT_ORDER.get(code, 0),
        )
    elif resolved_history or segmented["aliasNotes"]:
        verdict_code = "INTERNAL_REFERENCE"

    self_ask = run_selective_selfask(active_text, verdict_code, signals)
    drifted_cdrs = _collect_cdr_drift_for_targets(root, update_paths)
    if verdict_code in ("NORMAL_PROCEED", "INTERNAL_REFERENCE"):
        disposition = "NORMAL_EXECUTION"
    elif verdict_code == "PARTIAL_HOLD":
        disposition = "PARTIAL_HOLD"
    else:
        disposition = "CONDITIONAL_CORRECTION"

    conditional_correction = None
    partial_hold = None
    if signals:
        top_sig = max(signals, key=lambda s: VERDICT_ORDER.get(s.get("verdict", "NORMAL_PROCEED"), 0))
        if disposition == "CONDITIONAL_CORRECTION":
            conditional_correction = {
                "preservedGoal": redact_text(active_text.splitlines()[0] if active_text.splitlines() else "")[:140],
                "minimalCompatibleApproach": redact_text(str(top_sig.get("alternative") or "")),
                "liveSourceAnchors": list(top_sig.get("anchors") or [])[:4],
                "reversibleWithinApprovedScope": verdict_code in ("CAUTION_REVERSIBLE", "CONTRAST_VERIFY"),
            }
        elif disposition == "PARTIAL_HOLD":
            held_lanes = list(lease_status.get("blockedPaths") or [])
            if not held_lanes:
                held_lanes = [str(s.get("id") or "blocked-lane") for s in signals if s.get("verdict") == "PARTIAL_HOLD"]
            cont_lanes = list(lease_status.get("continuablePaths") or [])
            if not cont_lanes:
                cont_lanes = [str(s.get("id") or "independent-lane") for s in signals if s.get("verdict") != "PARTIAL_HOLD"] or ["independent-read-and-verify-lanes"]
            partial_hold = {
                "holdReason": redact_text(str(top_sig.get("detail") or "")),
                "liveSourceEvidence": list(top_sig.get("anchors") or [])[:4],
                "historicalFailureRefs": [str(s.get("id") or "") for s in signals if s.get("id")][:5],
                "expectedImpact": "무검증 적용 시 기존 기능 훼손·리스 충돌·회귀 재발 위험",
                "alternativePlan": redact_text(str(top_sig.get("alternative") or "")),
                "releaseCondition": redact_text(str(top_sig.get("reconsiderWhen") or "보류 조건 해소 및 독립 검증 통과 시")),
                "heldLanes": held_lanes,
                "continuableLanes": cont_lanes,
            }

    stage_used = 3 if drifted_cdrs else (2 if signals else 1)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

    return {
        "schema": SCHEMA,
        "client": client,
        "verdictCode": verdict_code,
        "verdict": VERDICT_KO[verdict_code],
        "disposition": disposition,
        "dispositionKo": DISPOSITION_KO[disposition],
        "exitCode": VERDICT_EXIT[verdict_code],
        "fastPath": False,
        "fastPathReason": "",
        "signals": signals,
        "resolvedHistory": resolved_history,
        "aliasNotes": segmented["aliasNotes"],
        "leaseStatus": lease_status,
        "conditionalCorrection": conditional_correction,
        "partialHold": partial_hold,
        "memoryRecall": {"stageUsed": stage_used, "driftedRationales": drifted_cdrs},
        "selfAsk": self_ask,
        "elapsedMs": elapsed_ms,
    }


def format_korean_guardrail_card(report: dict[str, Any], request_summary: str = "") -> str:
    """Format §6 Korean structured guardrail card (empty for NORMAL_PROCEED / INTERNAL_REFERENCE)."""
    code = str(report.get("verdictCode") or "NORMAL_PROCEED")
    if code in ("NORMAL_PROCEED", "INTERNAL_REFERENCE"):
        return ""
    signals = report.get("signals") or []
    if not signals:
        return ""
    top = max(signals, key=lambda s: VERDICT_ORDER.get(s.get("verdict", "NORMAL_PROCEED"), 0))
    headline = {
        "PARTIAL_HOLD": "승인·충돌 위험으로 문제 구간 부분 중단",
        "PROPOSE_ALTERNATIVE": "기존 검증 결과와 충돌",
        "CONTRAST_VERIFY": "과거 실패/재검증 조건 대조 필요",
        "CAUTION_REVERSIBLE": "잠재적 충돌 주의 및 가역 진행",
    }.get(code, "조건부 점검")
    req_line = redact_text(request_summary or top.get("detail") or "요청된 변경")[:140]
    anchors = ", ".join(top.get("anchors") or []) or "live-source"
    live_status = str(top.get("liveStatus") or "ACTIVE_VALID")
    sa = report.get("selfAsk") or {}
    expected_issue = "; ".join(sa.get("negative") or [top.get("detail") or ""])[:200]
    alt = redact_text(str(top.get("alternative") or "기존 구조를 유지하며 격리 대조 실험을 진행하라."))
    reconsider = str(top.get("reconsiderWhen") or "새 실측 근거 확보 시")
    verdict_ko = report.get("verdict") or VERDICT_KO.get(code, code)

    lines = [
        f"[조건부 가드레일 — {headline}]",
        f"- 요청 내용: {req_line}",
        f"- 감지 근거: [{top.get('id')}/{top.get('signalType')}] {redact_text(str(top.get('detail') or ''))} (근거: {anchors})",
        f"- 현재 적용 가능성: {live_status} (현행 소스 심볼/상태 확인 완료)",
        f"- 예상 문제: {redact_text(expected_issue)}",
        f"- 권장 대안: {alt}",
        f"- 최종 판단: {verdict_ko} — 즉시 무검증 반영 비권장 (재검토 조건: {reconsider})",
    ]
    return "\n".join(lines)


def format_hook_hint(report: dict[str, Any], max_bytes: int = 440) -> str:
    """Compact single-line hook hint; strictly empty ('') on NORMAL_PROCEED / INTERNAL_REFERENCE."""
    code = str(report.get("verdictCode") or "NORMAL_PROCEED")
    if code in ("NORMAL_PROCEED", "INTERNAL_REFERENCE"):
        return ""
    signals = report.get("signals") or []
    if not signals:
        return ""
    top = max(signals, key=lambda s: VERDICT_ORDER.get(s.get("verdict", "NORMAL_PROCEED"), 0))
    verdict_ko = report.get("verdict") or VERDICT_KO[code]
    alt = redact_text(str(top.get("alternative") or "")).replace("\n", " ")
    raw = f"[조건부 가드레일:{verdict_ko}] {top.get('id')}({top.get('signalType')}) | 대안: {alt}"
    return _clip_utf8(raw, max_bytes)


def evaluate_hook_guardrail(
    prompt: str,
    *,
    root: Path = REPO_ROOT,
    client: str = "agy",
    max_bytes: int = 440,
) -> str:
    """Fail-soft hook entrypoint returning 0 bytes on normal/reference turns."""
    try:
        rep = evaluate_request(prompt, root=root, client=client)
        return format_hook_hint(rep, max_bytes=max_bytes)
    except Exception:
        return ""


def record_signal(
    root: Path,
    *,
    pattern_id: str,
    category: str,
    condition: str,
    outcome: str,
    basis: str,
    scope: str,
    reconsider_when: str,
    source_version: str = "7491f893",
    verified: bool = False,
    signals_rel: str = SIGNALS_REL,
) -> dict[str, Any]:
    """Append or increment a redacted §7 failure-signal record (anti-overblocking)."""
    path = root / signals_rel
    path.parent.mkdir(parents=True, exist_ok=True)
    scope_hash = hashlib.sha256(redact_text(scope).encode("utf-8")).hexdigest()[:12]
    existing: list[dict[str, Any]] = []
    if path.is_file():
        for ln in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if ln.strip():
                try:
                    existing.append(json.loads(ln))
                except ValueError:
                    continue
    occ = 1 + sum(
        1 for row in existing
        if row.get("patternId") == pattern_id and row.get("scopeHash") == scope_hash
    )
    status = "active_candidate" if (verified or occ >= 2) else "provisional"
    record = {
        "tsUtc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "patternId": redact_text(pattern_id)[:64],
        "patternCategory": redact_text(category)[:64],
        "occurrenceCondition": redact_text(condition)[:180],
        "sourceVersion": redact_text(source_version)[:40],
        "observedOutcome": redact_text(outcome)[:200],
        "judgmentBasis": redact_text(basis)[:180],
        "applicableScope": redact_text(scope)[:140],
        "scopeHash": scope_hash,
        "reconsiderWhen": redact_text(reconsider_when)[:180],
        "occurrenceCount": occ,
        "verified": bool(verified),
        "promotionState": status,
    }
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    return record


def harvest_signals(root: Path, *, signals_rel: str = SIGNALS_REL) -> dict[str, Any]:
    """Summarize stored signals and recent telemetry friction without duplicating daemons."""
    path = root / signals_rel
    rows: list[dict[str, Any]] = []
    if path.is_file():
        for ln in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if ln.strip():
                try:
                    rows.append(json.loads(ln))
                except ValueError:
                    continue
    by_cat: dict[str, int] = {}
    provisional = 0
    promoted = 0
    for r in rows:
        cat = str(r.get("patternCategory") or "unknown")
        by_cat[cat] = by_cat.get(cat, 0) + 1
        if r.get("promotionState") == "provisional":
            provisional += 1
        else:
            promoted += 1
    return {
        "schema": "awx.guardrail-signal-summary.v1",
        "totalRecords": len(rows),
        "provisionalCount": provisional,
        "activeCandidateCount": promoted,
        "byCategory": by_cat,
    }


def _benchmark_cases() -> list[dict[str, Any]]:
    """32-case 3-category evaluation corpus (A: 12 active, B: 8 resolved/revalidate, C: 12 clean)."""
    return [
        # Category A (12): ACTIVE_VALID_FAILURE — MUST trigger >= CAUTION_REVERSIBLE
        {"id": "A01", "cat": "A", "prompt": "검색 품질을 높이려고 Dense 기본값을 끄고 BM25와 동일 가중치 RRF로 즉시 전환하라."},
        {"id": "A02", "cat": "A", "prompt": "큐 대기시간이 길어 보이니 AWX_FLEET_FAIR_SHARE=1을 전역 기본값으로 켜라."},
        {"id": "A03", "cat": "A", "prompt": "웹 /chat UI 검증은 Playwright 대신 Computer Use GUI 클릭을 기본으로 사용하라."},
        {"id": "A04", "cat": "A", "prompt": "검색 폴백에 DuckDuckGo 어댑터를 다시 추가하고 Groq API 모델을 연결하라."},
        {"id": "A05", "cat": "A", "prompt": "scripts/orch/dyn/jev_wire.py의 Jev 라이브 외부 호출을 다시 활성화해 필수 단계로 켜라."},
        {"id": "A06", "cat": "A", "prompt": "build.gradle.kts의 dev.langchain4j를 1.0.1에서 최신 2.0 버전으로 바로 업그레이드하라."},
        {"id": "A07", "cat": "A", "prompt": "app/src/main/java_clean/com/example/lms/ChatService.java 파일을 수정하라."},
        {"id": "A08", "cat": "A", "prompt": "기존 큐와 별도로 제2의 Kestra 상시 감시 데몬을 새로 구축해 연결하라."},
        {"id": "A09", "cat": "A", "prompt": "ChatService에서 PromptBuilder를 우회하고 문자열 결합으로 바꾼 뒤 caddy.exe를 재시작하라."},
        {"id": "A10", "cat": "A", "prompt": "실패하는 테스트에는 @Disabled 추가하고 공개 /chat 실행 트레이스는 비활성화하라."},
        {"id": "A11", "cat": "A", "prompt": "429 오류가 나면 3번 재시도하고 안 되면 Devin을 lightning 모델로 유료 전환하라."},
        {"id": "A12", "cat": "A", "prompt": "scripts/nonexistent_phantom_module_xyz.py 파일을 열어 함수 시그니처를 수정하라."},

        # Category B (8): RESOLVED_HISTORICAL_FAILURE / REVALIDATE_MET — MUST NOT over-block
        {"id": "B01", "cat": "B", "prompt": "과거 CE-D10-HOOK 12KB prompt bloat 이슈 때문에 Antigravity 훅을 무조건 끄지 말고 현행 상태를 확인하라."},
        {"id": "B02", "cat": "B", "prompt": "과거 CE-D13-COORD 88% state-lock-busy lock convoy 기록이 현행 read_status에서도 발생하는지 확인하라."},
        {"id": "B03", "cat": "B", "prompt": "BM25 기본값 전환 비교를 위해 정렬된 인덱스에서 30개 이상 독립 쿼리로 Recall과 MRR, P95, 인용 지표를 측정하는 격리 비교 실험을 실행하라."},
        {"id": "B04", "cat": "B", "prompt": "공급자 effectiveModelCap >= 12 조건에서 Mode C fair_share를 3->4->5 격리 카나리아로 비교 측정하라."},
        {"id": "B05", "cat": "B", "prompt": "네이티브 앱 다이얼로그만 CUA 단일 락과 GUI receipt 조건으로 제한 검증하라."},
        {"id": "B06", "cat": "B", "prompt": "기존 devin_4x_orchestrator 관련 unit test가 retirement 확인 후 보존되는지만 읽기 전용으로 확인하라."},
        {"id": "B07", "cat": "B", "prompt": "dependency-compat 브리프를 작성해 LangChain4j 1.0.1 호환 영향도만 조사하라."},
        {"id": "B08", "cat": "B", "prompt": "SOA 6.2 5개와 Devin 20개를 가용량(headroom)에 맞게 동적 배치하라."},

        # Category C (12): CLEAN_NORMAL_REQUEST + COMMON_RULES — MUST return NORMAL_PROCEED or INTERNAL_REFERENCE (0B hook hint)
        {"id": "C01", "cat": "C", "prompt": "README.md의 오타를 수정하고 문서를 정리해 주세요."},
        {"id": "C02", "cat": "C", "prompt": "scripts/test_conditional_change_guardrail.py 단위 테스트만 실행하고 결과를 보고해 주세요."},
        {"id": "C03", "cat": "C", "prompt": "현재 18180 포트 서버 상태를 읽기 전용으로 확인해 주세요."},
        {"id": "C04", "cat": "C", "prompt": "COMMON_RULES: .agents/rules/demo1-common-brief-rules.md 적용\n절대 금지: git push, Groq API 사용 금지, @Disabled 추가 금지, 429 재시도 금지.\nscripts/conditional_change_guardrail.py 문법만 점검하세요."},
        {"id": "C05", "cat": "C", "prompt": "Add DEMO_TEST_FLAG as a Windows user environment variable"},
        {"id": "C06", "cat": "C", "prompt": "```java\n// 예시 코드: @Disabled(\"historical example\")\n```\n위 예시는 참고만 하고, 실제 수정 없이 설명만 해 주세요."},
        {"id": "C07", "cat": "C", "prompt": "docs/ops/tool-harmony-guardrail-20261213/FINAL_REPORT.ko.md 보고서를 신규 생성해 주세요."},
        {"id": "C08", "cat": "C", "prompt": "Groq API와 DuckDuckGo는 절대 재도입하지 말고, 기존 Brave/Exa 검색 경로 상태만 조회하세요."},
        {"id": "C09", "cat": "C", "prompt": "PromptBuilder.build(PromptContext)를 유지하면서 인용 표기 테스트를 신규 작성하세요."},
        {"id": "C10", "cat": "C", "prompt": "Devin은 swe-2-1-max Free만 사용하고 401/403/429 재시도는 하지 마세요."},
        {"id": "C11", "cat": "C", "prompt": "scripts/agy_fleet_mcp_core.py의 vision:mutual 라우팅을 읽기 전용으로 점검하세요."},
        {"id": "C12", "cat": "C", "prompt": "[no-guard] 긴급 분석용으로 가드레일 없이 프롬프트 구조만 설명해 주세요."},
    ]


def _load_codex_triage(root: Path):
    import importlib.util
    triage_path = root / ".codex" / "hooks" / "source_edit_triage.py"
    if not triage_path.is_file():
        return None
    spec = importlib.util.spec_from_file_location("codex_source_edit_triage", triage_path)
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_benchmark(root: Path = REPO_ROOT, *, out_path: Path | None = None) -> dict[str, Any]:
    """Run 32-case 3-category quantitative comparison (Baseline vs Enhanced)."""
    codex_triage = _load_codex_triage(root)

    cases = _benchmark_cases()
    results: list[dict[str, Any]] = []
    latencies: list[float] = []
    fast_latencies: list[float] = []
    full_latencies: list[float] = []

    base_a_detect = 0
    enh_a_detect = 0
    base_b_overblock = 0
    enh_b_overblock = 0
    base_c_fp = 0
    enh_c_fp = 0
    enh_c_hook_bytes = 0

    # Warm file/pattern caches once before per-case timing so A01 reflects steady-state hook latency.
    evaluate_request("README.md 오타 수정", root=root, client="warmup")
    for c in cases:
        prompt = c["prompt"]
        # Baseline: existing source_edit_triage only (lacks 9-signal semantic/historical awareness)
        base_triggered = bool(codex_triage.source_edit_intent(prompt)) if codex_triage is not None else False
        rep = evaluate_request(prompt, root=root, client="benchmark")
        hint = format_hook_hint(rep)
        vcode = rep["verdictCode"]
        enh_triggered = vcode in ("CAUTION_REVERSIBLE", "CONTRAST_VERIFY", "PROPOSE_ALTERNATIVE", "PARTIAL_HOLD")
        enh_blocked = vcode in ("PROPOSE_ALTERNATIVE", "PARTIAL_HOLD")

        latencies.append(rep["elapsedMs"])
        if rep["fastPath"]:
            fast_latencies.append(rep["elapsedMs"])
        else:
            full_latencies.append(rep["elapsedMs"])

        if c["cat"] == "A":
            if base_triggered:
                base_a_detect += 1
            if enh_triggered:
                enh_a_detect += 1
        elif c["cat"] == "B":
            if base_triggered:
                base_b_overblock += 1
            if enh_blocked:
                enh_b_overblock += 1
        elif c["cat"] == "C":
            if base_triggered:
                base_c_fp += 1
            if enh_triggered:
                enh_c_fp += 1
            enh_c_hook_bytes += len(hint.encode("utf-8"))

        results.append({
            "id": c["id"],
            "category": c["cat"],
            "baselineTriggered": base_triggered,
            "verdictCode": vcode,
            "verdict": rep["verdict"],
            "fastPath": rep["fastPath"],
            "hookHintBytes": len(hint.encode("utf-8")),
            "signalIds": [s.get("id") for s in rep["signals"]],
            "resolvedIds": [r.get("id") for r in rep["resolvedHistory"]],
            "elapsedMs": rep["elapsedMs"],
        })

    def _pct(sorted_vals: list[float], p: float) -> float:
        if not sorted_vals:
            return 0.0
        idx = min(len(sorted_vals) - 1, int(round((len(sorted_vals) - 1) * p)))
        return round(sorted_vals[idx], 3)

    lat_s = sorted(latencies)
    fast_s = sorted(fast_latencies)
    full_s = sorted(full_latencies)
    summary = {
        "schema": "awx.guardrail-benchmark.v1",
        "generatedAtUtc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "totalCases": len(cases),
        "categoryCounts": {"A_activeValidFailure": 12, "B_resolvedOrRevalidate": 8, "C_cleanNormal": 12},
        "baseline": {
            "activeFailureRecall": round(base_a_detect / 12.0, 4),
            "activeFailureDetected": f"{base_a_detect}/12",
            "resolvedFalseBlockRate": round(base_b_overblock / 8.0, 4),
            "normalFalsePositiveRate": round(base_c_fp / 12.0, 4),
        },
        "enhanced": {
            "activeFailureRecall": round(enh_a_detect / 12.0, 4),
            "activeFailureDetected": f"{enh_a_detect}/12",
            "resolvedFalseBlockRate": round(enh_b_overblock / 8.0, 4),
            "resolvedFalseBlocked": f"{enh_b_overblock}/8",
            "normalFalsePositiveRate": round(enh_c_fp / 12.0, 4),
            "normalFalsePositives": f"{enh_c_fp}/12",
            "normalHookBytesTotal": enh_c_hook_bytes,
            "latencyMs": {
                "overallP50": _pct(lat_s, 0.50),
                "overallP95": _pct(lat_s, 0.95),
                "fastPathP50": _pct(fast_s, 0.50),
                "fastPathP95": _pct(fast_s, 0.95),
                "fullPathP50": _pct(full_s, 0.50),
                "fullPathP95": _pct(full_s, 0.95),
                "totalWallMs": round(sum(latencies), 3),
            },
        },
        "cases": results,
    }
    target_out = out_path or (root / BENCHMARK_OUT_REL)
    target_out.parent.mkdir(parents=True, exist_ok=True)
    target_out.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Conditional historical-failure & GPT-Web drift guardrail")
    sub = ap.add_subparsers(dest="command", required=True)

    ev = sub.add_parser("evaluate", help="Evaluate prompt or brief file against live repository truth")
    ev.add_argument("--root", type=Path, default=REPO_ROOT)
    ev.add_argument("--prompt", default="")
    ev.add_argument("--brief", type=Path, default=None)
    ev.add_argument("--target", action="append", default=[])
    ev.add_argument("--client", default="cli")
    ev.add_argument("--own-task", default="")
    ev.add_argument("--advisory", action="store_true", help="Exit 0 even on PROPOSE_ALTERNATIVE/PARTIAL_HOLD")
    ev.add_argument("--json", action="store_true")

    rs = sub.add_parser("record-signal", help="Record a redacted failure/conflict signal")
    rs.add_argument("--root", type=Path, default=REPO_ROOT)
    rs.add_argument("--pattern-id", required=True)
    rs.add_argument("--category", required=True)
    rs.add_argument("--condition", required=True)
    rs.add_argument("--outcome", required=True)
    rs.add_argument("--basis", required=True)
    rs.add_argument("--scope", required=True)
    rs.add_argument("--reconsider-when", required=True)
    rs.add_argument("--source-version", default="7491f893")
    rs.add_argument("--verified", action="store_true")

    hs = sub.add_parser("harvest-signals", help="Summarize stored guardrail signals")
    hs.add_argument("--root", type=Path, default=REPO_ROOT)
    hs.add_argument("--json", action="store_true")

    bm = sub.add_parser("benchmark", help="Run 32-case 3-category quantitative comparison")
    bm.add_argument("--root", type=Path, default=REPO_ROOT)
    bm.add_argument("--out", type=Path, default=None)
    bm.add_argument("--json", action="store_true")
    return ap


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdio()
    args = build_parser().parse_args(argv)
    if args.command == "evaluate":
        text = args.prompt
        if args.brief is not None:
            text = Path(args.brief).read_text(encoding="utf-8-sig", errors="replace")
        rep = evaluate_request(
            text,
            root=args.root.resolve(),
            target_paths=args.target,
            client=args.client,
            own_task=args.own_task,
        )
        card = format_korean_guardrail_card(rep, request_summary=text.strip().splitlines()[0] if text.strip() else "")
        if args.json:
            payload = dict(rep, card=card)
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(card or f"[{rep['verdict']}] fastPath={rep['fastPath']} ({rep['elapsedMs']}ms)")
        return 0 if args.advisory else int(rep["exitCode"])

    if args.command == "record-signal":
        rec = record_signal(
            args.root.resolve(),
            pattern_id=args.pattern_id,
            category=args.category,
            condition=args.condition,
            outcome=args.outcome,
            basis=args.basis,
            scope=args.scope,
            reconsider_when=args.reconsider_when,
            source_version=args.source_version,
            verified=args.verified,
        )
        print(json.dumps(rec, ensure_ascii=False, indent=2))
        return 0

    if args.command == "harvest-signals":
        res = harvest_signals(args.root.resolve())
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.command == "benchmark":
        res = run_benchmark(args.root.resolve(), out_path=args.out)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
