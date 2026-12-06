#!/usr/bin/env python3
"""Parallel companion for devin_fleet_orchestrate."""
from __future__ import annotations

import concurrent.futures
import json
import re
import sys
from datetime import datetime
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
import devin_offload_cli as offload  # noqa: E402
import devin_fleet_orchestrate as fleet  # noqa: E402
import devin_fleet_progress as progress  # noqa: E402
import devin_fleet_rebalancer as rebalancer  # noqa: E402
import devin_fleet_supervisor_helper as sup_helper  # noqa: E402
import devin_sol_evidence_packet as sep  # noqa: E402

MAX_PARALLEL = 20
ROW_KEYS = ("worker", "index", "title", "access", "allowed_paths")

def _width(n, cap=MAX_PARALLEL):
    return max(1, min(int(n or 1), int(cap or MAX_PARALLEL)))

def _pool(fn, items, cap=MAX_PARALLEL):
    """Ordered map on a bounded thread pool; input order is preserved."""
    items = list(items)
    with concurrent.futures.ThreadPoolExecutor(
            max_workers=_width(len(items), cap)) as ex:
        return list(ex.map(fn, items))

def _claim_row(n, store, ttl_sec, dry_run):
    """One worker's claim-edit row; never raises."""
    r = {"worker": n["worker"], "claimStatus": "n/a",
         "claim": None, "reason": None}
    if n["access"] != "edit":
        return r
    if dry_run:
        r["claimStatus"] = "dry-run"
        return r
    try:
        c = fleet.run_process(fleet.coord_argv(
            "claim-edit", store, n["worker"], n["allowed_paths"],
            ["--ttl-sec", str(ttl_sec)]))
    except Exception as exc:  # one bad spawn must not kill the batch
        c = {"status": "error",
             "reason": "claim_exc:%s" % type(exc).__name__}
    r["claimStatus"] = c.get("status") or "error"
    r["claim"] = c.get("claim")
    r["store"] = store
    if r["claimStatus"] != "claimed":
        r["reason"] = "claim_%s:%s" % (r["claimStatus"],
                                     c.get("reason") or "")
    return r

def parallel_claim_edit(norms, store, ttl_sec=3600, dry_run=False,
                        cap=MAX_PARALLEL):
    """Concurrent claim-edit over all edit workers; claim rows in input
    order: {worker, claimStatus, claim, reason}. Non-edit workers return
    claimStatus "n/a" without spawning; dry_run marks "dry-run"."""
    return _pool(lambda n: _claim_row(n, store, ttl_sec, dry_run),
                 norms, cap)

def _delegate_row(n, claim, dry_run, force, devin_sub):
    """One devin_sub delegate merged into the launch result row."""
    r = {k: n.get(k) for k in ROW_KEYS}
    r.update({"delegated": False, "claimStatus": claim["claimStatus"],
              "run_id": None, "state": None,
              "reason": claim.get("reason")})
    if claim["claimStatus"] not in ("n/a", "dry-run"):
        r["claim"] = claim["claim"]  # seq parity: key set only when it ran
    if r["reason"]:  # failed claim -> never delegate (sequential parity)
        return r
    try:
        res = fleet.run_devin_sub(offload._delegate_argv(
            n, dry_run=dry_run, force=force), devin_sub)
    except Exception as exc:
        res = {"ok": False,
               "reason": "delegate_exc:%s" % type(exc).__name__}
    r.update(delegated=bool(res.get("ok")),
             run_id=res.get("run_id") or res.get("subRunId"),
             state=res.get("state"), reason=res.get("reason"))
    if isinstance(claim.get("claim"), dict) and claim["claim"].get("generation") is not None:
        r["claimGen"] = claim["claim"].get("generation")
    if n["access"] == "edit" and not dry_run and r.get("delegated") and r.get("run_id"):
        from central_exec_coordinator import apply_delegated_run_bind
        apply_delegated_run_bind(r, claim.get("store"), n["worker"], n["allowed_paths"], r.get("claim"))
    return r

def parallel_delegate(norms, claims=None, dry_run=False, force=False,
                      devin_sub=None, cap=MAX_PARALLEL):
    """Concurrent devin_sub delegate for every worker whose claim row has
    no reason (non-edit, dry-run, or claimed). Result rows in input order,
    same shape as devin_fleet_orchestrate._claim_and_delegate."""
    claims = claims or [{"claimStatus": "n/a", "claim": None,
                         "reason": None} for _ in norms]
    return _pool(lambda nc: _delegate_row(nc[0], nc[1], dry_run, force,
                                        devin_sub),
                 zip(norms, claims), cap)

def parallel_claim_and_delegate(norms, args, cap=MAX_PARALLEL):
    """Parallel two-phase drop-in for sequential claim+delegate rows."""
    dry = bool(getattr(args, "dry_run", False))
    claims = parallel_claim_edit(
        norms, getattr(args, "store", None) or str(fleet.DEFAULT_STORE),
        getattr(args, "ttl_sec", 3600), dry, cap)
    return parallel_delegate(norms, claims, dry,
                             bool(getattr(args, "force", False)),
                             getattr(args, "devin_sub", None), cap)

def account_admission_status(bridge_path: Path, checked_at: datetime, models=()) -> dict:
    """Read canonical account/model cooldown plus recovery/ramp without changing admission."""
    file = bridge_path.resolve().parent.parent / "devin-dispatch" / "ratelimit-cooldown.json"
    try:
        snapshot = json.loads(file.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {"state": "unknown", "reason": "snapshot_unavailable"}
    except (AttributeError, OSError, TypeError, ValueError):
        return {"state": "unknown", "reason": "snapshot_unreadable"}
    return sup_helper.canonical_admission_status(snapshot, checked_at, models)

def status_observations(args, workers, by_id, checked_at: datetime) -> dict:
    result = {}
    if getattr(args, "delta", False):
        result["delta"] = status_delta(workers, by_id)
    if getattr(args, "recovery", False):
        models = sorted({worker["model"] for worker in workers if isinstance(worker.get("model"), str)})
        result["recovery"] = account_admission_status(Path(args.devin_sub), checked_at, models)
    return result

def _last_seen(w):
    return (w.get("state"), bool(w.get("terminal")),
            bool(w.get("accepted")), w.get("acceptanceStatus"))

def status_delta(workers, by_id):
    """Compact 20-worker status delta vs the manifest's last-seen fields.

    workers: manifest worker rows (may carry state/terminal/accepted/
    acceptanceStatus from the previous poll). by_id: run_id -> fresh status
    dict from one batch poll. Returns live counts plus only the rows that
    changed; unchanged workers collapse to counts.unchanged."""
    rows, counts = [], {"total": len(workers), "terminal": 0,
                        "accepted": 0, "changed": 0}
    for w in workers:
        s = by_id.get(w.get("run_id"), {}) or {}
        cur = (s.get("state"), bool(s.get("terminal")),
               bool(s.get("accepted")), s.get("acceptanceStatus"))
        counts["terminal"] += bool(s.get("terminal"))
        counts["accepted"] += bool(s.get("accepted"))
        if cur != _last_seen(w):
            counts["changed"] += 1
            rows.append({"worker": w["worker"], "run_id": w.get("run_id"),
                         "state": s.get("state"),
                         "terminal": s.get("terminal"),
                         "accepted": s.get("accepted"),
                         "acceptanceStatus": s.get("acceptanceStatus")})
    counts["unchanged"] = counts["total"] - counts["changed"]
    return {"allTerminal": 0 < counts["total"] == counts["terminal"],
            "counts": counts, "changed": rows}

def _result_row(rid, devin_sub):
    """One `devin_sub result <rid>` row; never raises."""
    try:
        res = fleet.run_devin_sub(["result", rid], devin_sub)
    except Exception as exc:
        res = {"ok": False,
               "reason": "result_exc:%s" % type(exc).__name__}
    rj = res.get("result_json") or {}
    files = [str(f.get("path") if isinstance(f, dict) else f)
             for f in (rj.get("changedFiles") or [])][:12]
    return {"run_id": rid, "ok": bool(res.get("ok")),
            "state": res.get("state"), "accepted": res.get("accepted"),
            "acceptanceStatus": res.get("acceptanceStatus"),
            "status": rj.get("status"),
            "summary": str(rj.get("summary") or "")[:160],
            "result_dir": (res.get("result_dir") or res.get("run_dir")
                           or res.get("resultDir")),
            "changedFiles": files, "reason": res.get("reason")}

def observe_verified_tickets(store, ticket_ids):
    """Recognize exact tickets previously applied by the scheduled owner."""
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
    return sorted(expected), [*extra, "--completed-edit", "--expected-postimages",
                              json.dumps(expected, separators=(",", ":"), sort_keys=True)]


def publish_runtime_completion_detail(worker, store, devin_sub):
    """Verify completed runtime edit evidence and enqueue central verification, keeping exact ticketId."""
    from vibe_chat_autorefresh import packaged_path
    allowed = worker.get("allowed_paths") or ()
    if not worker.get("accepted") or not any(packaged_path(p) for p in allowed):
        return {"ok": True, "status": "not_required", "ticketId": None, "paths": []}
    receipt = fleet.run_devin_sub(["result", worker["run_id"]], devin_sub)
    result = receipt.get("result_json") or {}
    if (receipt.get("ok") is not True or receipt.get("run_id") != worker["run_id"]
            or receipt.get("accepted") is not True or receipt.get("acceptanceStatus") != "PASS"
            or result.get("status") not in ("DONE", "PASS")):
        return {"ok": False, "status": "evidence_failed", "ticketId": None, "paths": []}
    request = runtime_completion_request(worker, result, fleet)
    if request is None:
        return {"ok": False, "status": "completion-proof-unavailable", "ticketId": None, "paths": []}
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

def publish_runtime_completion(worker, store, devin_sub):
    detail = publish_runtime_completion_detail(worker, store, devin_sub)
    if detail.get("ticketId"):
        worker["verifyTicketId"] = detail["ticketId"]
    if detail.get("status"):
        worker["verifyEnqueueStatus"] = detail["status"]
    return bool(detail.get("ok"))

def collect_results(run_ids, devin_sub=None, cap=MAX_PARALLEL):
    """Fetch result artifacts and fill missing paths with one passive batch status."""
    ids, seen = [], set()
    for rid in run_ids:
        if rid not in seen:
            ids.append(rid)
            if rid:
                seen.add(rid)
    rows = _pool(lambda rid: _result_row(rid, devin_sub), ids, cap)
    unresolved = [r for r in rows if r["status"] and not r["result_dir"]]
    if unresolved:
        _, status = fleet._status_batch([r["run_id"] for r in unresolved], devin_sub)
        for row in unresolved:
            row["result_dir"] = status.get(row["run_id"], {}).get("result_dir")
    term = offload.TERMINAL_STATES
    return {"ok": bool(rows) and all(r["ok"] for r in rows),
            "allAccepted": bool(rows) and all(r["accepted"] for r in rows),
            "allTerminal": bool(rows) and all(r["state"] in term
                                              for r in rows),
            "runs": rows}

def _packet_summary(pkt):
    summary = {"runId": pkt.get("runId"), "status": pkt.get("status"),
               "files": len(pkt.get("changedFiles") or []), "bytes": sep.packet_bytes(pkt),
               "verification": pkt.get("verification")}
    if "atif" in pkt:
        summary["atif"] = pkt["atif"]
    return summary

def _emit_packet(pkt, out_dir):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / ("%s.packet.json" % (pkt.get("runId") or "run"))
    path.write_text(json.dumps(pkt, ensure_ascii=False, indent=1),
                    encoding="utf-8")
    return str(path)

def _rollup_row(w, run, build, repo_root, out_dir):
    row = {"worker": w["worker"], "run_id": w.get("run_id"),
           "status": run.get("status"), "state": run.get("state"),
           "accepted": run.get("accepted"),
           "acceptanceStatus": run.get("acceptanceStatus"),
           "summary": run.get("summary"),
           "changedFiles": run.get("changedFiles") or []}
    rd = run.get("result_dir")
    if not rd:
        return row
    try:
        rid = w.get("run_id", "")
        export = rebalancer._locate_via_devin_sub_ledger(rid) if progress.RUN_ID.fullmatch(rid) else None
        options = {"telemetry_dir": export.parent, "run_id": rid} if export else {}
        pkt = build(rd, repo_root, **options)
        row["packet"] = _packet_summary(pkt)
        if out_dir:
            row["packet"]["written"] = _emit_packet(pkt, out_dir)
    except Exception as exc:  # packet trouble never blocks the rollup
        row["packetError"] = type(exc).__name__
    return row

def evidence_rollup(workers, devin_sub=None, repo_root=".", out_dir=None,
                    collect=None, packet_builder=None, cap=MAX_PARALLEL):
    """Batch result and evidence-packet rollup; packet failures degrade."""
    workers = list(workers)
    ids = [w.get("run_id") for w in workers if w.get("run_id")]
    collect = collect or collect_results(ids, devin_sub, cap)
    by_id = {r["run_id"]: r for r in collect.get("runs") or []}
    build = packet_builder or sep.build_packet
    rows = _pool(lambda w: _rollup_row(w, by_id.get(w.get("run_id"), {})
                                       or {}, build, repo_root, out_dir),
                 workers, cap)
    pkts = [r["packet"] for r in rows if r.get("packet")]
    return {"ok": bool(collect.get("ok")),
            "allAccepted": bool(collect.get("allAccepted")),
            "allTerminal": bool(collect.get("allTerminal")),
            "workers": rows, "packets": len(pkts),
            "packetBytes": sum(p.get("bytes", 0) for p in pkts),
            "packetErrors": sum(1 for r in rows if r.get("packetError"))}

if __name__ == "__main__":
    print(json.dumps({"ok": True, "module": "devin_fleet_parallel_ext",
                      "maxParallel": MAX_PARALLEL}, indent=2))
