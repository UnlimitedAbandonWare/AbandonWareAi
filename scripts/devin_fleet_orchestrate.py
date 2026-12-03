#!/usr/bin/env python3
"""Central <=20-Devin fleet orchestrator."""
from __future__ import annotations
import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
for _s in (sys.stdout, sys.stderr):
    try: _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError): pass
SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path: sys.path.insert(0, str(SCRIPT_DIR))
import devin_offload_cli as offload  # noqa: E402
import devin_fleet_progress as progress  # noqa: E402
from central_exec_coordinator import DEFAULT_STORE, shared_vision_decisions  # noqa: E402
from devin_free_model_policy import MANAGED_MODEL_FAMILIES, managed_model_id  # noqa: E402
COORD = SCRIPT_DIR / "central_exec_coordinator.py"
VERIFY_CYCLE = SCRIPT_DIR / "chat_patch_verify_cycle.py"
MANIFEST_DIR = REPO_ROOT / "data" / "agent-handoff" / "devin-fleet"
MAX_WORKERS = 20
DEFAULT_TTL_SEC = 3600
WORKER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")
def utc_now(): return datetime.now(timezone.utc).isoformat()
def run_devin_sub(argv, devin_sub=None, timeout=180):
    return offload.run_devin_sub(argv, devin_sub, timeout=timeout)
def run_process(argv, timeout=180):
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "exit": -1, "reason": "invoke_failed:%s" % type(exc).__name__}
    obj = offload._parse_last_json(proc.stdout) or {}
    obj["exit"] = proc.returncode
    if proc.returncode and not obj.get("reason"):
        obj["reason"] = (proc.stderr or proc.stdout or "")[-200:]
    return obj
def load_plan(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        return None, "plan_unreadable: %s" % exc
    tasks = data.get("tasks") if isinstance(data, dict) else data
    if not isinstance(tasks, list) or not tasks:
        return None, "plan has no tasks"
    return tasks, None
def worker_id(task, index, fleet_id):
    raw = str((task or {}).get("worker") or (task or {}).get("id") or "")
    wid = re.sub(r"[^A-Za-z0-9._:-]+", "-", raw.strip()).strip("-.")
    if not wid or not WORKER_ID_RE.match(wid):
        wid = "%s-w%d" % (fleet_id, index)
    return wid[:80]
def validate_plan(tasks, max_workers=MAX_WORKERS, fleet_id="fleet",
                  auto_route=False, queue_state=None, free_verifier=None,
                  free_cache=None, isolation=None, coord_store=None):
    """Normalize every task; return (norms, issues, conflicts)."""
    if len(tasks) > max_workers:
        return None, ["plan has %d tasks > max_workers %d" % (len(tasks), max_workers)], []
    import devin_orch_router as router
    primary_model = managed_model_id()
    norms, issues, seen = [], [], {}
    for i, t in enumerate(tasks):
        if not isinstance(t, dict):
            issues.append("task[%d] not an object" % i)
            norms.append({"index": i, "worker": "%s-bad%d" % (fleet_id, i), "title": "", "goal": "", "context": "", "access": "read-only", "allowed_paths": [], "acceptance": []})
            continue
        raw_m = str(t.get("model") or "").strip().lower()
        t_in = dict(t, model="auto") if raw_m == "swe-2-1-max" else t
        norm, probs = offload.validate_task(t_in)
        model_problem = router.model_policy_problem(raw_m)
        if model_problem:
            probs.append("model_" + model_problem)
        if raw_m == "swe-2-1-max":
            norm["model"] = "swe-2-1-max"
        norm["worker"], norm["index"] = worker_id(t, i, fleet_id), i
        if auto_route:
            norm = router.route_task(norm, include_tool_route=False)
        norm.update({k: t[k] for k in ("symbols", "domains", "baseCommit", "needsRestart") if k in t})
        if raw_m in ("", "auto", "default"):
            norm["model"] = primary_model
            if auto_route:
                norm["routeReason"] = "shared-managed-model"
        elif raw_m in MANAGED_MODEL_FAMILIES:
            norm["model"] = raw_m
        if norm["worker"] in seen:
            probs.append("duplicate worker id %r (task[%d])" % (norm["worker"], seen[norm["worker"]]))
        seen[norm["worker"]] = i
        norms.append(norm)
        issues += ["task[%d] %s" % (i, x) for x in probs]
    iso = isolation or router.attest_worktree_isolation()
    if not iso.get("ok"):
        issues.append("worktree_isolation:" + (iso.get("reason") or "invalid"))
    if not issues:
        norms, _free_meta = router.assign_free_pool_models(norms, queue_state=queue_state or {}, primary=primary_model, verifier=free_verifier, cache_path=free_cache)
        norms = [router.attach_isolation_context(n, iso) for n in norms]
        if auto_route:
            norms = router.order_workers_for_launch(norms)
    conflicts = [] if issues else offload.plan_conflicts(norms)
    if coord_store is not None and not issues and not conflicts:
        conflicts = _vision_conflicts(norms, coord_store)
    return norms, issues, conflicts
def _vision_conflicts(norms, store):
    editors = [n for n in norms if n["access"] == "edit"]
    proposals = [dict(agent=n["worker"], taskId=n["worker"], paths=n["allowed_paths"], goal=n["goal"],
                      **{k: n[k] for k in ("symbols", "domains", "baseCommit", "needsRestart") if k in n}) for n in editors]
    return [{"tasks": [n["title"]], "indexes": [n["index"]], "reason": "shared_vision:" + d["verdict"]}
            for n, d in zip(editors, shared_vision_decisions(proposals, store)) if not d["ok"]]
def coord_argv(action, store, worker=None, paths=None, extra=None):
    argv = [sys.executable, "-B", str(COORD), action, "--store", str(store)]
    if worker: argv += ["--worker", worker]
    for p in paths or []: argv += ["--path", p]
    return argv + list(extra or [])
def write_manifest(path, doc):
    p = Path(path); p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return str(p)
def load_manifest(path):
    try: doc = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc: return None, "manifest_unreadable: %s" % exc
    if not isinstance(doc.get("workers"), list) or not doc["workers"]: return None, "manifest has no workers"
    return doc, None
def _dyn_bridges():
    if str(REPO_ROOT) not in sys.path: sys.path.insert(0, str(REPO_ROOT))
    try: from scripts.orch.dyn import bridges; return bridges
    except ImportError: return None
def cmd_validate(args):
    tasks, err = load_plan(args.plan)
    if err: return 1, {"ok": False, "issues": [err], "conflicts": [], "tasks": []}
    import devin_orch_router as router
    iso = router.attest_worktree_isolation(getattr(args, "worktree_path", None), getattr(args, "canonical_root", None), getattr(args, "writable_root", None))
    qs = router.parse_queue_state(getattr(args, "queue_state", None))
    norms, issues, conflicts = validate_plan(
        tasks, args.max_workers, auto_route=getattr(args, "auto_route", False),
        queue_state=qs, free_cache=getattr(args, "free_model_cache", None), isolation=iso)
    ok = not issues and not conflicts
    keys = ("index", "worker", "title", "access", "allowed_paths", "acceptance", "model", "priority", "difficulty", "routeReason", "modelRouteReason")
    out = {"ok": ok, "issues": issues, "conflicts": conflicts, "maxWorkers": args.max_workers,
           "taskCount": len(tasks), "tasks": [{k: t[k] for k in keys if k in t} for t in (norms or [])],
           "worktreeIsolation": iso,
           "freePool": {"primaryModel": managed_model_id(), "paidFallbackBlocked": True,
                        "assignments": {t["worker"]: t.get("model") for t in (norms or [])}}}
    if (b := _dyn_bridges()): b.attach_fleet_party_opt(out, norms or tasks, args)
    return (0 if ok else 1), out
def _claim_and_delegate(n, args):
    r = {"worker": n["worker"], "index": n["index"], "title": n["title"],
         "access": n["access"], "allowed_paths": n["allowed_paths"],
         "delegated": False, "claimStatus": "n/a", "run_id": None,
         "state": None, "reason": None}
    for k in ("model", "priority", "difficulty"):
        if k in n:
            r[k] = n[k]
    if n["access"] == "edit":
        if args.dry_run:
            r["claimStatus"] = "dry-run"
        else:
            c = run_process(coord_argv(
                "claim-edit", args.store, n["worker"], n["allowed_paths"],
                ["--ttl-sec", str(args.ttl_sec)]), timeout=getattr(args, "operation_timeout", 180))
            r["claimStatus"] = c.get("status") or "error"
            r["claim"] = c.get("claim")
            if r["claimStatus"] != "claimed":
                r["reason"] = "claim_%s:%s" % (r["claimStatus"],
                                             c.get("reason") or "")
                return r
    res = run_devin_sub(offload._delegate_argv(
        n, dry_run=args.dry_run, force=args.force), args.devin_sub, timeout=getattr(args, "operation_timeout", 180))
    r.update(delegated=bool(res.get("ok")),
             run_id=res.get("run_id") or res.get("subRunId"),
             state=res.get("state"), reason=res.get("reason"))
    if isinstance(r.get("claim"), dict) and r["claim"].get("generation") is not None:
        r["claimGen"] = r["claim"].get("generation")
    return r
def admission_clock(): return time.time()
def admission_sleep(seconds): return time.sleep(seconds)
def rolling_parallel_launch(norms, args):
    import devin_orch_router as router
    return router.rolling_parallel_launch(
        norms, args, clock=admission_clock, sleep=admission_sleep,
        primary_model=managed_model_id())
def cmd_launch(args):
    tasks, err = load_plan(args.plan)
    if err:
        return 1, {"ok": False, "reason": err}
    if progress.is_progress_path(args.manifest) or progress.has_progress_tasks(tasks):
        return 1, {"ok": False, "reason": "use-advance-for-progress-plan"}
    fleet_id = args.fleet_id or "f" + datetime.now().strftime("%y%m%d%H%M%S")
    import devin_orch_router as router
    iso = router.attest_worktree_isolation(getattr(args, "worktree_path", None), getattr(args, "canonical_root", None), getattr(args, "writable_root", None))
    if not iso.get("ok"):
        return 1, {"ok": False, "reason": "worktree_isolation:" + (iso.get("reason") or "invalid"), "worktreeIsolation": iso}
    qs = router.parse_queue_state(getattr(args, "queue_state", None))
    norms, issues, conflicts = validate_plan(
        tasks, args.max_workers, fleet_id,
        auto_route=getattr(args, "auto_route", False), queue_state=qs,
        free_cache=getattr(args, "free_model_cache", None), isolation=iso, coord_store=args.store)
    if issues or conflicts:
        return 1, {"ok": False, "reason": "validate_failed",
                   "issues": issues, "conflicts": conflicts}
    pre_opt = {}
    if (b := _dyn_bridges()):
        try: b.attach_fleet_party_opt(pre_opt, norms, args)
        except (ValueError, RuntimeError) as exc: return 1, {"ok": False, "reason": str(exc)}
    if getattr(args, "sequential", False):
        results = [_claim_and_delegate(n, args) for n in norms]
    elif getattr(args, "no_rolling_stagger", False):
        import devin_fleet_parallel_ext as pext
        results = pext.parallel_claim_and_delegate(norms, args)
    else:
        results = rolling_parallel_launch(norms, args)
    pacing = router.rolling_admission_plan(
        norms, qs, max_starts=getattr(args, "rolling_max_starts", 4),
        base_window_sec=getattr(args, "rolling_window_sec", 24.0), now=0.0)
    manifest = {"schema": "devin-fleet-orchestrate/v1", "createdAt": utc_now(),
                "fleetId": fleet_id, "plan": str(args.plan),
                "dryRun": bool(args.dry_run), "store": str(args.store),
                "worktreeIsolation": iso, "admissionPacing": pacing,
                "workers": [dict(r, terminal=False, accepted=None,
                                 released=False) for r in results]}
    mpath = args.manifest or str(MANIFEST_DIR / ("%s.json" % fleet_id))
    ok = all(r["delegated"] for r in results)
    out = {"ok": ok, "dryRun": bool(args.dry_run), "fleetId": fleet_id,
           "manifest": write_manifest(mpath, manifest), "delegated": results,
           "worktreeIsolation": iso, "admissionPacing": pacing, **pre_opt}
    return (0 if ok else 1), out
def _status_batch(run_ids, devin_sub):
    argv = ["status"] + [x for r in dict.fromkeys(run_ids) for x in ("--run-id", r)]
    res = run_devin_sub(argv, devin_sub)
    return res, {r.get("run_id"): r for r in res.get("runs") or []}
def _status_rows(doc, by_id):
    req_keys = ("worker", "run_id", "state", "terminal", "accepted", "acceptanceStatus", "modelArg", "modelSeen", "modelSwitches")
    rows = []
    for w in doc["workers"]:
        s = by_id.get(w.get("run_id"), {})
        reason = s.get("reason")
        row = {"worker": w["worker"], "run_id": w.get("run_id"), "state": s.get("state"), "terminal": s.get("terminal"),
               "accepted": s.get("accepted"), "acceptanceStatus": s.get("acceptanceStatus"), "modelArg": s.get("modelArg"),
               "started": s.get("started"), "returned": s.get("returned"),
               "dispatchRunId": s.get("dispatchRunId") or None, "fallbackProvider": s.get("fallbackProvider"),
               "startedAt": s.get("startedAt") or None, "endedAt": s.get("endedAt") or None,
               "reasonCode": reason if isinstance(reason, str) and re.fullmatch("[a-zA-Z0-9_:-]{1,80}", reason) else None,
               "requestedModel": s.get("requestedModel") or w.get("model"), "modelSeen": s.get("modelSeen"),
               "reasoningEffort": s.get("reasoningEffort"), "agentId": s.get("agentId") or w.get("run_id"),
               "sessionId": s.get("sessionId"), "usage": s.get("usage"), "billing": s.get("billing"),
               "modelSwitches": s.get("modelSwitches", 0)}
        rows.append({k: v for k, v in row.items() if v is not None or k in req_keys})
    return rows
def cmd_status(args):
    if Path(args.manifest).name.endswith(".fleet-progress.json"):
        import devin_fleet_supervisor_helper as sup
        res = sup.project_progress_manifest_digest(Path(args.manifest))
        return (0 if res.get("ok") else 1), res
    doc, err = load_manifest(args.manifest)
    if err:
        return 1, {"ok": False, "reason": err}
    ids = [w["run_id"] for w in doc["workers"] if w.get("run_id")]
    if not ids:
        return 1, {"ok": False, "reason": "manifest has no run_ids"}
    deadline = time.time() + max(0, int(args.timeout or 0))
    while True:
        res, by_id = _status_batch(ids, args.devin_sub)
        rows = _status_rows(doc, by_id)
        all_term = all(r["terminal"] for r in rows)
        if not args.watch or all_term or time.time() >= deadline:
            out = {"ok": bool(res.get("ok")), "allTerminal": all_term, "watched": bool(args.watch),
                   "counts": res.get("counts"), "runs": rows, "reason": res.get("reason")}
            import devin_fleet_parallel_ext as pext
            out.update(pext.status_observations(args, doc["workers"], by_id, datetime.now(timezone.utc)))
            return (0 if res.get("ok") else 1), out
        time.sleep(max(2, int(args.interval or 15)))
def run_verify_cycle(target="main", store=None, timeout=900, ticket_ids=()):
    from devin_fleet_parallel_ext import observe_verified_tickets
    requested = list(dict.fromkeys(ticket_ids))
    if requested and target != "main":
        return {"status": "skipped", "reason": "completed-edit-tickets-require-main"}
    observed = observe_verified_tickets(store, requested)
    pending = [tid for tid in requested if tid not in observed]
    if requested and not pending:
        return {"status": "observed", "exit": 0, "verifiedTicketIds": observed}
    if not VERIFY_CYCLE.is_file():
        return {"status": "missing_script", "path": str(VERIFY_CYCLE)}
    argv = [sys.executable, "-B", str(VERIFY_CYCLE), "--target", target] + (["--store", str(store)] if store else [])
    argv += [arg for ticket in pending for arg in ("--ticket", ticket)]
    r = run_process(argv, timeout=timeout)
    applied = r.get("verifiedTicketIds")
    if r.get("exit") == 0 and r.get("verdict") == "PASS" and isinstance(applied, list):
        observed.extend(tid for tid in pending if tid in applied)
    return {"status": "ran", "exit": r.get("exit"), "reason": r.get("reason"),
            "verifiedTicketIds": observed, "detail": {k: v for k, v in r.items() if k != "exit"}}
def _release_extra_args(worker):
    claim = worker.get("claim") if isinstance(worker.get("claim"), dict) else {}
    run_id = worker.get("run_id")
    extra = ["--run-id", str(run_id)] if run_id else []
    gen = claim.get("generation") if claim.get("generation") is not None else worker.get("claimGen")
    if gen is not None:
        extra += ["--claim-gen", str(gen)]
    if claim.get("acquiredAt"):
        extra += ["--claim-acquired-at", claim["acquiredAt"]]
    if claim.get("taskId"):
        extra += ["--task-id", claim["taskId"]]
    return extra
def _release_terminal_workers(doc, by_id, dry_run, devin_sub=None):
    import devin_fleet_parallel_ext as pext
    released, still_open = [], []
    store = doc.get("store") or str(DEFAULT_STORE)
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
        r = run_process(coord_argv(
            "release-edit", store, w["worker"], extra=_release_extra_args(w)))
        w["released"] = r.get("status") == "released"
        if w["released"]:
            released.append(w["worker"])
        else:
            released.append("%s:FAIL:%s" % (w["worker"], r.get("reason") or r.get("status") or "error"))
            still_open.append(w["worker"])
    return released, still_open
def cmd_finalize(args):
    if Path(args.manifest).name.endswith(".fleet-progress.json"):
        import devin_fleet_supervisor_helper as sup
        return sup.finalize_progress_manifest(
            Path(args.manifest), verify_chat=args.verify_chat, verify_target=getattr(args, "verify_target", "main"),
            dry_run=args.dry_run, rollup=getattr(args, "rollup", False), sol_digest=getattr(args, "sol_digest", None),
            packet_out=args.packet_out, devin_sub=args.devin_sub, repo_root=REPO_ROOT, orch_mod=sys.modules[__name__],
        )
    doc, err = load_manifest(args.manifest)
    if err:
        return 1, {"ok": False, "reason": err}
    doc["store"] = store = doc.get("store") or args.store or str(DEFAULT_STORE)
    ids = [w["run_id"] for w in doc["workers"] if w.get("run_id")]
    _, by_id = _status_batch(ids, args.devin_sub) if ids else ({}, {})
    released, still_open = _release_terminal_workers(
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
        from vibe_chat_autorefresh import packaged_path
        runtime = [w for w in edits if any(packaged_path(p) for p in w.get("allowed_paths", ()))]
        missing = [w["worker"] for w in runtime if not w.get("verifyTicketId")
                   and w.get("verifyEnqueueStatus") not in {"no_runtime_changes", "ignored"}]
        auto_state = REPO_ROOT / "var/chat-vibe-refresh/automatic/state.json"
        target = getattr(args, "verify_target", "main")
        installed = offload._parse_last_json(auto_state.read_text(encoding="utf-8")) if auto_state.is_file() else {}
        if missing:
            verify.update(reason="runtime-ticket-evidence-unavailable", workers=missing)
        elif runtime and not ticket_ids:
            verify.update(reason="no_runtime_changes")
        elif ticket_ids and Path(store).resolve() == DEFAULT_STORE.resolve() and (installed or {}).get("target") == target:
            from devin_fleet_parallel_ext import observe_verified_tickets
            observed = observe_verified_tickets(store, ticket_ids)
            verify = ({"status": "observed", "exit": 0, "verifiedTicketIds": observed, "ticketIds": ticket_ids}
                      if set(ticket_ids) <= set(observed) else
                      {"status": "queued", "ticketIds": ticket_ids,
                       "reason": "scheduled-coordinator-consumes-completed-edits"})
        else:
            verify = run_verify_cycle(target=target, store=store, ticket_ids=ticket_ids)
            verify["ticketIds"] = ticket_ids
    if not args.dry_run:
        write_manifest(args.manifest, doc)
    rollup, digest = None, None
    if getattr(args, "rollup", False) or getattr(args, "sol_digest", None):
        import devin_fleet_parallel_ext as pext
        rollup = pext.evidence_rollup(doc["workers"], devin_sub=args.devin_sub, repo_root=str(REPO_ROOT), out_dir=args.packet_out or None)
    if getattr(args, "sol_digest", None) and not args.dry_run:
        import devin_orch_router as router
        digest = router.write_sol_digest(args.sol_digest, doc, rollup=rollup, by_id=by_id)
    from devin_fleet_supervisor_helper import _verify_chat_ok
    verify_ok = (not args.verify_chat or not edits or args.dry_run or verify.get("reason") == "no_runtime_changes"
                 or _verify_chat_ok(verify, ticket_ids))
    ok = all_accepted and not still_open and verify_ok
    cap = b.record_fleet_cap(doc, by_id, args, REPO_ROOT) if (b := _dyn_bridges()) else None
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
def cmd_reallocate(args):
    doc, err = load_manifest(args.manifest)
    if err:
        return 1, {"ok": False, "reason": err}
    ids = [w["run_id"] for w in doc["workers"] if w.get("run_id")]
    status, by_id = _status_batch(ids, args.devin_sub) if ids else ({"ok": True}, {})
    import devin_orch_router as router
    out = router.recommend_reallocation(doc, by_id)
    out["ok"] = bool(status.get("ok") and not out["actionCounts"].get("HOLD_STATUS_UNOBSERVED"))
    if getattr(args, "out", None):
        write_manifest(args.out, out)
    return (0 if out["ok"] else 1), out
def build_parser():
    ap = argparse.ArgumentParser(description="<=20-Devin fleet orchestrator over devin_sub + central_exec_coordinator")
    sp = ap.add_subparsers(dest="cmd")
    v = sp.add_parser("validate", help="plan guards + strict file-disjointness")
    v.add_argument("--plan", required=True, help="plan JSON file")
    v.add_argument("--max-workers", type=int, default=MAX_WORKERS)
    v.add_argument("--auto-route", action="store_true")
    l = sp.add_parser("launch", help="claim paths + delegate via devin_sub")
    l.add_argument("--plan", required=True)
    l.add_argument("--dry-run", action="store_true")
    l.add_argument("--force", action="store_true", help="devin_sub dedupe bypass")
    l.add_argument("--fleet-id", help="worker id prefix (default timestamp)")
    l.add_argument("--manifest", help="manifest JSON output path")
    l.add_argument("--store", default=str(DEFAULT_STORE), help="central coord dir")
    l.add_argument("--ttl-sec", type=int, default=DEFAULT_TTL_SEC)
    l.add_argument("--max-workers", type=int, default=MAX_WORKERS)
    l.add_argument("--auto-route", action="store_true")
    l.add_argument("--sequential", action="store_true", help="legacy serial")
    l.add_argument("--no-rolling-stagger", action="store_true")
    l.add_argument("--rolling-max-starts", type=int, default=8)
    l.add_argument("--rolling-window-sec", type=float, default=24.0)
    l.add_argument("--devin-sub", default=offload.DEVIN_SUB)
    for _p in (v, l):
        _p.add_argument("--queue-state", help="queue-state JSON or path")
        _p.add_argument("--free-model-cache", help="verified Free model cache JSON")
        _p.add_argument("--worktree-path")
        _p.add_argument("--canonical-root")
        _p.add_argument("--writable-root")
    s = sp.add_parser("status", help="compact status poll for a manifest")
    s.add_argument("--manifest", required=True)
    s.add_argument("--watch", action="store_true", help="poll until terminal")
    s.add_argument("--interval", type=int, default=15)
    s.add_argument("--timeout", type=int, default=900)
    s.add_argument("--delta", action="store_true")
    s.add_argument("--recovery", action="store_true", help="report the shared account admission deadline without mutating the queue")
    s.add_argument("--devin-sub", default=offload.DEVIN_SUB)
    f = sp.add_parser("finalize", help="release done claims + chat verify")
    f.add_argument("--manifest", required=True)
    f.add_argument("--verify-chat", action="store_true")
    f.add_argument("--verify-target", choices=("main", "dev"), default="main")
    f.add_argument("--dry-run", action="store_true")
    f.add_argument("--store", help="coordinator store for a manifest that does not record one")
    f.add_argument("--rollup", action="store_true")
    f.add_argument("--packet-out")
    f.add_argument("--sol-digest")
    f.add_argument("--devin-sub", default=offload.DEVIN_SUB)
    if (b := _dyn_bridges()):
        for _p in (v, l, f): b.add_dyn_cli_args(_p)
    ra = sp.add_parser("reallocate", help="classify failed/blocked workers")
    ra.add_argument("--manifest", required=True)
    ra.add_argument("--out")
    ra.add_argument("--devin-sub", default=offload.DEVIN_SUB)
    progress.add_parser(sp)
    return ap
def main(argv=None):
    ap = build_parser(); args = ap.parse_args(argv)
    handlers = {"validate": cmd_validate, "launch": cmd_launch, "status": cmd_status, "finalize": cmd_finalize,
                "reallocate": cmd_reallocate, "advance": lambda args: progress.advance(args, sys.modules[__name__])}
    if args.cmd not in handlers: ap.print_help(); return 2
    code, out = handlers[args.cmd](args)
    print(json.dumps(out, ensure_ascii=False, indent=2)); return code
if __name__ == "__main__": sys.exit(main())
