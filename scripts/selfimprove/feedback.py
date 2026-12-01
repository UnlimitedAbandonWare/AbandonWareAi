"""Read-only projection over existing selfimprove, receipt, journal and checkpoint.

An exported projection is not an authority store. It sends nothing and applies
no source edits. Journal receipt is a local reported acknowledgement, not proof
of external delivery. Hash binding detects drift; it does not authenticate authors.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path

from selfimprove.common import bounded
from selfimprove.verdict import adjudicate
from selfimprove.classify import classify
from selfimprove.collect import invoked_command
from run_verified_command import validate_bound_receipt
from codex_work_checkpoint import lease_check


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _file(root, name):
    name = str(name)
    parts = [p.casefold() for p in Path(name).parts]
    if (any(p.startswith(".env") or p in (".secrets", "secrets", "auth.json", ".auth") for p in parts)
            or Path(name).suffix.lower() in (".key", ".pem", ".pfx", ".p12", ".jks")):
        raise ValueError("protected-ref")
    path = bounded(root, name)
    if not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("missing-or-oversize-ref")
    return path


def _json(root, name):
    return json.loads(_file(root, name).read_text(encoding="utf-8-sig"))


def load_input(root, name):
    """Load an explicit local linkage index; receipt/journal bytes remain authority."""
    data = _json(root, name)
    if not isinstance(data, dict) or not isinstance(data.get("links"), list) or not isinstance(data.get("milestones", []), list):
        raise ValueError("invalid-feedback-input")
    return data


def _stamp(value):
    stamp = datetime.fromisoformat(value)
    if not stamp.tzinfo or stamp > datetime.now(timezone.utc):
        raise ValueError("unbound-clock")
    return stamp


def _binding(report):
    b = report["contractBinding"]
    return {k: b[k] for k in ("taskId", "revision", "stageId", "commandId", "contractHash")}


def _candidate_id(report, kind):
    projection = dict(_binding(report), type_id=kind, sourceIdentity=report["sourceIdentity"])
    return _hash(json.dumps(projection, sort_keys=True, separators=(",", ":")).encode())


def _note(journal, index, candidate_id, stage, kind, ref):
    if type(index) is not int or index < 0:
        raise ValueError("journal-index-missing")
    event = journal["events"][index]
    if (event["kind"] != kind or event["text"] != f"feedback:{candidate_id}:{stage}"
            or ref not in event["refs"]):
        raise ValueError("journal-stage-unbound")
    return _stamp(event["at"])


def _stages(root, candidate, report, milestone):
    result = {"received": False, "applied": False, "reverified": False,
              "complete": False, "historicalApplied": False, "historicalComplete": False, "stageReasons": {}}
    try:
        journal = _json(root, milestone["journal"])
        if journal.get("schemaVersion") != "awx.work_journal.v1" or journal["taskId"] != candidate["taskId"]:
            raise ValueError("journal-task-mismatch")
        received_ref = candidate["failures"][0]["receiptDir"] + "/run.json"
        received_at = _note(journal, milestone.get("receivedIndex"), candidate["id"], "received", "info", received_ref)
        if received_at < max(_stamp(f["endedAt"]) for f in candidate["failures"]):
            raise ValueError("received-before-failure")
        result["received"] = True
    except (ValueError, OSError, KeyError, TypeError, IndexError):
        result["stageReasons"]["received"] = "journal-receipt-missing-or-invalid"
    try:
        cycle = milestone["checkpointDir"]
        prefix = f"data/agent-handoff/codex-autonomy/{candidate['taskId']}/"
        if not cycle.startswith(prefix):
            raise ValueError("checkpoint-task-mismatch")
        state = _json(root, cycle + "/checkpoint.json")
        manifest_file = _file(root, cycle + "/manifest.json")
        if _hash(manifest_file.read_bytes()) != state["manifestSha256"]:
            raise ValueError("checkpoint-manifest-drift")
        manifest = json.loads(manifest_file.read_text(encoding="utf-8-sig"))
        if (manifest.get("version") != 1 or manifest.get("root") != str(Path(root).resolve()) or state.get("run") != cycle
                or state.get("status") not in ("sealed", "verified") or state.get("unchanged") is not False):
            raise ValueError("checkpoint-unapplied")
        lease_check(root, manifest, allow_released=True)
        sources = report["contractBinding"]["sourceFiles"]
        originals = {s["path"]: s["sha256"] for s in report["sourceIdentity"]}
        if set(t["path"] for t in manifest["targets"]) != set(sources):
            raise ValueError("checkpoint-source-set-mismatch")
        if not any(state["postimages"].get(name) != originals[name] for name in sources):
            raise ValueError("checkpoint-source-unchanged")
        current_sources = True
        for i, target in enumerate(manifest["targets"]):
            name = target["path"]
            if (target["preimageSha256"] != originals[name] or
                    _hash(_file(root, cycle + f"/before/{i}.bin").read_bytes()) != originals[name]):
                raise ValueError("checkpoint-source-drift")
            current_sources &= _hash(_file(root, name).read_bytes()) == state["postimages"][name]
        if _hash(_file(root, cycle + "/change.diff").read_bytes()) != state["diffSha256"]:
            raise ValueError("checkpoint-diff-drift")
        applied_at = _note(journal, milestone.get("appliedIndex"), candidate["id"], "applied", "change", cycle + "/checkpoint.json")
        if result["received"] and applied_at < received_at:
            raise ValueError("application-before-receipt")
        result["historicalApplied"] = True
        result["applied"] = current_sources
        if not current_sources:
            result["stageReasons"]["applied"] = "checkpoint-application-missing-or-invalid"
    except (ValueError, OSError, KeyError, TypeError, IndexError, UnboundLocalError):
        result["stageReasons"]["applied"] = "checkpoint-application-missing-or-invalid"
    try:
        green_dir = milestone["greenReceipt"]
        green = _json(root, green_dir + "/run.json")
        checked = validate_bound_receipt(bounded(root, green_dir), expected_phase="GREEN", expected_root=root)
        source_only_drift = checked["diagnostics"] == ["receipt-current-identity-mismatch"]
        if not checked["ok"] and not source_only_drift:
            raise ValueError("green-receipt-invalid")
        judged = adjudicate(green, root, bounded(root, green_dir))
        if judged["verdict"] != "PASS" and not (source_only_drift and judged["verdict"] == "NOT_RUN" and
                not judged["contradictions"] and set(judged["evidence_needed"]) == {"source-hash-drift"}):
            raise ValueError("green-adjudication-not-pass")
        tests = report["contractBinding"]["testFiles"]
        if (_binding(green) != _binding(report) or green["runId"] in {f["runId"] for f in candidate["failures"]}
                or [s for s in green["sourceIdentity"] if s["path"] in tests] !=
                   [s for s in report["sourceIdentity"] if s["path"] in tests]):
            raise ValueError("green-input-mismatch")
        verified_at = _note(journal, milestone.get("verifiedIndex"), candidate["id"], "reverified", "verify", green_dir + "/run.json")
        if (not result["historicalApplied"] or state.get("status") != "verified" or type(state.get("verificationExitCode")) is not int or state["verificationExitCode"] != 0
                or state.get("commandId") != green["contractBinding"]["commandId"] or
                not applied_at <= _stamp(green["startedAt"]) <= _stamp(green["endedAt"]) <= verified_at):
            raise ValueError("green-sequence-unconfirmed")
        if any(s["sha256"] != state["postimages"].get(s["path"]) for s in green["sourceIdentity"] if s["path"] in sources):
            raise ValueError("green-checkpoint-postimage-mismatch")
        result["historicalComplete"] = result["received"] and result["historicalApplied"]
        result["reverified"] = result["applied"] and checked["ok"]
        if not result["reverified"]:
            result["stageReasons"]["reverified"] = "bound-reverification-missing-or-invalid"
    except (ValueError, OSError, KeyError, TypeError, IndexError, UnboundLocalError):
        result["stageReasons"]["reverified"] = "bound-reverification-missing-or-invalid"
    result["complete"] = all(result[k] for k in ("received", "applied", "reverified"))
    return result


def project(root, events, links, cards, milestones=()):
    """Derive candidate lineage without modifying any input or shared state."""
    root = Path(root).resolve()
    event_map, link_map, milestone_map = {}, {}, {}
    conflicts = set()
    for event in events:
        event_id = event["id"]
        if event_id in event_map and event_map[event_id] != event:
            conflicts.add(event_id)
        event_map[event_id] = event
    for link in links:
        event_id = link["eventId"]
        if event_id in link_map and link_map[event_id] != link:
            conflicts.add(event_id)
        link_map[event_id] = link
    for milestone in milestones:
        cid = milestone["candidateId"]
        if cid in milestone_map and milestone_map[cid] != milestone:
            milestone_map[cid] = {"candidateId": cid, "claimComplete": True}
        else:
            milestone_map[cid] = milestone
    enabled = {c["type_id"] for c in cards if c.get("enabled") is True}
    grouped, reports, rejected, seen_runs = {}, {}, [], set()
    for event_id, event in sorted(event_map.items()):
        try:
            if event_id in conflicts or event["type_id"] not in enabled:
                raise ValueError("conflicting-or-unprescribed-event")
            link = link_map[event_id]
            receipt_file = _file(root, link["receiptDir"] + "/run.json")
            if _hash(receipt_file.read_bytes()) != link["receiptSha256"]:
                raise ValueError("receipt-hash-mismatch")
            report = json.loads(receipt_file.read_text(encoding="utf-8-sig"))
            checked = validate_bound_receipt(bounded(root, link["receiptDir"]), expected_phase="RED", expected_root=root)
            if not checked["ok"] or report["exitCode"] != event["exit_code"] or report["runId"] in seen_runs:
                raise ValueError("red-receipt-invalid-or-reused")
            ended = _stamp(report["endedAt"])
            if (event["command"] != invoked_command(report["commandArgv"]) or
                    not ended <= _stamp(event["ts"]) <= ended + timedelta(seconds=60) or
                    event["type_id"] != classify(_file(root, link["receiptDir"] + "/" + report["log"]).read_text(encoding="utf-8", errors="replace"))):
                raise ValueError("event-receipt-boundary-mismatch")
            cid = _candidate_id(report, event["type_id"])
            candidate = grouped.setdefault(cid, {"id": cid, **_binding(report), "type_id": event["type_id"],
                                                 "sourceIdentity": report["sourceIdentity"], "failures": []})
            candidate["failures"].append({"eventId": event_id, "runId": report["runId"],
                "endedAt": report["endedAt"], "receiptDir": link["receiptDir"], "receiptSha256": link["receiptSha256"]})
            reports[cid] = report
            seen_runs.add(report["runId"])
        except (ValueError, OSError, KeyError, TypeError, IndexError):
            rejected.append({"eventId": event_id, "reason": "failure-receipt-unbound-invalid-or-stale"})
    candidates = []
    for cid, candidate in sorted(grouped.items()):
        candidate["failures"].sort(key=lambda f: (f["endedAt"], f["eventId"]))
        candidate.update(_stages(root, candidate, reports[cid], milestone_map.get(cid, {})))
        candidates.append(candidate)
    tracked = sum(len(c["failures"]) for c in candidates)
    false_claims = sum(m.get("claimComplete") is True and not grouped.get(cid, {}).get("complete", False)
                       for cid, m in milestone_map.items())
    metrics = {"trackedFailures": tracked, "failureCount": len(event_map),
        "trackingStatus": "OBSERVED" if event_map else "NOT_RUN", "trackingRate": tracked / len(event_map) if event_map else None,
        "duplicateCandidates": len(candidates) - len({c["id"] for c in candidates}),
        "missingReceived": sum(not c["received"] for c in candidates),
        "missingApplied": sum(not c["applied"] for c in candidates),
        "missingReverified": sum(not c["reverified"] for c in candidates), "falseCompletionBlocked": false_claims}
    return {"candidates": candidates, "rejected": rejected, "metrics": metrics,
            "authority": "derived-local-projection", "externalDelivery": "NOT_RUN"}


def completion_contract(projection, analysis_pass=True):
    """Consumer gate for this fresh local feedback projection, never product health.

    An analysis PASS/exit0 alone is insufficient. Every candidate and every
    observed failure must be accounted for; zero exposure remains NOT_RUN.
    """
    candidates = projection.get("candidates", [])
    metrics = projection.get("metrics", {})
    failure_count = metrics.get("failureCount", 0)
    tracked = metrics.get("trackedFailures", 0)
    complete_ids = sorted(c["id"] for c in candidates if c.get("complete") is True)
    incomplete_ids = sorted(c["id"] for c in candidates if c.get("complete") is not True)
    rejected = len(projection.get("rejected", []))
    count_types = type(failure_count) is int and type(tracked) is int
    coherent = (count_types and 0 <= tracked <= failure_count and
        tracked == sum(len(c.get("failures", [])) for c in candidates) and
        len({c["id"] for c in candidates}) == len(candidates))
    allowed = bool(analysis_pass is True and coherent and candidates and failure_count > 0 and
        tracked == failure_count and not rejected and not incomplete_ids and
        metrics.get("falseCompletionBlocked", 0) == 0)
    status = "COMPLETE" if allowed else "NOT_RUN" if failure_count == 0 and not candidates else "INCOMPLETE"
    return {"schemaVersion": "awx.feedback-consumer.v1", "scope": "LOCAL_FEEDBACK_CHAIN",
        "status": status, "canDeclareFeedbackComplete": allowed,
        "candidateCount": len(candidates), "completeCandidateCount": len(complete_ids),
        "completeCandidateIds": complete_ids, "incompleteCandidateIds": incomplete_ids,
        "failureCount": failure_count, "trackedFailureCount": tracked,
        "untrackedFailureCount": max(0, failure_count - tracked) if count_types else None,
        "rejectedFailureCount": rejected, "requiresFreshProjection": True,
        "productCompletion": "NOT_PROVEN"}
