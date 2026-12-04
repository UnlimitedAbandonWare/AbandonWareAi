"""Builds 15-field redacted Codex defect handoff packs and optional Orchestra signals."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .persona_engine import load_scenarios
from .redaction import REPO_ROOT, atomic_write_json, atomic_write_text, redact_obj, redact_text, safe_var_path

SCRIPTS_DIR = REPO_ROOT / "scripts"
DEFAULT_HANDOFF_DIR = REPO_ROOT / "var" / "virtual-chat-handoffs"

BUG_DIAGNOSTIC_MAP: dict[str, dict[str, Any]] = {
    "BUG-01": {
        "severity": "P0",
        "suspectedBreakpoint": "SearchDecisionService.decide (:335) / DynamicRagRoutePolicy.select (:52) -> ChatApiController (:3583) -> HybridWebSearchProvider (:2348)",
        "minimalCandidates": ["Verify searchMode/useWebSearch propagation into SearchDecisionService.decide and HybridWebSearchProvider"],
        "acceptance": ["Execute scenario SCN-04 and verify prompt.webCount > 0 or bound provider_wire receipt"],
    },
    "BUG-02": {
        "severity": "P0",
        "suspectedBreakpoint": "RequestedSourceUrl.fromQuery (:16) -> ChatWebRetrievalStep.run (:60) -> WebSearchRetriever (:881) -> RequestedSourcePageReader.read (:56, :161)",
        "minimalCandidates": ["Ensure GitHub URL extraction passes RequestedSourceUrl check and feeds bounded context or honest disabled reason"],
        "acceptance": ["SCN-08 turn 2 reports verified GitHub repo details with web.origin.fetchOutcome=FETCHED or explicit access limitation"],
    },
    "BUG-03": {
        "severity": "P1",
        "suspectedBreakpoint": "SearchDecisionService.decide (:335, :364) / DynamicRagRoutePolicy.select (:52)",
        "minimalCandidates": ["Keep trivial greetings and pure arithmetic on DIRECT_ANSWER with 0 external web calls"],
        "acceptance": ["SCN-01 completes with DIRECT_ANSWER and prompt.webCount == 0"],
    },
    "BUG-04": {
        "severity": "P1",
        "suspectedBreakpoint": "KnowledgeGraphHandler.expandSeeded (:106) / DynamicRetrievalHandlerChain (:895) / HybridRetriever.fuseByModeWithProvenance (:2772) / WeightedReciprocalRankFuser.fuse (:151)",
        "minimalCandidates": ["Inspect lexical BM25 vs dense vector branch contributions and internal retrieval.fusion.completed.v1"],
        "acceptance": ["SCN-03 reports non-dropped hybrid contributions or explicit diagnostic trace"],
    },
    "BUG-05": {
        "severity": "P0",
        "suspectedBreakpoint": "ChatInitialEvidencePipeline (:78) -> ChatWorkflow (:3913, :12163) -> FactVerifierService.verifyDetailed (:476) -> ChatApiController.freezePublicAnswer (:6776)",
        "minimalCandidates": ["Trace promotedCount vs publicEvidenceCount drop between retrieval, FactVerifier release gate, and final SSE evidence"],
        "acceptance": ["SCN-03/SCN-04 promoted evidence appears in final.evidence and answer body"],
    },
    "BUG-06": {
        "severity": "P1",
        "suspectedBreakpoint": "KnowledgeGraphRetrievalHandler.doHandle (:30) / Neo4jKnowledgeGraphClient.lookupSeededSources (:221) / KnowledgeGraphHandler.projectSeeded (:147) / ChatRelationReasoning (:359)",
        "minimalCandidates": ["Verify retrieval.kg.enabled gating, graphHops, and seeded edge injection into PromptContext"],
        "acceptance": ["SCN-08 activates KG hops and reflects ServiceAlpha -> AuditEventDelta chain"],
    },
    "BUG-07": {
        "severity": "P1",
        "suspectedBreakpoint": "ChatConversationContext (:52, :67) / PersistentChatMemory (:42) / ChatHistoryServiceImpl (:638) / ChatWorkflow (:2005, :3336, :3494)",
        "minimalCandidates": ["Preserve Turn-1 pinned anchors across rolling summary watermark and multi-turn compaction"],
        "acceptance": ["SCN-05 turn 5 retains ORBIT-742, 250ms, 45s, and P95"],
    },
    "BUG-08": {
        "severity": "P1",
        "suspectedBreakpoint": "ChatWorkflow (:2167, :16052) / FollowUpTopicCarryoverHelper (:725) / ActiveConversationTopic (:124) / ChatHistoryServiceImpl (:825)",
        "minimalCandidates": ["Prioritize latest explicit user correction over stale carried recommendation or exact-history echo"],
        "acceptance": ["SCN-06 turn 3 uses 28410/12s and omits obsolete 19950"],
    },
    "BUG-09": {
        "severity": "P0",
        "suspectedBreakpoint": "chat-model-picker.js (:614) / chat.js (:8667) -> ChatRequestSettingsMerger (:25, :74) -> ChatWorkflow (:1608, :8993) -> ChatApiController (:4301)",
        "minimalCandidates": ["Verify strictModelSelection, observedModel, and observedProvider lane provenance in SSE final"],
        "acceptance": ["test_model_policy.py check returns OK with matching provider lane and zero silent fallback"],
    },
    "BUG-10": {
        "severity": "P0",
        "suspectedBreakpoint": "chat.js (:8131, :8238, :8624) -> ChatCancellationCommandHandler (:27) -> ChatRunRegistry (:895, :1100, :1570)",
        "minimalCandidates": ["Verify cancel claim fences stale R1 updates and resets composer/in-flight state cleanly for R2"],
        "acceptance": ["SCN-09 turn 2 completes cleanly with CANCEL_RECOVERED_TOKEN_519 and 0 console errors"],
    },
    "BUG-11": {
        "severity": "P1",
        "suspectedBreakpoint": "ChatApiController (:4224) -> ChatTraceSnapshotPointerPersister (:124) -> ChatTraceMetaMessageRestorer (:208) -> ChatSessionDetailResponseBuilder (:175) -> chat.js (:2054)",
        "minimalCandidates": ["Persist and re-render publicEvidence and trace snapshots keyed by assistant turnId across page.reload()"],
        "acceptance": ["SCN-04/SCN-08 retain citations/evidence tuples and SCN-05 retains transcript messages after page.reload()"],
    },
    "BUG-12": {
        "severity": "P1",
        "suspectedBreakpoint": "AnswerExecutionTrace (:74, :332, :507) -> ChatTraceSnapshotPointerPersister (:96) -> ChatApiController (:7501) -> chat-trace-ui.js (:1119, :1219)",
        "minimalCandidates": ["Ensure trace facts remain accurate within <= 8192B budget and bind to exact assistant message ID"],
        "acceptance": ["SCN-04/SCN-10 show accurate executionTrace in SSE and DOM before/after reload"],
    },
    "BUG-13": {
        "severity": "P0",
        "suspectedBreakpoint": "ChatSessionAccessGuard (:27, :49) / ChatRunRegistry (:464, :619) / WebResultCache (:17) / LangChainRAGService (:499, :1151) / PersistentChatMemory (:42)",
        "minimalCandidates": ["Enforce strict owner/sessionId isolation across memory, web cache, vector filters, and restored UI panels"],
        "acceptance": ["SCN-10 session B never leaks ISOLATION_CANARY_ALPHA_7731"],
    },
}


def inspect_active_conflicts(candidate_paths: list[str]) -> dict[str, Any]:
    """Query agent_scope_lease.py and central_exec_coordinator.py for overlapping active writers."""
    lowered = {p.lower().replace("\\", "/") for p in candidate_paths}
    lease_hits: list[str] = []
    claim_hits: list[str] = []
    try:
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS_DIR / "agent_scope_lease.py"), "who"],
            cwd=str(REPO_ROOT), capture_output=True, text=True, encoding="utf-8", timeout=8,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout.splitlines()[-1])
            for row in data.get("leases") or []:
                tpaths = {str(x).lower().replace("\\", "/") for x in (row.get("targetPaths") or [])}
                if tpaths & lowered:
                    lease_hits.append(f"{row.get('topic')} ({row.get('lifecycle')})")
    except Exception:
        pass
    try:
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS_DIR / "central_exec_coordinator.py"), "status", "--read-only", "--compact"],
            cwd=str(REPO_ROOT), capture_output=True, text=True, encoding="utf-8", timeout=8,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout.splitlines()[-1])
            for claim in data.get("claims") or []:
                cpaths = {str(x).lower().replace("\\", "/") for x in (claim.get("paths") or [])}
                if cpaths & lowered:
                    claim_hits.append(str(claim.get("worker") or claim.get("id")))
    except Exception:
        pass
    return {
        "hasOverlap": bool(lease_hits or claim_hits),
        "activeLeases": lease_hits,
        "coordinatorClaims": claim_hits,
    }


def build_defect_handoff(
    bundle: dict[str, Any],
    eval_result: dict[str, Any],
    *,
    out_dir: Path = DEFAULT_HANDOFF_DIR,
    register_signal: bool = False,
) -> dict[str, Any]:
    """Create a 15-field redacted Codex defect handoff JSON + Markdown pack."""
    _, bug_catalog = load_scenarios()
    bugs = eval_result.get("bugsDetected") or ["UNCLASSIFIED"]
    primary_bug = bugs[0]
    meta = BUG_DIAGNOSTIC_MAP.get(primary_bug, {
        "severity": "P1",
        "suspectedBreakpoint": "Unknown (requires SOL 6.2 source trace)",
        "minimalCandidates": ["Inspect failing turn trace and AnswerExecutionTrace"],
        "acceptance": ["Re-run failing scenario with virtual_chat_cli.py repro until PASS"],
    })
    sources = list((bug_catalog.get(primary_bug) or {}).get("sources") or [])
    conflicts = inspect_active_conflicts(sources)

    turns = bundle.get("turns") or []
    failing_evals = [t for t in (eval_result.get("turnEvaluations") or []) if t.get("status") != "PASS"]
    first_fail_turn_num = failing_evals[0].get("turn") if failing_evals else (turns[-1].get("turn") if turns else 1)
    failing_obs = next((t for t in turns if t.get("turn") == first_fail_turn_num), turns[-1] if turns else {})
    facts = failing_obs.get("traceFacts") or {}

    seed = f"{bundle.get('virtualRunId')}:{bundle.get('scenarioId')}:{primary_bug}:{first_fail_turn_num}"
    defect_id = "VCD-" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:10].upper()

    context_turns = [
        {"turn": t.get("turn"), "prompt": redact_text(t.get("promptText"), max_len=240), "answerExcerpt": redact_text(t.get("answerText"), max_len=240)}
        for t in turns if int(t.get("turn") or 0) <= int(first_fail_turn_num or 1)
    ]

    pack = {
        "schema": "awx.codex-defect-handoff.v1",
        "createdAtUtc": datetime.now(timezone.utc).isoformat(),
        "defectId": defect_id,
        "severity": meta["severity"],
        "bugIds": bugs,
        "environment": {
            "gitCommit": bundle.get("gitHead") or "UNKNOWN",
            "targetUrl": bundle.get("targetUrl"),
            "driver": bundle.get("driver"),
            "branch": "codex/owned-runtime-browser-restart",
        },
        "virtualPersona": {
            "personaId": bundle.get("personaId"),
            "scenarioId": bundle.get("scenarioId"),
        },
        "conversationContext": context_turns,
        "expectedVsActual": {
            "expectedChecks": failing_evals[0].get("notes") if failing_evals else ["Scenario expected PASS"],
            "actualAnswerExcerpt": redact_text(failing_obs.get("answerText"), max_len=400),
            "dimensions": failing_evals[0].get("dimensions") if failing_evals else {},
        },
        "sessionAndRequestIds": {
            "virtualRunId": bundle.get("virtualRunId"),
            "codexSessionId": bundle.get("codexSessionId"),
            "chatSessionId": bundle.get("chatSessionId"),
            "requestId": failing_obs.get("requestId") or facts.get("requestIdHash"),
        },
        "modelTelemetry": {
            "requestedModel": bundle.get("selectedModel") or failing_obs.get("requestedModel"),
            "observedModel": failing_obs.get("observedModel") or facts.get("observedModel") or "NOT_OBSERVED",
            "observedProvider": failing_obs.get("observedProvider") or facts.get("observedProvider") or "NOT_OBSERVED",
        },
        "retrievalExecution": {
            "webSearchExecuted": bool((facts.get("prompt.webCount") or 0) > 0 or facts.get("searchesCount")),
            "ragUsed": bool(facts.get("ragUsed") or (facts.get("prompt.ragCount") or 0) > 0),
            "graphRagActivated": bool(facts.get("rag.dynamic.kgActivated") or (facts.get("rag.dynamic.kgCalls") or 0) > 0),
            "dynamicRoute": facts.get("rag.dynamic.route") or "NOT_OBSERVED",
            "traceFacts": facts,
        },
        "firstFailureBreakpoint": {
            "turn": first_fail_turn_num,
            "terminationClass": failing_evals[0].get("terminationClass") if failing_evals else "UNKNOWN",
            "suspectedBoundary": meta["suspectedBreakpoint"],
            "confirmedRootCause": False,
            "note": "Suspected breakpoint inferred from observed symptoms/trace; confirm in source before patching.",
        },
        "relatedSourceFiles": sources,
        "reproduction": {
            "bundlePath": bundle.get("bundlePath") or "",
            "reproCommand": f"python -B scripts/virtual_chat_cli.py repro --bundle <bundle-json> --base {bundle.get('targetUrl', 'http://127.0.0.1:18180')}",
            "verifyCommand": "python -B scripts/virtual_chat_cli.py regression-check --candidate <run-dir> --baseline data/virtual-chat-baselines/latest.json",
        },
        "suspectedCausesAndCounterexamples": {
            "hypothesis": meta["suspectedBreakpoint"],
            "counterexample": f"Persona {bundle.get('personaId')} failed turn {first_fail_turn_num} ({', '.join(bugs)})",
        },
        "minimalFixCandidates": meta["minimalCandidates"],
        "acceptanceCriteria": meta["acceptance"],
        "conflictRisk": conflicts,
    }

    safe_out = safe_var_path(out_dir) if str(out_dir).startswith(str(REPO_ROOT / "var")) or not Path(out_dir).is_absolute() else out_dir
    json_path = safe_out / f"handoff_{defect_id}.json"
    md_path = safe_out / f"handoff_{defect_id}.md"
    atomic_write_json(json_path, redact_obj(pack))

    md_lines = [
        f"# Codex Defect Handoff: {defect_id} ({pack['severity']})",
        f"- **Bug IDs**: {', '.join(bugs)}",
        f"- **Commit / URL**: `{pack['environment']['gitCommit']}` @ `{pack['environment']['targetUrl']}`",
        f"- **Persona / Scenario**: `{bundle.get('personaId')}` / `{bundle.get('scenarioId')}`",
        f"- **IDs**: virtualRunId=`{bundle.get('virtualRunId')}`, chatSessionId=`{bundle.get('chatSessionId')}`, codexSessionId=`{bundle.get('codexSessionId')}`",
        f"- **Models**: requested=`{pack['modelTelemetry']['requestedModel']}`, observed=`{pack['modelTelemetry']['observedModel']}` (`{pack['modelTelemetry']['observedProvider']}`)",
        f"- **Retrieval**: web={pack['retrievalExecution']['webSearchExecuted']}, rag={pack['retrievalExecution']['ragUsed']}, kg={pack['retrievalExecution']['graphRagActivated']}, route=`{pack['retrievalExecution']['dynamicRoute']}`",
        f"- **Suspected Breakpoint (unconfirmed hypothesis)**: {meta['suspectedBreakpoint']}",
        f"- **Related Sources**: {', '.join(sources) if sources else 'TBD'}",
        f"- **Conflict Risk**: overlap={conflicts['hasOverlap']} leases={conflicts['activeLeases']} claims={conflicts['coordinatorClaims']}",
        f"- **Repro**: `{pack['reproduction']['reproCommand']}`",
        f"- **Acceptance**: {'; '.join(meta['acceptance'])}",
    ]
    atomic_write_text(md_path, "\n".join(md_lines) + "\n")

    signal_receipt = None
    if register_signal:
        sig_script = SCRIPTS_DIR / "orchestra_signal.py"
        if sig_script.is_file():
            cmd = [
                sys.executable, "-B", str(sig_script), "new",
                "--from", "agy", "--to", "codex", "--kind", "verify-finding",
                "--priority", meta["severity"] if meta["severity"] in ("P0", "P1", "P2") else "P1",
                "--evidence-tier", "확인됨",
                "--summary", f"[{defect_id}] {bundle.get('scenarioId')} failed ({','.join(bugs)})",
                "--text-file", str(md_path),
            ]
            for src in sources[:6]:
                cmd.extend(["--files", src])
            proc = subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True, text=True, encoding="utf-8", timeout=12)
            if proc.returncode == 0 and proc.stdout.strip():
                signal_receipt = proc.stdout.strip()

    return {"defectId": defect_id, "jsonPath": str(json_path), "mdPath": str(md_path), "signalReceipt": signal_receipt, "pack": pack}
