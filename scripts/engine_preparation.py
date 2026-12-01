#!/usr/bin/env python3
"""Opt-in, secret-free readiness advice over existing dot_tool_pick routes.

stdin: {"items": [{"request": {...}, "evidence": {...} | null}]}.
Only supplied metadata is evaluated. Nothing logs in, refreshes, dispatches,
reads credential stores, or authorizes execution. READY means metadata-ready;
the caller must establish the provenance of its proof and retain normal gates.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import time

import dot_tool_pick

SCHEMA = "awx.engine-preparation.v1"
MAX_AGE_SECONDS = 300
EXPIRY_BUFFER_SECONDS = 30
MAX_ITEMS = 64
MAX_INPUT_CHARS = 65536
ROUTE_ASKS = {"oauth-check": "oauth", "devin-dispatch": "devin dispatch",
              "db-check": "db check", "lease-scope": "lease", "coop-verify": "coop"}
ROUTE_SOURCES = {"oauth-check": "scripts/chatgpt_oauth_flow.py",
                 "db-check": "scripts/db_agent.py",
                 "lease-scope": "scripts/agent_scope_lease.py",
                 "coop-verify": "scripts/coop_verify.py"}
BINDING_KEYS = {"tool", "provider", "account", "session", "generation",
                "scopes", "model", "mode"}
EVIDENCE_KEYS = {"binding", "status", "proofKind", "checkedAt", "expiresAt", "httpStatus"}
DIGEST = re.compile(r"[a-f0-9]{64}\Z")
LABEL = re.compile(r"[A-Za-z0-9:._/-]{1,80}\Z")


GUIDANCE_KO = {'states': {'READY': '입력된 준비 정보 확인됨 · 실제 연결 미확인 · 실행 승인 아님', 'EXPIRED': '준비 정보 만료 또는 임박 · 허용된 갱신 절차를 기다리세요.', 'NEEDS_CONSENT': '추가 동의 필요 · 명시적 동의 전에는 실행하지 않습니다.', 'BLOCKED': '준비 차단 · 자동 재시도 중단 · 원인을 확인하세요.', 'UNKNOWN': '준비 근거 확인 필요 · 현재 정보를 확인하세요.'}, 'actions': {'reuse_existing_session': '제공된 메타데이터가 준비 조건을 만족합니다. 실제 인증 성공이나 실행 허가가 아닙니다. 기존 실행 절차에서 다시 확인하세요.', 'collect_current_metadata': '현재 요청과 일치하는 최신 메타데이터를 확인하세요. 확인 전에는 실행하지 마세요.', 'stop_no_retry': '호출을 중단하고 재시도하지 마세요. 거부 또는 오류 원인을 확인하세요.', 'await_explicit_consent': '명시적인 동의를 기다리세요. 로그인이나 권한 변경을 자동으로 시작하지 마세요.', 'await_authorized_renewal': '현재 실행을 멈추고 갱신 권한을 확인하세요. 세션을 자동으로 갱신하지 마세요.', 'repair_existing_route': '기존 도구 경로를 확인하고 복구하세요. 확인 전에는 실행하지 마세요.', 'check_clock_and_metadata': '시계와 준비 정보의 시각을 확인하세요. 재로그인 필요 여부는 아직 알 수 없습니다.', 'recheck_selected_route_metadata': '선택한 도구의 소스와 결속 증거를 다시 확인하세요. 기존 증거의 해시만 바꿔 재사용하지 마세요.'}}


class _SafeArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse messages may contain raw caller-supplied values.
        raise ValueError("cli_arguments_invalid")


def _result(state, reason, action):
    return {"state": state, "reason": reason, "nextAction": action,
            "userSummary": GUIDANCE_KO["states"][state],
            "nextActionKo": GUIDANCE_KO["actions"][action],
            "executionAuthorized": False, "executionStatus": "NOT_RUN",
            "authenticationState": "UNKNOWN", "nativeValidationStatus": "NOT_OBSERVED",
            "readinessScope": "SUPPLIED_METADATA_ONLY", "runtimeState": "UNKNOWN"}


def _unknown(reason):
    return _result("UNKNOWN", reason, "collect_current_metadata")


def _binding(value):
    if not isinstance(value, dict) or set(value) != BINDING_KEYS:
        return None
    if not isinstance(value["tool"], str) or value["tool"] not in ROUTE_ASKS:
        return None
    for field in ("account", "session", "generation"):
        if not isinstance(value[field], str) or not DIGEST.fullmatch(value[field]):
            return None
    for field in ("provider", "model"):
        if not isinstance(value[field], str) or not LABEL.fullmatch(value[field]):
            return None
    if value["mode"] not in ("chat", "context", "rag", "focus"):
        return None
    scopes = value["scopes"]
    if not isinstance(scopes, list) or not 1 <= len(scopes) <= 32:
        return None
    if any(not isinstance(s, str) or not LABEL.fullmatch(s) for s in scopes):
        return None
    if len(set(scopes)) != len(scopes):
        return None
    return {**value, "scopes": sorted(scopes)}


def existing_route(tool):
    """Selection and installed-file checks only; never executes its recipe."""
    root = Path(__file__).resolve().parents[1]
    picked = dot_tool_pick.pick(root, ROUTE_ASKS[tool])
    source = ROUTE_SOURCES.get(tool)
    # The external Devin dispatcher is deliberately not read here. Its owner
    # must supply a separate proven integration before live reuse is claimed.
    generation = (hashlib.sha256((root / "scripts/dot_tool_pick.py").read_bytes()
                                 + (root / source).read_bytes()).hexdigest()
                  if source else None)
    return {**picked, "generation": generation}


def _evaluate(item, now, route_lookup):
    if not isinstance(item, dict) or set(item) != {"request", "evidence"}:
        return _unknown("metadata_schema_invalid")
    request = _binding(item["request"])
    if request is None:
        return _unknown("request_invalid")
    proof = item["evidence"]
    if proof is None:
        return _unknown("proof_missing")
    if not isinstance(proof, dict) or set(proof) != EVIDENCE_KEYS:
        return _unknown("proof_schema_invalid")
    bound = _binding(proof["binding"])
    if bound is None:
        return _unknown("proof_binding_invalid")
    if request != bound:
        # Field names only; immutable so batch reuse cannot share mutable advice.
        return {**_unknown("binding_mismatch"), "checkFields": tuple(sorted(
            field for field in BINDING_KEYS if request[field] != bound[field]))}
    http = proof["httpStatus"]
    if http is not None and (type(http) is not int or not 100 <= http <= 599):
        return _unknown("http_status_invalid")
    if http is not None and http >= 400:
        return _result("BLOCKED", "http_denied_or_failed", "stop_no_retry")
    if http is not None and not 200 <= http < 300:
        return _unknown("http_not_session_success")
    checked, expires = proof["checkedAt"], proof["expiresAt"]
    if any(type(x) is not int or not 0 <= x <= 2**53 for x in (checked, expires)):
        return _unknown("proof_time_invalid")
    if checked > now:
        return _result("UNKNOWN", "proof_from_future", "check_clock_and_metadata")
    if now - checked > MAX_AGE_SECONDS:
        return _unknown("proof_stale")
    if proof["proofKind"] != "session_validated":
        return _unknown("proof_not_validated")
    status = proof["status"]
    if status == "blocked":
        return _result("BLOCKED", "provider_blocked", "stop_no_retry")
    if status == "needs_consent":
        return _result("NEEDS_CONSENT", "consent_required", "await_explicit_consent")
    if status == "expired" or (status == "valid" and expires - now <= EXPIRY_BUFFER_SECONDS):
        return _result("EXPIRED", "expired_or_expiring", "await_authorized_renewal")
    if status != "valid":
        return _unknown("proof_not_valid")
    try:
        route = route_lookup(request["tool"])
    except (OSError, RuntimeError):
        # Bound selector failures only; never echo errors or catch interrupts.
        return _unknown("route_metadata_unavailable")
    if (not isinstance(route, dict) or route.get("intent") != request["tool"]
            or route.get("verifiedExisting") is not True):
        return _result("BLOCKED", "route_unavailable", "repair_existing_route")
    if route.get("generation") != request["generation"]:
        # A combined digest cannot identify which source changed (or is absent).
        return {**_result("UNKNOWN", "route_generation_mismatch",
                          "recheck_selected_route_metadata"),
                "recheckScope": "selected_route_sources_and_bound_proof",
                "recheckTool": request["tool"], "changedSource": "UNDETERMINED"}
    # Deliberately do not copy credentials, caller labels, or route commands.
    return _result("READY", "fresh_bound_proof", "reuse_existing_session")


def _json_native(value):
    """Only exact JSON types may share a cache entry; do not erase Python types."""
    if type(value) is dict:
        return all(type(k) is str and _json_native(v) for k, v in value.items())
    if type(value) is list:
        return all(_json_native(v) for v in value)
    return type(value) in (str, int, float, bool, type(None))


def prepare_many(items, now=None, route_lookup=existing_route):
    """Batch-local reuse only. Every invocation reevaluates time and evidence."""
    now = int(time.time()) if now is None else now
    if type(now) is not int or not 0 <= now <= 2**53:
        raise ValueError("clock_invalid")
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
        raise ValueError("batch_invalid")
    cache, decisions, evaluations, reused = {}, [], 0, 0
    for item in items:
        # A digest bounds cache keys and is never emitted as proof of trust.
        try:
            raw = json.dumps(item, sort_keys=True, allow_nan=False).encode("utf-8")
            key = hashlib.sha256(raw).digest()
        except (TypeError, ValueError):
            evaluations += 1
            decisions.append(_unknown("metadata_schema_invalid"))
            continue
        # JSON serialization collapses tuple/list and int subclasses.
        # Evaluate those inputs independently so cache hits cannot mask validation.
        if not _json_native(item):
            evaluations += 1
            decisions.append(_evaluate(item, now, route_lookup))
            continue
        if key not in cache:
            evaluations += 1
            cache[key] = _evaluate(item, now, route_lookup)
        else:
            reused += 1
        decisions.append(dict(cache[key]))
    return {"schemaVersion": SCHEMA, "decisions": decisions,
            "evaluationCount": evaluations,
            "reusedDecisions": reused,
            "executionStatus": "NOT_RUN", "proofProvenance": "CALLER_SUPPLIED"}


def prepare_session_metadata(request, report, now=None, route_lookup=existing_route):
    """Opt-in pure adapter; the caller still owns validation and provenance.

    Accept only the versioned, secret-free evidence envelope. Native OAuth
    status/smoke reports cannot establish a bound session. Never infer a
    binding, proofKind, timestamps, expiry, or success from those reports.
    """
    evidence = None
    if (isinstance(report, dict) and set(report) == {"schemaVersion", "evidence"}
            and report["schemaVersion"] == "awx.engine-session-metadata.v1"):
        evidence = report["evidence"]
    result = prepare_many([{"request": request, "evidence": evidence}], now, route_lookup)
    if (isinstance(report, dict)
            and report.get("schemaVersion") == "awx.chatgpt-oauth-smoke.v1"):
        # Reuse the existing native report's schema, never its success/auth claims.
        # cmd_test_smoke has no account/session/generation/scope binding. Its time,
        # model and completed flag cannot establish current request authentication.
        # No raw receipt values (including output previews) enter this projection.
        result["nativeReceiptObservation"] = {
            "schemaVersion": "awx.chatgpt-oauth-smoke.v1",
            "provenance": "CALLER_SUPPLIED_UNVERIFIED",
            "verificationScope": "UNBOUND_NATIVE_SMOKE_REPORT_ONLY",
            "bindingStatus": "NOT_ESTABLISHED", "validationStatus": "NOT_RUN"}
        bound = _binding(request)
        if (bound is not None and bound["tool"] == "oauth-check"
                and bound["provider"] == "chatgpt_oauth"
                and type(report.get("httpStatus")) is int
                and report["httpStatus"] in (401, 403, 429)):
            result["decisions"][0] = _result(
                "BLOCKED", "http_denied_or_failed", "stop_no_retry")
    return result


def prepare_dispatch_dry_run(items, now=None, route_lookup=existing_route):
    """Preview existing Devin route handoff metadata; never grant or dispatch.

    Indices refer to the original batch. READY is caller metadata only, and
    the default adapter still cannot establish an external dispatcher generation.
    No commands, credential paths, or caller labels enter the preview.
    """
    result = prepare_many(items, now, route_lookup)
    preview = {"target": "devin-dispatch", "metadataReadyIndices": [],
               "heldIndices": [], "nonDispatchIndices": [],
               "executionAuthorized": False, "executionStatus": "NOT_RUN",
               "readinessScope": "SUPPLIED_METADATA_ONLY", "runtimeState": "UNKNOWN"}
    for index, (item, decision) in enumerate(zip(items, result["decisions"])):
        request = item.get("request") if isinstance(item, dict) else None
        if not isinstance(request, dict) or request.get("tool") != "devin-dispatch":
            preview["nonDispatchIndices"].append(index)
        elif decision["state"] == "READY":
            preview["metadataReadyIndices"].append(index)
        else:
            preview["heldIndices"].append(index)
    return {**result, "dispatchDryRun": preview}


def main(argv=None):
    parser = _SafeArgumentParser(description=__doc__)
    parser.add_argument("--now", type=int, help="explicit synthetic clock; default current UTC epoch")
    parser.add_argument("--dispatch-dry-run", action="store_true",
                        help="preview Devin handoff metadata only; never dispatch or authorize")
    try:
        args = parser.parse_args(argv)
        raw = sys.stdin.read(MAX_INPUT_CHARS + 1)
        if len(raw) > MAX_INPUT_CHARS:
            raise ValueError("input_too_large")
        doc = json.loads(raw)
        if not isinstance(doc, dict) or set(doc) != {"items"}:
            raise ValueError("input_schema_invalid")
        prepare = prepare_dispatch_dry_run if args.dispatch_dry_run else prepare_many
        result = prepare(doc["items"], args.now)
    except (ValueError, TypeError, RecursionError):
        print(json.dumps({"schemaVersion": SCHEMA, **_unknown("input_invalid")}))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0 if all(x["state"] == "READY" for x in result["decisions"]) else 3


if __name__ == "__main__":
    sys.exit(main())
