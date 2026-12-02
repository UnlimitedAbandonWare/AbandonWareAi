#!/usr/bin/env python3
"""grok_devin_fleet.py - Grok CLI front-end for single and 20-worker Devin fleets.

Thin orchestrator; it never re-implements dispatcher queues or locks. Real work
goes through the existing bridges:
  scripts/devin_offload_cli.py      delegate + batch-status + collect-results
  grokbot-tools/devin-sub/devin_sub.py  status list, wait, verify (SOL 6.2 lane)
  scripts/agy_devin.py + agy_fanout.py  WMI outside-job spawn for launches made
                                        from the headless grok-telegram work dir

Subcommands: orchestrate | launch | fleet20 | status | pulse | wait | collect | verify | self-test
Every subcommand prints one JSON object on stdout. Exit 0 = ok, 1 = refused or
failed, 2 = usage. Stdlib only, UTF-8 safe on Windows PowerShell 5.1 (`python -B`).

Guards (checked before any mutating call):
  * DEVIN_SUB_DEPTH>=1 or DEVIN_SUB_DISABLE=1 -> launches refused (recursion).
  * cwd inside C:/Users/nninn/grokbot-tools/grok-telegram/work refuses launch /
    fleet20 unless --allow-telegram-work is passed; allowed launches are routed
    through the WMI outside-job spawn so they survive the bridge job object.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
DEVIN_SUB = os.environ.get("DEVIN_SUB_PY") or r"C:\Users\nninn\grokbot-tools\devin-sub\devin_sub.py"
OFFLOAD_PY = os.environ.get("GROK_DEVIN_OFFLOAD_PY") or os.path.join(HERE, "devin_offload_cli.py")
AGY_DEVIN_PY = os.path.join(HERE, "agy_devin.py")
AGY_FANOUT_PY = os.path.join(HERE, "agy_fanout.py")
TELEGRAM_WORK = r"C:\Users\nninn\grokbot-tools\grok-telegram\work"
FLEET_MAX = 20
TERMINAL_STATES = ("DONE", "NEEDS_CONFIRM", "FAILED", "BLOCKED", "STOPPED")

try:
    import devin_offload_cli as offload
    import devin_orch_router as router
except ImportError:
    try:
        from scripts import devin_offload_cli as offload
        from scripts import devin_orch_router as router
    except ImportError:
        offload = None


def _last_json(text):
    """Parse the last JSON object in a tool's stdout (same contract as offload)."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        pass
    start = text.rfind("\n{")
    start = 0 if start < 0 else start + 1
    try:
        obj, _ = json.JSONDecoder().raw_decode(text[start:])
        return obj
    except ValueError:
        return None


def run_tool(script, argv, timeout=180):
    """Invoke `python -B <script> <argv>`; return its stdout JSON object."""
    cmd = [sys.executable, "-B", script] + list(argv)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "reason": "invoke_failed:%s" % type(exc).__name__}
    obj = _last_json(proc.stdout)
    if obj is None:
        return {"ok": False, "reason": "tool_no_json", "exit": proc.returncode,
                "stderr": (proc.stderr or "")[-400:]}
    obj["toolExit"] = proc.returncode
    return obj


def run_offload(argv, timeout=180):
    return run_tool(OFFLOAD_PY, argv, timeout)


def run_devin_sub(argv, timeout=180):
    return run_tool(DEVIN_SUB, argv, timeout)


def _agy_module():
    """Lazy-import agy_devin only when the outside-job path is actually needed."""
    try:
        import agy_devin as mod
        return mod
    except Exception:
        try:
            from scripts import agy_devin as mod
            return mod
        except Exception:
            return None


def run_offload_outside_job(argv, timeout=300):
    """Delegate through agy_devin's WMI spawn so the call outlives the caller's
    job object (grok-telegram bridge reaps plain children on command exit)."""
    return _run_tool_outside_job(OFFLOAD_PY, argv, timeout)


def _run_tool_outside_job(script, argv, timeout):
    agy = _agy_module()
    runner = getattr(agy, "_run_outside_job", None) if agy else None
    if runner is None:
        return {"ok": False, "reason": "outside_job_unavailable: agy_devin import failed"}
    try:
        rc, out = runner([sys.executable, "-B", str(script)] + list(argv), timeout)
    except Exception as exc:
        return {"ok": False, "reason": "outside_job_failed:%s" % type(exc).__name__}
    obj = _last_json(out)
    if obj is None:
        return {"ok": False, "reason": "outside_job_no_json", "exit": rc,
                "tail": (out or "")[-400:]}
    obj["toolExit"] = rc
    obj["outsideJob"] = True
    return obj


def _in_telegram_work(cwd=None):
    norm = os.path.normcase(os.path.abspath(cwd or os.getcwd()))
    base = os.path.normcase(TELEGRAM_WORK)
    return norm == base or norm.startswith(base + os.sep)


def launch_guard(cwd=None, env=None, allow_telegram=False):
    """'' when a mutating launch may proceed, else a refusal reason string."""
    env = os.environ if env is None else env
    try:
        depth = int(env.get("DEVIN_SUB_DEPTH") or 0)
    except (TypeError, ValueError):
        depth = 1
    if depth >= 1 or env.get("DEVIN_SUB_DISABLE") == "1":
        return "recursion_guard: DEVIN_SUB_DEPTH/DEVIN_SUB_DISABLE set"
    if _in_telegram_work(cwd) and not allow_telegram:
        return "telegram_work_dir: pass --allow-telegram-work to launch from grok-telegram/work"
    return ""


def _load_tasks(args):
    """(tasks, error): same inputs as devin_offload_cli (--plan/--task/--goal)."""
    if offload is not None:
        return offload.load_tasks(args)
    if getattr(args, "task", None):
        try:
            return [json.loads(x) for x in args.task], None
        except ValueError as exc:
            return None, "invalid --task JSON: %s" % exc
    if getattr(args, "goal", None):
        return [{"title": getattr(args, "title", "") or "", "goal": args.goal,
                 "context": getattr(args, "context", "") or "",
                 "access": getattr(args, "access", "edit") or "edit",
                 "allowed_paths": getattr(args, "allow", None) or [],
                 "acceptance": getattr(args, "accept", None) or []}], None
    if getattr(args, "plan", None):
        try:
            with open(args.plan, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
        except (OSError, ValueError) as exc:
            return None, "plan_unreadable: %s" % exc
        tasks = data.get("tasks") if isinstance(data, dict) else data
        if not isinstance(tasks, list) or not tasks:
            return None, "plan has no tasks"
        return tasks, None
    return None, "no task input: pass --plan, --task, or --goal/--accept/--allow"


def _validate(tasks):
    """(norms, issues, conflicts) via devin_offload_cli's spec guards."""
    if offload is None:
        return [], ["devin_offload_cli_missing"], []
    return offload.validate_plan_tasks(tasks, max_tasks=FLEET_MAX)


def _delegate_argv(norms, dry_run=False, force=False):
    """One offload `delegate` call carrying every normalized task as --task."""
    argv = ["delegate"]
    for n in norms:
        argv += ["--task", json.dumps(n, ensure_ascii=False)]
    if dry_run:
        argv.append("--dry-run")
    if force:
        argv.append("--force")
    return argv


def _delegate_via_plan(norms, runner, args, in_telegram):
    """Avoid Windows 32KB CreateProcess limit on 20-worker fleets by using --plan."""
    import tempfile
    fd, tmp_path = tempfile.mkstemp(prefix="grok-fleet-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"tasks": norms}, f, ensure_ascii=False)
        argv = ["delegate", "--plan", tmp_path]
        if args.dry_run:
            argv.append("--dry-run")
        if getattr(args, "force", False):
            argv.append("--force")
        return runner(argv, timeout=(max(300, args.timeout) if in_telegram else args.timeout))
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass


def _launch(args, cap):
    """Shared implementation for `launch` (cap 1) and `fleet20` (cap FLEET_MAX)."""
    reason = launch_guard(allow_telegram=getattr(args, "allow_telegram_work", False))
    if reason:
        return 1, {"ok": False, "reason": reason}
    tasks, err = _load_tasks(args)
    if err:
        return 1, {"ok": False, "reason": err}
    if len(tasks) > cap:
        return 1, {"ok": False, "reason": "fleet_too_large: %d tasks > cap %d"
                   % (len(tasks), cap)}
    norms, issues, conflicts = _validate(tasks)
    if issues or conflicts:
        return 1, {"ok": False, "reason": "plan_check_failed",
                   "issues": issues, "conflicts": conflicts}
    return _launch_devin(args, norms, cap)


def _launch_devin(args, norms, cap):
    in_telegram = _in_telegram_work()
    runner = run_offload_outside_job if in_telegram else run_offload
    batch_size = offload.MAX_PLAN_TASKS
    delegated = []
    for offset in range(0, len(norms), batch_size):
        batch = norms[offset:offset + batch_size]
        argv = _delegate_argv(batch, dry_run=args.dry_run,
                              force=getattr(args, "force", False))
        if sum(len(a) + 3 for a in argv) > 12000:
            res = _delegate_via_plan(batch, runner, args, in_telegram)
        else:
            res = runner(argv, timeout=(max(300, args.timeout) if in_telegram else args.timeout))
        delegated.extend(res.get("delegated") or [])
        if not res.get("ok"):
            break
    res["delegated"] = delegated
    res.update({"requested": len(norms), "fleetCap": cap,
                "runIds": [d.get("run_id") for d in delegated if d.get("run_id")],
                "outsideJob": in_telegram,
                "next": "status | wait | collect | verify"})
    return (0 if res.get("ok") else 1), res


def _hierarchy_plan(tasks, norms):
    decisions = []
    for index, (source, task) in enumerate(zip(tasks, norms), start=1):
        lane = str(source.get("lane", "auto")).lower()
        if lane not in {"auto", "local", "devin", "sol"}:
            raise ValueError(f"invalid lane for task {index}")
        priority = router.parse_priority(task.get("priority"), 2)
        difficulty = router.infer_difficulty(task)
        escalation = router.assess_sol_escalation(task, difficulty)
        if lane == "auto":
            if (priority == 0 and difficulty == "high" or escalation["escalate"]):
                lane = "sol"
            elif task["access"] == "read-only" and difficulty == "low" and priority >= 2:
                lane = "local"
            else:
                lane = "devin"
        if lane == "devin":
            task["priority"] = priority
            task["difficulty"] = difficulty
            raw_model = str(task.get("model") or "").strip()
            valid_explicit = tuple(getattr(router, "VALID_MODELS", ()))
            task["model"] = (
                raw_model
                if raw_model and raw_model != "auto" and raw_model in valid_explicit
                else getattr(router, "PRIMARY_MODEL", "swe-2-1-max")
            )
        role = None
        if lane == "sol":
            role = source.get("role", "verification")
            if role not in ("design", "verification"):
                raise ValueError(f"invalid SOL role for task {index}")
        decisions.append({"index": index, "lane": lane, "priority": priority,
                          "role": role,
                          "difficulty": difficulty, "model": (
                              "gpt-6.2-sol" if lane == "sol" else task.get("model") if lane == "devin" else None)})
    return sorted(decisions, key=lambda row: (row["priority"], row["index"]))


def _sol_handoff(task):
    assignment = "\n".join([task["goal"], *(f"Acceptance: {check}" for check in task["acceptance"])])
    if (len(assignment) > 1000 or len(task["context"]) > 2000 or len(task["allowed_paths"]) > 12
            or len(task["acceptance"]) > 6):
        raise ValueError("SOL task exceeds scoped handoff size")
    digest = hashlib.sha256(json.dumps(task, sort_keys=True).encode()).hexdigest()[:24]
    return {"schemaVersion": 1, "scopeId": f"grok-{digest}", "laneId": "sol",
            "role": "SOL 6.2 design and verification", "assignment": assignment,
            "summary": task["context"], "files": task["allowed_paths"]}


def _route_sol(task, handoff, timeout):
    route_script = Path(DEVIN_SUB).parent.parent / "auto-route" / "auto_route.py"
    spool = Path(REPO) / "var"
    with tempfile.TemporaryDirectory(prefix="grok-sol-", dir=spool) as scratch:
        packet = Path(scratch) / "handoff.json"
        request = Path(scratch) / "request.txt"
        packet.write_text(json.dumps(handoff, ensure_ascii=False), encoding="utf-8")
        request.write_text(handoff["scopeId"], encoding="utf-8")
        argv = ["route", "--lane", "codex", "--access", task["access"], "--scope-only",
                "--text-file", str(request), "--handoff-file", str(packet)]
        for path in task["allowed_paths"]:
            argv.extend(["--allow", path])
        runner = _run_tool_outside_job if _in_telegram_work() else run_tool
        receipt = runner(str(route_script), argv, timeout)
    return {key: receipt[key] for key in (
        "ok", "route_id", "state", "queued", "dispatched", "deduped", "reason",
        "admission", "admissionWhy", "toolExit") if key in receipt}


def cmd_orchestrate(args):
    """Consume one Grok plan. Local tasks stay with Grok; remote lanes reuse existing dispatchers."""
    guard = launch_guard(allow_telegram=args.allow_telegram_work)
    if guard and not args.dry_run:
        return 1, {"ok": False, "reason": guard}
    if not re.fullmatch(r"[a-f0-9]{24}", args.session_key or ""):
        return 1, {"ok": False, "reason": "grok_session_key_required"}
    tasks, error = _load_tasks(args)
    if error:
        return 1, {"ok": False, "reason": error}
    norms, issues, conflicts = _validate(tasks)
    if issues or conflicts:
        return 1, {"ok": False, "reason": "plan_check_failed", "issues": issues, "conflicts": conflicts}
    try:
        decisions = _hierarchy_plan(tasks, norms)
        devin = [norms[row["index"] - 1] for row in decisions if row["lane"] == "devin"]
        for task in devin:
            task["orchestration_session"] = args.session_key
        sol = []
        for row in decisions:
            if row["lane"] == "local":
                row["state"] = "LOCAL_ACTION"
            elif row["lane"] == "sol":
                if devin and row["role"] == "verification":
                    row["state"] = "WAIT_DEVIN_RESULTS"
                else:
                    sol.append(row)
        handoffs = [_sol_handoff(norms[row["index"] - 1]) for row in sol[:2]]
    except ValueError as exc:
        return 1, {"ok": False, "reason": str(exc)}
    for row in sol[2:]:
        row["state"] = "WAIT_SOL"
    out = {"ok": True, "routes": decisions, "runIds": [], "fleetCap": FLEET_MAX,
           "solCap": 2, "dryRun": args.dry_run, "paidFallback": False}
    if args.dry_run:
        return 0, out
    for row, handoff in zip(sol, handoffs):
        receipt = _route_sol(norms[row["index"] - 1], handoff, args.timeout)
        row["receipt"] = receipt
        if not receipt.get("ok"):
            out["ok"] = False
    if devin:
        code, receipt = _launch_devin(args, devin, FLEET_MAX)
        out.update(devin=receipt, runIds=receipt["runIds"], ok=out["ok"] and code == 0)
    return (0 if out["ok"] else 1), out


def cmd_launch(args):
    return _launch(args, 1)


def cmd_fleet20(args):
    return _launch(args, FLEET_MAX)


def _run_ids(args):
    ids = list(getattr(args, "run_ids", None) or [])
    ids += list(getattr(args, "run_id", None) or [])
    return list(dict.fromkeys(ids))


def cmd_status(args):
    ids = _run_ids(args)
    if args.dry_run:
        argv = (["batch-status"] + ids) if ids else ["status"]
        return 0, {"ok": True, "dryRun": True, "argv": argv, "tool": OFFLOAD_PY if ids else DEVIN_SUB}
    if not ids:
        return (0 if (res := run_devin_sub(["status"])).get("ok") else 1), res
    res = run_offload(["batch-status"] + ids, timeout=args.timeout)
    return (0 if res.get("ok") else 1), res


def cmd_pulse(args):
    """Condensed fleet heartbeat from `devin_sub.py status` (recent window)."""
    if args.dry_run:
        return 0, {"ok": True, "dryRun": True, "argv": ["status"], "tool": DEVIN_SUB}
    res = run_devin_sub(["status"], timeout=args.timeout)
    runs = res.get("runs") or []
    states, verify_running = {}, 0
    for r in runs:
        st = r.get("state") or "UNKNOWN"
        states[st] = states.get(st, 0) + 1
        verify_running += sum(1 for v in (r.get("verifies") or []) if v == "RUNNING")
    out = {"ok": bool(res.get("ok")), "cap": res.get("cap"),
           "ownRunning": res.get("own_running"), "states": states,
           "verifyRunning": verify_running,
           "runs": [{"run_id": r.get("run_id"), "state": r.get("state"),
                     "accepted": r.get("accepted"),
                     "acceptanceStatus": r.get("acceptanceStatus"),
                     "verifies": r.get("verifies")} for r in runs],
           "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S")}
    if res.get("reason"):
        out["reason"] = res["reason"]
    return (0 if out["ok"] else 1), out


def cmd_wait(args):
    ids = _run_ids(args)
    if not ids:
        return 2, {"ok": False, "reason": "no run ids given"}
    argv = ["batch-status"] + ids + ["--watch", "--timeout", str(args.timeout),
                                     "--interval", str(args.interval)]
    if args.dry_run:
        return 0, {"ok": True, "dryRun": True, "argv": argv, "tool": OFFLOAD_PY}
    res = run_offload(argv, timeout=args.timeout + 150)
    res["allTerminal"] = bool(res.get("allTerminal"))
    return (0 if res.get("ok") and res["allTerminal"] else 1), res


def cmd_collect(args):
    ids = _run_ids(args)
    if not ids:
        return 2, {"ok": False, "reason": "no run ids given"}
    argv = ["collect-results"] + ids
    for flag, name in (("--require-accepted", "require_accepted"),
                       ("--require-terminal", "require_terminal")):
        if getattr(args, name):
            argv.append(flag)
    if getattr(args, "out", None):
        argv += ["--out", args.out]
    if args.dry_run:
        return 0, {"ok": True, "dryRun": True, "argv": argv, "tool": OFFLOAD_PY}
    res = run_offload(argv, timeout=args.timeout)
    return (0 if res.get("ok") else 1), res


def cmd_verify(args):
    ids = _run_ids(args)
    if not ids:
        return 2, {"ok": False, "reason": "no run ids given"}
    reason = launch_guard(allow_telegram=True)
    if reason:
        return 1, {"ok": False, "reason": reason}
    argv = ["verify"] + [x for r in ids for x in ("--run-id", r)]
    if args.n:
        argv += ["-n", str(args.n)]
    if args.dry_run:
        argv.append("--dry-run")
    res = run_devin_sub(argv, timeout=args.timeout)
    return (0 if res.get("ok") else 1), res


def _self_test_checks():
    """Offline invariant checks; each returns (name, ok, detail)."""
    rows = []
    for name, path in (("tool_devin_sub", DEVIN_SUB), ("tool_offload", OFFLOAD_PY),
                       ("tool_agy_devin", AGY_DEVIN_PY), ("tool_agy_fanout", AGY_FANOUT_PY)):
        rows.append((name, os.path.isfile(path), path))
    rows.append(("offload_import", offload is not None, OFFLOAD_PY))
    clean = {}
    rows.append(("guard_telegram_refused",
                 launch_guard(cwd=TELEGRAM_WORK, env=clean).startswith("telegram_work_dir"),
                 TELEGRAM_WORK))
    rows.append(("guard_telegram_allowed",
                 launch_guard(cwd=TELEGRAM_WORK, env=clean, allow_telegram=True) == "", ""))
    rows.append(("guard_recursion",
                 launch_guard(cwd=REPO, env={"DEVIN_SUB_DEPTH": "1"},
                              allow_telegram=True).startswith("recursion_guard"), ""))
    if offload is not None:
        base = {"title": "self-test", "access": "edit",
                "goal": "grok_devin_fleet self-test validation sample goal",
                "allowed_paths": ["scripts/grok_devin_fleet.py"],
                "acceptance": ["python -B scripts/grok_devin_fleet.py self-test --json -> ok"], "context": ""}
        n1, i1 = offload.validate_task(base)
        n2, _ = offload.validate_task(dict(base, allowed_paths=["scripts/x.py"]))
        rows.append(("offload_validate_clean", not i1 and n1["access"] == "edit", ";".join(i1)))
        rows.append(("offload_conflict_detected",
                     bool(offload.plan_conflicts([n1, dict(n1)])), ""))
        rows.append(("offload_disjoint_ok",
                     offload.plan_conflicts([n1, n2]) == [], ""))
        rid = "20261125-205800-self-test-abcdef"
        rows.append(("run_id_shape", bool(offload.RUN_ID_RE.fullmatch(rid)), rid))
    parser = build_parser()
    rows.append(("parse_self_test",
                 parser.parse_args(["self-test", "--json"]).cmd == "self-test", ""))
    ns = parser.parse_args(["fleet20", "--plan", "p.json", "--dry-run", "--json"])
    rows.append(("parse_fleet20", ns.cmd == "fleet20" and ns.dry_run and ns.json, ""))
    ns = parser.parse_args(["verify", "--run-id", "x", "-n", "2"])
    rows.append(("parse_verify", ns.cmd == "verify" and ns.n == 2, ""))
    return rows


def cmd_self_test(args):
    checks = [{"name": n, "ok": bool(ok), "detail": d} for n, ok, d in _self_test_checks()]
    ok = all(c["ok"] for c in checks)
    out = {"ok": ok, "tool": os.path.abspath(__file__),
           "python": sys.version.split()[0], "repo": REPO,
           "dryRun": bool(args.dry_run), "checks": checks,
           "runners": {"offload": OFFLOAD_PY, "devinSub": DEVIN_SUB,
                       "outsideJob": "agy_devin._run_outside_job"}}
    return (0 if ok else 1), out


def _add_spec_args(p):
    p.add_argument("--plan", help="JSON file: {'tasks': [...]} or a bare task list")
    p.add_argument("--task", action="append", default=[], help="inline task JSON, repeatable")
    p.add_argument("--goal")
    p.add_argument("--accept", action="append", default=[])
    p.add_argument("--allow", action="append", default=[])
    p.add_argument("--access", default="edit", choices=["edit", "read-only"])
    p.add_argument("--title", default="")
    p.add_argument("--context", default="")


def _add_common(p, timeout=180):
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--json", action="store_true", help="output JSON (default already)")
    p.add_argument("--timeout", type=int, default=timeout)


def build_parser():
    ap = argparse.ArgumentParser(description="Grok CLI -> Devin fleet launcher over devin_offload_cli/devin_sub")
    sp = ap.add_subparsers(dest="cmd")
    adaptive = sp.add_parser("orchestrate", help="route a Grok plan to local tools, Devin, or SOL 6.2")
    _add_spec_args(adaptive)
    adaptive.add_argument("--allow-telegram-work", action="store_true")
    adaptive.add_argument("--session-key", help="stable orchestration_session_key from the Grok startup hook")
    _add_common(adaptive, timeout=300)
    for name, helptext, cap in (("launch", "validate + delegate ONE task spec", None),
                                ("fleet20", "validate + delegate up to 20 tasks", None)):
        p = sp.add_parser(name, help=helptext)
        _add_spec_args(p)
        p.add_argument("--force", action="store_true", help="devin_sub dedupe bypass")
        p.add_argument("--allow-telegram-work", action="store_true",
                       help="permit launching from grok-telegram/work (WMI outside-job spawn)")
        _add_common(p, timeout=300)
    st = sp.add_parser("status", help="recent fleet status or batch status by run id")
    st.add_argument("run_ids", nargs="*")
    st.add_argument("--run-id", action="append", default=[])
    _add_common(st)
    pu = sp.add_parser("pulse", help="compact fleet heartbeat (states, cap, verifies)")
    _add_common(pu)
    w = sp.add_parser("wait", help="watch run ids until every one is terminal")
    w.add_argument("run_ids", nargs="*")
    w.add_argument("--run-id", action="append", default=[])
    w.add_argument("--interval", type=int, default=15)
    _add_common(w, timeout=900)
    c = sp.add_parser("collect", help="aggregate result.json per run id")
    c.add_argument("run_ids", nargs="*")
    c.add_argument("--run-id", action="append", default=[])
    c.add_argument("--out", help="write aggregate JSON here")
    c.add_argument("--require-accepted", action="store_true")
    c.add_argument("--require-terminal", action="store_true")
    _add_common(c)
    v = sp.add_parser("verify", help="SOL 6.2 verify lane via devin_sub verify")
    v.add_argument("run_ids", nargs="*")
    v.add_argument("--run-id", action="append", default=[])
    v.add_argument("-n", type=int, default=0, help="verifier count 1..4")
    _add_common(v, timeout=300)
    t = sp.add_parser("self-test", help="offline invariant checks")
    _add_common(t)
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    handlers = {"launch": cmd_launch, "fleet20": cmd_fleet20, "status": cmd_status,
                "orchestrate": cmd_orchestrate,
                "pulse": cmd_pulse, "wait": cmd_wait, "collect": cmd_collect,
                "verify": cmd_verify, "self-test": cmd_self_test}
    if args.cmd not in handlers:
        build_parser().print_help()
        return 2
    code, out = handlers[args.cmd](args)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
