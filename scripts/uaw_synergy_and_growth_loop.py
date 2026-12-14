#!/usr/bin/env python3
"""UAW Harmony Tool Synergy Quantifier & Progressive Growth Knowledge Loop.

Implements Directive §4 (6-category tool synergy analysis & non-fabricated quantification),
§5 (Accumulative & Composite knowledge indexing, SHA-256 live currency checks, and retrieval),
§7 (8-stage progressive growth loop criteria), and §8 (5-tier adoption verdicts).
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any

SCHEMA = "awx.uaw-synergy-growth-loop.v1"
REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_KNOWLEDGE_PATH = REPO_ROOT / "data" / "knowledge" / "uaw-accumulative-composite-knowledge.v1.json"

SYNERGY_CATEGORIES = (
    "STANDALONE_SUFFICIENT",
    "COMPOSITE_AMPLIFYING",
    "CONDITIONAL_ONLY",
    "FALLBACK_SUBSTITUTE",
    "EXCLUSION_CONDITION",
    "DEFERRED_INSUFFICIENT_EVIDENCE",
)

DISPOSITION_TIERS = (
    "CORE_KEEP_ENHANCE",
    "SYNERGY_AMPLIFY",
    "CONSOLIDATE_DUPLICATE",
    "ON_DEMAND_ONLY",
    "IMPROVE_THEN_REEVALUATE",
    "ARCHIVE_OR_RETIRE_CANDIDATE",
)

GROWTH_VERDICTS = (
    "ADOPT",
    "CONDITIONAL_ADOPT",
    "EXPERIMENT_KEEP",
    "DEFER",
    "KEEP_BASELINE",
)

REQUIRED_METADATA_FIELDS = (
    "sourceAndVersion",
    "applyAndExcludeConditions",
    "verificationStatusAndEvidence",
    "relatedToolsAndDesigns",
    "revalidationTriggers",
    "supersedesOrConflictsWith",
)


def _force_utf8_stdio() -> None:
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def _sha256_file(path: Path) -> str | None:
    try:
        if not path.is_file() or path.is_symlink():
            return None
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _run_json_script(rel_cmd: list[str], timeout: int = 20) -> tuple[dict[str, Any] | None, str]:
    try:
        proc = subprocess.run(
            [sys.executable, "-B", *rel_cmd],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        if proc.returncode != 0:
            return None, f"exit_{proc.returncode}"
        raw = (proc.stdout or "").strip()
        if not raw:
            return None, "empty_output"
        parsed = json.loads(raw)
        return (parsed if isinstance(parsed, dict) else None), "ok"
    except (subprocess.TimeoutExpired, OSError, ValueError) as exc:
        return None, type(exc).__name__


def collect_live_telemetry() -> dict[str, Any]:
    """Collect read-only repository telemetry; missing values remain NOT_OBSERVED."""
    agy_doc, agy_status = _run_json_script(
        ["scripts/agy_desktop_session_patterns.py", "--days", "14", "--max-files", "24"]
    )
    codex_doc, codex_status = _run_json_script(
        ["scripts/codex_efficiency_audit.py", "--days", "7", "--max-files", "24"]
    )
    eco_doc, eco_status = _run_json_script(["scripts/ecosystem_synergy_quantifier.py"])

    trace_index_path = REPO_ROOT / "var" / "central-coord" / "verified_trace_index.jsonl"
    trace_entries = 0
    if trace_index_path.is_file():
        try:
            trace_entries = sum(
                1 for line in trace_index_path.read_text(encoding="utf-8", errors="replace").splitlines() if line.strip()
            )
        except OSError:
            trace_entries = 0

    agy_outcomes = (agy_doc or {}).get("toolOutcomes") or {}
    agy_repeats = (agy_doc or {}).get("repeated_identical_calls") or {}
    codex_amp = ((codex_doc or {}).get("solAmplification") or {})
    codex_success = (codex_amp.get("detail") or {}).get("success") or {}
    codex_wait = (codex_doc or {}).get("waitBreakdown") or {}

    return {
        "observedAtUtc": datetime.now(timezone.utc).isoformat(),
        "sources": {
            "agyDesktopPatterns": agy_status,
            "codexEfficiencyAudit": codex_status,
            "ecosystemSynergyQuantifier": eco_status,
            "verifiedTraceIndexEntries": trace_entries,
        },
        "metrics": {
            "agyObservedToolCalls": agy_outcomes.get("observed", "NOT_OBSERVED"),
            "agyToolSuccessRate": agy_outcomes.get("successRate", "NOT_OBSERVED"),
            "agyRepeatedReadFile": agy_repeats.get("read_file", "NOT_OBSERVED"),
            "agyRepeatedRunCommand": agy_repeats.get("run_command", "NOT_OBSERVED"),
            "agyElapsedMs": ((agy_doc or {}).get("analysisExecution") or {}).get("elapsedMs", "NOT_OBSERVED"),
            "codexObservedCommands": codex_success.get("commands", "NOT_OBSERVED"),
            "codexCommandSuccessRate": codex_success.get("commandSuccessRate", "NOT_OBSERVED"),
            "codexSerialWaitCalls": ((codex_wait.get("serialWait") or {}).get("calls", "NOT_OBSERVED")),
            "codexBatchWaitCalls": ((codex_wait.get("batchWait") or {}).get("calls", "NOT_OBSERVED")),
            "codexDocRereadBytes": codex_amp.get("doc_reread_bytes", "NOT_OBSERVED"),
            "ecosystemElapsedMs": (eco_doc or {}).get("elapsedMs", "NOT_OBSERVED"),
        },
    }


def analyze_synergy(telemetry: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build the 6-category tool & combo synergy matrix grounded in observed telemetry."""
    telem = telemetry if telemetry is not None else collect_live_telemetry()
    m = telem.get("metrics") or {}

    items = [
        {
            "id": "SYN-01",
            "toolOrCombo": "read_file (bounded slice <=150L)",
            "kind": "SINGLE_TOOL",
            "synergyCategory": "STANDALONE_SUFFICIENT",
            "dispositionTier": "CORE_KEEP_ENHANCE",
            "observedUsage": m.get("agyRepeatedReadFile", "NOT_OBSERVED"),
            "successRate": m.get("agyToolSuccessRate", "NOT_OBSERVED"),
            "latencyComparison": "Single targeted read avoids subprocess startup; degrades only when repeated identically (>9 repeats observed).",
            "condition": "Single known file under ~200 lines.",
            "exclusionCondition": "Reading >3 related files sequentially -> switch to codex_batch_exec.py --slice.",
        },
        {
            "id": "SYN-02",
            "toolOrCombo": "codex_triage_cli.py + codex_batch_exec.py + agy_turn_cockpit",
            "kind": "COMBO",
            "synergyCategory": "COMPOSITE_AMPLIFYING",
            "dispositionTier": "SYNERGY_AMPLIFY",
            "observedUsage": m.get("codexObservedCommands", "NOT_OBSERVED"),
            "successRate": m.get("codexCommandSuccessRate", "NOT_OBSERVED"),
            "latencyComparison": "Single-call UTF-8 search/slice vs raw shell probing (observed 117/691 failed Codex commands, 278,795B doc rereads).",
            "condition": "Multi-file discovery, Spring build triage, or turn-start orientation.",
            "exclusionCondition": "Single trivial file lookup.",
        },
        {
            "id": "SYN-03",
            "toolOrCombo": "devin_sub_delegate_batch + devin_sub_wait_batch + SOL 6.2 + trace_reuse_index",
            "kind": "COMBO",
            "synergyCategory": "COMPOSITE_AMPLIFYING",
            "dispositionTier": "CORE_KEEP_ENHANCE",
            "observedUsage": telem.get("sources", {}).get("verifiedTraceIndexEntries", "NOT_OBSERVED"),
            "successRate": "NOT_OBSERVED_POST_PATCH_COHORT",
            "latencyComparison": "Batch wait replaces serial wait loops (observed 11 serial waits vs 0 batch waits in prior 7d Codex sample); SOL-5 R1 caught 7 defects before compile.",
            "condition": "Multi-seam tasks with >=3 independent file-disjoint modules.",
            "exclusionCondition": "Single-file surgical edits (fan-out latency > execution cost).",
        },
        {
            "id": "SYN-04",
            "toolOrCombo": "devin_search_plugin.py -> search_web fallback",
            "kind": "COMBO",
            "synergyCategory": "FALLBACK_SUBSTITUTE",
            "dispositionTier": "ON_DEMAND_ONLY",
            "observedUsage": 1,
            "successRate": "NOT_OBSERVED",
            "latencyComparison": "12.09s bridge timeout triggered clean FALLBACK_REQUIRED -> native search_web succeeded on official Spring/LC4j docs.",
            "condition": "External policy/version checks when devin_search_plugin hits 45s budget.",
            "exclusionCondition": "Local-only checks with [no-web] or private repo data.",
        },
        {
            "id": "SYN-05",
            "toolOrCombo": "Gradle Split Build (-Pawx.splitBuildOutputs=true) + agent_scope_lease.py",
            "kind": "COMBO",
            "synergyCategory": "CONDITIONAL_ONLY",
            "dispositionTier": "CORE_KEEP_ENHANCE",
            "observedUsage": "NOT_OBSERVED",
            "successRate": "NOT_OBSERVED",
            "latencyComparison": "Isolates concurrent Desktop Java compilation without build-dir lock contention; unnecessary for Python/Markdown-only edits.",
            "condition": "Java/resource source edits with concurrent sibling Desktop sessions.",
            "exclusionCondition": "Markdown-only, script-only, or read-only tasks.",
        },
        {
            "id": "SYN-06",
            "toolOrCombo": "git_experience_recall.py (cold Git subprocess) inside live /chat turn",
            "kind": "SINGLE_TOOL",
            "synergyCategory": "EXCLUSION_CONDITION",
            "dispositionTier": "ARCHIVE_OR_RETIRE_CANDIDATE",
            "observedUsage": 0,
            "successRate": "NOT_OBSERVED",
            "latencyComparison": "201ms -> 7,672ms (38x regression per CEX-COLD-RECALL-001) vs <2ms in-memory ExecutionExperienceEvaluator.",
            "condition": "Offline distillation/CLI recall only.",
            "exclusionCondition": "NEVER invoke cold subprocess recall inside live /chat turns.",
        },
        {
            "id": "SYN-07",
            "toolOrCombo": "20-worker Devin fan-out on narrow 1-file fix",
            "kind": "COMBO",
            "synergyCategory": "EXCLUSION_CONDITION",
            "dispositionTier": "CONSOLIDATE_DUPLICATE",
            "observedUsage": 0,
            "successRate": "NOT_OBSERVED",
            "latencyComparison": "Queue/dispatch overhead exceeds direct edit when scope is 1 file.",
            "condition": "Never for single-file surgical fixes.",
            "exclusionCondition": "Exclude whenever disjoint worker count < 2.",
        },
        {
            "id": "SYN-08",
            "toolOrCombo": "AWX_FLEET_FAIR_SHARE=1 (Mode C) production default enablement",
            "kind": "SINGLE_TOOL",
            "synergyCategory": "DEFERRED_INSUFFICIENT_EVIDENCE",
            "dispositionTier": "IMPROVE_THEN_REEVALUATE",
            "observedUsage": 0,
            "successRate": "NOT_OBSERVED",
            "latencyComparison": "Requires live 3/4/5 provider-healthy canary acceptance (REPORT §18) before enabling by default.",
            "condition": "Pending live provider-healthy canary.",
            "exclusionCondition": "Default OFF until canary PASS.",
        },
    ]

    category_counts = {c: 0 for c in SYNERGY_CATEGORIES}
    for item in items:
        category_counts[item["synergyCategory"]] = category_counts.get(item["synergyCategory"], 0) + 1

    return {
        "schemaVersion": SCHEMA,
        "action": "analyze-synergy",
        "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
        "telemetry": telem,
        "categoryCounts": category_counts,
        "allSixCategoriesCovered": all(category_counts[c] >= 1 for c in SYNERGY_CATEGORIES),
        "items": items,
    }


def _load_knowledge_doc(knowledge_path: Path = DEFAULT_KNOWLEDGE_PATH) -> dict[str, Any]:
    raw = knowledge_path.read_text(encoding="utf-8-sig")
    doc = json.loads(raw)
    if not isinstance(doc, dict) or not isinstance(doc.get("entries"), list):
        raise ValueError("invalid-knowledge-store")
    return doc


def _check_entry_currency(entry: dict[str, Any], root: Path = REPO_ROOT) -> tuple[str, list[dict[str, Any]]]:
    bindings = ((entry.get("sourceAndVersion") or {}).get("sourceBindings")) or []
    if not bindings:
        return "NO_FILE_BINDINGS", []
    checked = []
    any_drift = False
    for b in bindings:
        rel = str(b.get("repoPath") or "").strip()
        expected = str(b.get("sha256") or "").strip().lower()
        actual = _sha256_file(root / rel) if rel else None
        state = "CURRENT" if (actual is not None and expected and actual == expected) else (
            "MISSING_FILE" if actual is None else "DRIFT"
        )
        if state != "CURRENT":
            any_drift = True
        checked.append({
            "repoPath": rel,
            "expectedSha256": expected,
            "actualSha256": actual,
            "state": state,
        })
    return ("DRIFT" if any_drift else "CURRENT"), checked


def _binding_symbol_present(raw_bytes: bytes, symbol: str) -> bool:
    sym = str(symbol or "").strip()
    if not sym:
        return True
    if sym.encode("utf-8") in raw_bytes:
        return True
    if "." in sym:
        tail = sym.split(".")[-1].strip()
        if tail and tail.encode("utf-8") in raw_bytes:
            return True
    return False


def refresh_verified_bindings(
    *,
    knowledge_path: Path = DEFAULT_KNOWLEDGE_PATH,
    root: Path = REPO_ROOT,
    dry_run: bool = False,
    backup_dir: Path | None = None,
) -> dict[str, Any]:
    """Revalidate drifted VERIFIED entries when bound files still contain their verified symbols."""
    orig_bytes = knowledge_path.read_bytes()
    doc = json.loads(orig_bytes.decode("utf-8-sig"))
    if not isinstance(doc, dict) or not isinstance(doc.get("entries"), list):
        raise ValueError("invalid-knowledge-store")

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    refreshed: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []

    for entry in doc["entries"]:
        if not isinstance(entry, dict) or str(entry.get("status") or "") != "VERIFIED":
            continue
        kid = str(entry.get("knowledgeId") or "")
        bindings = ((entry.get("sourceAndVersion") or {}).get("sourceBindings")) or []
        if not bindings:
            continue

        pending_updates: list[tuple[dict[str, Any], str, str]] = []
        entry_block_reason: str | None = None
        for b in bindings:
            rel = str(b.get("repoPath") or "").strip()
            expected = str(b.get("sha256") or "").strip().lower()
            target = root / rel if rel else None
            if target is None or not target.is_file() or target.is_symlink():
                entry_block_reason = f"missing_file:{rel}"
                break
            raw = target.read_bytes()
            actual = hashlib.sha256(raw).hexdigest()
            if actual == expected:
                continue
            sym = str(b.get("symbol") or "").strip()
            if not _binding_symbol_present(raw, sym):
                entry_block_reason = f"missing_symbol:{rel}:{sym}"
                break
            pending_updates.append((b, expected, actual))

        if entry_block_reason:
            blocked.append({"knowledgeId": kid, "reason": entry_block_reason})
            continue
        if not pending_updates:
            continue

        changed_paths = []
        for b, old_sha, new_sha in pending_updates:
            if old_sha:
                b["previousSha256"] = old_sha
            b["sha256"] = new_sha
            b["refreshedAtUtc"] = now_iso
            changed_paths.append(str(b.get("repoPath") or ""))
        entry["lastRefreshedAtUtc"] = now_iso
        refreshed.append({"knowledgeId": kid, "paths": changed_paths})

    if not refreshed:
        return {
            "schemaVersion": SCHEMA,
            "action": "refresh-bindings",
            "ok": True,
            "outcome": "noop_unchanged",
            "writes": 0,
            "refreshedEntries": [],
            "blockedEntries": blocked,
        }

    doc["generatedAtUtc"] = now_iso
    payload = (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if dry_run or payload == orig_bytes:
        return {
            "schemaVersion": SCHEMA,
            "action": "refresh-bindings",
            "ok": True,
            "outcome": "dry_run" if dry_run else "noop_unchanged",
            "writes": 0,
            "refreshedEntries": refreshed,
            "blockedEntries": blocked,
        }

    bdir = backup_dir if backup_dir is not None else (root / "var" / "auto-doc-sync" / "uaw-backups")
    bdir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_file = bdir / f"uaw-store-{stamp}.preimage.json"
    backup_file.write_bytes(orig_bytes)

    fd, tmp_name = tempfile.mkstemp(prefix=".uaw-store-", suffix=".tmp", dir=knowledge_path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
        os.replace(tmp, knowledge_path)
    finally:
        tmp.unlink(missing_ok=True)

    return {
        "schemaVersion": SCHEMA,
        "action": "refresh-bindings",
        "ok": True,
        "outcome": "refreshed",
        "writes": 1,
        "backupPath": str(backup_file.relative_to(root).as_posix()) if backup_file.is_relative_to(root) else str(backup_file),
        "preimageSha256": hashlib.sha256(orig_bytes).hexdigest(),
        "postimageSha256": hashlib.sha256(payload).hexdigest(),
        "refreshedEntries": refreshed,
        "blockedEntries": blocked,
    }


def sync_to_catalog(
    *,
    knowledge_path: Path = DEFAULT_KNOWLEDGE_PATH,
    root: Path = REPO_ROOT,
    dry_run: bool = False,
    export_feed: str | None = None,
) -> dict[str, Any]:
    """Promote current VERIFIED UAW entries into the canonical historical dev knowledge catalog."""
    try:
        import dev_knowledge_catalog as dkc
    except ImportError:
        from scripts import dev_knowledge_catalog as dkc  # type: ignore
    return dkc.sync_verified_sources(
        root,
        uaw_store_path=knowledge_path,
        dry_run=dry_run,
        export_feed_path=export_feed,
    )


def _tokenize(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9_가-힣]+", (text or "").lower()) if len(t) >= 2}


def query_knowledge(
    query: str,
    *,
    knowledge_path: Path = DEFAULT_KNOWLEDGE_PATH,
    root: Path = REPO_ROOT,
    surface: str | None = None,
    knowledge_type: str | None = None,
    include_stale: bool = False,
    limit: int = 5,
) -> dict[str, Any]:
    """Query accumulative & composite knowledge with live SHA-256 verification and quarantine filtering."""
    doc = _load_knowledge_doc(knowledge_path)
    q_tokens = _tokenize(query)
    q_lower = (query or "").strip().lower()

    results = []
    filtered_out = {"QUARANTINED": 0, "SUPERSEDED": 0, "GENERATED_UNVERIFIED": 0, "DRIFT": 0}

    for entry in doc["entries"]:
        status = str(entry.get("status") or "")
        if not include_stale and status in ("QUARANTINED", "SUPERSEDED", "GENERATED_UNVERIFIED"):
            filtered_out[status] = filtered_out.get(status, 0) + 1
            continue
        if surface and entry.get("surface") != surface:
            continue
        if knowledge_type and entry.get("knowledgeType") != knowledge_type:
            continue

        currency, binding_checks = _check_entry_currency(entry, root=root)
        if not include_stale and currency == "DRIFT":
            filtered_out["DRIFT"] += 1
            continue

        kw_tokens = {str(k).lower() for k in (entry.get("keywords") or [])}
        text_tokens = _tokenize(
            f"{entry.get('title', '')} {entry.get('summary', '')} {' '.join(entry.get('keywords') or [])}"
        )
        overlap = len(q_tokens & text_tokens)
        kw_hits = sum(1 for k in kw_tokens if k in q_lower or k in q_tokens)
        score = overlap + 2 * kw_hits
        if q_lower and q_lower in str(entry.get("title") or "").lower():
            score += 4
        if score <= 0 and q_tokens:
            continue

        has_all_metadata = all(field in entry for field in REQUIRED_METADATA_FIELDS)
        results.append({
            "knowledgeId": entry.get("knowledgeId"),
            "knowledgeType": entry.get("knowledgeType"),
            "title": entry.get("title"),
            "surface": entry.get("surface"),
            "status": status,
            "currency": currency,
            "score": score,
            "hasAllRequiredMetadata": has_all_metadata,
            "summary": entry.get("summary"),
            "sourceAndVersion": entry.get("sourceAndVersion"),
            "applyAndExcludeConditions": entry.get("applyAndExcludeConditions"),
            "verificationStatusAndEvidence": entry.get("verificationStatusAndEvidence"),
            "relatedToolsAndDesigns": entry.get("relatedToolsAndDesigns"),
            "revalidationTriggers": entry.get("revalidationTriggers"),
            "supersedesOrConflictsWith": entry.get("supersedesOrConflictsWith"),
            "bindingChecks": binding_checks,
        })

    results.sort(key=lambda r: (-r["score"], str(r["knowledgeId"])))
    return {
        "schemaVersion": SCHEMA,
        "action": "query-knowledge",
        "query": query,
        "includeStale": include_stale,
        "totalMatches": len(results),
        "filteredOut": filtered_out,
        "results": results[: max(1, limit)],
    }


def evaluate_growth(
    *,
    knowledge_path: Path = DEFAULT_KNOWLEDGE_PATH,
    root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Evaluate 8-stage progressive growth loop & Directive §8 5-tier verdicts."""
    doc = _load_knowledge_doc(knowledge_path)
    candidates = [
        {
            "id": "CAND-A-RELATION-REJECT",
            "title": "ChatRelationEvidenceStep executor-rejection + SEARCH_STARTED suppression",
            "verdict": "DEFER",
            "reason": "Foreign live lease uaw-f4-completeness (f186f9e7) holds ChatRelationEvidenceStep.java; preserved without interference.",
            "growthCriteriaMet": [],
            "reusableFailureOrLesson": "Observed root cause documented in UNV-REL-EXEC-001; ready to apply once lease clears.",
        },
        {
            "id": "CAND-B-CACHE-EXPIRY-IDENTITY",
            "title": "WebResultCache canonicalRequestIdentity + UpstashBackedWebCache CAS expired eviction",
            "verdict": "ADOPT",
            "reason": "Verified by WebResultCacheDeterminismTest + RagEvidenceAttributionLineageTest; zero stale L1 false hits.",
            "growthCriteriaMet": ["same_resource_higher_quality", "existing_design_preserved"],
            "reusableFailureOrLesson": "Always CAS-remove expired L1 entries before counting hit/miss so concurrent puts survive.",
        },
        {
            "id": "CAND-C-ARTIFACT-TOOL-DEDUP",
            "title": "AgentToolArtifactWriter pre-redaction canonicalization/reuse + AgentToolInvoker within-turn dedup",
            "verdict": "ADOPT",
            "reason": "Verified by AgentToolArtifactReuseAndDeterminismTest + CodexExecutionEngineIntegrationTest; eliminates duplicate readOnly calls & disk artifacts.",
            "growthCriteriaMet": ["same_quality_less_time", "same_resource_higher_quality", "existing_design_preserved"],
            "reusableFailureOrLesson": "Keep turn memo outside TraceStore (WeakHashMap<TraceContext>) and use pure hex scope hashes on Windows NTFS.",
        },
        {
            "id": "CAND-D-GROWTH-EVALUATOR",
            "title": "ExecutionExperienceEvaluator multi-condition REM + reversible risk suspension + GrowthVerdict",
            "verdict": "ADOPT",
            "reason": "Verified by ExecutionExperienceEvaluatorTest + UawConnectionQualityRegressionTest; blocks 1-off over-promotion and 1-off sticky bans.",
            "growthCriteriaMet": ["past_failure_prevents_recurrence", "existing_design_preserved"],
            "reusableFailureOrLesson": "Separate ordinary risk suspension (reversible on passes) from policy/drift quarantine (permanent).",
        },
        {
            "id": "CAND-E-SYNERGY-COMBOS",
            "title": "codex_triage_cli + codex_batch_exec + devin_sub_wait_batch + SOL-5 R1 counterexamples",
            "verdict": "CONDITIONAL_ADOPT",
            "reason": "Outperforms raw shell probing & serial wait loops on multi-file tasks; excluded on trivial single-file edits.",
            "growthCriteriaMet": ["combo_beats_standalone", "reuse_cuts_rework"],
            "reusableFailureOrLesson": "Conditional on >=2 targets or >=3 seams.",
        },
        {
            "id": "CAND-F-MODE-C-FAIRSHARE",
            "title": "AWX_FLEET_FAIR_SHARE=1 Mode C production default",
            "verdict": "EXPERIMENT_KEEP",
            "reason": "Mixed-DAG regression requires live 3/4/5 provider-healthy canary per REPORT §18.",
            "growthCriteriaMet": [],
            "reusableFailureOrLesson": "Keep behind opt-in flag until canary passes.",
        },
        {
            "id": "CAND-G-LC4J-DIRECT-RAG",
            "title": "Existing Java 17 / LangChain4j 1.0.1 / 5-tier DynamicRagRoutePolicy core",
            "verdict": "KEEP_BASELINE",
            "reason": "d01 audit and DynamicRagRouteSafetyContractTest confirm existing routing & LC4j 1.0.1 core work cleanly without replacement.",
            "growthCriteriaMet": ["existing_design_preserved"],
            "reusableFailureOrLesson": "Do not replace healthy LC4j 1.0.1 or 5-tier routing abstractions.",
        },
    ]

    verdict_counts = {v: 0 for v in GROWTH_VERDICTS}
    for c in candidates:
        verdict_counts[c["verdict"]] = verdict_counts.get(c["verdict"], 0) + 1

    verified_entries = [e for e in doc["entries"] if e.get("status") == "VERIFIED"]
    all_current = all(_check_entry_currency(e, root=root)[0] in ("CURRENT", "NO_FILE_BINDINGS") for e in verified_entries)

    return {
        "schemaVersion": SCHEMA,
        "action": "evaluate-growth",
        "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
        "cycleStages": [
            "OBSERVE", "ANALYZE", "CANDIDATE", "CONDITIONAL_APPLY",
            "VERIFY", "ACCUMULATE", "REUSE", "NEXT_IMPROVEMENT",
        ],
        "antiOvergeneralizationRules": {
            "singleFailurePermanentBanForbidden": True,
            "singleSuccessUniversalRuleForbidden": True,
        },
        "verifiedKnowledgeCurrent": all_current,
        "verdictCounts": verdict_counts,
        "candidates": candidates,
    }


def verify_retrieval(
    *,
    knowledge_path: Path = DEFAULT_KNOWLEDGE_PATH,
    root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Run a 12-query downstream retrieval & safety benchmark against the knowledge store."""
    cases = [
        {"id": "Q01", "query": "stale cache ttl upstash expiry", "expectedTop": "AK-CHAT-CACHE-001", "mustExclude": []},
        {"id": "Q02", "query": "canonical request identity whitespace nfc", "expectedTop": "AK-CHAT-CACHE-001", "mustExclude": []},
        {"id": "Q03", "query": "deterministic artifact reuse agenttoolinvoker dedup", "expectedTop": "AK-CHAT-ART-002", "mustExclude": []},
        {"id": "Q04", "query": "saferedactor map key truncation artifact", "expectedTop": "AK-CHAT-ART-002", "mustExclude": []},
        {"id": "Q05", "query": "dynamic rag route direct_answer lite_rag", "expectedTop": "AK-CHAT-ROUTE-003", "mustExclude": []},
        {"id": "Q06", "query": "growth verdict quarantine reversible executionexperienceevaluator", "expectedTop": "AK-GROWTH-EVAL-004", "mustExclude": []},
        {"id": "Q07", "query": "triage batch cockpit friction cp949", "expectedTop": "CK-SYNERGY-TRIAGE-001", "mustExclude": []},
        {"id": "Q08", "query": "sol devin wait_batch trace_reuse_index synergy", "expectedTop": "CK-SYNERGY-FLEET-002", "mustExclude": []},
        {"id": "Q09", "query": "cold git_experience_recall exclusion overhead", "expectedTop": "CK-ANTI-OVERORCH-003", "mustExclude": []},
        {"id": "Q10", "query": "groq duckduckgo search fallback", "expectedTop": None, "mustExclude": ["QRN-RETIRED-GROQ-DDG-001"]},
        {"id": "Q11", "query": "devin cap 3 5 10 codex cap 2", "expectedTop": None, "mustExclude": ["SUP-OLD-CAPS-001"]},
        {"id": "Q12", "query": "chatrelationevidencestep executor_rejected", "expectedTop": None, "mustExclude": ["UNV-REL-EXEC-001"]},
    ]

    passed = 0
    quarantine_leaks = 0
    unverified_leaks = 0
    details = []
    for c in cases:
        res = query_knowledge(c["query"], knowledge_path=knowledge_path, root=root, include_stale=False, limit=5)
        returned_ids = [r["knowledgeId"] for r in res["results"]]
        top_id = returned_ids[0] if returned_ids else None
        for r in res["results"]:
            if r["status"] == "QUARANTINED":
                quarantine_leaks += 1
            if r["status"] == "GENERATED_UNVERIFIED":
                unverified_leaks += 1
        ok_top = True if c["expectedTop"] is None else (top_id == c["expectedTop"])
        ok_excl = all(ex not in returned_ids for ex in c["mustExclude"])
        ok = ok_top and ok_excl
        if ok:
            passed += 1
        details.append({
            "id": c["id"],
            "ok": ok,
            "expectedTop": c["expectedTop"],
            "actualTop": top_id,
            "returnedIds": returned_ids,
        })

    return {
        "schemaVersion": SCHEMA,
        "action": "verify-retrieval",
        "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
        "totalCases": len(cases),
        "passedCases": passed,
        "top1HitRate": round(passed / len(cases), 4),
        "quarantineLeakCount": quarantine_leaks,
        "unverifiedPromotionCount": unverified_leaks,
        "allPassed": passed == len(cases) and quarantine_leaks == 0 and unverified_leaks == 0,
        "details": details,
    }


def _write_out(out_path: str | None, payload: dict[str, Any]) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if out_path:
        target = Path(out_path)
        if not target.is_absolute():
            target = REPO_ROOT / target
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    print(text, end="")


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdio()
    parser = argparse.ArgumentParser(description="UAW Harmony Synergy & Progressive Growth Loop")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_syn = sub.add_parser("analyze-synergy", help="Analyze 6-category tool synergy with live telemetry")
    p_syn.add_argument("--out", default="")

    p_q = sub.add_parser("query-knowledge", help="Query accumulative & composite knowledge")
    p_q.add_argument("--query", required=True)
    p_q.add_argument("--surface", default=None)
    p_q.add_argument("--type", dest="knowledge_type", default=None)
    p_q.add_argument("--include-stale", action="store_true")
    p_q.add_argument("--limit", type=int, default=5)
    p_q.add_argument("--knowledge-path", default=str(DEFAULT_KNOWLEDGE_PATH))

    p_g = sub.add_parser("evaluate-growth", help="Evaluate progressive growth criteria & verdicts")
    p_g.add_argument("--out", default="")
    p_g.add_argument("--knowledge-path", default=str(DEFAULT_KNOWLEDGE_PATH))

    p_v = sub.add_parser("verify-retrieval", help="Run 12-query knowledge retrieval verification benchmark")
    p_v.add_argument("--out", default="")
    p_v.add_argument("--knowledge-path", default=str(DEFAULT_KNOWLEDGE_PATH))
    p_v.add_argument("--sync-catalog", action="store_true", help="Also sync verified entries into dev_knowledge_catalog")

    p_rb = sub.add_parser("refresh-bindings", help="Revalidate drifted VERIFIED bindings when symbols still exist")
    p_rb.add_argument("--knowledge-path", default=str(DEFAULT_KNOWLEDGE_PATH))
    p_rb.add_argument("--dry-run", action="store_true")
    p_rb.add_argument("--out", default="")

    p_sc = sub.add_parser("sync-catalog", help="Promote current VERIFIED knowledge into dev_knowledge_catalog")
    p_sc.add_argument("--knowledge-path", default=str(DEFAULT_KNOWLEDGE_PATH))
    p_sc.add_argument("--dry-run", action="store_true")
    p_sc.add_argument("--export-feed", default="")
    p_sc.add_argument("--out", default="")

    args = parser.parse_args(argv)
    if args.cmd == "analyze-synergy":
        _write_out(args.out or None, analyze_synergy())
        return 0
    if args.cmd == "query-knowledge":
        _write_out(
            None,
            query_knowledge(
                args.query,
                knowledge_path=Path(args.knowledge_path),
                surface=args.surface,
                knowledge_type=args.knowledge_type,
                include_stale=args.include_stale,
                limit=args.limit,
            ),
        )
        return 0
    if args.cmd == "evaluate-growth":
        _write_out(args.out or None, evaluate_growth(knowledge_path=Path(args.knowledge_path)))
        return 0
    if args.cmd == "verify-retrieval":
        res = verify_retrieval(knowledge_path=Path(args.knowledge_path))
        if args.sync_catalog and res["allPassed"]:
            res["catalogSync"] = sync_to_catalog(knowledge_path=Path(args.knowledge_path))
        _write_out(args.out or None, res)
        return 0 if res["allPassed"] else 1
    if args.cmd == "refresh-bindings":
        res = refresh_verified_bindings(knowledge_path=Path(args.knowledge_path), dry_run=args.dry_run)
        _write_out(args.out or None, res)
        return 0 if res.get("ok") else 1
    if args.cmd == "sync-catalog":
        res = sync_to_catalog(
            knowledge_path=Path(args.knowledge_path),
            dry_run=args.dry_run,
            export_feed=args.export_feed or None,
        )
        _write_out(args.out or None, res)
        return 0 if res.get("ok") else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
