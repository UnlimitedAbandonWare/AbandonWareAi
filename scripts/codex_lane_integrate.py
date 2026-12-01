#!/usr/bin/env python3
"""Integration gate for one parallel-lane plan (INTEGRATOR runs this).

Contract DEMO1-DEVIN-CODEX-PARALLEL-LANES-20261002 (DV10). Read-only check:

  * every OWNER lane journal is closed or carries a handoff record
  * each lane's last checkpoint postimage sha still equals the live file sha
    (a mismatch names which later task's postimage matches instead)
  * no LANE_VIOLATION (a lane's sealed checkpoint wrote outside writeScope)
  * foreign-hunk snapshots under lane task dirs lose 0 hunks other than the
    ones a journal event marked intentional

Then it merges the focused test classes each lane reported (lane-report.json
`tests` or journal verify events) into ONE gradle line for the integrator to
run - this tool never runs Gradle itself.

  python -B scripts/codex_lane_integrate.py check --plan plan-ab12cd34 --json

Result: READY_FOR_INTEGRATION_TEST | BLOCKED(reasons[]). Exit 0 ready,
7 blocked, 2 usage.

READY permits integration tests; it is never a product PASS. A lane may set
foreignHunkCheck=required|optional|not-applicable. Unspecified OWNER policy
requires preservation evidence. Explicit optional omission is NOT_OBSERVED;
observed errors still block. N/A requires verified empty checkpoint evidence
and explicitly empty write/planned scopes, not a failed read projected to {}.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_parallel_lib as lib
import codex_parallel_preflight as preflight

SCHEMA = "awx.lane-integrate.v1"
TEST_ARG_RE = re.compile(r"--tests\s+\"?([A-Za-z0-9_.*]+)")
SNAPSHOT_GLOBS = ("*foreign*hunk*.json", "*hunk*snapshot*.json")
ALLOWED_WRITE_EXTRA = ("data/agent-handoff", "var/", "__patch_drop__")


def required_json(path, kind, identity):
    """One canonical read: preserve missing/invalid/error, never project to {}."""
    try:
        return json.loads(path.read_text(encoding="utf-8-sig")), None
    except FileNotFoundError:
        return None, f"{kind}-missing:{identity}"
    except (ValueError, UnicodeError):
        return None, f"{kind}-invalid:{identity}"
    except OSError as exc:
        return None, f"{kind}-read-error:{identity}:{type(exc).__name__}"


def checked_postimages(root, task_id):
    """Consume required checkpoint documents before any lossy helper projection."""
    task_dir = Path(root) / lib.JOURNAL_BASE / str(task_id)
    result = {"postimages": {}, "checked": 0, "verified": 0,
              "reasons": [], "checkpoints": []}
    try:
        paths = sorted(set(task_dir.glob("*/checkpoint.json")) |
                       {p.with_name("checkpoint.json")
                        for p in task_dir.glob("*/manifest.json")})
    except OSError as exc:
        paths = []
        result["reasons"].append(f"checkpoint-list-error:{task_id}:{type(exc).__name__}")
    if not paths and not result["reasons"]:
        result["reasons"].append(f"checkpoint-missing:{task_id}")
    for path in paths:
        result["checked"] += 1
        identity = f"{task_id}:{path.parent.name}"
        doc, reason = required_json(path, "checkpoint", identity)
        if reason:
            result["reasons"].append(reason)
            continue
        if (not isinstance(doc, dict)
                or doc.get("status") not in ("sealed", "verified")
                or not isinstance(doc.get("postimages"), dict)
                or any(not isinstance(p, str) or not p
                       or (s is not None and (not isinstance(s, str)
                           or re.fullmatch(r"[0-9a-f]{64}", s) is None))
                       for p, s in doc["postimages"].items())):
            result["reasons"].append(f"checkpoint-evidence-invalid:{identity}")
            continue
        result["verified"] += 1
        result["checkpoints"].append(path.relative_to(root).as_posix())
        result["postimages"].update(doc["postimages"])
    result["status"] = "UNKNOWN" if result["reasons"] else "VERIFIED"
    return result


def valid_handoff(root, journal, evidence):
    task_id = journal["taskId"]
    doc, reason = required_json(Path(root) / lib.JOURNAL_BASE / task_id /
                                "handoff.json", "handoff", task_id)
    if reason:
        return False, reason
    valid = isinstance(doc, dict) and evidence["status"] == "VERIFIED"
    if valid and doc.get("schemaVersion") == "awx.parallel-handoff.v1":
        valid = (doc.get("fromTask") == task_id
                 and doc.get("lastCheckpoint") in evidence["checkpoints"]
                 and isinstance(doc.get("ownedChanges"), list)
                 and all(isinstance(p, str) for p in doc["ownedChanges"])
                 and set(evidence["postimages"]) <= set(doc["ownedChanges"]))
    elif valid and doc.get("schemaVersion") == "awx.handoff.v1":
        valid = (doc.get("taskId") == task_id and doc.get("unresolved") == []
                 and doc.get("plannedScope") == journal.get("plannedScope")
                 and isinstance(doc.get("files"), list)
                 and all(isinstance(f, dict) and isinstance(f.get("path"), str)
                         for f in doc["files"]))
        if valid:
            files = {f["path"]: f.get("currentSha256") for f in doc["files"]}
            valid = all(p in files and files[p] == s
                        for p, s in evidence["postimages"].items())
    else:
        valid = False
    return bool(valid), None if valid else f"handoff-invalid:{task_id}"


def plan_errors(plan):
    if (not isinstance(plan, dict) or plan.get("schemaVersion") != lib.PLAN_SCHEMA
            or not isinstance(plan.get("planId"), str) or not plan["planId"]
            or not isinstance(plan.get("lanes"), list) or not plan["lanes"]):
        return ["plan-invalid:structure-or-empty-lanes"]
    seen, errors = set(), []
    for lane in plan["lanes"]:
        if (not isinstance(lane, dict) or not isinstance(lane.get("laneId"), str)
                or not lane["laneId"] or lane["laneId"] in seen
                or lane.get("role") not in ("OWNER", "VERIFIER", "INTEGRATOR")
                or not isinstance(lane.get("writeScope"), list)
                or any(not isinstance(p, str) or not p for p in lane["writeScope"])
                or (lane["role"] == "VERIFIER" and lane["writeScope"])):
            errors.append("plan-invalid:lane-identity-role-or-scope")
            continue
        seen.add(lane["laneId"])
    if not errors:
        roles = [lane["role"] for lane in plan["lanes"]]
        if roles.count("INTEGRATOR") != 1 or not any(r in roles for r in ("OWNER", "VERIFIER")):
            errors.append("plan-invalid:no-checkable-lanes-or-integrator")
    return errors


def lane_journals(root, plan):
    mapping = {}
    for journal in lib.iter_journals(root):
        plan_tag, lane_tag = lib.lane_tag(journal)
        if plan_tag == plan.get("planId") and lane_tag:
            mapping.setdefault(lane_tag, []).append(journal)
    return mapping


def reported_tests(root, task_id):
    task_dir = Path(root) / lib.JOURNAL_BASE / str(task_id)
    tests = []
    report = lib._read_json(task_dir / "lane-report.json")
    if isinstance(report, dict):
        tests += [str(t) for t in report.get("tests") or []]
    journal = lib._read_json(task_dir / "journal.json") or {}
    for event in journal.get("events") or []:
        tests += TEST_ARG_RE.findall(str(event.get("text") or ""))
    for run in task_dir.glob("*/run.json") if task_dir.is_dir() else []:
        doc = lib._read_json(run) or {}
        cmd = doc.get("command")
        if isinstance(cmd, list):
            cmd = " ".join(str(c) for c in cmd)
        tests += TEST_ARG_RE.findall(str(cmd or ""))
    return sorted(set(tests))


def check_postimage_drift(root, journal, posts=None):
    """live sha vs the lane's last checkpoint postimage; on mismatch name the
    task whose postimage does match the current bytes."""
    drift = []
    if posts is None:
        posts = lib.latest_checkpoint_postimages(root, journal.get("taskId"))
    for path, sha in posts.items():
        # A planned deletion needs positive absence evidence; a swallowed hash
        # read failure returning None is not evidence that the file is absent.
        if sha is None:
            try:
                (Path(root) / path).stat()
            except FileNotFoundError:
                continue
            except OSError as exc:
                drift.append({"path": path, "reasonCode": "postimage-read-error",
                              "errorType": type(exc).__name__})
                continue
        try:
            current = lib.file_sha(root, path)
        except Exception as exc:
            drift.append({"path": path, "reasonCode": "postimage-read-error",
                          "errorType": type(exc).__name__})
            continue
        if current is None:
            drift.append({"path": path, "reasonCode": "postimage-unavailable"})
            continue
        if current == sha:
            continue
        culprit = None
        for other in lib.iter_journals(root):
            if other.get("taskId") == journal.get("taskId"):
                continue
            if lib.latest_checkpoint_postimages(root, other.get("taskId")).get(path) == current:
                culprit = other.get("taskId")
                break
        drift.append({"path": path, "expectedPostimage": sha[:12] if sha else None,
                      "currentSha": current[:12],
                      "lastWriterTaskId": culprit})
    return drift


def check_foreign_hunks(root, task_ids, requirement="required", no_changes=False,
                        policy_source="required-default", journals=None):
    """Re-run lost_hunks on every snapshot file found in lane task dirs.
    Every discovered snapshot must be valid and complete, even for optional
    checks. Required absence and check errors remain UNKNOWN, never verified.
    Counters distinguish attempted snapshots, verified snapshots and errors."""
    import foreign_hunk_preserve_check as fhpc
    lost, checked, verified, errors = 0, 0, 0, 0
    reasons = []
    intended = set()
    if requirement not in ("required", "optional", "not-applicable"):
        reasons.append("foreign-hunk-policy-invalid:lane")
    if requirement == "not-applicable" and not no_changes:
        reasons.append("foreign-hunk-not-applicable-unproven:lane")
    for task_id in task_ids:
        try:
            if journals is not None:
                journal = journals[task_id]
            else:
                journal, reason = required_json(
                    Path(root) / lib.JOURNAL_BASE / task_id / "journal.json", "journal", task_id)
                if reason:
                    reasons.append(reason)
                    continue
            for event in journal.get("events") or []:
                for m in re.finditer(r"[Ii]ntentional foreign hunk[^.]*?([A-Za-z0-9_./\\-]+\.[a-z]+)",
                                     str(event.get("text") or "")):
                    intended.add(lib.canon(m.group(1)))
        except Exception as exc:
            reasons.append(f"foreign-hunk-journal-error:{task_id}:{type(exc).__name__}")
    for task_id in task_ids:
        task_dir = Path(root) / lib.JOURNAL_BASE / task_id
        try:
            # Deduplicate: a foreign-hunk-snapshot name matches both globs.
            snapshots = sorted({p for pattern in SNAPSHOT_GLOBS
                                for p in task_dir.glob(pattern)})
        except Exception as exc:
            reasons.append(f"foreign-hunk-snapshot-list-error:{task_id}:{type(exc).__name__}")
            continue
        if not snapshots and requirement == "required":
            reasons.append(f"foreign-hunk-snapshot-missing:{task_id}")
        for snap_path in snapshots:
            checked += 1
            try:
                snap, read_reason = required_json(snap_path, "foreign-hunk-snapshot",
                                                  f"{task_id}:{snap_path.name}")
                if read_reason:
                    errors += 1
                    reasons.append(read_reason)
                    continue
                valid = (isinstance(snap, dict)
                         and snap.get("schemaVersion") == "awx.foreign-hunk-preserve.v1"
                         and isinstance(snap.get("files"), list))
                if valid:
                    valid = all(isinstance(f, dict) and isinstance(f.get("path"), str)
                                and bool(f["path"]) and isinstance(f.get("hunks"), list)
                                and all(isinstance(h, dict)
                                        and all(isinstance(h.get(k), list)
                                                and all(isinstance(v, str)
                                                        and re.fullmatch(r"[0-9a-f]{64}", v)
                                                        for v in h[k])
                                                for k in ("added", "deleted"))
                                        for h in f["hunks"])
                                for f in snap["files"])
                if not valid:
                    errors += 1
                    reasons.append(f"foreign-hunk-snapshot-invalid:{task_id}:{snap_path.name}")
                    continue
                # Materialize before counting: a partial generator is not verified.
                rows = list(fhpc.lost_hunks(Path(root), snap))
                count = sum(1 for row in rows
                            if lib.canon(row.get("path")) not in intended)
            except Exception as exc:
                errors += 1
                reasons.append(f"foreign-hunk-check-error:{task_id}:{snap_path.name}:{type(exc).__name__}")
                continue
            verified += 1
            lost += count
    status = ("UNKNOWN" if reasons else "FAILED" if lost else
              "VERIFIED" if verified else "NOT_APPLICABLE"
              if requirement == "not-applicable" and no_changes else "NOT_OBSERVED")
    return {"lost": lost, "snapshotsChecked": checked,
            "snapshotsVerified": verified, "snapshotErrors": errors,
            "note": "no-snapshot-files" if checked == 0 else None,
            "status": status, "requirement": requirement,
            "policySource": policy_source, "reasons": reasons}


def run_check(root, plan):
    reasons, lanes_report, tests = [], [], []
    hunk_totals = {"lost": 0, "snapshotsChecked": 0,
                   "snapshotsVerified": 0, "snapshotErrors": 0}
    invalid = plan_errors(plan)
    if invalid:
        return {"schemaVersion": SCHEMA, "ok": False,
                "planId": plan.get("planId") if isinstance(plan, dict) else None,
                "result": "BLOCKED", "reasons": invalid, "lanes": [],
                "foreignHunks": hunk_totals, "collectedTests": [],
                "integrationTestCommand": ""}
    discovery_error = None
    try:
        journals_by_lane = lane_journals(root, plan)
    except Exception as exc:
        journals_by_lane = {}
        discovery_error = type(exc).__name__
    owner_lanes = [l for l in plan["lanes"] if l["role"] == "OWNER"]
    for lane in owner_lanes:
        lane_id = lane["laneId"]
        js = journals_by_lane.get(lane_id) or []
        row = {"laneId": lane_id, "tasks": [j.get("taskId") for j in js],
               "closed": bool(js), "drift": [], "violations": [],
               "status": "NOT_READY", "reasons": [], "postimages": []}
        lane_reasons = row["reasons"]
        if not js:
            if discovery_error:
                lane_reasons.append(f"lane-journal-query-error:{lane_id}:{discovery_error}")
            lane_reasons.append(f"lane-unassigned:{lane_id}")
            reasons += lane_reasons
            lanes_report.append(row)
            continue
        no_changes = lane.get("writeScope") == []
        consumed_journals = {}
        for discovered in js:
            task_id = discovered.get("taskId")
            if not isinstance(task_id, str) or not task_id or Path(task_id).name != task_id:
                lane_reasons.append(f"journal-identity-invalid:{lane_id}")
                no_changes, row["closed"] = False, False
                continue
            journal, reason = required_json(Path(root) / lib.JOURNAL_BASE /
                                            str(task_id) / "journal.json", "journal", task_id)
            if reason:
                lane_reasons.append(reason)
                no_changes, row["closed"] = False, False
                continue
            if (not isinstance(journal, dict) or journal.get("schemaVersion") != lib.JOURNAL_SCHEMA
                    or journal.get("taskId") != task_id
                    or not isinstance(journal.get("plannedScope"), list)
                    or any(not isinstance(p, str) or not p for p in journal["plannedScope"])
                    or not isinstance(journal.get("events"), list)
                    or lib.lane_tag(journal) != (plan["planId"], lane_id)):
                lane_reasons.append(f"journal-evidence-invalid:{task_id}")
                no_changes, row["closed"] = False, False
                continue
            consumed_journals[task_id] = journal
            evidence = checked_postimages(root, task_id)
            row["postimages"].append({"taskId": task_id, **evidence})
            lane_reasons += evidence["reasons"]
            done = journal.get("status") == "closed"
            if journal.get("status") == "in_progress":
                done, handoff_reason = valid_handoff(root, journal, evidence)
                if handoff_reason:
                    lane_reasons.append(handoff_reason)
            elif not done:
                lane_reasons.append(f"lane-journal-status-invalid:{lane_id}:{task_id}")
            row["closed"] = row["closed"] and done
            if not done:
                lane_reasons.append(f"lane-open:{lane_id}:{journal.get('taskId')}")
            try:
                posts = evidence["postimages"]
                no_changes = (no_changes and evidence["status"] == "VERIFIED"
                              and not posts and journal["plannedScope"] == [])
                if not posts and not no_changes:
                    lane_reasons.append(f"postimage-unobserved:{task_id}")
                row["drift"] += check_postimage_drift(root, journal, posts)
            except Exception as exc:
                no_changes = False
                lane_reasons.append(f"postimage-check-error:{journal.get('taskId')}:{type(exc).__name__}")
            tests += reported_tests(root, journal.get("taskId"))
        # Reuse this invocation's first required-evidence outcome. The follow-up
        # must not reopen a denied artifact through a different API.
        evidence_reasons = list(lane_reasons) + [
            f"{d['reasonCode']}:{d['path']}" for d in row["drift"] if d.get("reasonCode")]
        if evidence_reasons:
            row["violationsCheck"] = {"status": "NOT_RUN",
                "reasonCode": "required-evidence-unavailable", "reasons": evidence_reasons}
        else:
            row["violationsCheck"] = {"status": "UNKNOWN"}
            try:
                violations = preflight.lane_violations(root, plan, lane_id)
                if not isinstance(violations, list):
                    lane_reasons.append(f"lane-violation-check-invalid:{lane_id}")
                else:
                    row["violations"] = violations
                    row["violationsCheck"]["status"] = "VERIFIED"
            except Exception as exc:
                lane_reasons.append(f"lane-violation-check-error:{lane_id}:{type(exc).__name__}")
        if row["drift"]:
            lane_reasons += [f"{d.get('reasonCode', 'postimage-drift')}:{d['path']}"
                             for d in row["drift"]]
        if row["violations"]:
            lane_reasons += [f"lane-violation:{v.get('taskId')}:{v.get('path', v.get('paths'))}"
                        for v in row["violations"]]
        hunks = check_foreign_hunks(root, list(consumed_journals),
                    requirement=lane.get("foreignHunkCheck", "required"),
                    no_changes=no_changes,
                    policy_source="lane" if "foreignHunkCheck" in lane else "required-default",
                    journals=consumed_journals)
        row["foreignHunks"] = hunks
        lane_reasons += hunks["reasons"]
        if hunks["lost"]:
            lane_reasons.append(f"foreign-hunk-lost:{hunks['lost']}")
        for key in hunk_totals:
            hunk_totals[key] += hunks[key]
        row["status"] = "NOT_READY" if lane_reasons else "READY"
        reasons += lane_reasons
        lanes_report.append(row)
    hunk_totals["note"] = "no-snapshot-files" if not hunk_totals["snapshotsChecked"] else None
    ready = not reasons
    test_cmd = ""
    if tests:
        joined = " ".join(f"--tests {t}" for t in sorted(set(tests)))
        test_cmd = f".\\gradlew.bat test {joined}"
    return {"schemaVersion": SCHEMA, "ok": True, "planId": plan["planId"],
            "result": "READY_FOR_INTEGRATION_TEST" if ready else "BLOCKED",
            "readinessMode": "OWNER_INTEGRATION" if owner_lanes else "READ_ONLY_PLAN",
            "reasons": reasons, "lanes": lanes_report,
            "foreignHunks": hunk_totals,
            "integrationTestCommand": test_cmd,
            "collectedTests": sorted(set(tests))}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    sub = parser.add_subparsers(dest="action", required=True)
    check = sub.add_parser("check")
    check.add_argument("--plan", required=True)
    check.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    if args.action == "check":
        plan, reason = required_json(root / lib.PLAN_BASE / args.plan /
                                     "plan.json", "plan", args.plan)
        body = run_check(root, plan)
        if reason:
            body["planId"], body["reasons"] = args.plan, [reason]
        print(json.dumps(body, ensure_ascii=True, indent=2))
        return 0 if body["result"] == "READY_FOR_INTEGRATION_TEST" else 7
    return 2


if __name__ == "__main__":
    sys.exit(main())
