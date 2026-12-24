"""Close legacy fleet manifests through the existing orchestration entry points."""

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path


def observe_verified_tickets(store, ticket_ids):
    """Recognize exact tickets previously applied by the scheduled owner."""
    import devin_fleet_orchestrate as fleet
    from central_exec_coordinator import has_completed_edit_binding

    if not ticket_ids:
        return []
    status = fleet.run_process(fleet.coord_argv("status", store or fleet.DEFAULT_STORE, extra=["--read-only", "--compact"]))
    if status.get("exit") != 0 or not isinstance(status.get("verifyQueue"), list):
        return []
    observed = set()
    for row in status["verifyQueue"]:
        if not isinstance(row, dict) or row.get("id") not in ticket_ids or row.get("state") != "verified":
            continue
        cycle_id = row.get("cycleId")
        if (not row.get("postimages") or not has_completed_edit_binding(row)
                or not isinstance(cycle_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", cycle_id)):
            continue
        receipt_path = fleet.REPO_ROOT / "var/chat-vibe-refresh/cycles" / cycle_id / "receipt.json"
        try:
            receipt = json.loads(receipt_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if not isinstance(receipt, dict) or receipt.get("cycleId") != cycle_id or receipt.get("verdict") != "PASS":
            continue
        resolved = receipt.get("verifyQueueResolved")
        if (receipt.get("schema") == "awx.chat-patch-verify-cycle.v1" and receipt.get("target") == "main"
                and isinstance(resolved, dict) and resolved.get("verdict") == "verified"
                and isinstance(resolved.get("resolvedIds"), list) and row["id"] in resolved["resolvedIds"]):
            observed.add(row["id"])
    return sorted(observed)


def runtime_completion_request(worker, result, fleet_api):
    from central_exec_coordinator import canon, CoordError
    from vibe_chat_autorefresh import packaged_path

    changed = result.get("changedFiles")
    if not isinstance(changed, list):
        return None
    expected = {}
    for row in changed:
        path = row.get("path") if isinstance(row, dict) else row
        if not isinstance(path, str) or not path.strip():
            return None
        if not packaged_path(path):
            continue
        sha = row.get("sha256") if isinstance(row, dict) else None
        if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", sha):
            return None
        try:
            canonical = canon(path)
        except CoordError:
            return None
        if canonical in expected and expected[canonical] != sha.lower():
            return None
        expected[canonical] = sha.lower()
    if not expected:
        return [], []
    extra = fleet_api._release_extra_args(worker)
    if not all(flag in extra for flag in ("--run-id", "--claim-gen", "--claim-acquired-at")):
        return None
    claim = worker.get("claim") or {}
    attempt = worker.get("registrationAttemptId")
    if attempt or claim.get("registrationAttemptId"):
        try:
            paths = sorted({canon(p) for p in worker.get("allowed_paths") or ()})
        except (TypeError, CoordError):
            return None
        if (not attempt or claim.get("registrationAttemptId") != attempt or worker.get("bindHold")
                or not claim.get("taskId") or paths != claim.get("paths") or not paths
                or worker.get("boundRunId", claim.get("runId")) != worker["run_id"]
                or claim.get("runId") not in (None, worker["run_id"])):
            return None
        extra += ["--registration-attempt-id", attempt, "--release-on-enqueue"]
        for path in paths:
            extra += ["--claim-path", path]
    return sorted(expected), [*extra, "--completed-edit", "--expected-postimages",
                              json.dumps(expected, separators=(",", ":"), sort_keys=True)]


def _confirmed_request(worker, devin_sub, fleet):
    receipt = fleet.run_devin_sub(["result", worker["run_id"]], devin_sub)
    result = receipt.get("result_json")
    if (receipt.get("ok") is not True or receipt.get("run_id") != worker["run_id"]
            or receipt.get("accepted") is not True or receipt.get("acceptanceStatus") != "PASS"
            or not isinstance(result, dict) or result.get("status") not in ("DONE", "PASS")):
        return None, "evidence_failed"
    return runtime_completion_request(worker, result, fleet), "completion-proof-unavailable"


def publish_runtime_completion_detail(worker, store, devin_sub):
    """Verify completed runtime edit evidence and enqueue central verification, keeping exact ticketId."""
    from vibe_chat_autorefresh import packaged_path
    import devin_fleet_orchestrate as fleet
    from devin_orch_router import unregistered_acceptance
    allowed = worker.get("allowed_paths") or ()
    if unregistered_acceptance(worker):
        return {"ok": False, "status": "unregistered_acceptance", "ticketId": None, "paths": []}
    if not worker.get("accepted") or not any(packaged_path(p) for p in allowed):
        return {"ok": True, "status": "not_required", "ticketId": None, "paths": []}
    request, error = _confirmed_request(worker, devin_sub, fleet)
    if request is None:
        return {"ok": False, "status": error, "ticketId": None, "paths": []}
    paths, extra = request
    if not paths:
        return {"ok": True, "status": "no_runtime_changes", "ticketId": None, "paths": []}
    args = fleet.coord_argv("enqueue-verify", store, worker["worker"], paths, extra)
    posted = fleet.run_process(args)
    status = posted.get("status")
    ticket = posted.get("ticket") if isinstance(posted.get("ticket"), dict) else {}
    ticket_id = posted.get("ticketId") or ticket.get("id") or posted.get("id")
    ok = status in ("enqueued", "ignored") and (status != "enqueued" or bool(ticket_id))
    return {"ok": ok, "status": status, "ticketId": ticket_id, "paths": paths}


def _release_binding(worker, store, devin_sub, fleet):
    """Legacy manifests cannot reconstruct a lost attempt. Require the original bound claim."""
    import central_exec_coordinator as coord
    from types import SimpleNamespace

    claim, run_id = worker.get("claim"), worker.get("run_id")
    if (worker.get("bindHold") or not isinstance(claim, dict) or not run_id
            or claim.get("runId") != run_id or claim.get("worker") != worker["worker"]
            or not isinstance(claim.get("preimages"), dict)
            or not isinstance(worker.get("allowed_paths"), list)
            or worker.get("claimGen", claim.get("generation")) != claim.get("generation")):
        return None
    attempt = worker.get("registrationAttemptId")
    args = SimpleNamespace(worker=worker["worker"], claim_gen=claim.get("generation"),
                           claim_acquired_at=claim.get("acquiredAt"), task_id=claim.get("taskId"),
                           registration_attempt_id=attempt, claim_preimages=claim["preimages"])
    try:
        paths = sorted({coord.canon(p) for p in worker["allowed_paths"]})
        if coord._bind_denial(claim, args, paths) or not (Path(store) / "state.json").is_file():
            return None
        binding = dict(worker=worker["worker"], run_id=run_id, claimGen=args.claim_gen, paths=paths,
                       acquiredAt=args.claim_acquired_at, taskId=args.task_id, registrationAttemptId=attempt)
        central = coord.Store(store)
        with central.mutex():
            current = [c for c in central.load()["claims"] if c.get("worker") == worker["worker"]]
        if worker.get("released") is True:
            return binding if not current and worker.get("releaseReceipt") == binding else None
        if not current and attempt and worker.get("state") == "DONE" and worker.get("accepted") is True:
            from devin_fleet_progress import refresh_atomic_release_receipt
            request, _ = _confirmed_request(worker, devin_sub, fleet)
            if not request or not request[0]:
                return None
            proof = refresh_atomic_release_receipt(worker, store, worker.get("verifyTicketId"))
            if proof and proof.get("releaseReceipt") == binding:
                worker.update(proof)
                return binding
        if (len(current) == 1 and current[0].get("runId") == run_id
                and not coord._bind_denial(current[0], args, paths)):
            return binding
    except (OSError, ValueError, TypeError, coord.CoordError):
        return None


def release_terminal_workers(doc, by_id, dry_run, devin_sub, fleet):
    import devin_fleet_parallel_ext as pext
    from devin_fleet_progress import fleet_status, unregistered_acceptance
    released, still_open = [], []
    store = doc.get("store") or str(fleet.DEFAULT_STORE)
    for w in doc["workers"]:
        s = fleet_status(w, by_id.get(w.get("run_id"), {}))
        native = by_id.get(w.get("run_id"))
        if native:
            w["nativeAcceptance"] = {field: native.get(field) for field in ("state", "accepted", "acceptanceStatus")}
        w["state"], w["acceptanceStatus"] = s.get("state"), s.get("acceptanceStatus")
        w["terminal"] = s.get("terminal") is True
        w["accepted"] = (w["terminal"] and s.get("state") == "DONE" and s.get("returned", True) is True
                         and s.get("accepted") is True and w["acceptanceStatus"] == "PASS")
        if w["access"] != "edit":
            continue
        binding = _release_binding(w, store, devin_sub, fleet) if w["accepted"] and not unregistered_acceptance(w) else None
        if not binding:
            w.update(accepted=False, acceptanceStatus="UNVERIFIED")
            still_open.append(w["worker"])
            continue
        if w.get("released") is True:
            continue
        if dry_run:
            w["released"], released = "dry", released + [w["worker"]]
            continue
        detail = pext.publish_runtime_completion_detail(w, store, devin_sub)
        if detail.get("ticketId"):
            w["verifyTicketId"] = detail["ticketId"]
        if detail.get("status"):
            w["verifyEnqueueStatus"] = detail["status"]
        if detail.get("ok") is not True:
            w.update(accepted=False, acceptanceStatus="UNVERIFIED")
            released.append("%s:COMPLETION_EVIDENCE_FAILED" % w["worker"])
            still_open.append(w["worker"])
            continue
        if binding["registrationAttemptId"] and detail.get("status") == "enqueued":
            from devin_fleet_progress import refresh_atomic_release_receipt
            proof = refresh_atomic_release_receipt(w, store, detail.get("ticketId"))
            if proof and proof.get("releaseReceipt") == binding:
                w.update(proof)
                released.append(w["worker"])
            else:
                w.update(accepted=False, acceptanceStatus="UNVERIFIED")
                still_open.append(w["worker"])
            continue
        extra = fleet._release_extra_args(w)
        if binding["registrationAttemptId"]:
            extra += ["--registration-attempt-id", binding["registrationAttemptId"]]
        r = fleet.run_process(fleet.coord_argv("release-edit", store, w["worker"], binding["paths"], extra))
        w["released"] = (r.get("exit") == 0 and r.get("status") == "released" and r.get("worker") == w["worker"]
                         and r.get("released") == binding["paths"] and r.get("remaining") == [])
        if w["released"]:
            w["releaseReceipt"] = binding
            released.append(w["worker"])
        else:
            w.update(accepted=False, acceptanceStatus="UNVERIFIED")
            released.append("%s:FAIL:%s" % (w["worker"], r.get("reason") or r.get("status") or "error"))
            still_open.append(w["worker"])
    return released, still_open


def _runtime_verification(edits, ticket_ids, store, target, verify, fleet):
    from vibe_chat_autorefresh import packaged_path
    runtime = [w for w in edits if any(packaged_path(p) for p in w.get("allowed_paths", ()))]
    missing = [w["worker"] for w in runtime if not w.get("verifyTicketId")
               and w.get("verifyEnqueueStatus") not in {"no_runtime_changes", "ignored"}]
    auto_state = fleet.REPO_ROOT / "var/chat-vibe-refresh/automatic/state.json"
    installed = fleet.offload._parse_last_json(auto_state.read_text(encoding="utf-8")) if auto_state.is_file() else {}
    if missing:
        verify.update(reason="runtime-ticket-evidence-unavailable", workers=missing)
    elif runtime and not ticket_ids:
        verify.update(reason="no_runtime_changes")
    elif ticket_ids and Path(store).resolve() == fleet.DEFAULT_STORE.resolve() and (installed or {}).get("target") == target:
        from devin_fleet_parallel_ext import observe_verified_tickets
        observed = observe_verified_tickets(store, ticket_ids)
        verify = ({"status": "observed", "exit": 0, "verifiedTicketIds": observed, "ticketIds": ticket_ids}
                  if set(ticket_ids) <= set(observed) else
                  {"status": "queued", "ticketIds": ticket_ids,
                   "reason": "scheduled-coordinator-consumes-completed-edits"})
    else:
        verify = fleet.run_verify_cycle(target=target, store=store, ticket_ids=ticket_ids)
        verify["ticketIds"] = ticket_ids
    return verify



def digest_paths(md_path, manifest_path):
    md = Path(md_path).resolve()
    machine = md.with_suffix(".json")
    if md == machine or Path(manifest_path).resolve() in (md, machine.resolve()):
        raise ValueError("digest-path-conflict")
    return md, machine


def _replace_digest_part(path, content):
    try:
        if path.read_bytes() == content:
            return False
    except FileNotFoundError:
        pass
    fd, temp_path = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
        os.replace(temp_path, path)
    finally:
        Path(temp_path).unlink(missing_ok=True)
    return True


def publish_final_digest(paths, digest, checkpointed=False):
    """The JSON commit contains the hash of the Markdown rendered from its decisions."""
    from central_exec_coordinator import CoordError, Store
    from devin_orch_router import render_sol_digest_md

    md, machine = paths
    text = render_sol_digest_md(digest)
    text += "\n## Finalization decisions\n"
    text += "- Fleet: %s\n" % digest["finalizationStatus"]
    text += "- Counts: `%s`\n" % json.dumps(digest["counts"], ensure_ascii=False)
    for row in digest["decisions"]:
        text += "- %s (%s) — **%s**\n" % (row["worker"], row.get("run_id") or "unassigned", row["decision"])
    md_bytes = text.encode("utf-8")
    md_hash = hashlib.sha256(md_bytes).hexdigest()
    json_bytes = (json.dumps(dict(digest, mdSha256=md_hash), ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    metadata = {"md": str(md), "json": str(machine)}
    try:
        with Store(machine.with_name(machine.name + ".lock")).mutex(blocking=False):
            old_md = md.read_bytes() if md.exists() else None
            md_updated = _replace_digest_part(md, md_bytes)
            try:
                json_updated = _replace_digest_part(machine, json_bytes)
            except OSError:
                if md_updated and md.read_bytes() == md_bytes:
                    md.unlink() if old_md is None else _replace_digest_part(md, old_md)
                raise
    except CoordError as exc:
        if str(exc) != "state-lock-busy":
            raise
        return dict(metadata, status="write-busy", reason="digest-lock-busy")
    except OSError as exc:
        return dict(metadata, status="write-failed", reason=type(exc).__name__)
    status = ("recovered" if checkpointed else "written") if md_updated or json_updated else "unchanged"
    return dict(metadata, status=status, mdBytes=len(md_bytes), mdSha256=md_hash,
                jsonSha256=hashlib.sha256(json_bytes).hexdigest(),
                states=digest["states"], reallocation=digest["reallocation"])


def _final_statuses(doc, status_by_run, held=()):
    statuses = {}
    for worker in doc["workers"]:
        if not (run_id := worker.get("run_id")):
            continue
        status = dict((status_by_run or {}).get(run_id, {}))
        if worker["worker"] in held and worker.get("terminal") and status.get("accepted") is True:
            status["reason"] = ("%s lease_finalization_hold" % (status.get("reason") or "")).strip()
        status.update(state=worker.get("state"), accepted=worker["accepted"],
                      acceptanceStatus=worker.get("acceptanceStatus"))
        statuses[run_id] = status
    return statuses


def final_digest(doc, rollup, decisions, counts, ok, statuses=None):
    from collections import Counter
    from devin_orch_router import build_fleet_digest
    from devin_fleet_supervisor_helper import acceptance_flags

    statuses = _final_statuses(doc, None) if statuses is None else statuses
    flags = acceptance_flags(counts, len(decisions))
    if rollup is not None:
        _project_rollup(doc, rollup, decisions, counts)
        rollup.update(flags)
    digest = build_fleet_digest(doc, rollup=rollup, by_id=statuses)
    accepted = {row["worker"] for row in decisions if row["decision"] == "ACCEPTED"}
    excluded = accepted | {row["worker"] for row in decisions if row["decision"] in {"SKIPPED", "REPAIRED"}}
    actions = [row for row in digest["nonDoneActions"] if row["worker"] not in excluded]
    realloc = dict(Counter(row["action"] for row in actions))
    if accepted:
        realloc["KEEP_ACCEPTED"] = len(accepted)
    for bucket in digest["byModel"].values():
        bucket["accepted"] = 0
    for worker in doc["workers"]:
        if worker["worker"] in accepted:
            status = statuses.get(worker.get("run_id"), {})
            model = str(status.get("modelArg") or worker.get("model") or "default")
            digest["byModel"][model]["accepted"] += 1
    return dict(digest, **flags, decisions=decisions, counts=counts, reallocation=realloc, nonDoneActions=actions,
                held=[r["worker"] for r in decisions if r["decision"] == "HELD"],
                finalizationStatus="FINALIZED" if ok else "INCOMPLETE")


def worker_decision(worker, decision):
    return {"worker": worker["worker"], "decision": decision, "usageStatus": "unobserved",
            "run_id": worker.get("run_id"), "resultSha256": worker.get("resultSha256"),
            "modelSeen": worker.get("modelSeen"), "reason": worker.get("blockerReason"),
            **({"toolRoute": worker["toolRoute"]} if "toolRoute" in worker else {})}


def _project_rollup(doc, rollup, decisions, counts):
    rows = {w["worker"]: w for w in doc["workers"]}
    for row in rollup.get("workers", []):
        if worker := rows.get(row.get("worker")):
            row["nativeAcceptance"] = worker.get("nativeAcceptance") or {
                k: row.get(k) for k in ("state", "accepted", "acceptanceStatus")}
            row.update(accepted=worker["accepted"], acceptanceStatus=worker["acceptanceStatus"])
    rollup["counts"] = counts
    rollup["decisions"] = decisions


def _legacy_report(doc, rollup, still_open, statuses, ok):
    held = set(still_open) | {w["worker"] for w in doc["workers"] if not w["accepted"] and w.get("acceptanceStatus") != "FAIL"}
    decisions = [worker_decision(w, "ACCEPTED" if w["accepted"] else "HELD" if w["worker"] in held
                                 else "UNACCEPTED") for w in doc["workers"]]
    counts = {"accepted": sum(row["decision"] == "ACCEPTED" for row in decisions), "held": len(held)}
    return final_digest(doc, rollup, decisions, counts, ok, statuses)


def finalize(args, fleet):
    doc, err = fleet.load_manifest(args.manifest)
    if err:
        return 1, {"ok": False, "reason": err}
    ids = [w["run_id"] for w in doc["workers"] if w.get("run_id")]
    # A transport lookup can be deduplicated, but a native run proves at most one assignment.
    if len(ids) != len(set(ids)):
        return 1, {"ok": False, "allAccepted": False, "reason": "duplicate_run_binding",
                   "manifest": str(args.manifest)}
    digest_path = getattr(args, "sol_digest", None)
    try:
        paths = digest_paths(digest_path, args.manifest) if digest_path else None
    except ValueError:
        return 1, {"ok": False, "reason": "digest-path-conflict"}
    doc["store"] = store = doc.get("store") or args.store or str(fleet.DEFAULT_STORE)
    _, by_id = fleet._status_batch(ids, args.devin_sub) if ids else ({}, {})
    released, still_open = fleet._release_terminal_workers(
        doc, by_id, args.dry_run, args.devin_sub)
    edits = [w for w in doc["workers"] if w["access"] == "edit"]
    all_terminal = bool(doc["workers"]) and all(w["terminal"] for w in doc["workers"])
    all_accepted = all_terminal and all(
        w["accepted"] is True and w.get("acceptanceStatus") == "PASS" for w in doc["workers"])
    ticket_ids = [w["verifyTicketId"] for w in edits if w.get("verifyTicketId")]
    verify = {"status": "skipped", "ticketIds": ticket_ids,
              "reason": "not_requested" if not args.verify_chat
              else ("edit_workers_open" if still_open else "incomplete" if not all_accepted else "dry-run")}
    if args.verify_chat and edits and all_accepted and not args.dry_run and not still_open:
        verify = _runtime_verification(
            edits, ticket_ids, store, getattr(args, "verify_target", "main"), verify, fleet,
        )
    if not args.dry_run:
        fleet.write_manifest(args.manifest, doc)
    from devin_fleet_supervisor_helper import _verify_chat_ok
    verify_ok = (not args.verify_chat or not edits or args.dry_run or verify.get("reason") == "no_runtime_changes"
                 or _verify_chat_ok(verify, ticket_ids))
    ok = all_accepted and not still_open and verify_ok
    statuses = _final_statuses(doc, by_id, still_open)
    rollup, digest = _legacy_finalize_report(args, doc, statuses, still_open, ok, fleet, paths)
    ok = ok and (digest is None or digest["status"] in {"written", "unchanged", "dry-run"})
    cap = b.record_fleet_cap(doc, statuses, args, fleet.REPO_ROOT) if (b := fleet._dyn_bridges()) else None
    out = {
        "ok": ok, "allTerminal": all_terminal, "allAccepted": all_accepted,
        "allEditTerminal": all(w["terminal"] for w in edits),
        "released": released, "stillOpen": still_open, "rollup": rollup, "solDigest": digest, "verifyChat": verify,
        "manifest": str(args.manifest),
        "workers": [{"worker": w["worker"], "state": w.get("state"), "terminal": w["terminal"],
                     "accepted": w["accepted"], "released": w["released"], "verifyTicketId": w.get("verifyTicketId")}
                    for w in doc["workers"]]}
    if cap is not None:
        out["capabilityUpdate"] = cap
    return (0 if ok else 1), out


def _legacy_finalize_report(args, doc, statuses, still_open, ok, fleet, paths):
    from devin_fleet_parallel_ext import evidence_rollup
    if args.dry_run:
        return None, {"status": "dry-run", "md": str(paths[0]), "json": str(paths[1])} if paths else None
    if not paths and not getattr(args, "rollup", False):
        return None, None
    rollup = evidence_rollup(doc["workers"], devin_sub=args.devin_sub,
                             repo_root=str(fleet.REPO_ROOT), out_dir=args.packet_out or None)
    report = _legacy_report(doc, rollup, still_open, statuses, ok)
    return rollup, publish_final_digest(paths, report) if paths else None
