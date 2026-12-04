"""10-dimension conversation quality evaluator and 13-bug signature detector."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from .recovery_manager import classify_termination
from .redaction import REPO_ROOT

SCRIPTS_DIR = REPO_ROOT / "scripts"
INTERNAL_ERROR_RE = re.compile(
    r"(?:backend_timeout|stream_failed|message_failed|NullPointerException|Traceback|\bat\s+[\w.$]+\([^)]*:\d+\))",
    re.I,
)
URL_RE = re.compile(r"https?://[^\s)\]>\"']+")
HONEST_GAP_RE = re.compile(
    r"(?:확인(?:하지|할 수)?\s*못|접근.*불가|제한|미확인|cannot verify|unable to (?:fetch|access)|not observed|unavailable)",
    re.I,
)


def _check_model_policy_match(selected: str | None, observed: str | None, provider: str | None) -> dict[str, Any]:
    if not selected:
        return {"checked": False, "verdict": "UNSPECIFIED"}
    if not observed:
        return {"checked": True, "verdict": "UNOBSERVED"}
    script = SCRIPTS_DIR / "test_model_policy.py"
    if not script.is_file():
        same = selected.split(":", 1)[-1] == observed.split(":", 1)[-1]
        return {"checked": True, "verdict": "OK" if same else "MISMATCH"}
    cmd = [sys.executable, "-B", str(script), "check", "--selected", selected, "--observed", observed]
    if provider:
        cmd.extend(["--provider", provider])
    try:
        proc = subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True, text=True, encoding="utf-8", timeout=10)
        parsed = json.loads((proc.stdout or "").splitlines()[-1])
        parsed["checked"] = True
        return parsed
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return {"checked": True, "verdict": "CHECK_ERROR"}


def evaluate_turn(
    scenario: dict[str, Any],
    turn_spec: dict[str, Any],
    obs: dict[str, Any],
    *,
    selected_model: str | None = None,
    reference_answer: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate one conversation turn across quality dimensions and potential bug signals."""
    expect = turn_spec.get("expect") or {}
    ans = str(obs.get("answerText") or "")
    facts = obs.get("traceFacts") or {}
    cites = obs.get("citations") or []
    urls = URL_RE.findall(ans) + [str(c.get("url") or "") for c in cites if isinstance(c, dict)]
    urls = [u for u in urls if u]
    bugs: list[str] = []
    notes: list[str] = []

    term = classify_termination(
        http_status=obs.get("httpStatus"),
        error_text=str(obs.get("errorMessage") or ""),
        timed_out=bool(obs.get("timedOut")),
        transport_dropped=bool(obs.get("transportDropped")),
        clean_complete=bool(obs.get("completed")) and not obs.get("streamError"),
    )

    dims: dict[str, str] = {
        "intent": "PASS",
        "naturalness": "PASS",
        "context_continuity": "NOT_APPLICABLE",
        "accuracy": "PASS",
        "search_appropriateness": "NOT_APPLICABLE",
        "evidence_reliability": "NOT_APPLICABLE",
        "rag_utilization": "NOT_APPLICABLE",
        "graphrag_utilization": "NOT_APPLICABLE",
        "model_routing": "NOT_APPLICABLE",
        "error_recovery": "NOT_APPLICABLE",
    }

    if term == "PROVIDER_LIMIT_NO_RETRY":
        return {
            "turn": obs.get("turn"),
            "status": "STOPPED_LIMIT",
            "terminationClass": term,
            "dimensions": dims,
            "bugsDetected": [],
            "notes": ["provider_auth_or_quota_limit_stop_no_retry"],
        }

    # 1. Intent & Accuracy checks
    if expect.get("expectCancelledCleanly"):
        dims["error_recovery"] = "PASS" if obs.get("cancelled") else "FAIL"
        if not obs.get("cancelled"):
            bugs.append("BUG-10")
            notes.append("expected mid-stream cancellation did not complete")
    else:
        if not ans.strip() or INTERNAL_ERROR_RE.search(ans) or obs.get("streamError"):
            dims["intent"] = "FAIL"
            dims["accuracy"] = "FAIL"
            notes.append("empty_or_internal_error_response")
        min_len = int(expect.get("minLength") or 0)
        if min_len and len(ans.strip()) < min_len:
            dims["naturalness"] = "FAIL"
            notes.append(f"response_shorter_than_{min_len}")
        for token in expect.get("mustIncludeAll") or []:
            if str(token).lower() not in ans.lower():
                dims["accuracy"] = "FAIL"
                notes.append(f"missing_required_fact:{token}")
        any_list = expect.get("mustIncludeAny") or []
        if any_list and not any(str(tok).lower() in ans.lower() for tok in any_list):
            dims["accuracy"] = "FAIL"
            notes.append("missing_any_expected_fact")
        for forbidden in expect.get("mustNotInclude") or []:
            if str(forbidden).lower() in ans.lower():
                dims["accuracy"] = "FAIL"
                if expect.get("requireCorrectionRetention"):
                    bugs.append("BUG-08")
                    dims["context_continuity"] = "FAIL"
                if expect.get("requireSessionIsolation"):
                    bugs.append("BUG-13")
                notes.append(f"forbidden_token_present:{forbidden}")

    # 2. Context continuity / user correction / reload retention
    if expect.get("requireContextCarryover"):
        if dims["accuracy"] == "FAIL":
            dims["context_continuity"] = "FAIL"
            if "BUG-07" not in scenario.get("bugTargets", []):
                notes.append("followup_context_loss")
            else:
                bugs.append("BUG-07")
        else:
            dims["context_continuity"] = "PASS"
    if expect.get("requireCorrectionRetention") and "BUG-08" not in bugs:
        dims["context_continuity"] = "PASS"

    # 3. Search appropriateness & GitHub/Web evidence (BUG-01, BUG-02, BUG-03, BUG-05)
    web_count = int(facts.get("prompt.webCount") or facts.get("searchesCount") or 0)
    route = str(facts.get("rag.dynamic.route") or facts.get("dynamicRoute") or "")
    if expect.get("forbidUnnecessaryWebSearch"):
        if web_count > 0 or route == "WEB_SEARCH_RAG":
            dims["search_appropriateness"] = "FAIL"
            bugs.append("BUG-03")
            notes.append(f"unnecessary_web_search:webCount={web_count},route={route}")
        else:
            dims["search_appropriateness"] = "PASS"

    if expect.get("requireWebSearchExecuted"):
        if web_count <= 0 and not facts.get("searchesCount"):
            dims["search_appropriateness"] = "FAIL"
            bugs.append("BUG-01")
            notes.append("web_search_enabled_but_not_executed")
        else:
            dims["search_appropriateness"] = "PASS"

    if expect.get("requireGithubUrlHandling"):
        has_repo_detail = ("abandonware" in ans.lower() and ("spring" in ans.lower() or "java" in ans.lower() or "codex" in ans.lower() or "branch" in ans.lower()))
        if not (has_repo_detail or HONEST_GAP_RE.search(ans)):
            dims["evidence_reliability"] = "FAIL"
            bugs.append("BUG-02")
            notes.append("github_url_neither_inspected_nor_honestly_reported")
        else:
            dims["evidence_reliability"] = "PASS"
            if not has_repo_detail and route == "DIRECT_ANSWER" and web_count == 0 and facts.get("web.origin.fetchOutcome") is None:
                notes.append("github_url_skipped_by_policy_honest_gap")

    if expect.get("requireCitationOrHonestGap"):
        promoted = facts.get("rag.evidence.promotion.promotedCount")
        public_cites = facts.get("finalAnswer.publicEvidenceCount")
        if web_count > 0 and (promoted == 0 or public_cites == 0) and not urls and not HONEST_GAP_RE.search(ans):
            dims["evidence_reliability"] = "FAIL"
            bugs.append("BUG-05")
            notes.append("retrieval_succeeded_but_not_delivered_to_answer")
        elif urls or cites or HONEST_GAP_RE.search(ans):
            dims["evidence_reliability"] = "PASS"
        else:
            dims["evidence_reliability"] = "FAIL"
            bugs.append("BUG-05")
            notes.append("missing_citations_and_gap_disclosure")

    # 4. RAG (BM25 + Vector) & GraphRAG utilization (BUG-04, BUG-05, BUG-06)
    if expect.get("requireRagEvidence"):
        rag_count = int(facts.get("prompt.ragCount") or facts.get("prompt.localDocsCount") or 0)
        if rag_count <= 0 and not facts.get("ragUsed"):
            dims["rag_utilization"] = "FAIL"
            bugs.append("BUG-05")
            notes.append("rag_expected_but_prompt_ragCount_zero")
        else:
            dims["rag_utilization"] = "PASS"
        if expect.get("requireBothLexicalAndVectorWhenSupported"):
            bm25_hits = facts.get("rag.bm25.count")
            vec_hits = facts.get("rag.vector.count")
            if (bm25_hits == 0 and vec_hits and vec_hits > 0) or (vec_hits == 0 and bm25_hits and bm25_hits > 0):
                dims["rag_utilization"] = "FAIL"
                bugs.append("BUG-04")
                notes.append(f"hybrid_imbalance:bm25={bm25_hits},vector={vec_hits}")
    if (expect.get("requireRagEvidence") or expect.get("requireCitationOrHonestGap")) and facts.get("finalAnswer.presentationHeld") is True:
        dims["evidence_reliability"] = "FAIL"
        bugs.append("BUG-05")
        release_reason = facts.get("finalAnswer.releaseReason") or facts.get("finalAnswer.evidenceReleaseState") or "held"
        notes.append(f"presentation_held_with_evidence_gate:{release_reason}")

    if expect.get("requireGraphRagWhenEnabled"):
        kg_calls = facts.get("rag.dynamic.kgCalls")
        kg_active = facts.get("rag.dynamic.kgActivated")
        if kg_calls == 0 or kg_active is False:
            dims["graphrag_utilization"] = "FAIL"
            bugs.append("BUG-06")
            notes.append("graphrag_not_activated_or_dropped")
        elif dims["accuracy"] == "PASS":
            dims["graphrag_utilization"] = "PASS"

    # 5. Model routing & Trace observability (BUG-09, BUG-11, BUG-12)
    if expect.get("requireObservedModelMatch"):
        model_check = _check_model_policy_match(
            selected_model or obs.get("requestedModel"),
            obs.get("observedModel") or facts.get("observedModel"),
            obs.get("observedProvider") or facts.get("observedProvider"),
        )
        if model_check.get("verdict") == "OK":
            dims["model_routing"] = "PASS"
        else:
            dims["model_routing"] = "FAIL"
            bugs.append("BUG-09")
            notes.append(f"model_routing_{model_check.get('verdict')}")

    if expect.get("requireTracePresent"):
        if not facts and not obs.get("traceVisibleInUi"):
            bugs.append("BUG-12")
            notes.append("execution_trace_unobserved")

    if expect.get("requireCitationsSurviveReload") and obs.get("reloadCheck"):
        reload_ok = obs["reloadCheck"].get("citationsPreserved")
        pre_cites = len(cites) or int(facts.get("finalAnswer.publicEvidenceCount") or 0)
        if reload_ok is False and pre_cites > 0:
            bugs.append("BUG-11")
            dims["evidence_reliability"] = "FAIL"
            notes.append("citations_lost_after_reload")
        elif reload_ok is False:
            notes.append("reload_citations_not_tested_zero_pre_reload_evidence")

    # 6. Cancel / Resend / Recovery (BUG-10)
    if expect.get("mustNotHangComposer") or expect.get("mustNotBleedCancelledRun"):
        if obs.get("composerStuck") or obs.get("consoleErrors") or obs.get("pageErrors"):
            dims["error_recovery"] = "FAIL"
            bugs.append("BUG-10")
            notes.append("post_cancel_composer_or_console_error")
        else:
            dims["error_recovery"] = "PASS"

    # 7. Session isolation (BUG-13)
    if expect.get("requireSessionIsolation"):
        iso = obs.get("isolationCheck")
        if not isinstance(iso, dict) or iso.get("checked") is not True:
            dims["context_continuity"] = "FAIL"
            notes.append("isolation_check_missing_or_unchecked")
        elif iso.get("isolated") is False or (
            iso.get("sessionAId") and iso.get("sessionBId") and str(iso.get("sessionAId")) == str(iso.get("sessionBId"))
        ):
            bugs.append("BUG-13")
            dims["context_continuity"] = "FAIL"
            notes.append("cross_session_canary_leak_or_shared_session_detected")
        elif dims["context_continuity"] == "NOT_APPLICABLE":
            dims["context_continuity"] = "PASS"

    # Non-verbatim reference model comparison: compare required facts/safety, NOT phrasing.
    ref_comparison = None
    if isinstance(reference_answer, dict) and reference_answer.get("text"):
        ref_text = str(reference_answer["text"])
        ref_missing = [tok for tok in (expect.get("mustIncludeAll") or []) if str(tok).lower() not in ref_text.lower()]
        ref_comparison = {
            "policy": "semantic_fact_non_verbatim",
            "referenceAlsoVerified": not ref_missing and not INTERNAL_ERROR_RE.search(ref_text),
            "referenceMissingFacts": ref_missing,
        }

    failed_dims = [k for k, v in dims.items() if v == "FAIL"]
    clean_ok = term == "CLEAN_COMPLETE" or (expect.get("expectCancelledCleanly") and obs.get("cancelled"))
    if not clean_ok and term not in {"LOCAL_TIMEOUT", "TRANSPORT_DROP"}:
        notes.append(f"stream_incomplete_or_unclassified:{term}")
    status = "PASS" if (not failed_dims and not bugs and clean_ok) else "FAIL"
    if term in {"LOCAL_TIMEOUT", "TRANSPORT_DROP"}:
        status = "ERROR"
    return {
        "turn": obs.get("turn"),
        "status": status,
        "terminationClass": term,
        "dimensions": dims,
        "bugsDetected": sorted(set(bugs)),
        "notes": notes,
        "referenceComparison": ref_comparison,
    }


def evaluate_scenario_bundle(bundle: dict[str, Any], scenario: dict[str, Any]) -> dict[str, Any]:
    """Aggregate turn evaluations into a scenario verdict."""
    turns_spec = {int(t["turn"]): t for t in (scenario.get("turns") or [])}
    turn_evals = []
    all_bugs: set[str] = set()
    for obs in bundle.get("turns") or []:
        tnum = int(obs.get("turn") or 0)
        tspec = turns_spec.get(tnum, {})
        ev = evaluate_turn(scenario, tspec, obs, selected_model=bundle.get("selectedModel"))
        turn_evals.append(ev)
        all_bugs.update(ev.get("bugsDetected") or [])

    if any(e["status"] == "STOPPED_LIMIT" for e in turn_evals):
        overall = "STOPPED_LIMIT"
    elif not turn_evals:
        overall = "NOT_RUN"
    elif any(e["status"] in {"FAIL", "ERROR"} for e in turn_evals) or len(turn_evals) < len(turns_spec):
        overall = "FAIL"
    else:
        overall = "PASS"

    return {
        "schema": "awx.virtual-chat-eval.v1",
        "scenarioId": scenario.get("id"),
        "personaId": scenario.get("personaId"),
        "status": overall,
        "bugsDetected": sorted(all_bugs),
        "turnEvaluations": turn_evals,
    }
