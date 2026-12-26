"""Durable reservation and collection helpers for legacy fleet manifests."""
import json
import os
import re
from collections import Counter
from pathlib import Path
from threading import Lock

from status_doc import write_atomic


def write_manifest(path, doc):
    manifest = Path(path)
    manifest.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(manifest, [json.dumps(doc, ensure_ascii=False, indent=2), "\n"])
    return str(manifest)


def publish_launch(path, manifest, outcome):
    try:
        write_manifest(path, manifest)
    except OSError:
        return 1, {**outcome, "ok": False, "reason": "manifest_publish_failed"}
    return (0 if outcome["ok"] else 1), outcome


def reserve_manifest(path, fleet_id, plan, ready, deferred, *, dry_run):
    workers = [{key: task[key] for key in ("worker", "index", "access", "allowed_paths")}
               for task in ready]
    marker = {"schema": "devin-fleet-orchestrate/v1", "launchState": "SUBMITTING",
              "fleetId": fleet_id, "plan": str(plan), "dryRun": dry_run,
              "workers": sorted(workers + deferred, key=lambda row: row["index"])}
    manifest = Path(path)
    try:
        manifest.parent.mkdir(parents=True, exist_ok=True)
        with manifest.open("x", encoding="utf-8") as stream:
            json.dump(marker, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError:
        return "manifest_already_exists"
    except OSError:
        return "manifest_reservation_failed"
    return None


def pending_receipt_writer(path, run_id_pattern):
    lock = Lock()

    def remember(row):
        run_id = row.get("run_id")
        if not isinstance(run_id, str) or not run_id_pattern.fullmatch(run_id):
            return
        with lock:
            marker, err = load_manifest(path, allow_pending=True)
            if err or marker.get("launchState") != "SUBMITTING":
                raise OSError("pending_manifest_lost")
            for worker in marker["workers"]:
                if worker["index"] == row["index"] and worker["worker"] == row["worker"]:
                    worker["run_id"] = run_id
                    write_manifest(path, marker)
                    return
            raise OSError("pending_worker_unbound")

    return remember


def pending_status(doc, read_status, devin_sub, run_id_pattern):
    counts = Counter(worker.get("run_id") for worker in doc["workers"]
                     if isinstance(worker.get("run_id"), str) and run_id_pattern.fullmatch(worker["run_id"]))
    ids = [run_id for run_id, count in counts.items() if count == 1]
    _, by_id = read_status(ids, devin_sub) if ids else ({}, {})
    rows = []
    for worker in doc["workers"]:
        run_id = worker.get("run_id")
        native = by_id.get(run_id)
        rows.append({"worker": worker["worker"], "run_id": run_id, "accepted": None,
                     "state": worker.get("state") or "SUBMITTING",
                     "nativeAcceptance": {field: native.get(field) for field in
                                          ("state", "terminal", "returned", "accepted", "acceptanceStatus")}
                     if native else None})
    return 1, {"ok": False, "reason": "manifest_launch_pending_reconcile", "runs": rows}


def load_manifest(path, *, allow_pending=False):
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        return None, "manifest_unreadable: %s" % exc
    if not isinstance(doc, dict):
        return None, "manifest has no workers"
    if doc.get("launchState") == "SUBMITTING" and not allow_pending:
        return None, "manifest_launch_pending_reconcile"
    if not isinstance(doc.get("workers"), list) or not doc["workers"]:
        return None, "manifest has no workers"
    return doc, None


def deferred_worker(worker):
    return worker.get("state") == "HOLD" and worker.get("delegated") is False and not worker.get("run_id")


def partition_workers(workers):
    collectable, deferred = [], []
    for worker in workers:
        (deferred if deferred_worker(worker) else collectable).append(worker)
    return collectable, deferred


def worker_decision(worker, decision):
    reason = worker.get("reason") if deferred_worker(worker) else worker.get("blockerReason")
    return {"worker": worker["worker"], "decision": decision, "usageStatus": "unobserved",
            "run_id": worker.get("run_id"), "resultSha256": worker.get("resultSha256"),
            "modelSeen": worker.get("modelSeen"), "reason": reason,
            **({"toolRoute": worker["toolRoute"]} if "toolRoute" in worker else {})}


def _reason_code(reason):
    return reason if isinstance(reason, str) and re.fullmatch(r"[a-zA-Z0-9_:-]{1,80}", reason) else None


def status_rows(doc, by_id, fleet_status):
    req_keys = ("worker", "run_id", "state", "terminal", "accepted", "acceptanceStatus", "modelArg", "modelSeen", "modelSwitches")
    rows = []
    for worker in doc["workers"]:
        if deferred_worker(worker):
            rows.append({"worker": worker["worker"], "run_id": None, "state": "HOLD", "terminal": False,
                         "accepted": None, "acceptanceStatus": None, "modelArg": None, "modelSeen": None,
                         "modelSwitches": 0, "reasonCode": _reason_code(worker.get("reason")),
                         "existingRunId": worker.get("existingRunId")})
            continue
        status = fleet_status(worker, by_id.get(worker.get("run_id"), {}))
        reason = status.get("reason") if status else "exact_status_unobserved"
        row = {"worker": worker["worker"], "run_id": worker.get("run_id"),
               **{field: status.get(field) for field in ("state", "terminal", "accepted", "acceptanceStatus",
                                                        "modelArg", "started", "returned", "awaitingLatePublication",
                                                        "fallbackProvider", "modelSeen", "reasoningEffort", "sessionId",
                                                        "usage", "billing")},
               "dispatchRunId": status.get("dispatchRunId") or None,
               "startedAt": status.get("startedAt") or None, "endedAt": status.get("endedAt") or None,
               "reasonCode": _reason_code(reason),
               "requestedModel": status.get("requestedModel") or worker.get("model"),
               "agentId": status.get("agentId") or worker.get("run_id"),
               "modelSwitches": status.get("modelSwitches", 0)}
        rows.append({key: value for key, value in row.items() if value is not None or key in req_keys})
    return rows
