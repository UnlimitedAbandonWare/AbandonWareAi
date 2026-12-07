"""Shared task-entry preflight for Codex/Grok/Devin/Cline (awx.agent-preflight.v1).

One command, one report. Prints JSON only. Every agent that touches files runs
this first; every field is an observation (or a bounded probe), never a guess.
Observed:
  deviceBus   shared-resource registry probe (start by default; status only for
              explicit --offline-readonly investigation)
  journals    active work journals (any agent's unfinished task stays visible)
  leases      source-edit lease status incl. expired leases pending owner evidence
  changePlane ChangeIntent board summary (read-only intents.json projection)
  protections which agent adapters are observably installed (presence only;
              hook presence != enforcement - apply-time checks still bind)
  statusDoc    PROJECT_STATUS.md sha256 (the value update-row expects)
  tools        which common-guard entry points are present
  projectRoot  whether --root looks like DEMO1-PROJECT-ROOT (markers + canonical)
  signals      peer-signal packet: bus inbox refs, LEASE_RELEASE_REQUEST.md
               locations, active peer journals, and (with --agent) the
               goal-switch barrier check summary. Metadata/counts only -
               no document bodies, secrets, or conversation text.

Read-only: probes never mutate leases/journals. Exit 0 always unless the report
itself cannot be produced; degraded surfaces are fields, not exit codes.
"""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import time


def sha(path):
    import hashlib

    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def run_json(argv, cwd, timeout=30):
    # Importing preflight or asking for help must not load process machinery.
    import subprocess

    try:
        out = subprocess.run(argv, cwd=cwd, capture_output=True, text=True,
                             timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as failure:
        return {"status": "unavailable", "reason": type(failure).__name__}

    def reject_constant(value):
        raise ValueError("non-json-constant")

    stdout = out.stdout.strip()
    data, reason = None, None
    if not stdout:
        reason = "empty-json-output"
    else:
        try:
            data = json.loads(stdout, parse_constant=reject_constant)
        except ValueError:
            try:
                data = json.loads(stdout.splitlines()[-1], parse_constant=reject_constant)
            except (ValueError, IndexError):
                reason = "invalid-json-output"
        if reason is None and not isinstance(data, dict):
            data, reason = None, "json-object-required"
    report = {"status": "ok" if out.returncode == 0 and reason is None else "error",
              "exitCode": out.returncode, "result": data}
    if reason:
        report["reason"] = reason
    return report


LEASE_ACTIONS = (
    "begin", "end", "status", "verify", "bind-scope", "heartbeat", "recover",
)


def lease_guidance(leases_field):
    """Explain lease inventory vs overlap. Does not mutate leases."""
    result = {}
    if isinstance(leases_field, dict) and isinstance(leases_field.get("result"), dict):
        result = leases_field["result"]
    return {
        "schemaVersion": "awx.agent-preflight.lease-guidance.v1",
        "actions": list(LEASE_ACTIONS),
        "unsupportedActions": ["open"],
        "targetManifest": {
            "param": "TargetManifest",
            "kind": "json-file-path",
            "shape": {
                "targets": [{"path": "repo-relative", "sha256": "64-hex or null for a still-absent new file"}],
            },
            "inlineJsonNotAccepted": True,
            "unsupportedParams": ["TargetPath"],
        },
        "blockingCount": {
            "formula": "active+corrupt+expired",
            "value": result.get("sourceLeaseBlockingCount"),
            "repositoryWideHold": False,
            "meaning": "global inventory of reservations that still protect their declared targets; not proof that this session cannot proceed",
        },
        "overlap": {
            "how": "powershell -NoProfile -ExecutionPolicy Bypass -File __patch_drop__/source_edit_session.ps1 -Action status -Root . -Json -TargetManifest <json-file>",
            "fields": [
                "targetConflict.allowed",
                "targetConflict.conflictingLeaseCount",
                "targetConflict.unrelatedLeaseCount",
                "targetConflict.conflictingPaths",
            ],
            "proceedWhen": "targetConflict.allowed is true even if sourceLeaseBlockingCount > 0",
        },
        "expiredUnknown": {
            "stillBlocksOverlap": True,
            "recovery": "-Action recover quarantines proven same-host dead owners; stale reclaim (below) covers TTL/heartbeat-expired leases whose owner is not proven alive; do not delete or steal lock dirs",
            "ownerStateUnknown": "owner-evidence-needed + expired TTL/heartbeat = stale, reclaimable via the tool; a live lease (recent heartbeat or alive owner) is never force-released",
        },
        "staleReclaim": {
            "lifecycle": "live (valid TTL / recent heartbeat / alive owner) | stale (expired, owner not proven alive) | orphan (unreadable lock)",
            "tool": "python -B scripts/lease_conflict_autoflow.py reclaim [--targets <paths>] [--task <myTaskId>] [--dry-run] [--include-orphan]",
            "alias": "python -B scripts/agent_scope_lease.py reclaim",
            "policy": "stale leases are quarantined to source-edit-quarantine with receipt + stale-reclaim event + AUTO:lease-reclaimed journal; never ask the user to relay 'please end your lease' to another session",
        },
        "statusWithoutManifest": {
            "exit7IfAnyBlockingLease": True,
            "doesNotMeanRepositoryWideHold": True,
        },
        "conflictAutoflow": {
            "tool": "python -B scripts/lease_conflict_autoflow.py plan --goal-files <paths> --task <myTaskId> --execute",
            "skill": "$demo1-lease-conflict-autoflow",
            "policy": "stale overlap auto-reclaimed on --execute; live lease never forced; proceed non-overlapping targets; one informational prompt per conflict fingerprint",
        },
        "changePlane": {
            "tool": "python -B scripts/agent_change_plane.py propose|admit|renew|status|events|plan|request-release",
            "skill": "$demo1-agent-change-plane",
            "policy": "intent board over the same lease; admit delegates to begin; fence-gated renew/seal/end",
        },
    }


def change_plane_field(root):
    """Read-only projection of data/agent-handoff/change-plane/.

    Parses intents.json directly (never runs the tool, never mutates): the
    board may be absent on a fresh checkout and that is a field, not a failure.
    """
    field = {"schemaVersion": "awx.agent-preflight.change-plane.v1",
             "present": False, "activeIntents": 0, "blockedCount": 0,
             "runtimeOwner": None, "buildOwner": None, "lastEventSeq": 0}
    base = root / "data" / "agent-handoff" / "change-plane"
    intents_path = base / "intents.json"
    if not intents_path.is_file():
        return field
    field["present"] = True
    try:
        doc = json.loads(intents_path.read_bytes())
    except (OSError, ValueError):
        field["error"] = "intents-unreadable"
        return field
    live = ("admitted", "sealed")
    open_states = live + ("proposed",)
    for intent in (doc or {}).get("intents") or []:
        if not isinstance(intent, dict):
            continue
        state = intent.get("state")
        if state in open_states:
            field["activeIntents"] += 1
        elif state == "blocked":
            field["blockedCount"] += 1
        if state in live:
            for surface in intent.get("surfaces") or []:
                key = str(surface) + "Owner"
                if key in field and field[key] is None:
                    field[key] = {"intentId": intent.get("intentId"),
                                  "agent": intent.get("agent"),
                                  "taskId": intent.get("taskId")}
    nxt = (doc or {}).get("nextEventSeq")
    if isinstance(nxt, int) and nxt > 0:
        field["lastEventSeq"] = nxt - 1
    return field


JOURNAL_BASE = Path("data") / "agent-handoff" / "codex-autonomy"
RELEASE_DOC_NAME = "LEASE_RELEASE_REQUEST.md"
RELEASE_FALLBACK = Path("data") / "agent-handoff" / "change-plane" / "release-requests"
SAFE_TASK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")
SIGNAL_KINDS = ("lease_conflict", "lease_reclaim", "recovery", "hold")


def utc_iso(epoch):
    try:
        return datetime.fromtimestamp(epoch, timezone.utc).isoformat()
    except (OSError, ValueError, OverflowError):
        return None


def read_json(path, cap=524288):
    try:
        if path.stat().st_size > cap:
            return None
        return json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None


def release_requests(root, agent=None, limit=32):
    """LEASE_RELEASE_REQUEST.md locations under task dirs + the change-plane
    fallback dir. Paths/metadata only - request bodies are never copied."""
    entries = []
    base = root / JOURNAL_BASE
    if base.is_dir():
        for task_dir in sorted(base.iterdir()):
            doc = task_dir / RELEASE_DOC_NAME
            if not doc.is_file():
                continue
            journal = read_json(task_dir / "journal.json") or {}
            try:
                stat = doc.stat()
            except OSError:
                continue
            entries.append({
                "path": str(doc.relative_to(root)).replace("\\", "/"),
                "ownerTaskId": task_dir.name,
                "ownerAgent": journal.get("agent"),
                "bytes": stat.st_size,
                "mtimeUtc": utc_iso(stat.st_mtime),
                "fallback": False})
    fallback_dir = root / RELEASE_FALLBACK
    if fallback_dir.is_dir():
        for path in sorted(fallback_dir.glob("*.md")):
            try:
                stat = path.stat()
            except OSError:
                continue
            # Name shape is <fingerprint>-<ownerTaskId>; owner resolution is
            # best-effort via that task's journal.
            stem = path.stem
            owner_task = stem.split("-", 2)[2] if stem.count("-") >= 2 else None
            owner_agent = None
            if owner_task and SAFE_TASK.fullmatch(owner_task):
                doc = read_json(base / owner_task / "journal.json")
                owner_agent = (doc or {}).get("agent")
            entries.append({
                "path": str(path.relative_to(root)).replace("\\", "/"),
                "ownerTaskId": owner_task,
                "ownerAgent": owner_agent,
                "bytes": stat.st_size,
                "mtimeUtc": utc_iso(stat.st_mtime),
                "fallback": True})
    entries = entries[:limit]
    field = {"count": len(entries), "requests": entries}
    if agent:
        field["agent"] = agent
        field["addressedToAgent"] = sum(
            1 for e in entries if e.get("ownerAgent") == agent)
    return field


def peer_journals(root, journals_field, agent=None, tail=8, *, summary_only=False):
    """Active-journal summary + recent signal-kind event lines.

    Purpose strings are already truncated at journal open; event text is cut
    to 160 chars here. No file bodies, secrets, or conversation text.
    """
    journal_result = (journals_field or {}).get("result") or {}
    tasks = journal_result.get("tasks") or []
    rows = []
    for task in tasks[:32]:
        if not isinstance(task, dict):
            continue
        rows.append({"taskId": task.get("taskId"),
                     "agent": task.get("agent"),
                     "updatedAtUtc": task.get("updatedAtUtc"),
                     "eventCount": task.get("eventCount"),
                     "scopeCount": task.get("scopeCount"),
                     "purpose": str(task.get("purpose") or "")[:120]})
    field = {"activeCount": len(rows)}
    if not summary_only:
        recent = []
        base = root / JOURNAL_BASE
        for row in rows[:16]:
            task_id = str(row.get("taskId") or "")
            if not SAFE_TASK.fullmatch(task_id):
                continue
            doc = read_json(base / task_id / "journal.json") or {}
            for event in (doc.get("events") or [])[-40:]:
                if not isinstance(event, dict):
                    continue
                kind = str(event.get("kind") or "")
                text = str(event.get("text") or "")
                if kind in SIGNAL_KINDS or text.startswith("AUTO:"):
                    recent.append({"taskId": task_id, "at": event.get("at"),
                                   "kind": kind, "text": text[:160]})
        field.update(journals=rows, recentSignals=recent[-tail:])
    coverage = (journal_result.get("discovery") or {}).get("coverage")
    if coverage is not None:
        field["coverage"] = coverage
    if agent:
        field["agent"] = agent
        field["ownActiveCount"] = sum(
            1 for r in rows if r.get("agent") == agent)
        field["peerActiveCount"] = len(rows) - field["ownActiveCount"]
    return field


def inbox_field(root, py, probe=None):
    """awx_device_bus.py inbox as a compact signal - refs only, last 5."""
    res = (probe or run_json)([py, "-B", "scripts/awx_device_bus.py", "inbox",
                              "--root", str(root)], root)
    result = res.get("result") if isinstance(res.get("result"), dict) else {}
    refs = result.get("eventRefs") or []
    return {"status": res.get("status"), "exitCode": res.get("exitCode"),
            "observedStatus": result.get("status"),
            "eventCount": result.get("eventCount"),
            "latestEventRefs": [str(r) for r in refs[-5:]]}


def goal_switch_field(root, py, agent, probe=None, *, skip_lease_scan=False):
    """Optional barrier-check summary; needs an owner name to be meaningful."""
    if not agent:
        return {"status": "skipped",
                "reason": "agent not provided; run demo1_goal_switch_barrier.py check --agent <name>"}
    cmd = [py, "-B", "scripts/demo1_goal_switch_barrier.py", "check",
           "--root", str(root), "--agent", agent, "--no-auto-reap"]
    if skip_lease_scan:
        cmd.append("--skip-lease-scan")
    res = (probe or run_json)(cmd, root, timeout=30)
    result = res.get("result") if isinstance(res.get("result"), dict) else {}
    keep = ("ownedInProgressCount", "foreignInProgressCount",
            "switchRequired", "allowedOpen", "recommendedNext", "leaseScan")
    check = {k: result.get(k) for k in keep}
    check["ownedLeaseCount"] = len(result.get("ownedLeases") or [])
    return {"status": res.get("status"), "exitCode": res.get("exitCode"),
            "check": check}


def signals_field(root, py, agent, journals_field, probe=None, *, summarize_journals=False, skip_lease_scan=False):
    return {"schemaVersion": "awx.agent-preflight.signals.v1",
            "agent": agent,
            "inbox": inbox_field(root, py, probe),
            "releaseRequests": release_requests(root, agent),
            "peerJournals": peer_journals(root, journals_field, agent, summary_only=summarize_journals),
            "goalSwitch": goal_switch_field(root, py, agent, probe, skip_lease_scan=skip_lease_scan)}


def bounded_inventory(value):
    """Retain inventory counts and samples without overflowing an MCP response."""
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        if key == "purpose":  # Task prose is not needed for a guard observation.
            continue
        if isinstance(item, list):
            result[key] = [bounded_inventory(row) for row in item[:5]]
            result[key + "TotalCount"] = len(item)
            result[key + "Truncated"] = len(item) > 5
        else:
            result[key] = bounded_inventory(item)
    return result


def collect(root, agent=None, offline_readonly=False, probe_budget_seconds=None):
    root = Path(root).resolve()
    py = sys.executable
    if probe_budget_seconds is not None and (
            not offline_readonly or not 0 < probe_budget_seconds <= 15):
        raise ValueError("bounded-readonly-budget-required")
    deadline = (time.monotonic() + probe_budget_seconds
                if probe_budget_seconds is not None else None)

    def probe(argv, cwd, timeout=30):
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return {"status": "skipped", "reason": "probe-budget-exhausted"}
            timeout = min(timeout, 3, remaining)
        return run_json(argv, cwd, timeout=timeout)

    report = {"schemaVersion": "awx.agent-preflight.v1", "root": str(root),
              "mode": "offline-readonly" if offline_readonly else "standard"}

    device_bus = [py, "-B", "scripts/awx_device_bus.py", "status" if offline_readonly else "start"]
    if deadline is not None:
        device_bus.append("--recent-registry")
    report["deviceBus"] = probe([*device_bus, "--root", str(root)], root, timeout=45)

    journals = [py, "-B", "scripts/work_journal.py", "list", "--active"]
    if deadline is not None:
        journals.append("--recent-journals")
    report["journals"] = probe(journals, root)

    leases_script = root / "__patch_drop__" / "source_edit_session.ps1"
    if leases_script.is_file():
        report["leases"] = probe(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
             str(leases_script), "-Action", "status", "-Root", str(root),
             "-Json"], root, timeout=45)
    else:
        report["leases"] = {"status": "unavailable", "reason": "session-script-missing"}
    report["leaseGuidance"] = lease_guidance(report.get("leases"))
    report["changePlane"] = change_plane_field(root)
    report["signals"] = signals_field(root, py, agent, report.get("journals"), probe,
                                       summarize_journals=deadline is not None,
                                       skip_lease_scan=offline_readonly)

    def rel(*parts):
        p = root.joinpath(*parts)
        return {"present": p.exists(), "sha256": sha(p) if p.is_file() else None}

    report["protections"] = {
        "codexHook": rel(".codex", "hooks.json"),
        "devinHook": rel(".devin", "hooks.v1.json"),
        "grokDir": rel(".grok"),
        "clineRules": rel(".clinerules"),
        "agentsMd": rel("AGENTS.md"),
        "workLedgerSkill": rel(".agents", "skills", "demo1-work-ledger", "SKILL.md"),
    }
    status = root / "docs" / "PROJECT_STATUS.md"
    report["statusDoc"] = {"path": str(status), "present": status.is_file(),
                           "sha256": sha(status)}
    report["tools"] = {name: rel("scripts", name)["present"] for name in (
        "codex_work_checkpoint.py", "run_verified_command.py", "status_doc.py",
        "work_journal.py", "codex_home_quarantine.py", "awx_session_evidence.py",
        "agent_preflight.py", "agent_session_watch.py", "agent_work_guard.py",
        "agent_machine_context.py")}
    ratchet = root / "scripts" / "behavior_ratchet.py"
    if deadline is not None:
        # Ratchet check may restore files; an MCP observation must not run it.
        report["behaviorRatchet"] = {"status": "skipped",
                                     "reason": "bounded-readonly-observation"}
    elif ratchet.is_file() and (root / "configs" / "behavior-ratchet.json").is_file():
        report["behaviorRatchet"] = probe(
            [py, "-B", str(ratchet), "--root", str(root), "check", "--json"],
            root, timeout=30)
        # check exit 4 (REVERTED) surfaces as status=error here; it is a
        # ratchet verdict, never a preflight failure.
    else:
        report["behaviorRatchet"] = {"status": "unavailable",
                                     "reason": "ratchet-tool-missing"}
    report["machineContext"] = {
        "command": "python -B scripts/agent_machine_context.py [--pretty]",
        "present": rel("scripts", "agent_machine_context.py")["present"],
        "skill": "demo1-agent-machine-context",
        "note": "one-shot machine/env/tool/db-lane JSON probe; env names only, secrets never emitted"}
    guard = root / "scripts" / "agent_work_guard.py"
    if guard.is_file():
        report["projectRoot"] = probe(
            [py, "-B", str(guard), "root", "--root", str(root)], root, timeout=20)
    else:
        report["projectRoot"] = {"status": "unavailable",
                                 "reason": "work-guard-missing"}
    embed_guard = root / "scripts" / "embed_provider_order_guard.py"
    if embed_guard.is_file():
        # WARN mode (no --strict): a nonzero exit is a guard verdict
        # (0 PASS / 1 FAIL / 2 WARN), never a preflight failure.
        report["embedProviderOrder"] = probe(
            [py, "-B", str(embed_guard), "--root", str(root), "--json"],
            root, timeout=30)
    else:
        report["embedProviderOrder"] = {"status": "unavailable",
                                        "reason": "embed-guard-missing"}
    doctor = root / "scripts" / "envboot" / "doctor.py"
    if deadline is not None:
        # Doctor can inspect credentials/network; keep the status tool observational.
        report["envboot"] = {"mode": "WARN", "status": "skipped",
                             "reason": "bounded-readonly-observation"}
    else:
        report["envboot"] = {"mode": "WARN", **probe(
            [py, "-B", str(doctor), "check", "--root", str(root), "--fast", "--json"],
            root, timeout=5)} if doctor.is_file() else {
                "mode": "WARN", "status": "unavailable", "reason": "doctor-missing"}
    if deadline is not None:
        for field in ("deviceBus", "journals", "leases", "signals",
                      "projectRoot", "embedProviderOrder"):
            report[field] = bounded_inventory(report[field])
    return report


def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--agent", default=None,
                        help="caller agent name; scopes signals "
                             "(releaseRequests for-me count, own vs peer "
                             "journals, goal-switch barrier check)")
    parser.add_argument("--offline-readonly", action="store_true",
                        help="explicit offline read-only investigation: observe "
                             "device bus status without starting it; retain "
                             "all other preflight checks")
    args = parser.parse_args(argv)
    try:
        print(json.dumps(collect(args.root, agent=args.agent,
                                 offline_readonly=args.offline_readonly),
                         ensure_ascii=True))
        return 0
    except Exception as failure:  # report must always be printable
        print(json.dumps({"schemaVersion": "awx.agent-preflight.v1",
                          "status": "error", "reason": type(failure).__name__}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
