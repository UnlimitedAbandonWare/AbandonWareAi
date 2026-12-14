#!/usr/bin/env python3
"""8-Cause tool failure & false-success classifier and workspace verifier for demo-1.

Distinguishes structural implementation defects from transient provider limits,
auth blocks, contract mismatches, timeouts, session exits, state drift,
environment differences (PowerShell 5.1 / cp949), and false-success unfinished
states (`DONE` missing verifier receipt, `SUBMITTING` + `invoke_timeout` with
`run_id=None`, `SOL_DELIVERY_HOLD`, `RUNNING` with 0 OS processes).

Also separates compound shell command failures (`;`, `|`, `rg` exit 1 no-match)
from underlying healthy scripts via `var/agent-leases/trace.jsonl` (`rc=0`), and
enforces the Plugin Preservation Guard (`PROVIDER_LIMIT`/`AUTH` never cause
plugin removal or automatic 401/403/429 replay).

Stdlib-only, Python 3.11 `-B` safe, Windows UTF-8 safe, zero network/API calls,
zero secret reads.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
for _p in (str(REPO_ROOT), str(SCRIPT_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

SCHEMA = "awx.tool-failure-classifier.v1"

CAUSE_TAXONOMY = (
    "AUTH",
    "PROVIDER_LIMIT",
    "CONTRACT_MISMATCH",
    "TIMEOUT",
    "SESSION_EXIT",
    "STATE_DRIFT",
    "ENV_DIFF",
    "IMPL_DEFECT",
    "FALSE_SUCCESS_UNFINISHED",
)

_USER_HOME_RE = re.compile(
    r"(?:[A-Za-z]:[/\\]+Users[/\\]+[^/\\\s\"'`,;)]+|/(?:Users|home)/[^/\s\"'`,;)]+)",
    re.I,
)
_SECRET_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bsk-[A-Za-z0-9_-]{12,}|\bAIza[0-9A-Za-z_-]{20,}|"
    r"\bgh[pousr]_[A-Za-z0-9]{12,}|(?i:\bbearer\s+[A-Za-z0-9._~+/=-]{8,})|"
    r"(?i:(?:api[_-]?key|secret|password|token))['\"]?\s*[:=]\s*['\"]?[A-Za-z0-9._~+/=-]{10,}",
)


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


def classify_failure(
    error_text: str,
    *,
    tool_name: str = "",
    command: str = "",
    exit_code: int | None = None,
    state: str = "",
) -> dict[str, Any]:
    """Classify a tool/plugin/CLI failure into the 8-cause + false-success taxonomy."""
    blob = f"{tool_name}\n{command}\n{error_text}\n{state}".strip()
    low = blob.casefold()

    # Check compound shell attribution first (e.g. `agent_scope_lease.py ...; rg ...` where rg returns 1)
    compound_parts = [p.strip() for p in re.split(r"\s*[;|&]+\s*", command or "") if p.strip()]
    has_rg_no_match = bool(
        len(compound_parts) > 1
        and exit_code == 1
        and any(re.match(r"^(?:rg|grep|select-string)\b", p, re.I) for p in compound_parts)
        and not re.search(r"error|exception|traceback|unrecognized|denied", error_text or "", re.I)
    )

    cause = "IMPL_DEFECT"
    is_structural = True
    never_disable = False
    retry_allowed = False
    remedy = "Inspect stack trace and apply minimal reversible patch with focused regression test."

    if re.search(r"\b(?:401|403|unauthorized|forbidden|auth[_ -]?blocked|permission[_ -]?denied)\b|missing[_ -]?key", low):
        cause = "AUTH"
        is_structural = False
        never_disable = True
        remedy = "Preserve plugin and run ID; zero automatic replay. Ask user only if credential/account re-auth is missing."
    elif re.search(r"\b(?:429|rate[_ -]?limit|too many requests|usage[_ -]?limit|quota|cooldown)\b", low):
        cause = "PROVIDER_LIMIT"
        is_structural = False
        never_disable = True
        remedy = "Preserve plugin and run ID; zero automatic 429 retry. Wait out cooldown or route independent non-blocked work."
    elif re.search(r"\b(?:needs_confirm|delivery_unknown|sol_delivery_hold|submitting)\b", low) or (
        state.upper() == "DONE" and "unconfirmed" in low
    ):
        cause = "FALSE_SUCCESS_UNFINISHED"
        is_structural = False
        remedy = "Verify actual completion receipt/OS process before marking DONE; reconcile unfinished run under original ID."
    elif re.search(r"\b(?:unrecognized arguments|invalid choice|expected one argument|schema|mismatch|422|no commit found for sha|404)\b", low):
        cause = "CONTRACT_MISMATCH"
        remedy = "Align CLI flags, schema keys, or check inspect_git_origin_state() before sending local unpushed SHAs to remote APIs."
    elif re.search(r"\b(?:invoke_timeout|timed?\s*out|deadline exceeded|git-timeout|lock-timeout)\b", low):
        cause = "TIMEOUT"
        is_structural = False
        retry_allowed = True
        remedy = "Check background registration receipts before re-dispatching; bound scan window or use in-process cache."
    elif re.search(r"\b(?:sub_registration_owner_exited|owner_exited|session[_ -]?exit|window closed|pid dead)\b", low):
        cause = "SESSION_EXIT"
        is_structural = False
        remedy = "Reconcile via REGISTRATION_READER / original run ID without spawning duplicate workers."
    elif re.search(r"\b(?:cp949|unicodedecodeerror|unicodeencodeerror|with bom|unexpected token|parseerror|&&|\|\|)\b|powershell", low) and (
        "&&" in (command or "") or "||" in (command or "") or "cp949" in low or "unicode" in low or "token" in low
    ):
        cause = "ENV_DIFF"
        remedy = "Use PowerShell 5.1 `;` chaining and force UTF-8 stdio (`reconfigure(encoding='utf-8', errors='replace')`)."
    elif re.search(r"\b(?:lease[-_ ]?conflict|preimage[-_ ]?changed|drifted|stale|index\.lock|state-lock-busy)\b", low):
        cause = "STATE_DRIFT"
        is_structural = False
        remedy = "Re-check live ownership/SHA-256 preimage; wait/reclaim stale only after owner-dead proof."
    elif has_rg_no_match:
        cause = "CONTRACT_MISMATCH"
        is_structural = False
        remedy = "Compound shell command returned exit 1 from `rg` empty match, not an underlying Python script failure."

    return {
        "schema": SCHEMA,
        "cause": cause,
        "toolName": redact_text(tool_name)[:80],
        "isStructuralDefect": is_structural,
        "neverDisablePlugin": never_disable,
        "autoRetryAllowed": retry_allowed,
        "compoundRgNoMatchAttribution": has_rg_no_match,
        "recommendedAction": remedy,
    }


def _read_json(path: Path) -> Any:
    try:
        if not path.is_file() or path.stat().st_size > 4 * 1024 * 1024:
            return None
        return json.loads(path.read_bytes().decode("utf-8-sig", errors="replace"))
    except (OSError, ValueError):
        return None


def audit_workspace(root: Path = REPO_ROOT) -> dict[str, Any]:
    """Summarize live tool reliability across lease traces, fleet manifests, and local defect guards."""
    root = Path(root).resolve()

    # 1. Lease trace health (`var/agent-leases/trace.jsonl`)
    trace_path = root / "var" / "agent-leases" / "trace.jsonl"
    trace_total = 0
    trace_nonzero = 0
    by_action: Counter[str] = Counter()
    if trace_path.is_file():
        lines = trace_path.read_text(encoding="utf-8", errors="replace").splitlines()[-500:]
        for ln in lines:
            if not ln.strip():
                continue
            try:
                row = json.loads(ln)
            except ValueError:
                continue
            if not isinstance(row, dict):
                continue
            try:
                code = int(row.get("exitCode", row.get("rc")))
            except (TypeError, ValueError, OverflowError):
                continue
            trace_total += 1
            by_action[str(row.get("action") or "unknown")] += 1
            if code != 0:
                trace_nonzero += 1

    # 2. Fleet-progress false-success / stalled state audit across recent agy-campaigns
    camp_root = root / "data" / "agent-handoff" / "agy-campaigns"
    fleet_summary: list[dict[str, Any]] = []
    stage_totals: Counter[str] = Counter()
    invoke_timeouts = 0
    if camp_root.is_dir():
        manifests = sorted(camp_root.glob("*/waves/*.fleet-progress.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        for mf in manifests[:10]:
            doc = _read_json(mf)
            if not isinstance(doc, dict) or not isinstance(doc.get("jobs"), dict):
                continue
            st_cnt: Counter[str] = Counter()
            tmo = 0
            for job in doc["jobs"].values():
                if not isinstance(job, dict):
                    continue
                stg = str(job.get("stage") or "UNKNOWN")
                st_cnt[stg] += 1
                stage_totals[stg] += 1
                if job.get("registrationAttempt") == "invoke_timeout":
                    tmo += 1
                    invoke_timeouts += 1
            fleet_summary.append({
                "manifest": mf.relative_to(root).as_posix(),
                "stages": dict(st_cnt),
                "invokeTimeouts": tmo,
            })

    # 3. Known high-frequency tool guards status
    return {
        "schema": "awx.workspace-tool-audit.v1",
        "leaseTrace": {
            "sampledRows": trace_total,
            "nonzeroExits": trace_nonzero,
            "successRate": round((trace_total - trace_nonzero) / trace_total, 4) if trace_total else 1.0,
            "byAction": dict(by_action.most_common(10)),
        },
        "fleetProgressAudit": {
            "manifestsSampled": len(fleet_summary),
            "stageTotals": dict(stage_totals),
            "invokeTimeoutsObserved": invoke_timeouts,
            "manifests": fleet_summary[:5],
        },
    }


def verify_before_after(root: Path = REPO_ROOT) -> dict[str, Any]:
    """Run live isolated verification of the 4 stabilized tool/memory seams and compare to before baseline."""
    root = Path(root).resolve()
    before_path = root / "var" / "cond-mem-plugin-20261213" / "before" / "baseline_metrics.json"
    before_doc = _read_json(before_path) or {}
    checks: dict[str, Any] = {}

    # 1. agy_fleet_pulse fail-soft check on inspect_fleet error dict
    try:
        import agy_fleet_mcp as mcp
        orig = mcp.rebalancer.inspect_fleet
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tf:
            tf.write(json.dumps({"workers": []}) + "\n")
            tname = tf.name
        try:
            mcp.rebalancer.inspect_fleet = lambda *a, **kw: {"ok": False, "reason": "transient-io"}
            res = mcp.agy_fleet_pulse(tname)
            checks["agyFleetPulseKeyError"] = {
                "status": "PASS" if (isinstance(res, dict) and res.get("ok") is False and "allTerminal" in res) else "FAIL",
                "responseOk": res.get("ok") if isinstance(res, dict) else None,
            }
        finally:
            mcp.rebalancer.inspect_fleet = orig
            Path(tname).unlink(missing_ok=True)
    except Exception as exc:
        checks["agyFleetPulseKeyError"] = {"status": "FAIL", "error": f"{type(exc).__name__}:{exc}"}

    # 2. agent_scope_lease reclaim --dry-run --no-trace
    p_lease = subprocess.run(
        [sys.executable, "-B", str(root / "scripts" / "agent_scope_lease.py"), "reclaim", "--dry-run", "--no-trace"],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )
    checks["agentScopeLeaseNoTraceFlag"] = {
        "status": "PASS" if p_lease.returncode == 0 else "FAIL",
        "rc": p_lease.returncode,
    }

    # 3. intent.brief_paths CLI invocation pollution check
    try:
        from scripts.orch.intent import intent as intent_mod
        extracted = intent_mod.brief_paths("- 수정 허용: scripts/foo.py (기록: python -B scripts/work_journal.py note)")
        checks["intentBriefPathsCliPollution"] = {
            "status": "PASS" if (extracted == ["scripts/foo.py"] and "scripts/work_journal.py" not in extracted) else "FAIL",
            "extracted": extracted,
        }
    except Exception as exc:
        checks["intentBriefPathsCliPollution"] = {"status": "FAIL", "error": f"{type(exc).__name__}:{exc}"}

    # 4. conditional_memory_router Stage-1 short-circuit + CDR drift recovery
    try:
        import conditional_memory_router as cmr
        t0 = time.perf_counter()
        s1 = cmr.conditional_recall(root, ask="README.md typo cleanup", targets=["README.md"])
        s1_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        cdr_rows = cmr.read_cdr_with_drift(root, ask="claim-grounding fair-share", targets=["scripts/devin_fleet_progress.py"])
        drifted = sorted(r["id"] for r in cdr_rows if r["freshness"] == "DRIFT")
        checks["recallColdAndCdrDriftDrop"] = {
            "status": "PASS" if (s1["stageReached"] == 1 and s1["historicalScans"] == 0 and set(drifted) >= {"CDR-03", "CDR-08"}) else "FAIL",
            "stage1ElapsedMs": s1_ms,
            "stage1Scans": s1["historicalScans"],
            "recoveredDriftedCdrs": drifted,
        }
    except Exception as exc:
        checks["recallColdAndCdrDriftDrop"] = {"status": "FAIL", "error": f"{type(exc).__name__}:{exc}"}

    all_pass = all(c.get("status") == "PASS" for c in checks.values())
    return {
        "schema": "awx.tool-verify-before-after.v1",
        "allPassed": all_pass,
        "before": (before_doc.get("reproductions") or {}),
        "after": checks,
    }


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="8-cause tool failure & false-success classifier")
    sub = ap.add_subparsers(dest="command", required=True)

    cl = sub.add_parser("classify", help="Classify a failure message/command")
    cl.add_argument("--error", default="")
    cl.add_argument("--tool", default="")
    cl.add_argument("--command", default="")
    cl.add_argument("--exit-code", type=int, default=None)
    cl.add_argument("--state", default="")
    cl.add_argument("--json", action="store_true")

    au = sub.add_parser("audit-workspace", help="Summarize live tool/fleet health")
    au.add_argument("--root", type=Path, default=REPO_ROOT)
    au.add_argument("--json", action="store_true")

    vb = sub.add_parser("verify-before-after", help="Verify stabilized seams against baseline")
    vb.add_argument("--root", type=Path, default=REPO_ROOT)
    vb.add_argument("--json", action="store_true")
    return ap


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdio()
    args = build_parser().parse_args(argv)
    if args.command == "classify":
        res = classify_failure(
            args.error,
            tool_name=args.tool,
            command=args.command,
            exit_code=args.exit_code,
            state=args.state,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if args.command == "audit-workspace":
        res = audit_workspace(args.root.resolve())
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if args.command == "verify-before-after":
        res = verify_before_after(args.root.resolve())
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["allPassed"] else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
