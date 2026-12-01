"""Wake one checkpointed Grok fleet through the existing managed dispatcher."""
from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

from central_exec_coordinator import CoordError, Store
from checkpoint_doctor import read_contract
from devin_fleet_progress import FINISHED, RUN_ID, SCHEMA, dependency_closure, exact_rows, run_id_args, save
from devin_fleet_supervisor_helper import (
    compute_dynamic_interval, normalize_task_dependencies, project_progress_manifest_digest,
)

ROOT = Path(__file__).resolve().parents[1]
CADENCE_SCHEMA = "grok-fleet-cadence/v1"
MAX_SLOTS = 10
MAX_STEP_OUTPUT = 1024 * 1024
ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
ROUTE_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")


def task_folder(root, task_id):
    if not ID.fullmatch(task_id):
        raise ValueError("cadence_task_id")
    folder = root / "data/agent-handoff/codex-autonomy" / task_id
    if folder != folder.resolve(strict=True) or not folder.is_dir():
        raise ValueError("cadence_task_path")
    return folder


def anchored(path):
    if path != path.resolve() or (path.exists() and not path.is_file()):
        raise ValueError("cadence_untrusted_path")
    return path


def object_file(path):
    data = json.loads(anchored(path).read_bytes())
    if not isinstance(data, dict):
        raise ValueError("cadence_invalid_document")
    return data


def checkpoint(folder):
    doc = read_contract(anchored(folder / "state.md"))
    if doc["taskId"] != folder.name:
        raise ValueError("cadence_checkpoint_task_mismatch")
    return doc


def bound_config(path, folder):
    state = object_file(path)
    if state.get("schema") != CADENCE_SCHEMA or state.get("taskId") != folder.name:
        raise ValueError("cadence_unbound_state")
    if type(state.get("creditLimit")) is not int or state["creditLimit"] != 0:
        raise ValueError("cadence_paid_budget_unsupported")
    ceiling = state.get("slots")
    admission = state.get("admissionSlots", ceiling)
    if type(ceiling) is not int or type(admission) is not int or not 1 <= admission <= ceiling <= MAX_SLOTS:
        raise ValueError("cadence_slots_invalid")
    return state


def check_plan(folder, args):
    from devin_fleet_orchestrate import MAX_WORKERS
    from devin_offload_cli import plan_conflicts, validate_task
    from vibe_chat_autorefresh import packaged_path

    plan = anchored(folder / "fleet.plan.json")
    if not plan.exists():
        if args.design or args.verify_task:
            raise ValueError("cadence_plan_required")
        return None
    raw = plan.read_bytes()
    doc = json.loads(raw)
    tasks = doc.get("tasks") if isinstance(doc, dict) else None
    if not isinstance(tasks, list) or not 1 <= len(tasks) <= MAX_WORKERS:
        raise ValueError("cadence_plan_tasks")
    specs, edges = [], {}
    for task in tasks:
        name = task.get("worker") if isinstance(task, dict) else None
        if not isinstance(name, str) or not ID.fullmatch(name) or name in edges:
            raise ValueError("cadence_plan_task_identity")
        if task.get("existing_run_id"):
            raise ValueError("cadence_plan_foreign_run")
        spec, issues = validate_task(task)
        if issues or spec["allow_protected"]:
            raise ValueError("cadence_plan_task_validation")
        for path in spec["allowed_paths"]:
            lower = path.lower()
            if (packaged_path(path) or lower.startswith(("data/agent-handoff/", ".grok/", ".agents/"))
                    or lower in {"scripts/grok_fleet_cadence.py", "scripts/grok_fleet_schedule.ps1",
                                 "scripts/grok_agy_console.ps1", "scripts/grok_scoped_exec.py"}):
                raise ValueError("cadence_protected_write_scope")
        after, repair = normalize_task_dependencies(task), task.get("on_failure", [])
        if any(not isinstance(group, list) or any(not isinstance(ref, str) for ref in group)
               for group in (after, repair)) or set(after) & set(repair):
            raise ValueError("cadence_plan_dependency")
        edges[name] = {ref: "PASS" for ref in after} | {ref: "FAIL" for ref in repair}
        specs.append(spec)
    if args.verify_task not in edges:
        raise ValueError("cadence_independent_verifier_required")
    ancestors = dependency_closure(edges)
    names = list(edges)
    for conflict in plan_conflicts(specs):
        if len(conflict["indexes"]) != 2:
            raise ValueError("cadence_protected_write_scope")
        a, b = (names[index] for index in conflict["indexes"])
        if a not in ancestors[b] and b not in ancestors[a]:
            raise ValueError("cadence_concurrent_write_scope")
    return hashlib.sha256(raw).hexdigest()


def configure(folder, path, args, now):
    doc = checkpoint(folder)
    if doc["taskStatus"] != "active":
        raise ValueError("cadence_checkpoint_inactive")
    plan_hash = check_plan(folder, args)
    armed = getattr(args, "armed", False)
    if armed and (not plan_hash or not args.design):
        raise ValueError("cadence_armed_plan_required")
    mode = "armed" if armed else "running"
    admission = MAX_SLOTS if args.slots is None else args.slots
    if path.exists():
        prior = bound_config(path, folder)
        settings = {"intervalMinutes": args.interval_minutes, "stepSeconds": args.step_seconds,
                    "planSha256": plan_hash, "instructionRef": doc["instructionRef"], "verifyTask": args.verify_task}
        if (prior["mode"] == mode and (armed or prior["until"] > now) and bool(prior["design"]) == args.design
                and (not armed or prior.get("activationWindowSeconds") == args.lifetime_minutes * 60)
                and prior.get("admissionSlots", prior["slots"]) == admission
                and all(prior.get(key) == value for key, value in settings.items())):
            return prior
        raise ValueError("cadence_existing_binding_mismatch")
    state = {"schema": CADENCE_SCHEMA, "taskId": folder.name, "mode": mode, "nextDueAt": now,
            "until": now + args.lifetime_minutes * 60, "intervalMinutes": args.interval_minutes,
            "stepSeconds": args.step_seconds, "creditLimit": args.credit_limit, "slots": MAX_SLOTS,
            "admissionSlots": admission,
            "planSha256": plan_hash, "instructionRef": doc["instructionRef"],
            "verifyTask": args.verify_task, "design": {"state": "READY"} if args.design else None,
            "subscriptionCallsAllowed": bool(plan_hash), "paidApiAllowed": False, "cycles": 0, "history": []}
    if armed:
        state["activationWindowSeconds"] = args.lifetime_minutes * 60
    return state


def activate(folder, state, expected, now, activation_ref=None):
    config = SimpleNamespace(verify_task=state["verifyTask"], design=bool(state["design"]))
    if (not expected or expected != state["planSha256"] or expected != check_plan(folder, config)):
        raise ValueError("cadence_plan_digest_mismatch")
    doc = checkpoint(folder)
    if doc["taskStatus"] != "active" or doc["instructionRef"] != state["instructionRef"]:
        raise ValueError("cadence_checkpoint_inactive")
    if activation_ref is not None and not re.fullmatch(r"[a-f0-9]{32}", activation_ref):
        raise ValueError("cadence_activation_ref_invalid")
    if state["mode"] == "running" and "activatedAt" in state:
        if activation_ref != state.get("activationRef"):
            raise ValueError("cadence_already_activated")
        return
    window = state.get("activationWindowSeconds")
    if state["mode"] != "armed" or type(window) is not int or not 60 <= window <= 604800:
        raise ValueError("cadence_activation_requires_armed")
    state.update(mode="running", activatedAt=now, nextDueAt=now, until=now + window)
    if activation_ref:
        state["activationRef"] = activation_ref


def run_fleet(arguments, seconds):
    ms = time.monotonic()
    argv = [sys.executable, "-B", str(ROOT / "scripts/devin_fleet_orchestrate.py"), *arguments]
    env = dict(os.environ, DEVIN_FLEET_STEP_SEC=str(seconds - 15), PYTHONIOENCODING="utf-8")
    # Detached dispatcher descendants can retain stdout after the direct child exits.
    with tempfile.TemporaryFile() as stdout:
        with subprocess.Popen(argv, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=stdout,
                              stderr=subprocess.DEVNULL, env=env) as child:
            try:
                child.wait(timeout=seconds)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)
                output = {"ok": False, "reason": "cadence_step_timeout"}
            else:
                stdout.seek(0)
                raw = stdout.read(MAX_STEP_OUTPUT + 1)
                try:
                    output = json.loads(raw) if raw and len(raw) <= MAX_STEP_OUTPUT else None
                except ValueError:
                    output = None
                if not isinstance(output, dict):
                    output = {"ok": False, "reason": "cadence_step_invalid_result"}
            receipt = {"pid": child.pid, "exit": child.returncode,
                       "elapsedMs": round((time.monotonic() - ms) * 1000)}
    return output, receipt


def design_receipt(route, rid, run_tool):
    closed = run_tool(route, ["status", rid], 15)
    if closed.get("route_id") != rid or closed.get("phase") != "END":
        return None
    link = (closed.get("codex") or {}).get("codex_run_dir")
    if not isinstance(link, str) or not link:
        return None
    run = Path(link)
    if run != run.resolve() or run.parent != (ROOT / "var/grokbot-codex-runs").resolve():
        return None
    try:
        meta = object_file(run / "meta.json")
        receipt = object_file(run / "summary.json")
    except (ValueError, OSError):
        return None
    if (receipt.get("schemaVersion") != "awx.codex-run-summary.v1"
            or Path(receipt.get("runDir") or "") != run or Path(meta.get("runDir") or "") != run):
        return None
    model = meta.get("modelCheck") or {}
    actual = model.get("actual") if model.get("state") == "OK" else None
    return {"nativeRunId": run.name, "modelSeen": actual, "childExit": receipt.get("childExit"),
            "elapsedMs": receipt.get("durationMs"), "accepted": receipt.get("resultAccepted") is True,
            "tokenUsage": numeric_fields(receipt, ("inputTokens", "outputTokens", "cachedInputTokens")) or None,
            "chargeObserved": False}


def codex_subscription_ready():
    from agy_codex_sol import resolve_codex_exe

    cli = resolve_codex_exe()
    if cli is None:
        return False
    result = subprocess.run([str(cli), "login", "status"], cwd=ROOT, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=10)
    return result.returncode == 0 and result.stdout.strip() == b"Logged in using ChatGPT"


def design_step(doc, state, persist):
    from grok_devin_fleet import DEVIN_SUB, _route_sol, _sol_handoff, run_tool

    design = state["design"]
    phase = design["state"]
    if phase == "PASS":
        return True
    if phase == "READY":
        if not codex_subscription_ready():
            design["state"] = "BILLING_ROUTE_HOLD"
            return False
        task = {"goal": "Assess the scope, dependencies and local verification of this pinned Grok fleet plan.",
                "context": f"Read the public task checkpoint under codex-autonomy/{state['taskId']} and "
                           f"fleet.plan.json with SHA-256 {state['planSha256']}. Goal: {doc['goal'][:400]}. "
                           f"Run python -B scripts/grok_fleet_cadence.py check-plan --task {state['taskId']}. "
                           "The SOL job ends at the pinned plan review. Report the exact command, observed exit "
                           "code, digest, and scope or dependency findings. Cite an inspected source location as "
                           "plain path:line with a numeric line, and write exit 0 only if the command returned 0. "
                           "When the plan passes, start with the exact line RESULT: PASS, then use the supervisor's "
                           "ACCEPTANCE_JSON format and put the command evidence before the two closing lines. "
                           "Place LOOP_CHECKS: 1/1 immediately before the last line LOOP_STATE: DONE - pinned plan verified. "
                           "Use CONTINUE or BLOCKED if the plan itself has unresolved findings. Keep downstream execution "
                           "out of the design review's acceptance count.",
                "access": "read-only", "allowed_paths": [], "acceptance": [
                    "Verify bounded write scope and DAG dependencies with the read-only plan checker and record its exit code."]}
        handoff = _sol_handoff(task)
        design.update(state="SUBMITTING", scopeId=handoff["scopeId"])
        persist()
        receipt = _route_sol(task, handoff, 30)
        rid = receipt.get("route_id")
        if isinstance(rid, str) and ROUTE_ID.fullmatch(rid) and receipt.get("ok") is True:
            design.update(state="ACTIVE", routeId=rid)
        else:
            design["state"] = "DELIVERY_HOLD"
        return False
    if phase != "ACTIVE":
        return False
    rid = design.get("routeId")
    if not isinstance(rid, str) or not ROUTE_ID.fullmatch(rid):
        raise ValueError("cadence_design_route_invalid")
    route = Path(DEVIN_SUB).parent.parent / "auto-route/auto_route.py"
    result = run_tool(route, ["status", rid, "--observe"], 20)
    if result.get("route_id") != rid or result.get("lane") != "codex":
        return False
    if result.get("phase") == "END":
        receipt = design_receipt(route, rid, run_tool)
        if receipt:
            design["receipt"] = receipt
        if result.get("decision") == "STOP_VERIFIED" and result.get("receipt_status") == "PASS":
            design["state"] = ("PASS" if receipt and receipt["modelSeen"] == "gpt-6.2-sol"
                               and receipt["childExit"] == 0 and receipt["accepted"] else "MODEL_EVIDENCE_HOLD")
        else:
            design["state"] = "REVIEW_HOLD"
        return design["state"] == "PASS"
    if result.get("phase") == "ADMISSION_PENDING" and result.get("state") == "CPU_PENDING":
        run_tool(route, ["status", rid], 20)
        return False
    if result.get("phase") == "DELIVERY_PENDING" and result.get("state") == "CPU_DISPATCHING":
        return False
    if result.get("decision") == "HOLD_NO_REDISPATCH":
        design["state"] = "REVIEW_HOLD"
        return False
    if result.get("phase") == "CODEX":
        run_tool(route, ["status", rid], 20)
        return False
    return False


def numeric_fields(doc, keys):
    return {key: value for key in keys if type(value := doc.get(key)) in (int, float)
            and 0 <= value < 10 ** 18}


def billing_observation(raw):
    charge = numeric_fields(raw, ("chargedAmount",)) if raw.get("chargeObserved") is True else {}
    status = raw.get("billingStatus")
    tier = raw.get("costTier")
    return {"status": status if isinstance(status, str) and re.fullmatch(r"[A-Z0-9_]{1,60}", status) else "UNKNOWN",
            "tier": tier if tier in ("Free", "Paid") else "Unknown",
            "paidFallbackBlocked": raw.get("paidFallbackBlocked") is True,
            "chargeObserved": bool(charge), "chargedAmount": charge.get("chargedAmount")}


def elapsed_seconds(row):
    try:
        start, end = (datetime.fromisoformat(str(row[key]).replace(" KST", "+09:00"))
                      for key in ("startedAt", "endedAt"))
        elapsed = (end - start).total_seconds()
        return round(elapsed, 3) if elapsed >= 0 else None
    except (KeyError, TypeError, ValueError):
        return None


def evidence(manifest):
    from grok_devin_fleet import DEVIN_SUB, run_tool

    view = project_progress_manifest_digest(manifest)
    if not view.get("ok"):
        return {}
    work = object_file(manifest)
    ids = {job["run_id"] for job in view["jobs"] if job.get("run_id")}
    if ids:
        native = run_tool(DEVIN_SUB, ["status", *run_id_args(sorted(ids))], 10)
        rows = exact_rows(native.get("runs"), ids)
    else:
        rows = {}
    jobs = []
    for job in view["jobs"]:
        rid = job.get("run_id")
        row = rows.get(rid, {})
        usage = row.get("usage") if isinstance(row.get("usage"), dict) else {}
        billing = row.get("billing") if isinstance(row.get("billing"), dict) else {}
        jobs.append({**job, "started": row.get("started"), "returned": row.get("returned"),
                     "terminal": row.get("terminal"), "awaitingLatePublication": row.get("awaitingLatePublication"),
                     "fallbackExited": row.get("reason") == "fallback_exited",
                     "accepted": row.get("accepted"), "modelSeen": row.get("modelSeen"),
                     "startedAt": row.get("startedAt"), "endedAt": row.get("endedAt"),
                     "requestedModel": row.get("requestedModel"),
                     "elapsedSeconds": elapsed_seconds(row),
                     "replacementAttempts": int(bool(work["jobs"][job["id"]].get("priorAttempt"))),
                     "tokenUsage": numeric_fields(usage, ("promptTokens", "completionTokens", "cachedTokens", "totalTokens")) or None,
                     "billing": billing_observation(billing)})
    return {key: view[key] for key in ("status", "counts", "solReview", "finalization")} | {"jobs": jobs}


def native_admission_hold():
    from grok_devin_fleet import DEVIN_SUB, run_tool

    view = run_tool(DEVIN_SUB, ["pool-status"], 12)
    if view.get("ok") is not True or view.get("schema") != "managed-agent-pool.v1":
        return "WAIT_PROVIDER_STATE"
    paused = (view.get("devin") or {}).get("accountPaused")
    reasons = view.get("pendingReasons") or {}
    if paused is True or any(reasons.get(reason, 0) > 0 for reason in ("account_cooldown_wait", "free_recovery_wait")):
        return "WAIT_PROVIDER_RECOVERY"
    return None if paused is False else "WAIT_PROVIDER_STATE"


def recover_design_review(folder, state):
    from grok_devin_fleet import DEVIN_SUB, run_tool

    design = state.get("design") or {}
    rid = design.get("routeId")
    if (design.get("state") != "REVIEW_HOLD" or design.get("priorReview")
            or not isinstance(rid, str) or not ROUTE_ID.fullmatch(rid)
            or anchored(folder / "fleet.fleet-progress.json").exists()):
        raise ValueError("cadence_resume_requires_paused_unexpired")
    route = Path(DEVIN_SUB).parent.parent / "auto-route/auto_route.py"
    observed = run_tool(route, ["status", rid, "--observe"], 15)
    required = {"route_id": rid, "lane": "codex", "phase": "END", "state": "CODEX_PARTIAL",
                "decision": "CONTINUE_SAME_CHAT", "receipt_status": "PASS"}
    if any(observed.get(key) != value for key, value in required.items()):
        raise ValueError("cadence_design_recovery_unconfirmed")
    native = design_receipt(route, rid, run_tool)
    if (not native or native != design.get("receipt") or native["modelSeen"] != "gpt-6.2-sol"
            or native["childExit"] != 0 or native["accepted"] is not True):
        raise ValueError("cadence_design_recovery_unconfirmed")
    config = SimpleNamespace(verify_task=state["verifyTask"], design=True)
    if check_plan(folder, config) != state["planSha256"]:
        raise ValueError("cadence_plan_digest_mismatch")
    state["design"] = {"state": "READY", "priorReview": {"routeId": rid, "receipt": native}}


def advance_due(folder, state, persist):
    from grok_scoped_exec import run_action

    doc = checkpoint(folder)
    if doc["taskStatus"] != "active" or doc["instructionRef"] != state["instructionRef"]:
        return {"status": "CHECKPOINT_HOLD"}
    if state["planSha256"] is None:
        receipt = run_action("git-status", None)
        return {"status": ("LOCAL_ONLY" if receipt.get("ownerOutputVerified") is True
                           and type(receipt.get("childExit")) is int and receipt["childExit"] == 0 else "LOCAL_HOLD"),
                "modelCalls": 0, "git": receipt}
    plan, manifest = (anchored(folder / name) for name in ("fleet.plan.json", "fleet.fleet-progress.json"))
    if hashlib.sha256(plan.read_bytes()).hexdigest() != state["planSha256"]:
        return {"status": "PLAN_HOLD"}
    if state["design"] is not None and not design_step(doc, state, persist):
        return {"status": "DESIGN_" + state["design"]["state"]}
    if "activationWindowSeconds" in state and not manifest.is_file() and (hold := native_admission_hold()):
        return {"status": hold}
    if not codex_subscription_ready():
        return {"status": "BILLING_ROUTE_HOLD"}
    if state["until"] - time.time() < state["stepSeconds"] + 30:
        return {"status": "INSUFFICIENT_TIME_BUDGET"}
    args = ["--manifest", str(manifest)]
    supervisor = Store(manifest.with_name(manifest.name + ".supervisor"))
    if supervisor.dir != supervisor.dir.resolve():
        raise ValueError("cadence_supervisor_path")
    anchored(supervisor.lock_path)
    with supervisor.mutex(blocking=False):
        if manifest.is_file():
            current = object_file(manifest)
            if (current.get("schema") != SCHEMA or current.get("planSha256") != state["planSha256"]
                    or current.get("instructionRef") != state["instructionRef"]):
                return {"status": "MANIFEST_HOLD"}
            if (current.get("finalization") or {}).get("ok") is True:
                return {"status": "FINALIZED", "managed": evidence(manifest)}
        admission = state.get("admissionSlots", state["slots"])
        slot_args = ["--slots", str(state["slots"])]
        if admission != state["slots"]:
            slot_args.extend(["--admission-slots", str(admission)])
        report, process = run_fleet(["advance", "--plan", str(plan), *args, *slot_args,
                                    "--instruction-ref", state["instructionRef"], "--sol-review", state["verifyTask"],
                                    "--sol-on-rate-limit"], state["stepSeconds"])
        if process["exit"] == 0 and report.get("status") == "READY_FOR_REVIEW":
            final, result = run_fleet(["finalize", *args], 20)
            if result["exit"] == 0 and final.get("ok") is True:
                report["status"] = "FINALIZED"
            process["finalize"] = result
        result = {"status": report.get("status", "STEP_HOLD"), "process": process,
                  "managed": evidence(manifest) if manifest.is_file() else {}}
        if report.get("reason") in ("cadence_step_timeout", "cadence_step_invalid_result"):
            result["reason"] = report["reason"]
        return result


def record_interruption(state, now):
    last = state.get("last") or {}
    if last.get("status") == "TICK_STARTED":
        recent = {**last, "cycle": state["cycles"], "status": "TICK_INTERRUPTED", "observedAt": now}
        state["history"] = (state.get("history", []) + [recent])[-24:]


def receipt_directories(folder, state):
    from grok_devin_fleet import DEVIN_SUB

    manifest = folder / "fleet.fleet-progress.json"
    if not state["planSha256"] or not manifest.is_file():
        return {}
    doc = object_file(manifest)
    if (doc.get("schema") != SCHEMA or doc.get("planSha256") != state["planSha256"]
            or doc.get("instructionRef") != state["instructionRef"]):
        return {}
    runs = Path(DEVIN_SUB).resolve().parent / "runs"
    ids = set()
    for job in doc["jobs"].values():
        if job["stage"] not in FINISHED:
            ids.add(job.get("run_id"))
            ids.add((job.get("nativeRateLimitReview") or {}).get("reviewRunId"))
    ids.add((doc.get("solReview") or {}).get("run_id"))
    return {rid: runs / rid for rid in ids if isinstance(rid, str) and RUN_ID.fullmatch(rid)
            and (runs / rid).resolve() == runs / rid and (runs / rid).is_dir()}


def completion_signals(directories):
    from grok_devin_fleet import TERMINAL_STATES

    signals = {}
    for rid, directory in directories.items():
        records = []
        for name in ("sub-run.json", "sub-run.json.replica"):
            try:
                record = object_file(directory / name)
            except (OSError, ValueError):
                continue
            if record.get("id") == rid and type(record.get("storageRevision", 0)) is int:
                records.append(record)
        record = max(records, key=lambda row: row.get("storageRevision", 0), default={})
        verifies = [(v.get("k"), v.get("state"), v.get("exit")) for v in (record.get("verifies") or [])
                    if isinstance(v, dict) and v.get("state") in {"DONE", "FINISHED", "FAILED"}]
        if record.get("state") in TERMINAL_STATES or verifies:
            signal = [record.get(key) for key in ("state", "verdict", "reason", "terminalReviewId")]
            signals[rid] = hashlib.sha256(json.dumps([signal, verifies]).encode()).hexdigest()
    return signals


def wait_for_change(directories, seconds, already_changed):
    """Arm native notifications before rechecking the checkpoint and exact receipts."""
    try:
        import pywintypes
        import win32con
        import win32event
        import win32file
    except ImportError:
        if not already_changed():
            time.sleep(seconds)
        return
    handles = []
    try:
        for path in directories:
            try:
                handles.append(win32file.FindFirstChangeNotification(
                    str(path), False, win32con.FILE_NOTIFY_CHANGE_FILE_NAME | win32con.FILE_NOTIFY_CHANGE_LAST_WRITE))
            except pywintypes.error:
                continue
        if not already_changed():
            if handles:
                win32event.WaitForMultipleObjects(handles, False, max(1, int(seconds * 1000)))
            else:
                time.sleep(seconds)
    finally:
        for handle in handles:
            win32file.FindCloseChangeNotification(handle)


def watch(folder, args):
    tick = SimpleNamespace(**(vars(args) | {"action": "tick", "watching": True}))
    store = Store(folder / "cadence" / "watch")
    if store.dir != store.dir.resolve():
        raise ValueError("cadence_watch_lock_path")
    anchored(store.lock_path)
    with store.mutex(blocking=False):
        while True:
            try:
                result = control(folder, tick)
            except CoordError as exc:
                if str(exc) != "state-lock-busy":
                    raise
                time.sleep(1)
                continue
            state = bound_config(folder / "cadence/state.json", folder)
            if state["mode"] != "running" or state["planSha256"] is None:
                return result
            directories = receipt_directories(folder, state)
            seconds = min(120, state["nextDueAt"] - time.time(), state["until"] - time.time())
            if seconds > 0:
                wait_for_change([folder / "cadence", *directories.values()], seconds, lambda: (
                    state != bound_config(folder / "cadence/state.json", folder)
                    or new_completion(state, completion_signals(directories))))


def new_completion(state, signals):
    seen = state.get("completionSignals", {})
    return any(seen.get(rid) != signal for rid, signal in signals.items())


def update_adaptive_due(state, outcome, now):
    view = outcome.get("managed") or {}
    ceiling = state["intervalMinutes"] * 60
    delay, signature, idle, reason = compute_dynamic_interval(
        view.get("counts") or {}, {job["id"]: job for job in view.get("jobs", [])},
        outcome["status"], state.get("progressSignature"), state.get("idleStreak", 0),
        min_sec=min(30, ceiling), max_sec=ceiling,
    )
    state.update(nextDueAt=now + delay, progressSignature=signature, idleStreak=idle, waitReason=reason)


def exhausted_fallbacks(outcome):
    if outcome["status"] != "HOLD":
        return False
    jobs = [job for job in (outcome.get("managed") or {}).get("jobs", []) if job.get("run_id")]
    unaccepted = [job for job in jobs if job["stage"] not in FINISHED]
    return (bool(unaccepted)
            and all(job.get("terminal") is True and job.get("awaitingLatePublication") is False for job in jobs)
            and all(job["stage"] == "NO_RESULT" and job.get("fallbackExited") and job.get("returned") is False
                    for job in unaccepted))


def run_tick(folder, path, state, now, watching):
    if state["mode"] != "running":
        return {"status": state["mode"].upper(), "mode": state["mode"], "workInvocations": 0}
    if now >= state["until"]:
        record_interruption(state, now)
        state.update(mode="expired", last={"status": "EXPIRED"})
    else:
        signals = completion_signals(receipt_directories(folder, state)) if watching else {}
        early = now < state["nextDueAt"]
        if early and not new_completion(state, signals):
            return {"status": "NOT_DUE", "workInvocations": 0, "nextDueAt": state["nextDueAt"]}
        record_interruption(state, now)
        if state["until"] - now < state["stepSeconds"] + 35 and state["planSha256"] is not None:
            state.update(mode="expired", last={"status": "INSUFFICIENT_TIME_BUDGET"})
        else:
            run_cycle(folder, path, state, now, watching, signals, early)
    save(path, state)
    return state


def run_cycle(folder, path, state, now, watching, signals, early):
    interval = state["intervalMinutes"] * 60
    due = state["nextDueAt"]
    next_due = due if early else due + (int((now - due) // interval) + 1) * interval
    wake_reason = "worker_completion" if early else "timer"
    if watching:
        state["completionSignals"] = state.get("completionSignals", {}) | signals
    state.update(cycles=state["cycles"] + 1, nextDueAt=next_due,
                 last={"status": "TICK_STARTED", "pid": os.getpid(), "startedAt": now,
                       "wakeReason": wake_reason})
    save(path, state)
    outcome = advance_due(folder, state, lambda: save(path, state))
    if exhausted_fallbacks(outcome):
        outcome = {**outcome, "status": "RESULTS_HOLD", "reason": "fallback_results_unaccepted"}
    ended = time.time()
    state["last"] = {**outcome, "pid": os.getpid(), "endedAt": ended, "wakeReason": wake_reason}
    recent = {"cycle": state["cycles"], "pid": os.getpid(), "status": outcome["status"],
              "endedAt": ended, "wakeReason": wake_reason}
    for name in ("process", "modelCalls", "reason"):
        if name in outcome:
            recent[name] = outcome[name]
    state["history"] = (state.get("history", []) + [recent])[-24:]
    if outcome["status"] == "FINALIZED":
        state["mode"] = "completed"
    elif outcome["status"] == "INSUFFICIENT_TIME_BUDGET":
        state["mode"] = "expired"
    elif outcome["status"] in {"PLAN_HOLD", "CHECKPOINT_HOLD", "MANIFEST_HOLD", "RESULTS_HOLD",
                              "DESIGN_DELIVERY_HOLD", "DESIGN_REVIEW_HOLD", "DESIGN_SUBMITTING",
                              "DESIGN_MODEL_EVIDENCE_HOLD", "BILLING_ROUTE_HOLD",
                              "DESIGN_BILLING_ROUTE_HOLD"}:
        state["mode"] = "held"
    elif watching and state["planSha256"] is not None:
        update_adaptive_due(state, outcome, ended)


def control(folder, args):
    if args.action == "status":
        path = anchored(folder / "cadence/state.json")
        return bound_config(path, folder) if path.exists() else {"mode": "not-configured", "taskId": folder.name}
    if args.action == "check-plan":
        state = bound_config(folder / "cadence/state.json", folder)
        config = SimpleNamespace(verify_task=state["verifyTask"], design=bool(state["design"]))
        plan_hash = check_plan(folder, config)
        if not plan_hash or state["planSha256"] != plan_hash:
            raise ValueError("cadence_plan_digest_mismatch")
        return {"ok": True, "status": "PASS", "checksPassed": 1, "checksTotal": 1, "planSha256": plan_hash}
    store = Store(folder / "cadence")
    if store.dir != store.dir.resolve():
        raise ValueError("cadence_lock_path")
    anchored(store.lock_path)
    with store.mutex(blocking=args.action != "tick"):
        now = time.time()
        path = anchored(store.state_path)
        state = configure(folder, path, args, now) if args.action == "configure" else bound_config(path, folder)
        if args.action == "activate":
            activate(folder, state, args.expected_plan_sha256, now, getattr(args, "activation_ref", None))
        elif args.action == "pause":
            if state["mode"] not in {"running", "paused"}:
                raise ValueError("cadence_pause_requires_running")
            state["mode"] = "paused"
        elif args.action == "stop":
            if state["mode"] not in {"completed", "expired"}:
                state["mode"] = "stopped"
        elif args.action == "resume":
            if now >= state["until"] or state["mode"] not in {"paused", "held"}:
                raise ValueError("cadence_resume_requires_paused_unexpired")
            if state["mode"] == "held":
                recover_design_review(folder, state)
            state.update(mode="running", nextDueAt=now)
        elif args.action == "interval":
            if state["mode"] not in {"running", "paused"}:
                raise ValueError("cadence_interval_requires_active")
            state.update(intervalMinutes=args.interval_minutes, nextDueAt=now + args.interval_minutes * 60)
        elif args.action == "slots":
            if args.slots is None:
                raise ValueError("cadence_slots_required")
            if state["mode"] not in {"running", "paused"} or now >= state["until"]:
                raise ValueError("cadence_slots_requires_active_unexpired")
            if not 1 <= args.slots <= state["slots"]:
                raise ValueError("cadence_slots_exceed_bound")
            state["admissionSlots"] = args.slots
        elif args.action == "budget":
            if state["mode"] not in {"running", "paused"} or now >= state["until"]:
                raise ValueError("cadence_budget_requires_active_unexpired")
            state["until"] = now + args.lifetime_minutes * 60
        elif args.action == "tick":
            return run_tick(folder, path, state, now, getattr(args, "watching", False))
        save(path, state)
        return state


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("configure", "activate", "status", "check-plan", "tick", "watch", "pause", "resume",
                                           "stop", "interval", "slots", "budget"))
    parser.add_argument("--task", required=True)
    parser.add_argument("--interval-minutes", type=int, choices=range(1, 121), metavar="1..120", default=10)
    parser.add_argument("--lifetime-minutes", type=int, choices=range(1, 10081), metavar="1..10080", default=60)
    parser.add_argument("--step-seconds", type=int, choices=range(60, 181), metavar="60..180", default=90)
    parser.add_argument("--slots", type=int, choices=range(1, MAX_SLOTS + 1), metavar="1..10")
    parser.add_argument("--credit-limit", type=int, choices=(0,), default=0)
    parser.add_argument("--verify-task")
    parser.add_argument("--design", action="store_true")
    parser.add_argument("--armed", action="store_true")
    parser.add_argument("--expected-plan-sha256")
    parser.add_argument("--activation-ref")
    args = parser.parse_args(argv)
    if args.action in {"tick", "watch"}:
        for name in ("OPENAI_API_KEY", "AZURE_OPENAI_API_KEY", "AI_GATEWAY_API_KEY", "XAI_API_KEY", "GROQ_API_KEY"):
            os.environ.pop(name, None)
    try:
        folder = task_folder(ROOT, args.task)
        out = watch(folder, args) if args.action == "watch" else control(folder, args)
        code = 0
    except CoordError as exc:
        out = {"status": "OWNER_BUSY"} if str(exc) == "state-lock-busy" else {"status": "HOLD", "reason": "coordination_failed"}
        code = 0 if out["status"] == "OWNER_BUSY" else 2
    except (ValueError, OSError, subprocess.SubprocessError, KeyError, TypeError) as exc:
        reason = str(exc) if type(exc) is ValueError and str(exc).startswith("cadence_") else type(exc).__name__
        out, code = {"status": "HOLD", "reason": reason}, 2
    print(json.dumps(out, ensure_ascii=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
