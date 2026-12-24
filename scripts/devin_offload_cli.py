#!/usr/bin/env python3
"""devin_offload_cli.py - Sol 6.2 -> managed Devin offload helper.

Compact wrapper over grokbot-tools/devin-sub/devin_sub.py so Codex/Sol can
delegate repeatable scoped code/doc/test tasks to Devin workers without
re-learning the bridge flags each time.

Subcommands:
  plan-check       Validate one task (--goal/--accept/--allow ...) or a --plan
                   JSON batch of up to three tasks with distinct goals, at most
                   4096 UTF-8 context bytes per task, and disjoint edit paths.
  delegate         Submit the task (or every --plan task) via `devin_sub.py
                   delegate`; validation failures or scope conflicts abort.
  batch-status     `devin_sub.py status --run-id ...` condensed to one row per
                   run plus counts; --watch polls until every run is terminal.
  collect-results  `devin_sub.py result <id>` per run, aggregated; optional
                   --out JSON artifact and --require-accepted/--require-terminal.

Every subcommand prints one JSON object on stdout. Exit 0 = ok, 1 = failed
check/submission, 2 = usage. Stdlib only, `python -B` safe on cp949 consoles.
devin_sub guards still apply server-side: no secrets in text, repo-relative
allowed_paths, >=1 acceptance checks, no 401/403/429 retry, no git writes.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

DEVIN_SUB = os.environ.get("DEVIN_SUB_PY") or r"C:\Users\nninn\grokbot-tools\devin-sub\devin_sub.py"
REPO_PREFIX = "c:/abandonware/demo-1/demo-1/src/"
MAX_PLAN_TASKS = 3
MAX_CONTEXT_BYTES = 4096
TERMINAL_STATES = ("DONE", "NEEDS_CONFIRM", "FAILED", "BLOCKED", "STOPPED")
SECRET_PATH_RE = re.compile(
    r"(?i)(^|/)(\.env[^/]*|[^/]*secret[^/]*|[^/]*token[^/]*|auth\.json|"
    r"[^/]*credential[^/]*|[^/]*\.(pem|key|p12|pfx|jks|keystore))$")
BLOB_SECRET_RE = re.compile(
    r"(?i)(sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY)")
RUN_ID_RE = re.compile(
    r"(?:brief-[0-9a-f]{24}(?:-dry-[0-9a-f]{8})?|"
    r"\d{8}-\d{6}-[a-z0-9-]{1,32}-[0-9a-f]{6}(?:-dry)?(?:-[0-9a-f]{1,20})?)")
SHARED_RESOURCES = (
    ("gradle", re.compile(r"(^|/)(?:build|settings)\.gradle(?:\.kts)?$|"
                          r"(^|/)gradle\.(?:properties|lockfile)$|"
                          r"(^|/)libs\.versions\.toml$|^gradle(?:/|$)")),
    ("configs", re.compile(r"^configs(?:/|$)")),
    ("central-coord", re.compile(r"^var/central-coord(?:/|$)")),
    ("g2-runtime", re.compile(r"^run/g2-runtime(?:/|$)")),
)
PROTECTED_ANCHORS = (
    "var/central-coord", "run/g2-runtime", "main/resources/static",
    "main/resources/templates/chat-ui.html",
    "scripts/central_exec_coordinator.py", "scripts/agent_work_guard.py",
    "scripts/safe_service_port_ctl.py", "scripts/chat_patch_verify_cycle.py",
    "scripts/vibe_chat_autorefresh.py",
    "main/java/com/example/lms/api/chatapicontroller.java",
    "main/java/com/example/lms/service/chat",
)
PROTECTED_CHAT_JAVA_RE = re.compile(
    r"(?i)^main/java/.*/(?:api|service|prompt|config)/.*chat")
LEASE_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "agent_scope_lease.py")


def norm_path(p):
    """Mirror devin_sub.norm_path: repo-relative only, no .., .git or secrets."""
    s = (p or "").strip().strip("\"'").replace("\\", "/")
    if not s:
        return None, "empty"
    if re.match(r"^[A-Za-z]:/", s):
        if not s.lower().startswith(REPO_PREFIX):
            return None, "outside_repo:" + s
        s = s[len(REPO_PREFIX):]
    if s.startswith("./"):
        s = s.lstrip("./")
    parts = [x for x in s.split("/") if x not in ("", ".")]
    if any(x == ".." for x in parts):
        return None, "dotdot:" + s
    s = "/".join(parts).rstrip("/")
    low = "/" + s.lower() + "/"
    if not s or s.lower() == ".git" or "/.git/" in low:
        return None, "git_path:" + s
    if SECRET_PATH_RE.search(s):
        return None, "secret_like:" + s
    return s, ""


def validate_task(task):
    """Return (normalized task, issues[]) mirroring devin_sub delegate guards."""
    t = dict(task or {})
    goal = str(t.get("goal") or "").strip()
    context = str(t.get("context") or "")
    issues = [] if isinstance(t.get("requireNativeDevin", False), bool) else [
        "requireNativeDevin must be a boolean"]
    if len(goal) < 15:
        issues.append("goal too short (<15 chars); rewrite per spec template")
    try:
        if len(context.encode("utf-8")) > MAX_CONTEXT_BYTES:
            issues.append(f"context exceeds {MAX_CONTEXT_BYTES} UTF-8 bytes")
    except UnicodeEncodeError:
        issues.append("context must be valid UTF-8")
    raw_acc = t.get("acceptance") or t.get("accept") or []
    acc = [str(a).strip() for a in raw_acc if str(a).strip()]
    if not acc:
        issues.append("at least one acceptance check is required")
    elif len(acc) > 8:
        issues.append(">8 acceptance checks; split the spec")
    access = "read-only" if str(t.get("access") or "edit").lower().startswith("read") else "edit"
    allowed = []
    for p in (t.get("allowed_paths") or t.get("allow") or []):
        n, why = norm_path(p)
        if n:
            allowed.append(n)
        else:
            issues.append("allowed_path rejected (%s)" % why)
    allowed = sorted(set(allowed))
    if access == "edit" and not allowed:
        issues.append("access=edit needs allowed_paths (or use access=read-only)")
    if access == "read-only":
        allowed = []
    if BLOB_SECRET_RE.search(goal + "\n" + context):
        issues.append("secret-like value in goal/context; remove it")
    norm = {"title": str(t.get("title") or goal[:60]).strip(), "goal": goal,
            "context": context, "access": access,
            "allowed_paths": allowed, "acceptance": acc,
            "allow_protected": str(t.get("allow_protected")).strip().lower() in ("1", "true", "yes"),
            **({"requireNativeDevin": True} if t.get("requireNativeDevin") is True else {})}
    if t.get("model") is not None and str(t.get("model")).strip():
        m = str(t.get("model")).strip()
        if m not in ("auto", "swe-2-1-max"):
            issues.append("model must be auto or the active managed Devin model")
        else:
            norm["model"] = m
    if t.get("priority") is not None:
        norm["priority"] = t.get("priority")
    if t.get("difficulty") is not None and str(t.get("difficulty")).strip():
        d = str(t.get("difficulty")).strip().lower()
        if d not in ("low", "medium", "high"):
            issues.append("difficulty must be low|medium|high")
        else:
            norm["difficulty"] = d
    _copy_session_metadata(t, norm, issues)
    return norm, issues


def _copy_session_metadata(t, norm, issues):
    session_key = t.get("orchestration_session")
    if session_key is not None:
        if not isinstance(session_key, str) or not re.fullmatch(r"[a-f0-9]{24}", session_key):
            issues.append("invalid orchestration session key")
        else:
            norm["orchestration_session"] = session_key
    if __package__:
        from .devin_plan_tools import copy_metadata
    else:
        from devin_plan_tools import copy_metadata
    copy_metadata(t, norm, issues)


def _paths_overlap(a, b):
    """Boundary-aware prefix overlap either direction (case-insensitive).

    '*'/'**' and trailing '/*' glob claims overlap everything below them."""
    a, b = str(a).lower().rstrip("/"), str(b).lower().rstrip("/")
    a = a[:-2] if a.endswith("/*") else a
    b = b[:-2] if b.endswith("/*") else b
    if a in ("*", "**") or b in ("*", "**"):
        return True
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def _resource_labels(task):
    """Shared build/config resource labels an edit task's paths touch."""
    return {label for label, rx in SHARED_RESOURCES
            for p in task.get("allowed_paths") or [] if rx.search(p)}


def _protected_hit(path):
    """Protected /chat-runtime or coordinator anchor this path touches."""
    for a in PROTECTED_ANCHORS:
        if _paths_overlap(path, a):
            return a
    return "chat-java-runtime" if PROTECTED_CHAT_JAVA_RE.search(path) else None


def plan_conflicts(norms):
    """Scope + indirect shared-resource + protected-surface conflict check.

    Edit tasks conflict when allowed paths overlap (equal or ancestor prefix),
    when they hit the same shared build/config resource (gradle files, root
    configs/, coordinator state, g2 runtime), or when a task claims protected
    /chat runtime or coordinator-authority paths without allow_protected=true.
    Read-only tasks never conflict because their editable set is empty.
    """
    conflicts = []
    editors = [(i, t) for i, t in enumerate(norms) if t.get("access") == "edit"]
    for x in range(len(editors)):
        for y in range(x + 1, len(editors)):
            i, a = editors[x]
            j, b = editors[y]
            hit = next((p for p in a["allowed_paths"] for q in b["allowed_paths"]
                        if _paths_overlap(p, q)), None)
            if hit:
                conflicts.append({"tasks": [a["title"], b["title"]],
                                  "indexes": [i, j], "path": hit,
                                  "reason": "scope_overlap"})
                continue
            shared = sorted(_resource_labels(a) & _resource_labels(b))
            if shared:
                conflicts.append({"tasks": [a["title"], b["title"]],
                                  "indexes": [i, j], "resource": shared,
                                  "reason": "shared_resource"})
    for i, t in editors:
        if t.get("allow_protected"):
            continue
        hit = next((p for p in t.get("allowed_paths") or []
                    if _protected_hit(p)), None)
        if hit:
            conflicts.append({"tasks": [t["title"]], "indexes": [i],
                              "path": hit, "resource": _protected_hit(hit),
                              "reason": "protected_path"})
    return conflicts


def _lease_who(timeout=30):
    """Parsed `agent_scope_lease.py who --json` (empty dict on failure)."""
    proc = subprocess.run([sys.executable, "-B", LEASE_SCRIPT, "who", "--json"],
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout)
    return _parse_last_json(proc.stdout) or {}


def lease_conflicts(norms, runner=None):
    """Opt-in (--check-leases): edit paths overlapping live scope leases.

    runner() returns the parsed `agent_scope_lease.py who --json` object
    (injectable for tests). Fail-soft: any tool/parse problem yields []."""
    if runner is None:
        runner = _lease_who
    try:
        data = runner() or {}
    except Exception:
        return []
    leased = [str(p).replace("\\", "/").lower()
              for row in data.get("leases") or []
              if row.get("status") in ("active", "expired")
              for p in row.get("targetPaths") or []]
    leased += [str(p).replace("\\", "/").lower()
               for row in data.get("claims") or []
               if not row.get("released")
               for p in (row.get("targets") or [])
               + (row.get("reservePaths") or [])]
    leased += [str(p).replace("\\", "/").lower()
               for row in data.get("activeJournals") or []
               for p in row.get("plannedScope") or []]
    out = []
    for i, t in enumerate(norms):
        if t.get("access") != "edit":
            continue
        for p in t.get("allowed_paths") or []:
            hit = next((q for q in leased if _paths_overlap(p, q)), None)
            if hit:
                out.append({"tasks": [t.get("title", "")], "indexes": [i],
                            "path": p, "leasedPath": hit,
                            "reason": "active_lease"})
                break
    return out


def load_tasks(args):
    """Return (task list, error) from --plan JSON, --task JSON, or spec flags."""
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
    if getattr(args, "task", None):
        try:
            return [json.loads(x) for x in args.task], None
        except ValueError as exc:
            return None, "invalid --task JSON: %s" % exc
    if getattr(args, "goal", None):
        return [{"title": getattr(args, "title", "") or "",
                 "goal": args.goal, "context": getattr(args, "context", "") or "",
                 "access": getattr(args, "access", "edit") or "edit",
                 "allowed_paths": getattr(args, "allow", None) or [],
                 "acceptance": getattr(args, "accept", None) or []}], None
    return None, "no task input: pass --plan, --task, or --goal/--accept/--allow"


def _parse_last_json(text):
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


def run_devin_sub(argv, devin_sub=None, timeout=180):
    """Invoke `python -B devin_sub.py <argv>`; return its stdout JSON object."""
    target = devin_sub or DEVIN_SUB
    cmd = [sys.executable, "-B", target] + list(argv)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "reason": "devin_sub_invoke_failed:%s" % type(exc).__name__}
    obj = _parse_last_json(proc.stdout)
    if obj is None:
        return {"ok": False, "reason": "devin_sub_no_json", "exit": proc.returncode,
                "stderr": (proc.stderr or "")[-400:]}
    return obj


def _delegate_argv(task, dry_run=False, force=False):
    argv = ["delegate", "--goal", task["goal"],
            "--access", task["access"], "--title", task["title"]]
    for a in task["acceptance"]:
        argv += ["--accept", a]
    for p in task["allowed_paths"]:
        argv += ["--allow", p]
    if __package__:
        from .devin_plan_tools import handoff_context
    else:
        from devin_plan_tools import handoff_context
    if context := handoff_context(task, MAX_CONTEXT_BYTES):
        argv += ["--context", context]
    if task.get("model"):
        argv += ["--model", str(task["model"])]
    if task.get("priority") is not None:
        argv += ["--priority", str(task["priority"])]
    if task.get("difficulty"):
        argv += ["--difficulty", str(task["difficulty"])]
    if task.get("orchestration_session"):
        argv += ["--orchestration-session", task["orchestration_session"]]
    if task.get("campaign"):
        argv += ["--campaign", task["campaign"]]
    if task.get("requireNativeDevin") is True:
        argv.append("--require-native-devin")
    if dry_run:
        argv.append("--dry-run")
    if force:
        argv.append("--force")
    return argv


def _validated_plan(args):
    """Load + validate all tasks; return (norms, issues, conflicts)."""
    tasks, err = load_tasks(args)
    if err:
        return None, [err], []
    norms, issues, conflicts = validate_plan_tasks(tasks, max_tasks=MAX_PLAN_TASKS)
    if getattr(args, "check_leases", False) and not issues and norms:
        conflicts = conflicts + lease_conflicts(norms)
    return norms, issues, conflicts


def validate_plan_tasks(tasks, *, max_tasks):
    """Validate the entire input before callers submit any batch."""
    if len(tasks) > max_tasks:
        return None, [f"plan supports at most {max_tasks} tasks per call; use scripts/grok_devin_fleet.py fleet20 for up to 20 tasks or chunk into <={max_tasks}-task plans"], []
    norms, issues = [], []
    goal_indexes = {}
    for i, t in enumerate(tasks):
        if not isinstance(t, dict):
            issues.append(f"task[{i}] task must be a JSON object")
            continue
        norm, probs = validate_task(t)
        norms.append(norm)
        issues += ["task[%d] %s" % (i, x) for x in probs]
        goal_key = " ".join(norm["goal"].casefold().split())
        if goal_key in goal_indexes:
            issues.append(f"task[{i}] duplicate goal of task[{goal_indexes[goal_key]}]")
        else:
            goal_indexes[goal_key] = i
    return norms, issues, ([] if issues else plan_conflicts(norms))


def cmd_plan_check(args):
    norms, issues, conflicts = _validated_plan(args)
    ok = not issues and not conflicts
    out = {"ok": ok, "issues": issues, "conflicts": conflicts,
           "reason": issues[0] if norms is None else "", "tasks": [
        {"title": t["title"], "access": t["access"],
         "allowed_paths": t["allowed_paths"], "acceptance": t["acceptance"]}
        for t in (norms or [])]}
    if args.dry_run and ok:
        out["delegate_argv"] = [
            [os.path.basename(args.devin_sub or DEVIN_SUB)] +
            _delegate_argv(t, dry_run=True, force=getattr(args, "force", False))
            for t in norms if t]
    return (0 if ok else 1), out


def cmd_delegate(args):
    norms, issues, conflicts = _validated_plan(args)
    if issues or conflicts:
        return 1, {"ok": False, "reason": "plan_check_failed",
                   "issues": issues, "conflicts": conflicts}
    results = []
    for t in norms:
        argv = _delegate_argv(t, dry_run=args.dry_run, force=args.force)
        res = run_devin_sub(argv, args.devin_sub)
        results.append({"title": t["title"], "ok": bool(res.get("ok")),
                        "run_id": res.get("run_id") or res.get("subRunId"),
                        "state": res.get("state"), "reason": res.get("reason"),
                        "deduped": res.get("deduped"), "result_dir": res.get("result_dir")})
    return (0 if all(r["ok"] for r in results) else 1), {
        "ok": all(r["ok"] for r in results), "dryRun": bool(args.dry_run),
        "delegated": results}


def _run_ids(args):
    ids = list(getattr(args, "run_ids", None) or [])
    ids += list(getattr(args, "run_id", None) or [])
    return list(dict.fromkeys(ids))


def _compact_batch(res):
    runs = [{"run_id": r.get("run_id"), "state": r.get("state"),
             "terminal": r.get("terminal"), "accepted": r.get("accepted"),
             "acceptanceStatus": r.get("acceptanceStatus"),
             "reason": r.get("reason"),
             **{key: r[key] for key in ("nativeStarted", "alternateStarted", "returned",
                                       "requireNativeDevin") if key in r}}
            for r in res.get("runs") or []]
    return {"ok": res.get("ok"), "counts": res.get("counts"), "runs": runs,
            "reason": res.get("reason")}


def cmd_batch_status(args):
    ids = _run_ids(args)
    if not ids:
        return 2, {"ok": False, "reason": "no run ids given"}
    bad = [r for r in ids if not RUN_ID_RE.fullmatch(r)]
    if bad:
        return 1, {"ok": False, "reason": "invalid_run_id", "bad": bad}
    argv = ["status"] + [x for r in ids for x in ("--run-id", r)]
    deadline = time.time() + max(0, int(getattr(args, "timeout", 0) or 0))
    while True:
        res = run_devin_sub(argv, args.devin_sub)
        out = _compact_batch(res)
        done = (not args.watch or not out.get("runs")
                or all(r.get("terminal") for r in out["runs"])
                or time.time() >= deadline)
        if done:
            out["watched"] = bool(args.watch)
            out["allTerminal"] = bool(out.get("runs")) and all(
                r.get("terminal") for r in out["runs"])
            return (0 if res.get("ok") else 1), out
        time.sleep(max(2, int(getattr(args, "interval", 15) or 15)))


def cmd_collect_results(args):
    ids = _run_ids(args)
    if not ids:
        return 2, {"ok": False, "reason": "no run ids given"}
    rows = []
    for rid in ids:
        res = run_devin_sub(["result", rid], args.devin_sub)
        rj = res.get("result_json") or {}
        rows.append({"run_id": rid, "ok": bool(res.get("ok")),
                     "state": res.get("state"), "accepted": res.get("accepted"),
                     "acceptanceStatus": res.get("acceptanceStatus"),
                     "status": rj.get("status"),
                     "verifies": len(res.get("verifies") or []),
                     "reason": res.get("reason")})
    out = {"ok": all(r["ok"] for r in rows),
           "allAccepted": bool(rows) and all(r["accepted"] for r in rows),
           "allTerminal": all(r["state"] in TERMINAL_STATES for r in rows),
           "runs": rows}
    if getattr(args, "out", None):
        try:
            with open(args.out, "w", encoding="utf-8") as f:
                json.dump(out, f, ensure_ascii=False, indent=2)
            out["written"] = args.out
        except OSError as exc:
            out["write_error"] = str(exc)
    code = 0 if out["ok"] else 1
    if args.require_accepted and not out["allAccepted"]:
        code = 1
    if args.require_terminal and not out["allTerminal"]:
        code = 1
    return code, out


def _add_spec_args(p):
    p.add_argument("--plan", help="JSON file: {'tasks': [...]} or a bare task list")
    p.add_argument("--task", action="append", default=[],
                   help="inline task JSON, repeatable")
    p.add_argument("--goal")
    p.add_argument("--accept", action="append", default=[])
    p.add_argument("--allow", action="append", default=[])
    p.add_argument("--access", default="edit", choices=["edit", "read-only"])
    p.add_argument("--title", default="")
    p.add_argument("--context", default="")


def main(argv=None):
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    ap = argparse.ArgumentParser(description="Codex -> Devin offload helper over devin_sub.py")
    sp = ap.add_subparsers(dest="cmd")
    pc = sp.add_parser("plan-check", help="validate spec(s) + scope-disjoint edit paths")
    _add_spec_args(pc)
    pc.add_argument("--dry-run", action="store_true", help="also render delegate argv")
    pc.add_argument("--force", action="store_true")
    pc.add_argument("--check-leases", action="store_true",
                    help="also flag edit paths overlapping live agent_scope_lease claims")
    pc.add_argument("--devin-sub", default=DEVIN_SUB)
    dl = sp.add_parser("delegate", help="submit task(s) to devin_sub.py delegate")
    _add_spec_args(dl)
    dl.add_argument("--dry-run", action="store_true")
    dl.add_argument("--force", action="store_true", help="devin_sub dedupe bypass")
    dl.add_argument("--check-leases", action="store_true",
                    help="also flag edit paths overlapping live agent_scope_lease claims")
    dl.add_argument("--devin-sub", default=DEVIN_SUB)
    bs = sp.add_parser("batch-status", help="compact status for run ids")
    bs.add_argument("run_ids", nargs="*")
    bs.add_argument("--run-id", action="append", default=[])
    bs.add_argument("--watch", action="store_true", help="poll until all terminal")
    bs.add_argument("--interval", type=int, default=15)
    bs.add_argument("--timeout", type=int, default=900)
    bs.add_argument("--devin-sub", default=DEVIN_SUB)
    cr = sp.add_parser("collect-results", help="aggregate result.json per run id")
    cr.add_argument("run_ids", nargs="*")
    cr.add_argument("--run-id", action="append", default=[])
    cr.add_argument("--out", help="write aggregate JSON here")
    cr.add_argument("--require-accepted", action="store_true")
    cr.add_argument("--require-terminal", action="store_true")
    cr.add_argument("--devin-sub", default=DEVIN_SUB)
    args = ap.parse_args(argv)
    handlers = {"plan-check": cmd_plan_check, "delegate": cmd_delegate,
                "batch-status": cmd_batch_status, "collect-results": cmd_collect_results}
    if args.cmd not in handlers:
        ap.print_help()
        return 2
    code, out = handlers[args.cmd](args)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
