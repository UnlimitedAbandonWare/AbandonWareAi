"""Close legacy fleet manifests through the existing orchestration entry points."""

from pathlib import Path


def release_terminal_workers(doc, by_id, dry_run, devin_sub, fleet):
    import devin_fleet_parallel_ext as pext
    released, still_open = [], []
    store = doc.get("store") or str(fleet.DEFAULT_STORE)
    for w in doc["workers"]:
        s = by_id.get(w.get("run_id"), {})
        w["state"], w["accepted"] = s.get("state"), s.get("accepted")
        w["acceptanceStatus"] = s.get("acceptanceStatus")
        w["terminal"] = bool(s.get("terminal"))
        if w["access"] != "edit":
            continue
        if not w["terminal"]:
            still_open.append(w["worker"])
            continue
        if w.get("released") in (True, "dry"):
            continue
        if dry_run:
            w["released"], released = "dry", released + [w["worker"]]
            continue
        detail = pext.publish_runtime_completion_detail(w, store, devin_sub)
        if detail.get("ticketId"):
            w["verifyTicketId"] = detail["ticketId"]
        if detail.get("status"):
            w["verifyEnqueueStatus"] = detail["status"]
        if not detail.get("ok"):
            released.append("%s:COMPLETION_EVIDENCE_FAILED" % w["worker"])
            still_open.append(w["worker"])
            continue
        r = fleet.run_process(fleet.coord_argv(
            "release-edit", store, w["worker"], extra=fleet._release_extra_args(w)))
        w["released"] = r.get("status") == "released"
        if w["released"]:
            released.append(w["worker"])
        else:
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


def finalize(args, fleet):
    doc, err = fleet.load_manifest(args.manifest)
    if err:
        return 1, {"ok": False, "reason": err}
    ids = [w["run_id"] for w in doc["workers"] if w.get("run_id")]
    # A transport lookup can be deduplicated, but a native run proves at most one assignment.
    if len(ids) != len(set(ids)):
        return 1, {"ok": False, "allAccepted": False, "reason": "duplicate_run_binding",
                   "manifest": str(args.manifest)}
    doc["store"] = store = doc.get("store") or args.store or str(fleet.DEFAULT_STORE)
    _, by_id = fleet._status_batch(ids, args.devin_sub) if ids else ({}, {})
    released, still_open = fleet._release_terminal_workers(
        doc, by_id, args.dry_run, args.devin_sub)
    edits = [w for w in doc["workers"] if w["access"] == "edit"]
    all_edit_terminal = all(w["terminal"] for w in edits)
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
    rollup, digest = None, None
    if getattr(args, "rollup", False) or getattr(args, "sol_digest", None):
        import devin_fleet_parallel_ext as pext
        rollup = pext.evidence_rollup(doc["workers"], devin_sub=args.devin_sub, repo_root=str(fleet.REPO_ROOT), out_dir=args.packet_out or None)
    if getattr(args, "sol_digest", None) and not args.dry_run:
        import devin_orch_router as router
        digest = router.write_sol_digest(args.sol_digest, doc, rollup=rollup, by_id=by_id)
    from devin_fleet_supervisor_helper import _verify_chat_ok
    verify_ok = (not args.verify_chat or not edits or args.dry_run or verify.get("reason") == "no_runtime_changes"
                 or _verify_chat_ok(verify, ticket_ids))
    ok = all_accepted and not still_open and verify_ok
    cap = b.record_fleet_cap(doc, by_id, args, fleet.REPO_ROOT) if (b := fleet._dyn_bridges()) else None
    out = {
        "ok": ok, "allTerminal": all_terminal, "allAccepted": all_accepted,
        "allEditTerminal": all_edit_terminal,
        "released": released, "stillOpen": still_open, "rollup": rollup, "solDigest": digest, "verifyChat": verify,
        "manifest": str(args.manifest),
        "workers": [{"worker": w["worker"], "state": w.get("state"), "terminal": w["terminal"],
                     "accepted": w["accepted"], "released": w["released"], "verifyTicketId": w.get("verifyTicketId")}
                    for w in doc["workers"]]}
    if cap is not None:
        out["capabilityUpdate"] = cap
    return (0 if ok else 1), out
