#!/usr/bin/env python3
"""agent_work_pipeline.py — turn a pasted brief into a phased work plan
with a turn budget and a human-review summary (0913g0/0924b0 lineage,
weekly directive P8).

Phase sequencing is delegated to devin_task_orchestrate.plan (playbook
SSOT); this adds the scheduling layer on top:
  - phase class: read-only | write | verify (from the phase's write list)
  - turn budget per phase: 2 + tool count, capped at 12
  - single JSON plan + markdown summary for human review

Actions:
  plan --brief-file <path> | --brief "<text>"
       [--out plan.json] [--summary plan.md]
  update --plan <plan.json> --done <phaseId>[,<phaseId>...]
      Recomputes remaining phases and budget after completed phases.
      Optional --state <state.json> reports task-local waits and selects the
      next ready phase. Handoff phases require current caller scope and fresh
      --task journal evidence. Readiness never grants authority or executes it.
  done-check [--task <taskId>] [--text "<claim>"]
      Completion-claim gate (contract DEMO1-DEVIN-QUARANTINE-AGENT-GRAFT-
      20260929 §C1): wraps agent_done_evidence_guard so a pipeline caller
      lints a Done/PARTIAL claim against claim text AND the task journal's
      verify events before reporting it. Exit 0 evidence ok, 2 blocked,
      3 task-or-text-required.

Exit codes: 0 ok, 2 usage/io, 3 no input. Read-only over the repo;
--out/--summary write only where asked.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))
import devin_task_orchestrate as orch  # noqa: E402
import stack_evolution_advisor  # noqa: E402

SCHEMA = "awx.agent-work-pipeline.v1"
BASE_TURNS = 2
MAX_PHASE_TURNS = 12
STATE_SCHEMA = "awx.agent-work-pipeline-state.v1"
WAIT_ACTIONS = {
    "user-decision": "await-specific-user-decision",
    "product-auth": "await-user-authentication",
    "technical-review": "complete-technical-review",
    "materials": "reconcile-required-materials",
    "denied": "preserve-denial-no-retry",
    "execution-unknown": "inspect-existing-execution",
    "source-conflict": "coordinate-source-owner-and-preimage",
    "technical-dependency": "resolve-technical-dependency",
}


def _phase_class(phase: dict) -> str:
    if phase.get("write"):
        return "write"
    if phase.get("id", "").startswith(("verify", "capture")):
        return "verify"
    return "read-only"


def _budget(phase: dict) -> int:
    return min(MAX_PHASE_TURNS, BASE_TURNS + len(phase.get("tools") or []))


def build_plan(brief: str) -> dict:
    doc = orch.plan(brief)
    phases = []
    for phase in doc.get("phases", []):
        phases.append({
            "id": phase.get("id"),
            "skill": phase.get("skill"),
            "guard": phase.get("guard"),
            "class": _phase_class(phase),
            "budgetTurns": _budget(phase),
            "tools": phase.get("tools") or [],
            "write": phase.get("write") or [],
            "skip": phase.get("skip") or [],
            "stop": phase.get("stop"),
            "dependsOn": phase.get("dependsOn", [phases[-1]["id"]] if phases else []),
        })
    execution_lanes = doc.get("executionLanes") or []
    stack_fit = doc.get("stackFit")
    adoption_checks = doc.get("adoptionChecks") or {}
    return {
        "schemaVersion": SCHEMA,
        "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
        "matchedPlaybooks": doc.get("matchedPlaybooks"),
        "forbidden": doc.get("forbidden"),
        "stackFit": stack_fit,
        "executionScopeStatus": doc.get("executionScopeStatus"),
        "executionLanes": execution_lanes,
        "adoptionChecks": adoption_checks,
        "stackAdvisory": stack_evolution_advisor.advise(
            brief,
            stack_fit=stack_fit,
            execution_lanes=execution_lanes,
            root=ROOT,
        ),
        "phases": phases,
        "totalBudgetTurns": sum(p["budgetTurns"] for p in phases),
        "humanSummary": _summary(phases),
        "doneGuard": {
            "beforeClaimingDone": "python -B scripts/agent_work_pipeline.py "
                                  "done-check --task <taskId> --text "
                                  "\"<completion claim>\"",
            "exitBlocked": 2,
        },
    }


def _summary(phases: list[dict]) -> str:
    lines = ["# 작업 계획표 (자동 생성)", ""]
    for i, p in enumerate(phases, 1):
        lines.append(f"{i}. `{p['id']}` [{p['class']}] "
                     f"skill={p['skill']} budget={p['budgetTurns']}턴")
        if p.get("stop"):
            lines.append(f"   - stop: {p['stop']}")
    lines.append("")
    lines.append(f"총 예산: {sum(p['budgetTurns'] for p in phases)}턴 / "
                 f"{len(phases)}단계")
    return "\n".join(lines)


def cmd_plan(args) -> tuple[dict, int]:
    if args.brief_file:
        brief = Path(args.brief_file).read_text(encoding="utf-8-sig")
    elif args.brief:
        brief = args.brief
    else:
        return {"schemaVersion": SCHEMA, "status": "error",
                "reason": "brief-required"}, 2
    plan_doc = build_plan(brief)
    if args.out:
        Path(args.out).write_text(
            json.dumps(plan_doc, ensure_ascii=True, indent=2),
            encoding="utf-8")
        plan_doc["planPath"] = args.out
    if args.summary:
        Path(args.summary).write_text(plan_doc["humanSummary"],
                                      encoding="utf-8")
        plan_doc["summaryPath"] = args.summary
    return plan_doc, 0


def _handoff_wait(phase, request, packet, task):
    """Consume native journal verdicts; never synthesize receipt acceptance."""
    handoff = phase.get("handoff")
    if not isinstance(handoff, dict):
        return "materials", "handoff-materials-required"
    if (not isinstance(request, dict) or
            any(not isinstance(request.get(key), str) or not request[key] for key in ("ref", "revision")) or
            handoff.get("requestRef") != request["ref"] or
            handoff.get("requestRevision") != request["revision"]):
        return "materials", "request-binding-mismatch"
    action = handoff.get("action")
    if action not in ("source-apply", "source-verify"):
        return "user-decision", "unsupported-handoff-action"
    bindings = handoff.get("sourceBindings")
    if (not isinstance(bindings, list) or not bindings or
            any(not isinstance(row, dict) or not isinstance(row.get("path"), str) or
                not row["path"] or not isinstance(row.get("sha256"), str) or
                not re.fullmatch(r"[0-9a-f]{64}", row["sha256"]) for row in bindings)):
        return "materials", "handoff-source-bindings-required"
    expected = {row["path"]: row["sha256"] for row in bindings}
    if len(expected) != len(bindings):
        return "materials", "handoff-source-bindings-required"
    if not all(isinstance(request.get(key), list) and
               all(isinstance(item, str) and item for item in request[key])
               for key in ("phaseIds", "actions", "targets")):
        return "materials", "request-scope-incomplete"
    if (phase["id"] not in request["phaseIds"] or action not in request["actions"] or
            not set(expected).issubset(request["targets"])):
        return "user-decision", "request-scope-mismatch"
    if packet is None:
        return "technical-review", "journal-evidence-required"
    if packet.get("taskId") != task:
        return "materials", "journal-task-mismatch"
    if not isinstance(packet.get("unresolved"), list):
        return "materials", "journal-unresolved-state-unknown"
    if packet["unresolved"]:
        return "technical-review", "journal-unresolved"
    stages = packet.get("completionStages", {})
    if not isinstance(stages, dict) or any(not isinstance(stages.get(name), dict) or
           stages[name].get("status") != "PASS"
           for name in ("authorCheck", "independentAcceptance")):
        return "technical-review", "review-or-checks-incomplete"
    source = packet.get("sourceCloseEvidence", {})
    if not isinstance(source, dict):
        return "source-conflict", "source-current-evidence-incomplete"
    files = source.get("files")
    if (source.get("status") != "PASS" or not isinstance(files, list) or not files or
            any(not isinstance(row, dict) or row.get("verificationStatus") != "PASS"
                or not isinstance(row.get("path"), str) for row in files)):
        return "source-conflict", "source-current-evidence-incomplete"
    observed = {row["path"]: row.get("postimageSha256") for row in files}
    if len(observed) != len(files) or observed != expected:
        return "source-conflict", "source-binding-mismatch"
    return None, None


def _schedule(phases, done, state, packet, task):
    """A read-only projection; dependency/material waits are not permissions."""
    if (not isinstance(state, dict) or state.get("schemaVersion") != STATE_SCHEMA or
            not isinstance(state.get("phases", {}), dict)):
        raise ValueError("state-schema-invalid")
    ids = [p.get("id") for p in phases]
    if (len(ids) > 200 or any(not isinstance(name, str) or not name for name in ids) or
            len(ids) != len(set(ids))):
        raise ValueError("plan-phase-identity-invalid")
    snapshots = state.get("phases", {})
    if set(snapshots) - set(ids):
        raise ValueError("state-phase-unknown")
    # A plan-only done claim cannot clear a current wait/denial/unknown state.
    ignored_done = {name for name in done if name in snapshots and
                    (not isinstance(snapshots[name], dict) or
                     snapshots[name].get("waitKind") not in (None, "none"))}
    done = done - ignored_done
    dependencies, invalid = {}, {}
    for i, phase in enumerate(phases):
        name = phase["id"]
        deps = phase.get("dependsOn", ids[i - 1:i])
        if not isinstance(deps, list) or any(not isinstance(dep, str) for dep in deps):
            invalid[name] = "dependency-invalid"
            deps = []
        elif any(dep not in ids for dep in deps):
            invalid[name] = "dependency-unknown"
        dependencies[name] = deps
    issues = {}

    def dependency_issue(name, trail):
        if name in trail:
            return "dependency-cycle"
        if name in issues:
            return issues[name]
        reason = invalid.get(name)
        if not reason:
            reason = next((issue for dep in dependencies[name]
                           if (issue := dependency_issue(dep, trail | {name}))), None)
        issues[name] = reason
        return reason

    handoff_waits = {p["id"]: _handoff_wait(p, state.get("request"), packet, task)
                     for p in phases if "handoff" in p}
    # Validate derived waits even for done claims. Propagate rejected claims
    # through dependencies before they can make downstream work ready.
    while True:
        rejected = {name for name in done if name in dependencies and (
            dependency_issue(name, set()) or
            any(dep not in done for dep in dependencies[name]) or
            handoff_waits.get(name, (None, None))[0])}
        if not rejected:
            break
        ignored_done.update(rejected)
        done = done - rejected
    rows, ready, waiting, decisions = {}, [], [], []
    for phase in phases:
        name = phase["id"]
        if name in done:
            continue
        snapshot = snapshots.get(name, {})
        kind = snapshot.get("waitKind") if isinstance(snapshot, dict) else "execution-unknown"
        reason = None
        if kind in (None, "none"):
            kind = None
            reason = dependency_issue(name, set())
            pending = [dep for dep in dependencies[name] if dep not in done]
            if reason or pending:
                kind, reason = "technical-dependency", reason or "dependency-incomplete"
            elif "handoff" in phase:
                kind, reason = handoff_waits[name]
        elif not isinstance(kind, str) or kind not in WAIT_ACTIONS:
            kind, reason = "execution-unknown", "wait-kind-unknown"
        row = {"status": "WAITING" if kind else "READY", "dependsOn": dependencies[name],
               "waitKind": kind, "reason": reason,
               "waitTarget": snapshot.get("waitTarget") if isinstance(snapshot, dict) else None,
               "waitSince": snapshot.get("waitSince") if isinstance(snapshot, dict) else None,
               "nextSafeAction": WAIT_ACTIONS[kind] if kind else "handoff-next-phase" if "handoff" in phase
                                 else "continue-existing-workflow",
               "handoffStatus": ("WAITING" if kind else "READY") if "handoff" in phase else "NOT_REQUESTED"}
        rows[name] = row
        (waiting if kind else ready).append(name)
        if kind == "user-decision":
            decisions.append(name)
    return {"phaseStates": rows, "readyPhaseIds": ready, "waitingPhaseIds": waiting,
            "userDecisionPhaseIds": decisions,
            "effectiveDone": sorted(done), "ignoredDonePhaseIds": sorted(ignored_done),
            "readinessBasis": "caller-scope-and-current-journal-evidence; not-authorization",
            "handoffExecution": "NOT_RUN", "handoffDelivery": "NOT_RUN"}


def cmd_update(args) -> tuple[dict, int]:
    if getattr(args, "acceptance_ref", []) and not getattr(args, "task", None):
        return {"schemaVersion": SCHEMA, "status": "error", "reason": "acceptance-ref-requires-task"}, 2
    if getattr(args, "run_ref", []) and not getattr(args, "task", None):
        return {"schemaVersion": SCHEMA, "status": "error", "reason": "run-ref-requires-task"}, 2
    doc = json.loads(Path(args.plan).read_text(encoding="utf-8-sig"))
    done = set()
    for item in args.done or []:
        done.update(part for part in item.split(",") if part)
    remaining = [p for p in doc.get("phases", [])
                 if p.get("id") not in done]
    phases = doc.get("phases", [])
    stages = {name: {"status": "NOT_RUN"} for name in
              ("authorCheck", "independentAcceptance", "sourceApplication", "runtimeVerification")}
    packet = None
    if getattr(args, "task", None):
        import work_journal
        packet = work_journal.handoff(getattr(args, "root", "."), args.task, write=False,
                      acceptance_refs=getattr(args, "acceptance_ref", []), run_refs=getattr(args, "run_ref", []))
        stages.update(packet["completionStages"])
    schedule = {}
    if getattr(args, "state", None):
        state = json.loads(Path(args.state).read_text(encoding="utf-8-sig"))
        schedule = _schedule(phases, done, state, packet, getattr(args, "task", None))
        done = set(schedule["effectiveDone"])
        remaining = [p for p in phases if p.get("id") not in done]
    stages["planCompletion"] = {"status": "PASS" if not remaining else "NOT_RUN",
                                "completedCount": sum(p.get("id") in done for p in phases),
                                "totalCount": len(phases)}
    next_phase = (next((p for p in remaining if p["id"] in schedule["readyPhaseIds"]), None)
                  if schedule else remaining[0] if remaining else None)
    result = {
        "schemaVersion": SCHEMA,
        "done": sorted(done),
        "remaining": [p["id"] for p in remaining],
        "remainingBudgetTurns": sum(p["budgetTurns"] for p in remaining),
        "nextPhase": next_phase,
        "complete": not remaining,
        "completeBasis": "plan-only",
        "planComplete": not remaining,
        "completionStages": stages,
        "noChangePhaseCount": sum(p.get("id") in done and p.get("result") == "NO_CHANGE" for p in phases),
        "implementationComplete": bool(not remaining and all(stages[name]["status"] == "PASS" for name in
                                       ("authorCheck", "independentAcceptance", "sourceApplication", "runtimeVerification"))),
        **schedule,
    }
    for key in ("stackFit", "executionScopeStatus", "executionLanes", "adoptionChecks", "stackAdvisory"):
        if key in doc:
            result[key] = doc[key]
    return result, 0


def cmd_done_check(args) -> tuple[dict, int]:
    try:
        import agent_done_evidence_guard as guard
    except ImportError as exc:
        return {"schemaVersion": SCHEMA, "ok": False,
                "reason": f"guard-unavailable:{type(exc).__name__}"}, 2
    if not args.task and not args.text:
        return {"schemaVersion": SCHEMA, "ok": False,
                "reasons": ["task-or-text-required"]}, 3
    reasons, detail = [], {"via": "agent_work_pipeline.done-check"}
    if args.text:
        reasons += guard.lint_text(args.text)
        detail["textLinted"] = True
    if args.task:
        jreasons, jdetail = guard.journal_reasons(
            Path(args.root).resolve(), args.task, args.text)
        reasons += jreasons
        detail.update(jdetail)
    reasons = list(dict.fromkeys(reasons))
    return {"schemaVersion": SCHEMA, "ok": not reasons,
            "reasons": reasons, "detail": detail}, (2 if reasons else 0)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--brief-file")
    p.add_argument("--brief")
    p.add_argument("--out")
    p.add_argument("--summary")
    p = sub.add_parser("update")
    p.add_argument("--plan", required=True)
    p.add_argument("--done", action="append", default=[])
    p.add_argument("--state", help="Optional task-local wait/request snapshot; readiness only, never authorization")
    p.add_argument("--task", help="Optional journal task for independently reported completion stages")
    p.add_argument("--root", default=".")
    p.add_argument("--acceptance-ref", action="append", default=[])
    p.add_argument("--run-ref", action="append", default=[])
    p = sub.add_parser("done-check")
    p.add_argument("--task")
    p.add_argument("--text")
    p.add_argument("--root", default=".")
    args = parser.parse_args(argv)

    try:
        if args.action == "done-check":
            result, code = cmd_done_check(args)
        else:
            result, code = (cmd_plan(args) if args.action == "plan"
                            else cmd_update(args))
    except (OSError, ValueError, KeyError, TypeError) as error:
        result, code = {"schemaVersion": SCHEMA, "status": "error",
                        "reason": str(error)}, 2
    print(json.dumps(result, ensure_ascii=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
