#!/usr/bin/env python3
"""agent_recovery_status.py — one-call blocker/recovery summary.

Replaces the repeated 5+ command recovery drill
(work_journal list + lease status + reclaim dry-run + docs lookup +
checkpoint-begin failure interpretation) with a single JSON answer.
Directive: .devin/PROMPTS/codex-weekly-skill-directive-20260924.md P2.

Actions:
  status [--targets targets.json] [--skip-lease-scan]
      leases   : begin allowed? conflict owners (hashed) + quarantine candidates
      journals : in_progress journals with age + cleanup suggestion
      nextActions : ordered guidance for the current state
  guide --reason <firstBlockingRule>
      static map from a failed checkpoint/lease reason to the next action
  observe-run --run-id <expected> < sanitized-observation.json
      read-only interpretation of a caller-supplied native run observation;
      never starts/retries a command or verifies process liveness itself

Read-only: never releases, reclaims, or edits foreign journals/leases.
Exit codes: 0 ok (including "holds found"), 2 usage/subprocess error.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

# nmb1110: best-effort — reconfigure 실패해도 JSON 출력 경로는 그대로 동작
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

SCHEMA = "awx.agent-recovery-status.v1"
SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
STALE_JOURNAL_HOURS = 24

GUIDE = {
    "source-lease-scope": [
        "Declare every target in the lease TargetManifest (docs/*.md, "
        "agent-prompts/, .agents/skills/**.md are artifacts — split them "
        "into a lease-free cycle).",
        "Or re-begin the lease with the missing paths added.",
    ],
    "source-owner-lease-required": [
        "Acquire a target-scoped lease: source_edit_session.ps1 -Action "
        "begin -TargetManifest <targets.json>.",
        "Or restrict targets to artifact paths (docs/, agent-prompts/, "
        ".agents/skills/**.md, root Markdown).",
    ],
    "source-lease-expired": [
        "Renew: source_edit_session.ps1 -Action heartbeat -LeaseFingerprint <f>.",
        "If the lease is foreign and stale: lease_conflict_autoflow.py "
        "reclaim --dry-run, then reclaim (never force-release a live lease).",
    ],
    "source-lease-drift": [
        "Re-read the lease.json bytes; a renewal rewrote it. Re-run begin "
        "with the current fingerprint.",
    ],
    "checkpoint-already-exists": [
        "Use a fresh <taskId>/cycle-NN directory, or inspect/restore the "
        "existing run first (codex_work_checkpoint.py status|restore).",
    ],
    "credential-path-protected": [
        "Remove the credential path from targets; .env/.pem/.key/.p12/.pfx/"
        ".jks are never checkpoint targets.",
    ],
    "invalid-or-unavailable-local-evidence": [
        "Write a decision packet JSON with goalId/reasonCode/risk(5 factors "
        "0-4)/gates(8 bools), then assess+begin.",
    ],
    "backup-preserve-failed": [
        "Do NOT start the change — preimage could not be preserved. Check "
        "disk/path permissions, then retry begin.",
    ],
}


def _strict_json(text):
    def reject_constant(value):
        raise ValueError("non-finite-json")
    def unique_object(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("duplicate-json-key")
            obj[key] = value
        return obj
    return json.loads(text, parse_constant=reject_constant,
                      object_pairs_hook=unique_object)


def _reported_error(data):
    if type(data.get("httpStatus")) is int and data["httpStatus"] in (401, 403, 429):
        return f"http-stop:{data['httpStatus']}"
    if data.get("errorCategory") == "HTTP_STOP":
        return "http-stop:reported"
    if (data.get("errorCategory") == "ACCESS_DENIED" or
            data.get("status") in ("denied", "access_denied") or
            data.get("reasonCode") == "access-denied"):
        return "access-denied"
    if data.get("status") in ("unavailable", "skipped", "error"):
        reason = data.get("reasonCode")
        if reason in ("tool-unavailable", "invalid-arguments", "file-not-found",
                      "access-denied", "execution-not-run", "execution-unknown"):
            return reason
        return f"reported-status({data['status']})"
    return None


def _unavailable(error):
    category, next_action = "EVIDENCE_UNAVAILABLE", "inspect-local-evidence"
    for prefix, kind, action in (
        ("tool-unavailable", "TOOL_UNAVAILABLE", "use-existing-same-scope-read-fallback"),
        ("invalid-arguments", "INVALID_ARGUMENTS", "correct-local-arguments"),
        ("file-not-found", "FILE_NOT_FOUND", "verify-local-input-path"),
        ("access-denied", "ACCESS_DENIED", "preserve-denial:stop-same-action"),
        ("http-stop:", "HTTP_STOP", "preserve-stop:no-further-request"),
        ("execution-not-run", "NOT_RUN", "inspect-original-run-request"),
        ("execution-unknown", "EXECUTION_UNKNOWN", "inspect-native-run-status"),
        ("empty-output", "EMPTY_OUTPUT", "inspect-local-output"),
        ("non-json-output", "INVALID_OUTPUT", "inspect-local-output"),
        ("non-object-output", "INVALID_OUTPUT", "inspect-local-output"),
        ("subprocess-error", "COMMAND_FAILED", "inspect-local-command-result"),
    ):
        if error.startswith(prefix):
            category, next_action = kind, action
            break
    return {"status": "unavailable", "error": error,
            "errorCategory": category, "nextAction": next_action}


def _run(cmd, timeout=60, allowed_exit_codes=(0,)):
    # nmb1110: best-effort — spawn/실행 예외는 (None, 사유코드) 로 변환되어
    # _unavailable 을 통해 출력 JSON 으로 표면화됨 (삼킴 아님)
    try:
        proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True,
                              text=True, timeout=timeout)
    except FileNotFoundError:
        return None, "tool-unavailable"
    except PermissionError:
        return None, "access-denied"
    except subprocess.TimeoutExpired:
        return None, "execution-unknown:timeout"
    except OSError:
        return None, "execution-unknown:os-error"
    if proc.returncode not in allowed_exit_codes:
        # Only explicit structured failure reasons are classified; exit 2 alone
        # is not proof of bad arguments, and stderr is never echoed.
        # nmb1110: best-effort — 비JSON 이면 구조화 사유 탐색을 건너뛰고
        # 아래 subprocess-error(exit=N) 로 실패가 그대로 보고됨
        try:
            data = _strict_json(proc.stdout.strip())
        except ValueError:
            data = None
        if isinstance(data, dict):
            error = _reported_error(data)
            if error:
                return None, error
        return None, f"subprocess-error(exit={proc.returncode})"
    if not proc.stdout.strip():
        return None, f"empty-output(exit={proc.returncode})"
    # nmb1110: surfaced — 비JSON 출력은 사유코드로 반환되어 표면화됨 (삼킴 아님)
    try:
        data = _strict_json(proc.stdout.strip())
    except ValueError:
        return None, f"non-json-output(exit={proc.returncode})"
    if not isinstance(data, dict):
        return None, "non-object-output"
    error = _reported_error(data)
    if error:
        return None, error
    return data, None


def _journal_summary(root):
    data, err = _run([sys.executable, "-B", str(SCRIPTS / "work_journal.py"),
                      "list", "--active", "--root", str(root)])
    if err:
        return _unavailable(err)
    tasks = data.get("tasks")
    if not isinstance(tasks, list) or any(not isinstance(task, dict)
                                          for task in tasks):
        return _unavailable("invalid-journal-output")
    now = datetime.now(timezone.utc)
    rows = []
    for task in tasks:
        age_h = None
        try:
            stamp = datetime.fromisoformat(
                str(task.get("updatedAtUtc", "")).replace("Z", "+00:00"))
            age_h = round((now - stamp).total_seconds() / 3600, 1)
        except (ValueError, TypeError) as exc:
            print(f"[NMB] _journal_summary: {type(exc).__name__}: "
                  f"{str(exc)[:80]}", file=sys.stderr)
        rows.append({
            "taskId": task.get("taskId"),
            "agent": task.get("agent"),
            "status": task.get("status"),
            "ageHours": age_h,
            "purpose": str(task.get("purpose") or "")[:120],
            "suggestion": ("stale-candidate: 진행 여부 미확인 — 소유자 확인 또는 "
                           "정리 제안" if age_h is not None
                           and age_h > STALE_JOURNAL_HOURS
                           else "recent" if age_h is not None
                           else "timestamp-unparseable: updatedAtUtc 해석 "
                                "실패 — 소유자 확인"),
        })
    return {"status": "ok", "inProgressCount": len(rows), "journals": rows}


def _lease_summary(root, targets_manifest):
    cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
           str(ROOT / "__patch_drop__" / "source_edit_session.ps1"),
           "-Action", "status", "-Root", str(root), "-Json"]
    if targets_manifest:
        cmd += ["-TargetManifest", targets_manifest]
    # Status exit 7 is the documented blocking-inventory verdict, not a
    # subprocess failure. Retain it only with the expected inventory shape.
    data, err = _run(cmd, timeout=90, allowed_exit_codes=(0, 7))
    if err:
        return _unavailable(err)
    counts = ("sourceLeaseBlockingCount", "sourceLeaseActiveCount",
              "sourceLeaseCorruptCount", "sourceLeaseExpiredCount")
    if any(type(data.get(key)) is not int or data[key] < 0 for key in counts):
        return _unavailable("invalid-lease-output")
    conflict = data.get("targetConflict")
    if ((targets_manifest or conflict is not None) and
            (not isinstance(conflict, dict) or
             type(conflict.get("allowed")) is not bool)):
        return _unavailable("invalid-target-conflict-output")
    out = {
        "status": "ok",
        "blockingCount": data.get("sourceLeaseBlockingCount"),
        "activeCount": data.get("sourceLeaseActiveCount"),
        "corruptCount": data.get("sourceLeaseCorruptCount"),
        "expiredCount": data.get("sourceLeaseExpiredCount"),
        "topics": data.get("sourceLeaseActiveTopics") or [],
    }
    if isinstance(conflict, dict):
        out["beginAllowed"] = conflict.get("allowed")
        out["conflictingPaths"] = conflict.get("conflictingPaths")
    return out


def _reclaim_candidates(root):
    data, err = _run([sys.executable, "-B",
                      str(SCRIPTS / "lease_conflict_autoflow.py"), "reclaim",
                      "--dry-run", "--root", str(root)])
    if err:
        return _unavailable(err)
    fields = ("reclaimed", "candidates", "skipped")
    if (not any(key in data for key in fields) or
            any(not isinstance(data[key], list) for key in fields if key in data)):
        return _unavailable("invalid-reclaim-output")
    return {"status": "ok",
            "candidates": (data or {}).get("reclaimed")
            or (data or {}).get("candidates") or [],
            "skipped": (data or {}).get("skipped") or []}


def _next_actions(leases, journals, reclaim):
    actions = []
    for name, field in (("leases", leases), ("journals", journals),
                        ("quarantineCandidates", reclaim)):
        if field.get("status") != "ok":
            actions.append(f"evidence-incomplete: {name} status="
                           f"{field.get('status', 'unknown')}; dependent-step-waits; "
                           f"{field.get('nextAction', 'inspect-local-evidence')}")
    if leases.get("status") == "ok":
        if leases.get("beginAllowed") is False:
            actions.append("target-conflict: proceed non-overlapping paths "
                           "only; never force-release a live lease")
        elif leases.get("beginAllowed") is not True:
            actions.append("target-evidence-missing: target overlap unverified; "
                           "supply --targets <TargetManifest JSON file>")
        if (leases.get("expiredCount") or 0) > 0 or reclaim.get("candidates"):
            actions.append("stale lease candidates exist: "
                           "lease_conflict_autoflow.py reclaim (dry-run "
                           "already shown) with your --task")
    stale_journals = [j for j in journals.get("journals", [])
                      if j.get("suggestion", "").startswith("stale")]
    if stale_journals:
        actions.append(f"{len(stale_journals)} in_progress journal(s) idle "
                       f">{STALE_JOURNAL_HOURS}h — 진행 여부 미확인; check "
                       "owner before cleanup, never mark done on their behalf")
    if not actions:
        actions.append("no blockers observed — begin/checkpoint may proceed")
    return actions


def cmd_status(args) -> dict:
    root = Path(args.root).resolve()
    journals = _journal_summary(root)
    leases = {"status": "skipped"} if args.skip_lease_scan \
        else _lease_summary(root, args.targets)
    reclaim = _reclaim_candidates(root)
    return {
        "schemaVersion": SCHEMA,
        "leases": leases,
        "quarantineCandidates": reclaim,
        "journals": journals,
        "evidenceStatus": ("complete" if all(
            field.get("status") == "ok" for field in (leases, journals, reclaim))
            and type(leases.get("beginAllowed")) is bool
            else "incomplete"),
        "nextActions": _next_actions(leases, journals, reclaim),
    }


def cmd_guide(args) -> dict:
    reason = str(args.reason or "").strip()
    steps = GUIDE.get(reason)
    return {
        "schemaVersion": SCHEMA,
        "reason": reason,
        "known": reason in GUIDE,
        "nextActions": steps or [
            "unmapped reason — read the blockingEvidence field, keep the "
            "hold, and check docs/codex-autonomous-work.md",
        ],
        "knownReasons": sorted(GUIDE),
    }


def cmd_observe_run(args) -> dict:
    # This is diagnostic input, never authority to execute or retry. Only
    # allowlisted state fields affect output; raw input is never returned.
    out = {"schemaVersion": SCHEMA, "evidenceSource": "caller-supplied-observation",
           "executionVerified": False, "automaticRetry": False,
           "reportedRunState": "UNKNOWN", "nextAction": "inspect-native-run-status"}
    # nmb1110: best-effort — UNKNOWN+stderr="" 은 테스트된 무결 축약 계약
    # (test_agent_recovery_observations.py:268); 파싱 실패는 UNKNOWN 으로 보고
    try:
        text = sys.stdin.read(65537)
        data = _strict_json(text) if len(text) <= 65536 else None
    except (ValueError, OSError, RecursionError):
        data = None
    if not isinstance(data, dict):
        return out
    error = _reported_error(data)
    if error == "access-denied" or (error and error.startswith("http-stop:")):
        out["nextAction"] = "preserve-stop:no-further-request"
        return out
    if not args.run_id.strip() or data.get("runId") != args.run_id:
        return out
    status, process = data.get("status"), data.get("processState")
    exit_code = data.get("exitCode")
    if (status == "running" and process == "alive" and
            data.get("identityConfirmed") is True and
            data.get("started") is not False and exit_code is None):
        out.update(reportedRunState="RUNNING", nextAction="wait-existing-run")
    elif (status == "not_run" and data.get("started") is False and
          process == "not-started" and data.get("pid") is None and exit_code is None):
        out.update(reportedRunState="NOT_RUN", nextAction="inspect-original-run-request")
    elif (process == "dead" and data.get("identityConfirmed") is True and
          data.get("started") is not False and type(exit_code) is int):
        if status == "completed" and exit_code == 0:
            out.update(reportedRunState="COMPLETED", nextAction="inspect-existing-result")
        elif status == "failed" and exit_code != 0:
            out.update(reportedRunState="FAILED", nextAction="inspect-original-run-request")
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    p = sub.add_parser("status")
    p.add_argument("--root", default=str(ROOT))
    p.add_argument("--targets", help="TargetManifest JSON for scoped begin check")
    p.add_argument("--skip-lease-scan", action="store_true",
                   help="skip the PowerShell lease inventory (journals+reclaim only)")
    p = sub.add_parser("guide")
    p.add_argument("--reason", required=True)
    p = sub.add_parser("observe-run", help="interpret sanitized native run status from stdin")
    p.add_argument("--run-id", required=True, help="expected existing run ID; never starts a run")
    args = parser.parse_args(argv)

    if args.action == "status":
        result = cmd_status(args)
    elif args.action == "guide":
        result = cmd_guide(args)
    else:
        result = cmd_observe_run(args)
    print(json.dumps(result, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
