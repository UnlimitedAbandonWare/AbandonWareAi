#!/usr/bin/env python3
"""Explain the ledger publication gate using read-only local review.

Usage: python -B scripts/rationale_hub/publish_dry_run.py
Print JSON; exit 0 for a complete CLEAN local review, 1 for BLOCKED/UNKNOWN,
2 for invalid arguments. No verdict authorizes publication or queries GitHub.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path


SCHEMA = "awx.rationale-publish-dry-run.v1"
LEDGER_REF = "refs/heads/rationale/ledger"
ZERO_OID = "0" * 40
REVIEW_SCRIPT = Path(__file__).resolve().parents[1] / "git_publish_review.py"
TIMEOUT_SECONDS = 90
UNKNOWN_REASONS = frozenset({
    "candidate-unavailable", "history-not-verifiable", "review-unavailable",
    "review-output-invalid", "review-git-error", "review-unknown",
    "remote-check-unavailable", "config-unavailable", "remote-oid-unknown",
    "ancestry-check-failed",
})
KNOWN_REASONS = UNKNOWN_REASONS | frozenset({
    "tree-secret-or-path-finding", "history-secret-or-truncated",
    "multiple-pushurls", "url-has-credentials", "target-unverified",
    "push-target-mismatch", "url-rewrite-present", "multi-ref-push",
    "hook-stdin-unparseable", "push-delete", "non-fast-forward",
    "approval-env-absent", "allow-ref-unconfigured",
})


def _load_reviewer():
    spec = importlib.util.spec_from_file_location("rat_publish_review", REVIEW_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _config(reviewer, root: Path, key: str) -> str:
    try:
        return reviewer.git(root, "config", "--get", key).decode("utf-8").strip()
    except reviewer.ReviewError as error:
        if str(error).startswith("git-exit-1:"):
            return ""
        raise


def _reason_code(reason: str) -> str:
    # Never forward free-form Git stderr, URLs, paths or fixture record bytes.
    code = reason.split(":", 1)[0]
    if code == "unexpected-ref":
        return f"unexpected-ref:{LEDGER_REF}"
    if code.startswith("git-"):
        return "review-git-error"
    return code if code in KNOWN_REASONS else "review-unknown"


def _invoke_review(root: Path, allow_target: str, allow_ref: str,
                   candidate: str, remote_oid: str) -> tuple[dict, int]:
    command = [sys.executable, "-B", str(REVIEW_SCRIPT), "--root", str(root),
               "--candidate", LEDGER_REF, "--remote", "origin", "--hook-stdin",
               "--allow-target", allow_target, "--allow-ref", allow_ref, "--json"]
    if remote_oid != ZERO_OID:
        command += ["--base", remote_oid]
    # Disable optional locks and lazy object fetch for ALL reviewer subprocesses.
    environment = {**os.environ, "GIT_OPTIONAL_LOCKS": "0",
                   "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"}
    line = f"{LEDGER_REF} {candidate} {LEDGER_REF} {remote_oid}\n"
    result = subprocess.run(command, input=line, cwd=root, capture_output=True,
                            text=True, encoding="utf-8", errors="replace",
                            timeout=TIMEOUT_SECONDS, check=False, env=environment)
    payload = json.loads(result.stdout)
    expected = {"CLEAN": 0, "BLOCKED": 1, "UNKNOWN": 3}
    if (not isinstance(payload, dict)
            or payload.get("schemaVersion") != "awx.publish-review.v1"
            or payload.get("verdict") not in expected
            or expected[payload["verdict"]] != result.returncode
            or not isinstance(payload.get("reasons"), list)
            or not all(isinstance(r, str) for r in payload["reasons"])
            or any(not isinstance(payload.get(k, {}), dict)
                   for k in ("treeScan", "historyScan", "remoteCheck", "refCheck"))):
        raise ValueError("invalid-review-output")
    if payload["verdict"] == "CLEAN" and (
            payload.get("reasons")
            or any(payload.get(k, {}).get("ok") is not True
                   for k in ("treeScan", "historyScan", "remoteCheck", "refCheck"))):
        raise ValueError("incomplete-clean-review")
    return payload, result.returncode


def dry_run(root: Path, remote_oid: str = ZERO_OID) -> dict:
    """Collect local evidence while preserving unknown history and gate failures.

    remote_oid is an independently supplied snapshot, never a queried remote tip.
    Neither this function nor the existing review CLI writes Git/configuration.
    """
    if not re.fullmatch(r"[0-9a-f]{40}", remote_oid):
        raise ValueError("invalid-remote-oid")
    root = root.resolve()
    reviewer = _load_reviewer()
    reasons: set[str] = set()
    checks = {"candidateExists": False, "allowRefMatches": False,
              "approvalEnvPresent": bool(os.environ.get("AWX_PUBLISH_APPROVED")),
              "targetMatches": None, "secretFindingCount": None,
              "reviewVerdict": "NOT_RUN", "reviewExit": None}
    allow_ref = allow_target = ""
    try:
        allow_ref = _config(reviewer, root, "publish.allowRef")
        allow_target = _config(reviewer, root, "publish.allowTarget")
    except reviewer.ReviewError:
        reasons.add("config-unavailable")
    checks["allowRefMatches"] = allow_ref == LEDGER_REF
    if not allow_ref:
        reasons.add("allow-ref-unconfigured")
    elif not checks["allowRefMatches"]:
        reasons.add(f"unexpected-ref:{LEDGER_REF}")
    if not checks["approvalEnvPresent"]:
        reasons.add("approval-env-absent")
    try:
        remote = reviewer.review_remote(root, "origin", allow_target)
        checks["targetMatches"] = remote["ok"]
        reasons.update(_reason_code(r) for r in remote["reasons"])
    except (reviewer.ReviewError, OSError, ValueError):
        reasons.add("remote-check-unavailable")
    candidate = LEDGER_REF
    try:
        candidate = reviewer.git(root, "rev-parse", "--verify",
                                 f"{LEDGER_REF}^{{commit}}").decode().strip()
        checks["candidateExists"] = True
    except reviewer.ReviewError:
        reasons.add("candidate-unavailable")
    # Invoke the canonical CLI even when resolution fails; independent checks
    # above keep its early return from concealing known publication blockers.
    try:
        payload, code = _invoke_review(root, allow_target, allow_ref, candidate, remote_oid)
        checks.update(reviewVerdict=payload["verdict"], reviewExit=code)
        reasons.update(_reason_code(r) for r in payload["reasons"])
        history = payload.get("historyScan", {})
        if history.get("status") in ("skipped", "not-run"):
            reasons.add("history-not-verifiable")
        if payload["verdict"] == "UNKNOWN":
            reasons.add("review-unknown")
        scans = [payload.get(name, {}) for name in ("treeScan", "historyScan")]
        checks["secretFindingCount"] = sum(len(scan.get("findings", [])) for scan in scans)
        if "treeScan" not in payload:
            checks["secretFindingCount"] = None
    except (OSError, subprocess.TimeoutExpired):
        reasons.add("review-unavailable")
    except (ValueError, TypeError):
        reasons.add("review-output-invalid")
    has_blocker = bool(reasons - UNKNOWN_REASONS)
    verdict = "BLOCKED" if has_blocker else ("UNKNOWN" if reasons else "CLEAN")
    return {"schemaVersion": SCHEMA, "verdict": verdict,
            "authorizedToPublish": False, "ref": LEDGER_REF, "remote": "origin",
            "reasons": sorted(reasons), "checks": checks,
            "assumptions": {"remoteOid": "assumed-new-ref" if remote_oid == ZERO_OID
                            else "caller-supplied-unverified-snapshot",
                            "remoteQueried": False, "ghAuth": "NOT_RUN",
                            "separatePrePushSecretGuard": "NOT_RUN"},
            "externalCalls": 0, "gitWrites": 0, "publishConfigWrites": 0}


def _oid_argument(value: str) -> str:
    if not re.fullmatch(r"[0-9a-fA-F]{40}", value):
        raise argparse.ArgumentTypeError("remote OID must contain 40 hex characters")
    return value.lower()


def main(argv: list[str] | None = None) -> int:
    """Print one JSON object and return the standalone dry-run exit status."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=REVIEW_SCRIPT.parents[1])
    parser.add_argument("--remote-oid", type=_oid_argument, default=ZERO_OID)
    args = parser.parse_args(argv)
    try:
        result = dry_run(args.root, args.remote_oid)
    except (OSError, ImportError):
        result = {"schemaVersion": SCHEMA, "verdict": "UNKNOWN",
                  "authorizedToPublish": False, "reasons": ["reviewer-unavailable"]}
    print(json.dumps(result, ensure_ascii=True, sort_keys=True))
    return 0 if result["verdict"] == "CLEAN" else 1


if __name__ == "__main__":
    raise SystemExit(main())
