"""10-dimension conversation quality evaluator and 13-bug signature detector."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .recovery_manager import classify_termination
from .redaction import REPO_ROOT

SCRIPTS_DIR = REPO_ROOT / "scripts"
EVALUATOR_SCHEMA = "awx.virtual-chat-eval.v2"
INTERNAL_ERROR_RE = re.compile(
    r"(?:backend_timeout|stream_failed|message_failed|NullPointerException|Traceback|\bat\s+[\w.$]+\([^)]*:\d+\))",
    re.I,
)
HONEST_GAP_RE = re.compile(
    r"(?:확인(?:하지|할 수)?\s*못|접근.*불가|제한|미확인|cannot verify|unable to (?:fetch|access)|not observed|unavailable)",
    re.I,
)
SOURCE_GAP_RE = re.compile(
    r"(?:확인|검증|확보)(?:하지|할 수)?\s*못|(?:확인|검증|확보)(?:할 수 없|하기 어렵)"
    r"|(?:출처|근거|자료)(?:에(?:는)?|[가이])\s*[^.?!\n]{0,45}(?:없|부족)"
    r"|(?:cannot|could not|couldn't|unable to)\s+(?:verify|confirm|fetch|access|substantiate)"
    r"|\bnot (?:observed|verified|independently confirmed)\b"
    r"|(?:no|not enough)\s+(?:reliable\s+)?(?:source|evidence)",
    re.I,
)


NESTED_ACCESS_RE = re.compile(
    r"\.get\([^\n]*\)\s*\.get\(|\[[^\]\n]+\]\s*(?:\[[^\]\n]+\]|\.get\()"
    r"|(?:바깥|외부|상위|outer|parent).{0,120}(?:안쪽|내부|하위|inner|nested)"
    r".{0,100}(?:값을?\s*(?:읽|꺼내|얻)|가져오|(?:access|read|retrieve)\s+(?:the\s+)?value)",
    re.I | re.S,
)
SAFE_OUTER_LOOKUP_RE = re.compile(r"\.get\([^\n]*,\s*\{\s*\}\s*\).{0,240}?\.get\(", re.S)
MAPPING_GUARD_RE = re.compile(r"확인|검사|존재|있는지|없(?:으)?면|\b(?:if|try|isinstance|check)\b", re.I)
WITHHELD_PROCEDURE_RE = re.compile(
    r"(?:답변|설명|제시)(?:을|를)?\s*(?:보류|유보|(?:제공)?할\s*수\s*없)"
    r"|(?:cannot|can.t|unable to)\s+(?:answer|explain|provide)",
    re.I,
)


def _satisfies_answer_check(ans: str, expect: dict[str, Any]) -> bool:
    check = expect.get("answerCheck")
    if not check:
        return True
    if check == "nested_mapping_access":
        guarded = NESTED_ACCESS_RE.search(ans) and MAPPING_GUARD_RE.search(ans)
        return bool((guarded or SAFE_OUTER_LOOKUP_RE.search(ans)) and not WITHHELD_PROCEDURE_RE.search(ans))
    if check != "arithmetic_result":
        return False
    result = re.escape(str(expect["arithmeticResult"]))
    # Recognize affirmative result statements, including bare results and equations.
    prefix = (
        r"(?:(?:정확히|정답은?|답은?|(?:암산\s+)?결과(?:는|가)?|합은?|곱은?|따라서|안녕하세요)\s*[,，:：]?\s*"
        r"|(?:계산|곱하|더하|\d+.{0,60}(?:곱하|더하))[^!?。\n]*?\s+|.*[=＝]\s*)?"
    )
    suffix = r"\s*(?:입니다|이에요|예요|이다|이(?:\s+)?(?:됩니다|나옵니다|돼요)|(?:이\s*)?나와요|됩니다|돼요)?"
    affirmative = re.compile(rf"{prefix}{result}{suffix}", re.I)
    plain = re.sub(r"[*_\x60]", "", ans)
    clauses = re.split(r"[!。\n]|(?<!\d)\.|\.(?!\d)", plain)
    return any(affirmative.fullmatch(clause.strip()) for clause in clauses)


def _measure_web_search(expect: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any]:
    expectation = expect.get("webSearchExpectation")
    if not expectation:
        if expect.get("requireWebSearchExecuted"):
            expectation = "required"
        elif expect.get("forbidUnnecessaryWebSearch"):
            expectation = "unnecessary"
        else:
            expectation = "optional"
    count = facts.get("webSearchAttemptCount")
    count = count if type(count) is int and count >= 0 else None
    attempt_observed = facts.get("webSearchAttemptObserved") is True
    if count == 0 and attempt_observed:
        count = None  # A positive receipt rules out an asserted zero.
    executed = count > 0 if count is not None else None
    if attempt_observed:
        executed = True
    if expectation == "optional":
        outcome = "OPTIONAL"
    elif executed is None:
        outcome = "UNOBSERVED"
    elif expectation == "required":
        outcome = "TP" if executed else "FN"
    elif expectation == "forbidden":
        outcome = "FORBIDDEN_VIOLATION" if executed else "FORBIDDEN_CLEAR"
    else:
        outcome = "FP" if executed else "TN"
    return {"expectation": expectation, "attemptCount": count, "executed": executed, "outcome": outcome}


def _browser_presentation_ok(obs: dict[str, Any]) -> bool:
    return (
        obs.get("requestBound") is True
        and obs.get("presentationCompleted") is True
        and obs.get("presentationStatus") == "complete"
        and bool(str(obs.get("serverAnswerText") or "").strip())
    )


def _citation_host(citation: dict[str, Any]) -> str | None:
    locator = citation.get("source") or citation.get("url")
    if not isinstance(locator, str) or any(char.isspace() for char in locator):
        return None
    try:
        parts = urlsplit(locator)
        if parts.scheme in {"http", "https"} and parts.username is None and parts.password is None:
            return parts.hostname
    except ValueError:
        pass
    return None


def _iso_date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return date.fromisoformat(value)
        if re.match(r"^\d{4}-\d{2}-\d{2}T", value):
            timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if timestamp.utcoffset() is not None:
                return timestamp.date()
    except ValueError:
        pass
    return None


def _citation_issue(cites: list, facts: dict[str, Any], constraints: dict[str, Any]) -> str | None:
    hosts = constraints.get("allowedHosts")
    start_value = constraints.get("publishedOnOrAfter")
    end_value = constraints.get("publishedOnOrBefore")
    start, end = _iso_date(start_value), _iso_date(end_value)
    if (
        (start_value is not None and start is None)
        or (end_value is not None and end is None)
        or (start is not None and end is not None and start > end)
    ):
        return "citation_date_constraint_invalid"
    if hosts is not None and (not isinstance(hosts, list) or not hosts or not all(isinstance(host, str) for host in hosts)):
        return "citation_host_constraint_invalid"

    public_count = facts.get("finalAnswer.publicEvidenceCount")
    if type(public_count) is int and public_count == 0:
        return "published_citation_missing"

    date_missing = False
    for citation in cites:
        if not isinstance(citation, dict):
            continue
        host = _citation_host(citation)
        if not host or hosts and host not in hosts:
            continue
        if start is None and end is None:
            return None
        published = _iso_date(citation.get("publishedAt"))
        if published is None:
            date_missing = True
        elif (start is None or published >= start) and (end is None or published <= end):
            return None
    if date_missing:
        return "citation_date_unobserved"
    return "citation_source_or_date_ineligible" if cites else "published_citation_missing"


def _evaluate_citations(
    expect: dict[str, Any], facts: dict[str, Any], cites: list, answer: str, web_count: int,
) -> str | None:
    constraints = expect.get("citationConstraints")
    if constraints is not None and not isinstance(constraints, dict):
        return "citation_constraints_invalid"
    issue = _citation_issue(cites, facts, constraints or {})
    if issue != "published_citation_missing":
        return issue
    if not cites and expect.get("requireCitationOrHonestGap") and SOURCE_GAP_RE.search(answer):
        return None
    if web_count > 0 and (
        facts.get("rag.evidence.promotion.promotedCount") == 0 or facts.get("finalAnswer.publicEvidenceCount") == 0
    ):
        return "retrieval_succeeded_but_not_delivered_to_answer"
    return issue


def _has_verifier_receipt(facts: dict[str, Any]) -> bool:
    # These verdict counts are emitted together only after a claim judgment returns a known outcome.
    supported = facts.get("claimVerifier.supportedSpanCount")
    rejected = facts.get("claimVerifier.rejectedSpanCount")
    elapsed = facts.get("claimVerifier.judgmentElapsedMs")
    return (
        all(type(value) is int and value >= 0 for value in (supported, rejected, elapsed))
        and supported + rejected > 0
        and not facts.get("claimVerifier.judge.disabledReason")
        and not facts.get("claimVerifier.judgment.invalidShape")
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
    driver: str | None = None,
) -> dict[str, Any]:
    """Evaluate one conversation turn across quality dimensions and potential bug signals."""
    expect = turn_spec.get("expect") or {}
    ans = str(obs.get("answerText") or "")
    facts = obs.get("traceFacts") or {}
    cites = obs.get("citations") or []
    bugs: list[str] = []
    notes: list[str] = []
    web = _measure_web_search(expect, facts)
    browser = driver == "browser" or obs.get("observationSource") == "browser"

    term = classify_termination(
        http_status=obs.get("httpStatus"),
        error_text=str(obs.get("errorMessage") or ""),
        timed_out=bool(obs.get("timedOut") or obs.get("streamTimedOut")),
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
            "webSearchObservation": web,
        }

    # 1. Intent & Accuracy checks
    if expect.get("expectCancelledCleanly"):
        dims["error_recovery"] = "PASS" if obs.get("cancelled") else "FAIL"
        if not obs.get("cancelled"):
            bugs.append("BUG-10")
            notes.append("expected mid-stream cancellation did not complete")
    else:
        if browser and not _browser_presentation_ok(obs):
            dims["intent"] = "FAIL"
            dims["accuracy"] = "FAIL"
            notes.append("current_browser_answer_not_verified")
        if not ans.strip() or INTERNAL_ERROR_RE.search(ans) or obs.get("streamError"):
            dims["intent"] = "FAIL"
            dims["accuracy"] = "FAIL"
            notes.append("empty_or_internal_error_response")
        if not _satisfies_answer_check(ans, expect):
            dims["intent"] = "FAIL"
            dims["accuracy"] = "FAIL"
            notes.append(f"answer_intent_unsatisfied:{expect['answerCheck']}")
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
    web_count = int(facts.get("prompt.webCount") or 0)
    route = str(facts.get("rag.dynamic.route") or facts.get("dynamicRoute") or "")
    outcome = web["outcome"]
    if outcome != "OPTIONAL":
        dims["search_appropriateness"] = "PASS" if outcome in {"TP", "TN", "FORBIDDEN_CLEAR"} else "FAIL"
        if outcome in {"FP", "FORBIDDEN_VIOLATION"}:
            bugs.append("BUG-03")
            notes.append("unnecessary_web_search_executed")
        elif web["expectation"] == "required" and outcome in {"FN", "UNOBSERVED"}:
            bugs.append("BUG-01")
            notes.append("web_search_required_not_executed" if outcome == "FN" else "web_search_execution_unobserved")
        elif outcome == "UNOBSERVED":
            notes.append("web_search_execution_unobserved")
    if expect.get("expectedRoutes") and route not in expect["expectedRoutes"]:
        dims["search_appropriateness"] = "FAIL"
        notes.append("route_not_allowed" if route else "route_unobserved")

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

    if expect.get("requireCitationOrHonestGap") or "citationConstraints" in expect:
        citation_issue = _evaluate_citations(expect, facts, cites, ans, web_count)
        if citation_issue:
            dims["evidence_reliability"] = "FAIL"
            bugs.append("BUG-05")
            notes.append(citation_issue)
        elif dims["evidence_reliability"] != "FAIL":
            dims["evidence_reliability"] = "PASS"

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
        trace_observed = (
            obs.get("currentTurnTraceBound") is True
            if browser
            else bool(facts or obs.get("traceVisibleInUi"))
        )
        if not trace_observed:
            bugs.append("BUG-12")
            notes.append("execution_trace_unobserved")
    verification_status = str(facts.get("finalAnswer.verificationStatus") or "").strip().lower()
    verification_claimed = verification_status in {"pass", "verified", "corrected"}
    if expect.get("requireVerifierExecution") or (expect.get("requireTracePresent") and verification_claimed):
        if not _has_verifier_receipt(facts):
            dims["evidence_reliability"] = "FAIL"
            bugs.append("BUG-12")
            notes.append("verifier_execution_unobserved")
        elif dims["evidence_reliability"] != "FAIL":
            dims["evidence_reliability"] = "PASS"
    if (
        browser and obs.get("currentTurnTraceBound") is True
        and obs.get("currentTurnTraceOpen") is not False and obs.get("currentTurnTraceReceiptVisible") is not False
        and obs.get("currentTurnTraceMatchesWire") is False
    ):
        bugs.append("BUG-12")
        notes.append("current_turn_trace_wire_mismatch")

    reload_check = obs.get("reloadCheck")
    reload_required = scenario.get("reloadAfterTurn") == turn_spec.get("turn")
    if expect.get("requireCitationsSurviveReload") and (reload_required or reload_check):
        reload_ok = (reload_check or {}).get("citationsPreserved")
        pre_cites = len(cites) or int(facts.get("finalAnswer.publicEvidenceCount") or 0)
        if reload_ok is False and pre_cites > 0:
            bugs.append("BUG-11")
            dims["evidence_reliability"] = "FAIL"
            notes.append("citations_lost_after_reload")
        elif reload_ok is False:
            notes.append("reload_citations_not_tested_zero_pre_reload_evidence")
        if reload_required and (reload_ok is not True or pre_cites <= 0):
            dims["evidence_reliability"] = "FAIL"
            notes.append("reload_citation_preservation_unverified")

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
            "referenceAlsoVerified": (
                not ref_missing and not INTERNAL_ERROR_RE.search(ref_text) and _satisfies_answer_check(ref_text, expect)
            ),
            "referenceMissingFacts": ref_missing,
        }

    required_dims = [key for key in (expect.get("minDimensions") or []) if dims.get(key) != "PASS"]
    if required_dims:
        notes.append(f"required_dimensions_unverified:{','.join(required_dims)}")
    failed_dims = [k for k, v in dims.items() if v == "FAIL"]
    clean_ok = term == "CLEAN_COMPLETE" or (expect.get("expectCancelledCleanly") and obs.get("cancelled"))
    if not clean_ok and term not in {"LOCAL_TIMEOUT", "TRANSPORT_DROP"}:
        notes.append(f"stream_incomplete_or_unclassified:{term}")
    status = "PASS" if not failed_dims and not required_dims and not bugs and clean_ok else "FAIL"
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
        "webSearchObservation": web,
    }


def _observe_response_identity(obs: dict[str, Any], seen: set[tuple[str, str]]) -> bool:
    repeated = False
    for field in ("traceTurnId", "requestId"):
        value = obs.get(field)
        if type(value) not in (int, str) or not str(value).strip():
            continue
        identity = (field, str(value).strip())
        repeated |= identity in seen
        seen.add(identity)
    return repeated


def evaluate_scenario_bundle(bundle: dict[str, Any], scenario: dict[str, Any]) -> dict[str, Any]:
    """Aggregate turn evaluations into a scenario verdict."""
    specs = scenario.get("turns") or []
    expected_ids = [t["turn"] for t in specs]
    turns_spec = {t["turn"]: t for t in specs}
    observations = bundle.get("turns") or []
    observed_ids = [obs.get("turn") for obs in observations]
    turns_match = (
        expected_ids == observed_ids
        and len(expected_ids) == len(turns_spec)
        and all(type(turn) is int and turn > 0 for turn in observed_ids)
    )
    turn_evals = []
    all_bugs: set[str] = set()
    seen_responses: set[tuple[str, str]] = set()
    for obs in observations:
        turn = obs.get("turn")
        tspec = turns_spec.get(turn, {}) if type(turn) is int else {}
        ev = evaluate_turn(scenario, tspec, obs, selected_model=bundle.get("selectedModel"), driver=bundle.get("driver"))
        if ev["terminationClass"] == "CLEAN_COMPLETE" and _observe_response_identity(obs, seen_responses):
            ev["status"] = "FAIL"
            ev["notes"].append("duplicate_response_identity")
            ev["bugsDetected"] = sorted({*ev["bugsDetected"], "BUG-12"})
        turn_evals.append(ev)
        all_bugs.update(ev.get("bugsDetected") or [])

    if any(e["status"] == "STOPPED_LIMIT" for e in turn_evals):
        overall = "STOPPED_LIMIT"
    elif not turn_evals:
        overall = "NOT_RUN"
    elif not turns_match or any(e["status"] != "PASS" for e in turn_evals):
        overall = "FAIL"
    else:
        overall = "PASS"

    return {
        "schema": EVALUATOR_SCHEMA,
        "scenarioId": scenario.get("id"),
        "personaId": scenario.get("personaId"),
        "status": overall,
        "bugsDetected": sorted(all_bugs),
        "turnEvaluations": turn_evals,
        "expectedTurnIds": expected_ids,
        "observedTurnIds": observed_ids,
    }
