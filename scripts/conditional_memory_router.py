#!/usr/bin/env python3
"""Three-stage conditional cross-source memory router for demo-1.

Connects Codex Desktop, Antigravity Desktop, and GitHub/Git lineage without
unconditional full-history scanning:
  Stage 1: Current scope, active sourceSet, pure-Python Git origin state,
           live leases/intents, and trace-reuse sufficiency (<5ms short-circuit).
  Stage 2: Triggered scoped recall across CDR-01..09 (with DRIFT tracking),
           historical-dev-knowledge-catalog, CGP-*, CE-* counterexamples,
           tool-learning-rag, and optional git_experience_recall fallback.
  Stage 3: Bounded 3-source cross-verification (Codex journals/friction +
           Antigravity campaigns/sentinel/relay + Git lineage) with
           active-source primacy when Stage 2 hits drift/contradiction.

Also provides 7-factor anti-recency pattern priority scoring and 5-store
storage routing (`memory`, `skill`, `project_rule`, `github_record`,
`session_log`).

Stdlib-only, Python 3.11 `-B` safe, Windows UTF-8 safe, zero network/API calls,
zero secret reads, zero edits to sibling-leased files.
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

SCHEMA = "awx.conditional-memory-router.v1"
CDR_REL = "configs/decision-rationale-registry.json"
PATTERNS_REL = "configs/conditional-guardrail-patterns.json"
LESSONS_REL = "docs/tool-learning-rag/lessons.json"
LINEAGE_REL = "docs/ops/historical-knowledge-restoration-20261213/COMMIT_SESSION_REPORT_LINEAGE.json"
INACTIVE_PREFIXES = ("app/src/main/java_clean/", "app/src/main/resources/", "project/src/main/java/")
STORAGE_ROLES = ("memory", "skill", "project_rule", "github_record", "session_log")

_USER_HOME_RE = re.compile(
    r"(?:[A-Za-z]:[/\\]+Users[/\\]+[^/\\\s\"'`,;)]+|/(?:Users|home)/[^/\s\"'`,;)]+)",
    re.I,
)
_SECRET_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bsk-[A-Za-z0-9_-]{12,}|\bAIza[0-9A-Za-z_-]{20,}|"
    r"\bgh[pousr]_[A-Za-z0-9]{12,}|(?i:\bbearer\s+[A-Za-z0-9._~+/=-]{8,})|"
    r"(?i:(?:api[_-]?key|secret|password|token))['\"]?\s*[:=]\s*['\"]?[A-Za-z0-9._~+/=-]{10,}",
)
_TOKEN_RE = re.compile(r"[a-z0-9가-힣_.-]{2,48}", re.I)

# Stage-2 Risk Trigger regexes (C1..C7)
_C1_CONFLICT_RE = re.compile(
    r"\b(?:groq|duckduckgo|ddg|jev|langchain4j|spring\s*boot|caddy|promptbuilder|@disabled|@ignore|kestra|lightning|ultrafast)\b|"
    r"기본값\s*(?:전환|교체|되돌)|충돌|모순|규칙\s*위반|비활성화|우회",
    re.I,
)
_C2_ERROR_RE = re.compile(
    r"\b(?:traceback|keyerror|valueerror|typeerror|oserror|unicodedecodeerror|unicodeencodeerror|"
    r"cp949|401|403|404|422|429|timeout|invoke_timeout|lease-conflict|unrecognized\s+arguments)\b|"
    r"오류|에러|예외|실패\s*재현|실패\s*원인",
    re.I,
)
_C3_REVERT_RE = re.compile(
    r"\b(?:revert|rollback|regress\w*|degrade\w*|reintroduce\w*)\b|되돌|원복|회귀|재발|퇴보|악화",
    re.I,
)
_C4_TOOL_FAIL_RE = re.compile(
    r"\b(?:mcp|plugin|cli|agy_fleet_pulse|agy_turn_cockpit|agent_scope_lease|intent\.py|"
    r"devin_sub|codex_git_inspect|source_edit_triage|hook)\b.{0,50}(?:fail|error|crash|hang|timeout|실패|오류|충돌|유실)|"
    r"(?:도구|플러그인|훅|테스트).{0,30}(?:반복\s*실패|재발|충돌|유실)",
    re.I,
)
_C5_RATIONALE_RE = re.compile(
    r"\b(?:why|rationale|reason|conditionalonproperty|pin(?:ned)?|deprecated|retired|cdr-\d+)\b|"
    r"왜|채택\s*이유|설계\s*의도|근거|휴면|보류\s*사유",
    re.I,
)
_C6_METRIC_RE = re.compile(
    r"\b(?:recall|mrr|p95|p99|makespan|fair[_ -]?share|mode\s*c|rrf|bm25|jaccard|benchmark)\b|"
    r"성능\s*(?:저하|악화|충돌)|지표\s*충돌|대조\s*측정",
    re.I,
)
_C7_MULTI_AGENT_RE = re.compile(
    r"\b(?:lease|claim|foreign|handoff|subdealer|concurrent|parallel|multi[- ]agent)\b|"
    r"다른\s*에이전트|타\s*세션|리스\s*충돌|동시\s*편집|인계",
    re.I,
)

_JSON_CACHE: dict[str, tuple[int, int, Any]] = {}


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


def _norm_rel(path_str: str) -> str:
    val = str(path_str or "").strip().replace("\\", "/")
    while val.startswith("./"):
        val = val[2:]
    return val.strip("/")


def _path_overlap(a: str, b: str) -> bool:
    al = _norm_rel(a).casefold()
    bl = _norm_rel(b).casefold()
    return bool(al and bl and (al == bl or al.startswith(bl + "/") or bl.startswith(al + "/")))


def _cached_json(path: Path, max_bytes: int = 4 * 1024 * 1024) -> Any:
    try:
        st = path.stat()
    except OSError:
        return None
    if not path.is_file() or st.st_size > max_bytes:
        return None
    key = str(path.resolve())
    cached = _JSON_CACHE.get(key)
    if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2]
    try:
        obj = json.loads(path.read_bytes().decode("utf-8-sig", errors="strict"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    _JSON_CACHE[key] = (st.st_mtime_ns, st.st_size, obj)
    return obj


_SENSITIVE_PATH_RE = re.compile(
    r"(?:^|/)(?:\.env[^/]*|\.secrets|\.git|secrets|auth\.json|.*\.(?:pem|key|pfx|p12|jks))$",
    re.I,
)


def _is_sensitive_rel(rel: str) -> bool:
    return bool(_SENSITIVE_PATH_RE.search(_norm_rel(rel)))


def _sha256_file(path: Path, max_bytes: int = 8 * 1024 * 1024) -> str | None:
    try:
        if path.is_symlink() or not path.is_file():
            return None
        if path.stat().st_size > max_bytes:
            return None
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _clip_utf8(text: str, max_bytes: int) -> str:
    raw = str(text or "").encode("utf-8", errors="replace")
    if len(raw) <= max_bytes:
        return str(text or "")
    if max_bytes <= 3:
        return raw[:max_bytes].decode("utf-8", errors="ignore")
    return raw[: max_bytes - 3].decode("utf-8", errors="ignore").rstrip() + "..."


def _read_git_ref(git_dir: Path, ref_name: str) -> str:
    loose = git_dir / ref_name
    if loose.is_file():
        try:
            val = loose.read_text(encoding="utf-8", errors="replace").strip()
            if re.fullmatch(r"[0-9a-fA-F]{40,64}", val):
                return val.lower()
        except OSError:
            pass
    packed = git_dir / "packed-refs"
    if packed.is_file():
        try:
            for ln in packed.read_text(encoding="utf-8", errors="replace").splitlines():
                if not ln or ln.startswith("#") or ln.startswith("^"):
                    continue
                parts = ln.split()
                if len(parts) >= 2 and parts[1] == ref_name and re.fullmatch(r"[0-9a-fA-F]{40,64}", parts[0]):
                    return parts[0].lower()
        except OSError:
            pass
    return ""


def inspect_git_origin_state(root: Path) -> dict[str, Any]:
    """Read HEAD, current branch, and origin/main without spawning git.exe."""
    git_entry = root / ".git"
    git_dir = git_entry
    if git_entry.is_file():
        try:
            txt = git_entry.read_text(encoding="utf-8", errors="replace").strip()
            if txt.lower().startswith("gitdir:"):
                cand = Path(txt.split(":", 1)[1].strip())
                git_dir = cand if cand.is_absolute() else (root / cand).resolve()
        except OSError:
            return {"available": False}
    if not git_dir.is_dir():
        return {"available": False}

    head_file = git_dir / "HEAD"
    if not head_file.is_file():
        return {"available": False}
    try:
        head_raw = head_file.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return {"available": False}

    branch = ""
    head_sha = ""
    if head_raw.startswith("ref:"):
        ref_name = head_raw.split(":", 1)[1].strip()
        if ref_name.startswith("refs/heads/"):
            branch = ref_name[len("refs/heads/") :]
        head_sha = _read_git_ref(git_dir, ref_name)
    elif re.fullmatch(r"[0-9a-fA-F]{40,64}", head_raw):
        head_sha = head_raw.lower()

    origin_main_sha = _read_git_ref(git_dir, "refs/remotes/origin/main")
    local_main_sha = _read_git_ref(git_dir, "refs/heads/main")
    branch_origin_sha = _read_git_ref(git_dir, f"refs/remotes/origin/{branch}") if branch else ""
    matches_origin = bool(head_sha and (head_sha == origin_main_sha or (branch_origin_sha and head_sha == branch_origin_sha)))
    return {
        "available": True,
        "branch": branch or "detached",
        "headSha": head_sha,
        "originMainSha": origin_main_sha,
        "localMainSha": local_main_sha,
        "headMatchesOriginRef": matches_origin,
        "unpushedLocalHead": bool(head_sha and origin_main_sha and not matches_origin),
    }


def read_cdr_with_drift(
    root: Path,
    ask: str = "",
    targets: list[str] | None = None,
    *,
    include_all_on_empty: bool = False,
) -> list[dict[str, Any]]:
    """Read CDR-01..09 read-only while explicitly flagging DRIFT instead of silently dropping entries."""
    reg_path = root / CDR_REL
    doc = _cached_json(reg_path)
    if not isinstance(doc, dict) or not isinstance(doc.get("entries"), list):
        return []
    tokens = {t.casefold() for t in _TOKEN_RE.findall(ask or "") if len(t) >= 2}
    norm_targets = [_norm_rel(t) for t in (targets or []) if _norm_rel(t)]
    out: list[dict[str, Any]] = []
    for entry in doc["entries"]:
        if not isinstance(entry, dict) or not entry.get("id"):
            continue
        eid = str(entry.get("id"))
        topic = str(entry.get("topic") or "")
        aliases = [str(a) for a in (entry.get("aliases") or []) if isinstance(a, str)]
        sources = entry.get("sources") if isinstance(entry.get("sources"), dict) else {}
        source_paths = [_norm_rel(p) for p in sources]
        hay = " ".join([eid, topic, *aliases, str(entry.get("summary") or ""), *source_paths]).casefold()
        target_hit = any(_path_overlap(t, sp) for t in norm_targets for sp in source_paths)
        token_hit = any(tok in hay for tok in tokens)
        if not include_all_on_empty and not target_hit and not token_hit:
            continue
        drifted: list[str] = []
        missing: list[str] = []
        if not sources:
            freshness = "UNAVAILABLE"
        else:
            root_resolved = root.resolve()
            for sp, exp in sources.items():
                sp_norm = _norm_rel(sp)
                if not sp_norm:
                    missing.append(str(sp))
                    continue
                fp = (root_resolved / sp_norm).resolve()
                try:
                    fp.relative_to(root_resolved)
                except ValueError:
                    missing.append(sp_norm)
                    continue
                actual = _sha256_file(fp)
                if actual is None:
                    missing.append(sp_norm)
                elif actual != str(exp).lower():
                    drifted.append(sp_norm)
            freshness = "DRIFT" if (drifted or missing) else "CURRENT"
        out.append({
            "source": "cdr",
            "id": eid,
            "topic": topic,
            "freshness": freshness,
            "driftedSources": drifted,
            "missingSources": missing,
            "summary": redact_text(str(entry.get("summary") or "")),
            "conclusion": redact_text(str(entry.get("conclusion") or "")),
            "whyMetrics": redact_text(str(entry.get("whyMetrics") or "")),
            "validConditions": redact_text(str(entry.get("validConditions") or "")),
            "revalidateWhen": redact_text(str(entry.get("revalidateWhen") or "")),
            "counterexamples": redact_text(str(entry.get("counterexamples") or "")),
            "sources": source_paths,
            "targetMatched": target_hit,
        })
    return out


def _check_live_ownership(root: Path, targets: list[str], own_task: str = "") -> dict[str, Any]:
    norm_targets = [_norm_rel(t) for t in targets if _norm_rel(t)]
    if not norm_targets:
        return {"conflicts": [], "foreignLeaseCount": 0, "coordClaimCount": 0}
    now = datetime.now(timezone.utc)
    conflicts: list[dict[str, Any]] = []

    snap = _cached_json(root / "var" / "agent-leases" / "status-snapshot.json")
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
            matched = [t for t in norm_targets for tp in (row.get("targetPaths") or []) if _path_overlap(t, str(tp))]
            if matched:
                conflicts.append({"kind": "lease", "owner": topic, "paths": sorted(set(matched))})

    coord = _cached_json(root / "var" / "central-coord" / "state.json")
    if isinstance(coord, dict):
        for claim in coord.get("claims") or []:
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
            matched = [t for t in norm_targets for cp in (claim.get("paths") or []) if _path_overlap(t, str(cp))]
            if matched:
                conflicts.append({"kind": "coord", "owner": worker or task_id, "paths": sorted(set(matched))})

    return {
        "conflicts": conflicts,
        "foreignLeaseCount": sum(1 for c in conflicts if c["kind"] == "lease"),
        "coordClaimCount": sum(1 for c in conflicts if c["kind"] == "coord"),
    }


def _check_trace_reuse_safe(root: Path, ask: str, targets: list[str]) -> dict[str, Any]:
    try:
        from scripts.orch import trace_reuse_index as tri
        guards = tri.lookup_counterexample_guards(targets)
        return {"classification": "UNCONFIRMED", "counterexampleGuards": guards}
    except Exception:
        return {"classification": "UNCONFIRMED", "counterexampleGuards": []}


def evaluate_stage1_scope(
    root: Path,
    *,
    ask: str = "",
    targets: list[str] | None = None,
    error_hint: str = "",
    own_task: str = "",
) -> dict[str, Any]:
    """Stage 1: Inspect current workspace scope, Git origin state, leases, and 7 Stage-2 triggers."""
    root = Path(root).resolve()
    norm_targets = [_norm_rel(t) for t in (targets or []) if _norm_rel(t)]
    target_states: list[dict[str, Any]] = []
    inactive_targets: list[str] = []
    missing_targets: list[str] = []

    for rel in norm_targets:
        low = rel.casefold()
        if low.startswith(INACTIVE_PREFIXES):
            inactive_targets.append(rel)
        fp = (root / rel).resolve()
        try:
            fp.relative_to(root)
            exists = fp.is_file() and not _is_sensitive_rel(rel)
        except ValueError:
            exists = False
        sha = _sha256_file(fp) if exists else None
        if not exists:
            missing_targets.append(rel)
        target_states.append({"path": rel, "exists": exists, "sha256": sha[:16] if sha else None})

    git_state = inspect_git_origin_state(root)
    ownership = _check_live_ownership(root, norm_targets, own_task=own_task)
    trace_info = _check_trace_reuse_safe(root, ask, norm_targets)

    # Check if any target path touches a drifted CDR entry or built-in counterexample guard
    drifted_cdrs_for_targets = [
        c for c in read_cdr_with_drift(root, ask="", targets=norm_targets) if c["freshness"] == "DRIFT"
    ]
    ce_guards = trace_info.get("counterexampleGuards") or []

    combined = f"{ask}\n{error_hint}".strip()
    triggers: list[str] = []
    if _C1_CONFLICT_RE.search(combined) or inactive_targets:
        triggers.append("C1_DIRECTIVE_DESIGN_CONFLICT")
    if error_hint.strip() or _C2_ERROR_RE.search(combined):
        triggers.append("C2_SIMILAR_PAST_ERROR")
    if _C3_REVERT_RE.search(combined) or drifted_cdrs_for_targets:
        triggers.append("C3_REPEATED_PATCH_REVERT")
    if _C4_TOOL_FAIL_RE.search(combined) or ce_guards:
        triggers.append("C4_RECURRING_TOOL_OR_TEST_FAILURE")
    from git_experience_recall import startup_recall_needed
    if _C5_RATIONALE_RE.search(combined) or startup_recall_needed(ask, ()):
        triggers.append("C5_OPAQUE_DESIGN_RATIONALE")
    if _C6_METRIC_RE.search(combined):
        triggers.append("C6_METRIC_REGRESSION_OR_CONFLICT")
    if ownership["conflicts"] or _C7_MULTI_AGENT_RE.search(combined):
        triggers.append("C7_MULTI_AGENT_CONFLICT_RISK")

    return {
        "stage": 1,
        "sufficient": len(triggers) == 0 and not missing_targets and bool(git_state.get("available")),
        "triggers": triggers,
        "targets": target_states,
        "inactiveTargets": inactive_targets,
        "missingTargets": missing_targets,
        "gitState": git_state,
        "ownership": ownership,
        "traceReuseClassification": trace_info.get("classification", "UNCONFIRMED"),
        "counterexampleGuardIds": [g.get("id") for g in ce_guards if isinstance(g, dict)],
        "driftedCdrIds": [c["id"] for c in drifted_cdrs_for_targets],
    }


def _match_guardrail_patterns(root: Path, combined: str, targets: list[str]) -> list[dict[str, Any]]:
    doc = _cached_json(root / PATTERNS_REL)
    if not isinstance(doc, dict) or not isinstance(doc.get("patterns"), list):
        return []
    tokens = {t.casefold() for t in _TOKEN_RE.findall(combined) if len(t) >= 3}
    norm_targets = [_norm_rel(t) for t in targets]
    hits: list[dict[str, Any]] = []
    for pat in doc["patterns"]:
        if not isinstance(pat, dict) or not pat.get("id"):
            continue
        rx_raw = str(pat.get("actionIntentRegex") or "")
        rx_hit = False
        if rx_raw:
            try:
                rx_hit = bool(re.search(rx_raw, combined, re.I))
            except re.error:
                rx_hit = False
        bindings = ((pat.get("sourceVersion") or {}).get("sourceBindings") or [])
        b_paths = [_norm_rel(str(b.get("path") or "")) for b in bindings if isinstance(b, dict)]
        resolved_in_source = False
        for b in bindings:
            if not isinstance(b, dict):
                continue
            res_sym = b.get("resolvedIfContainsSymbol")
            b_rel = _norm_rel(str(b.get("path") or ""))
            if res_sym and b_rel:
                bfp = (root / b_rel).resolve()
                try:
                    bfp.relative_to(root.resolve())
                    if bfp.is_file() and str(res_sym) in bfp.read_text(encoding="utf-8", errors="replace"):
                        resolved_in_source = True
                        break
                except (OSError, ValueError):
                    pass
        path_hit = any(_path_overlap(t, bp) for t in norm_targets for bp in b_paths)
        scope_hay = f"{pat.get('id')} {pat.get('title')} {pat.get('applicableScope')}".casefold()
        tok_hit = any(tok in scope_hay for tok in tokens) and len(tokens) >= 1
        if rx_hit or path_hit or (tok_hit and (pat.get("signalType") or "").startswith("S")):
            hits.append({
                "source": "guardrail-pattern",
                "id": pat["id"],
                "signalType": pat.get("signalType"),
                "title": redact_text(str(pat.get("title") or "")),
                "observedOutcome": redact_text(str(pat.get("observedOutcome") or "")),
                "recommendedAlternative": redact_text(str(pat.get("recommendedAlternative") or "")),
                "reconsiderWhen": redact_text(str(pat.get("reconsiderWhen") or "")),
                "exactIntentMatch": rx_hit and not resolved_in_source,
                "resolvedInSource": resolved_in_source,
                "pathMatch": path_hit,
            })
    hits.sort(key=lambda h: (not h["exactIntentMatch"], not h["pathMatch"], h["id"]))
    return hits[:4]


def _query_tool_lessons(root: Path, combined: str, limit: int = 3) -> list[dict[str, Any]]:
    doc = _cached_json(root / LESSONS_REL, max_bytes=4 * 1024 * 1024)
    if not isinstance(doc, dict) or not isinstance(doc.get("lessons"), list):
        return []
    tokens = {t.casefold() for t in _TOKEN_RE.findall(combined) if len(t) >= 2}
    if not tokens:
        return []
    scored: list[tuple[float, dict[str, Any]]] = []
    for row in doc["lessons"][:400]:
        if not isinstance(row, dict):
            continue
        hay = " ".join(str(row.get(k) or "") for k in ("situation", "tool", "command", "lesson", "taskType", "avoid")).casefold()
        hits = sum(1 for tok in tokens if tok in hay)
        if hits <= 0:
            continue
        conf = float(row.get("confidence") or 0.5)
        score = hits * (1.0 + 0.25 * min(conf, 2.0))
        scored.append((score, row))
    scored.sort(key=lambda x: x[0], reverse=True)
    out: list[dict[str, Any]] = []
    for sc, row in scored[:limit]:
        out.append({
            "source": "tool-learning-rag",
            "id": str(row.get("id") or ""),
            "tool": redact_text(str(row.get("best_tool") or row.get("tool") or "")),
            "situation": redact_text(str(row.get("situation") or ""))[:140],
            "avoid": redact_text(str(row.get("avoid") or ""))[:140],
            "score": round(sc, 2),
        })
    return out


def retrieve_stage2_scoped(
    root: Path,
    stage1: dict[str, Any],
    *,
    ask: str = "",
    targets: list[str] | None = None,
    error_hint: str = "",
    max_bytes: int = 1400,
    allow_git_fallback: bool = True,
) -> dict[str, Any]:
    """Stage 2: Bounded scoped recall across CDR (with DRIFT), HK catalog, CGP/CE, and lessons."""
    root = Path(root).resolve()
    norm_targets = [_norm_rel(t) for t in (targets or []) if _norm_rel(t)]
    combined = f"{ask}\n{error_hint}".strip()

    cdr_items = read_cdr_with_drift(root, ask=combined, targets=norm_targets)

    hk_items: list[dict[str, Any]] = []
    hk_warnings: list[dict[str, Any]] = []
    cat: dict[str, Any] = {"status": "unavailable"}
    try:
        import dev_knowledge_catalog as dkc
        cat = dkc.query_catalog(root, ask=combined[:260], targets=norm_targets[:4], limit=3, max_bytes=900)
        hk_items = list(cat.get("entries") or [])
        hk_warnings = list(cat.get("warnings") or [])
    except Exception:
        pass

    cgp_items = _match_guardrail_patterns(root, combined, norm_targets)

    ce_items: list[dict[str, Any]] = []
    try:
        from scripts.orch import trace_reuse_index as tri
        for g in tri.COUNTEREXAMPLE_GUARDS:
            g_targets = [_norm_rel(t) for t in (g.get("targets") or ())]
            if any(_path_overlap(t, gt) for t in norm_targets for gt in g_targets) or (
                str(g.get("id") or "").casefold() in combined.casefold()
            ):
                ce_items.append({
                    "source": "counterexample-guard",
                    "id": g["id"],
                    "failure": redact_text(str(g.get("failure") or "")),
                    "guard": redact_text(str(g.get("guard") or "")),
                    "test": str(g.get("test") or ""),
                })
    except Exception:
        pass

    lesson_items = _query_tool_lessons(root, combined, limit=2) if (
        "C4_RECURRING_TOOL_OR_TEST_FAILURE" in stage1["triggers"] or "C2_SIMILAR_PAST_ERROR" in stage1["triggers"]
    ) else []

    git_fallback_items: list[dict[str, Any]] = []
    git_attempted = False
    unavailable = []
    if cat.get("status") != "ok":
        unavailable.append("knowledge-catalog")
    if allow_git_fallback:
        try:
            import git_experience_recall as ger
            explicit = bool(ger.HISTORY_REQUEST.search(ask))
            sparse = (len(cdr_items) + len(hk_items) + len(cgp_items) + len(ce_items)) < 2
            drifted = any(e.get("sourceFreshness") in {"drifted", "deleted"} for e in hk_items[:1])
            if not ger.DRAFT_REQUEST.search(ask) and (
                explicit or drifted or (sparse and not ger.catalog_sufficient(cat))
            ):
                git_attempted = True
                ger_res = ger.recall(root, ask=combined[:240], targets=norm_targets[:4],
                                     limit=3, max_bytes=700, dedupe_provenance=True,
                                     catalog_result=cat, force_git=True)
                unavailable.extend(ger_res.get("unavailable") or [])
                git_fallback_items = [r for r in ger_res.get("entries") or []
                                      if r.get("source") != "knowledge-catalog"][:2]
        except Exception:
            unavailable.append("git")

    items: list[dict[str, Any]] = []
    for c in cdr_items:
        items.append({"kind": "cdr", "id": c["id"], "freshness": c["freshness"], "summary": c["summary"], "revalidateWhen": c["revalidateWhen"], "driftedSources": c["driftedSources"]})
    for w in hk_warnings:
        items.append({"kind": "hk-warning", "id": w.get("id"), "freshness": w.get("validityClass"), "summary": redact_text(str(w.get("warning") or ""))})
    for e in hk_items:
        items.append({
            "kind": "hk", "id": e.get("id"), "freshness": e.get("sourceFreshness"),
            "validity": e.get("validityClass"), "reliability": e.get("reliabilityTier"),
            "reports": e.get("reports", []), "commits": e.get("commits", []),
            "nextCheck": redact_text(str(e.get("revalidateWhen") or "")),
            "summary": redact_text(str(e.get("summary") or e.get("title") or "")),
        })
    for g in cgp_items:
        items.append({"kind": "cgp", "id": g["id"], "signalType": g["signalType"], "summary": g["title"], "alternative": g["recommendedAlternative"]})
    for ce in ce_items:
        items.append({"kind": "ce", "id": ce["id"], "summary": ce["failure"], "guard": ce["guard"]})
    for ls in lesson_items:
        items.append({"kind": "lesson", "id": ls["id"], "tool": ls["tool"], "summary": ls["situation"]})
    for gf in git_fallback_items:
        items.append({
            "kind": "git-experience", "id": str(gf.get("ref") or ""),
            "freshness": gf.get("sourceFreshness"), "targetFreshness": gf.get("targetFreshness"),
            "verificationScope": gf.get("verificationScope"), "reports": gf.get("reports", []),
            "decision": gf.get("decision"), "pitfall": gf.get("pitfall"),
            "nextCheck": gf.get("followUp"), "summary": redact_text(str(gf.get("summary") or "")),
        })

    # Enforce strict UTF-8 byte cap without letting one oversized entry block later compact items
    budget = max(400, int(max_bytes))
    trimmed: list[dict[str, Any]] = []
    for it in items:
        it = {k: v for k, v in it.items() if v not in (None, "", [])}
        cand = [*trimmed, it]
        if len(json.dumps(cand, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) <= budget:
            trimmed = cand
        elif not trimmed:
            slim = dict(it)
            if "summary" in slim:
                slim["summary"] = slim["summary"][:120]
            if len(json.dumps([slim], ensure_ascii=False, separators=(",", ":")).encode("utf-8")) <= budget:
                trimmed = [slim]

    drifted_ids = [c["id"] for c in cdr_items if c["freshness"] == "DRIFT"]
    contradiction_reasons: list[str] = []
    if drifted_ids:
        contradiction_reasons.append(f"drifted_cdr:{','.join(drifted_ids)}")
    if error_hint.strip() and not trimmed:
        contradiction_reasons.append("unresolved_error_zero_stage2_hits")
    if cgp_items and any(c.get("exactIntentMatch") for c in cgp_items):
        contradiction_reasons.append("active_directive_pattern_conflict")

    return {
        "stage": 2,
        "triggers": stage1["triggers"],
        "items": trimmed,
        "totalMatchedBeforeCap": len(items),
        "driftedCdrIds": drifted_ids,
        "crossSourceContradiction": bool(contradiction_reasons),
        "contradictionReasons": contradiction_reasons,
        "usedGitFallback": git_attempted,
        "unavailable": list(dict.fromkeys(unavailable)),
    }


def _scan_recent_codex_journals(root: Path, tokens: set[str], targets: list[str], limit_files: int = 48) -> list[dict[str, Any]]:
    base = root / "data" / "agent-handoff" / "codex-autonomy"
    if not base.is_dir():
        return []
    candidates: list[tuple[float, Path]] = []
    base_res = base.resolve()
    try:
        for d in base.iterdir():
            if d.is_symlink():
                continue
            jf = d / "journal.json"
            if not jf.is_symlink() and jf.is_file():
                try:
                    jf.resolve().relative_to(base_res)
                    candidates.append((jf.stat().st_mtime, jf))
                except (OSError, ValueError):
                    continue
    except OSError:
        return []
    candidates.sort(key=lambda x: x[0], reverse=True)
    matches: list[dict[str, Any]] = []
    for _, jf in candidates[:limit_files]:
        doc = _cached_json(jf, max_bytes=256 * 1024)
        if not isinstance(doc, dict):
            continue
        scope = [_norm_rel(str(p)) for p in (doc.get("plannedScope") or [])]
        purpose = str(doc.get("purpose") or "")
        tid = str(doc.get("taskId") or "")
        path_hit = any(_path_overlap(t, sp) for t in targets for sp in scope)
        tok_hit = any(tok in (purpose + " " + tid + " " + " ".join(scope)).casefold() for tok in tokens)
        if path_hit or tok_hit:
            raw_res = doc.get("result")
            safe_res = raw_res if isinstance(raw_res, (str, bool, int, float)) or raw_res is None else str(raw_res)[:60]
            matches.append({
                "taskId": tid,
                "agent": str(doc.get("agent") or ""),
                "status": str(doc.get("status") or ""),
                "result": redact_text(str(safe_res))[:40] if safe_res is not None else None,
                "purpose": redact_text(purpose)[:120],
                "updatedAtUtc": str(doc.get("updatedAtUtc") or ""),
            })
            if len(matches) >= 5:
                break
    return matches


def _scan_recent_agy_campaigns(root: Path, tokens: set[str], targets: list[str], limit_files: int = 24) -> list[dict[str, Any]]:
    base = root / "data" / "agent-handoff" / "agy-campaigns"
    if not base.is_dir():
        return []
    candidates: list[tuple[float, Path]] = []
    base_res = base.resolve()
    try:
        for d in base.iterdir():
            if d.is_symlink():
                continue
            cf = d / "campaign.json"
            if not cf.is_symlink() and cf.is_file():
                try:
                    cf.resolve().relative_to(base_res)
                    candidates.append((cf.stat().st_mtime, cf))
                except (OSError, ValueError):
                    continue
    except OSError:
        return []
    candidates.sort(key=lambda x: x[0], reverse=True)
    matches: list[dict[str, Any]] = []
    for _, cf in candidates[:limit_files]:
        doc = _cached_json(cf, max_bytes=512 * 1024)
        if not isinstance(doc, dict):
            continue
        cid = str(doc.get("campaignId") or cf.parent.name)
        goal = str(doc.get("goal") or "")
        hay = (cid + " " + goal + " " + json.dumps(doc.get("allowedPaths") or doc.get("targetPaths") or [], ensure_ascii=False)).casefold()
        path_hit = any(_norm_rel(t).casefold() in hay for t in targets)
        tok_hit = any(tok in hay for tok in tokens)
        if path_hit or tok_hit:
            matches.append({
                "campaignId": cid,
                "status": str(doc.get("status") or ""),
                "executionOwner": str(doc.get("executionOwner") or ""),
                "goal": redact_text(goal)[:120],
                "updatedAtUtc": str(doc.get("updatedAtUtc") or ""),
            })
            if len(matches) >= 5:
                break
    return matches


def escalate_stage3_cross_source(
    root: Path,
    stage1: dict[str, Any],
    stage2: dict[str, Any],
    *,
    ask: str = "",
    targets: list[str] | None = None,
    error_hint: str = "",
) -> dict[str, Any]:
    """Stage 3: Bounded 3-source reconciliation (Codex + Antigravity + GitHub/Git) with active-source primacy."""
    root = Path(root).resolve()
    norm_targets = [_norm_rel(t) for t in (targets or []) if _norm_rel(t)]
    tokens = {t.casefold() for t in _TOKEN_RE.findall(f"{ask} {error_hint}") if len(t) >= 3}

    codex_journals = _scan_recent_codex_journals(root, tokens, norm_targets)
    agy_campaigns = _scan_recent_agy_campaigns(root, tokens, norm_targets)

    lineage_doc = _cached_json(root / LINEAGE_REL, max_bytes=1024 * 1024)
    lineage_summary = {}
    if isinstance(lineage_doc, dict):
        lineage_summary = {
            "baseCommit": lineage_doc.get("baseCommit"),
            "refs": lineage_doc.get("refs"),
            "mayToOctSignalTotal": lineage_doc.get("mayToOctSignalTotal"),
        }

    drifted_cdrs = stage2.get("driftedCdrIds") or []
    if drifted_cdrs or (stage2.get("contradictionReasons")):
        recon_status = "CONFLICT"
    elif codex_journals or agy_campaigns:
        recon_status = "ALIGNED"
    else:
        recon_status = "INSUFFICIENT_EVIDENCE"

    return {
        "stage": 3,
        "reconciliationStatus": recon_status,
        "activeSourcePrimacy": True,
        "authorityOrder": ["live_active_source", "verified_tests_and_leases", "cross_source_history_advisory"],
        "contradictionReasons": stage2.get("contradictionReasons") or [],
        "sources": {
            "codexDesktop": {
                "journalMatches": codex_journals,
                "scannedMaxFiles": 48,
            },
            "antigravityDesktop": {
                "campaignMatches": agy_campaigns,
                "scannedMaxFiles": 24,
            },
            "githubAndGit": {
                "liveGitState": stage1["gitState"],
                "lineageSummary": lineage_summary,
                "driftedCdrIds": stage2.get("driftedCdrIds") or [],
            },
        },
        "recommendation": (
            "현행 활성 소스 및 SHA-256 상태를 최우선 진실로 채택하고, "
            "DRIFT 상태인 과거 판단(CDR)은 해당 revalidateWhen 조건이 충족될 때만 재검증하라."
        ),
    }


def conditional_recall(
    root: Path,
    *,
    ask: str = "",
    targets: list[str] | None = None,
    error_hint: str = "",
    own_task: str = "",
    max_bytes: int = 1400,
    force_stage2: bool = False,
    force_stage3: bool = False,
    allow_git_fallback: bool = True,
) -> dict[str, Any]:
    """Execute 3-stage conditional recall, stopping at Stage 1 whenever current scope is sufficient."""
    t0 = time.perf_counter()
    root = Path(root).resolve()
    norm_targets = [_norm_rel(t) for t in (targets or []) if _norm_rel(t)]
    s1 = evaluate_stage1_scope(root, ask=ask, targets=norm_targets, error_hint=error_hint, own_task=own_task)

    if s1["sufficient"] and not force_stage2 and not force_stage3:
        return {
            "schema": SCHEMA,
            "stageReached": 1,
            "sufficient": True,
            "historicalScans": 0,
            "stage1": s1,
            "stage2": None,
            "stage3": None,
            "elapsedMs": round((time.perf_counter() - t0) * 1000.0, 3),
        }

    s2 = retrieve_stage2_scoped(
        root,
        s1,
        ask=ask,
        targets=norm_targets,
        error_hint=error_hint,
        max_bytes=max_bytes,
        allow_git_fallback=allow_git_fallback,
    )
    if not s2["crossSourceContradiction"] and not force_stage3:
        return {
            "schema": SCHEMA,
            "stageReached": 2,
            "sufficient": False,
            "historicalScans": 1,
            "stage1": s1,
            "stage2": s2,
            "stage3": None,
            "elapsedMs": round((time.perf_counter() - t0) * 1000.0, 3),
        }

    s3 = escalate_stage3_cross_source(root, s1, s2, ask=ask, targets=norm_targets, error_hint=error_hint)
    return {
        "schema": SCHEMA,
        "stageReached": 3,
        "sufficient": False,
        "historicalScans": 2,
        "stage1": s1,
        "stage2": s2,
        "stage3": s3,
        "elapsedMs": round((time.perf_counter() - t0) * 1000.0, 3),
    }


def _as_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        return val.strip().lower() in ("1", "true", "yes", "on")
    return False


def score_pattern_priority(entry: dict[str, Any]) -> dict[str, Any]:
    """Score a failure/decision pattern across 7 weighted factors with anti-recency & anti-single-failure guards."""
    def _clamp(val: Any, default: float = 0.5) -> float:
        try:
            f = float(val)
        except (TypeError, ValueError):
            return default
        return max(0.0, min(1.0, f))

    factors = entry.get("priorityFactors") if isinstance(entry.get("priorityFactors"), dict) else entry
    weights = {
        "usageFrequency": 0.16,
        "failureRecurrence": 0.18,
        "blastRadius": 0.16,
        "contradictionSeverity": 0.14,
        "reworkCost": 0.14,
        "crossFeatureRipple": 0.10,
        "evidenceReliabilityFreshness": 0.12,
    }
    raw_scores = {k: _clamp(factors.get(k), 0.5) for k in weights}
    weighted_0_100 = round(sum(raw_scores[k] * w for k, w in weights.items()) * 100.0, 2)

    verified = _as_bool(entry.get("verified")) or entry.get("reliabilityTier") in ("commit-verified", "test-verified")
    occurrences = int(entry.get("occurrenceCount") or entry.get("occurrences") or (2 if verified else 1))

    # Guard against recency bias and single-failure over-blocking:
    # A single occurrence (even verified) or unverified entries never auto-block.
    capped = False
    if occurrences < 2 and not verified:
        if weighted_0_100 > 45.0:
            weighted_0_100 = 45.0
            capped = True
        lifecycle = "provisional"
        auto_block_eligible = False
    elif not verified:
        lifecycle = "active_candidate"
        auto_block_eligible = False
    elif occurrences < 2:
        lifecycle = "active_verified"
        auto_block_eligible = False
    else:
        lifecycle = "active_verified"
        auto_block_eligible = weighted_0_100 >= 60.0

    return {
        "id": str(entry.get("id") or "unknown"),
        "score": weighted_0_100,
        "lifecycleState": lifecycle,
        "autoBlockEligible": auto_block_eligible,
        "singleFailureCapped": capped,
        "factors": raw_scores,
        "refreshWhen": redact_text(str(entry.get("refreshOrRetireWhen") or entry.get("reconsiderWhen") or "Re-check when target source SHA or test baseline changes")),
    }


def route_storage_destination(entry: dict[str, Any]) -> dict[str, Any]:
    """Route knowledge without duplication into the single canonical store among 5 roles."""
    verified = _as_bool(entry.get("verified"))
    occurrences = int(entry.get("occurrenceCount") or entry.get("occurrences") or (2 if verified else 1))
    kind = str(entry.get("kind") or "").casefold()

    if not verified and occurrences < 2:
        dest = "session_log"
        reason = "unverified_single_occurrence_stays_in_session_log"
    elif verified and (kind in ("architectural_invariant", "policy", "pin") or entry.get("projectWideConstraint")):
        dest = "project_rule"
        reason = "project_wide_design_or_change_constraint"
    elif verified and (kind in ("procedure", "workflow", "runbook") or entry.get("reusableProcedure")):
        dest = "skill"
        reason = "reusable_execution_procedure_with_triggers"
    elif verified and (kind in ("commit_evidence", "repro_report", "source_metric") or entry.get("commitSha")):
        dest = "github_record"
        reason = "source_commit_and_reproducible_verification_evidence"
    elif verified:
        dest = "memory"
        reason = "reusable_judgment_criterion_with_apply_and_counter_conditions"
    else:
        dest = "session_log"
        reason = "unverified_candidate_remains_in_session_log_until_verified"

    return {
        "destination": dest,
        "reason": reason,
        "pointerOnlyInSiblings": True,
        "applyWhen": redact_text(str(entry.get("applyWhen") or entry.get("occurrenceCondition") or "When scope matches target anchors")),
        "doNotApplyWhen": redact_text(str(entry.get("doNotApplyWhen") or entry.get("revalidateWhen") or "When revalidateWhen trigger is met or source is resolved")),
    }


def run_benchmark(root: Path = REPO_ROOT) -> dict[str, Any]:
    """Compare unconditional cold recall vs 3-stage conditional recall on representative cases."""
    root = Path(root).resolve()
    clean_ask = "README.md typo cleanup"
    t0 = time.perf_counter()
    s1_res = conditional_recall(root, ask=clean_ask, targets=["README.md"])
    s1_ms = round((time.perf_counter() - t0) * 1000.0, 3)

    t1 = time.perf_counter()
    s2_res = conditional_recall(root, ask="Why was bm25 weighted-rrf kept?", targets=["var/rag-fusion-1212-2651/BM25.ko.md"], allow_git_fallback=False)
    s2_ms = round((time.perf_counter() - t1) * 1000.0, 3)

    t2 = time.perf_counter()
    s3_res = conditional_recall(
        root,
        ask="Check CDR-03 claim-grounding and CDR-08 fair-share drift",
        targets=["scripts/devin_fleet_progress.py"],
        error_hint="DRIFT detected",
    )
    s3_ms = round((time.perf_counter() - t2) * 1000.0, 3)

    return {
        "schema": "awx.conditional-memory-benchmark.v1",
        "stage1CleanSkip": {
            "stageReached": s1_res["stageReached"],
            "historicalScans": s1_res["historicalScans"],
            "elapsedMs": s1_ms,
        },
        "stage2ScopedRecall": {
            "stageReached": s2_res["stageReached"],
            "triggers": (s2_res.get("stage2") or {}).get("triggers"),
            "itemCount": len(((s2_res.get("stage2") or {}).get("items") or [])),
            "elapsedMs": s2_ms,
        },
        "stage3CrossSource": {
            "stageReached": s3_res["stageReached"],
            "driftedCdrIds": (s3_res.get("stage2") or {}).get("driftedCdrIds"),
            "activeSourcePrimacy": (s3_res.get("stage3") or {}).get("activeSourcePrimacy"),
            "elapsedMs": s3_ms,
        },
    }


def format_compact_card(res: dict[str, Any], max_bytes: int = 1200) -> str:
    s1 = res.get("stage1") or {}
    s2 = res.get("stage2") or {}
    s3 = res.get("stage3") or {}
    lines = [
        f"[조건부 기억 회수 Stage {res.get('stageReached')}] sufficient={res.get('sufficient')} scans={res.get('historicalScans')} ({res.get('elapsedMs')}ms)",
        f"- Git: branch={s1.get('gitState', {}).get('branch')} unpushed={s1.get('gitState', {}).get('unpushedLocalHead')}",
    ]
    if s1.get("triggers"):
        lines.append(f"- Triggers: {', '.join(s1['triggers'])}")
    for it in (s2.get("items") or [])[:4]:
        lines.append(f"- [{it.get('kind')}:{it.get('id')}] {it.get('summary', '')[:110]}")
    if s3:
        lines.append(f"- Stage3 primacy={s3.get('activeSourcePrimacy')} drifted={s2.get('driftedCdrIds')}")
    return _clip_utf8("\n".join(lines), max_bytes)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="3-stage conditional cross-source memory router")
    sub = ap.add_subparsers(dest="command", required=True)

    rc = sub.add_parser("recall", help="Run 3-stage conditional memory recall")
    rc.add_argument("--root", type=Path, default=REPO_ROOT)
    rc.add_argument("--ask", default="")
    rc.add_argument("--target", action="append", default=[])
    rc.add_argument("--error", default="")
    rc.add_argument("--own-task", default="")
    rc.add_argument("--max-bytes", type=int, default=1400)
    rc.add_argument("--force-stage2", action="store_true")
    rc.add_argument("--force-stage3", action="store_true")
    rc.add_argument("--no-git-fallback", action="store_true")
    rc.add_argument("--compact", action="store_true")
    rc.add_argument("--json", action="store_true")

    ca = sub.add_parser("cross-analyze", help="Force bounded 3-source Codex/AGY/GitHub cross-analysis")
    ca.add_argument("--root", type=Path, default=REPO_ROOT)
    ca.add_argument("--ask", default="")
    ca.add_argument("--target", action="append", default=[])
    ca.add_argument("--error", default="")
    ca.add_argument("--json", action="store_true")

    sp = sub.add_parser("score-patterns", help="Score CGP patterns by 7 factors & storage destination")
    sp.add_argument("--root", type=Path, default=REPO_ROOT)
    sp.add_argument("--json", action="store_true")

    bm = sub.add_parser("benchmark", help="Measure Stage 1/2/3 latency and scan reduction")
    bm.add_argument("--root", type=Path, default=REPO_ROOT)
    bm.add_argument("--json", action="store_true")
    return ap


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdio()
    args = build_parser().parse_args(argv)
    if args.command == "recall":
        res = conditional_recall(
            args.root.resolve(),
            ask=args.ask,
            targets=args.target,
            error_hint=args.error,
            own_task=args.own_task,
            max_bytes=args.max_bytes,
            force_stage2=args.force_stage2,
            force_stage3=args.force_stage3,
            allow_git_fallback=not args.no_git_fallback,
        )
        if args.compact and not args.json:
            print(format_compact_card(res, max_bytes=args.max_bytes))
        else:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if args.command == "cross-analyze":
        res = conditional_recall(
            args.root.resolve(),
            ask=args.ask,
            targets=args.target,
            error_hint=args.error,
            force_stage2=True,
            force_stage3=True,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if args.command == "score-patterns":
        doc = _cached_json(args.root.resolve() / PATTERNS_REL) or {}
        scored = []
        for pat in doc.get("patterns") or []:
            if isinstance(pat, dict):
                scored.append({
                    **score_pattern_priority(pat),
                    "storage": route_storage_destination(pat),
                })
        scored.sort(key=lambda x: x["score"], reverse=True)
        print(json.dumps({"schema": "awx.pattern-priority.v1", "count": len(scored), "patterns": scored}, ensure_ascii=False, indent=2))
        return 0
    if args.command == "benchmark":
        res = run_benchmark(args.root.resolve())
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
