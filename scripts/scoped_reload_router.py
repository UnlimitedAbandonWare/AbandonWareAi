#!/usr/bin/env python3
"""Classify demo-1 changed paths into minimal scoped reload actions.

The lane names mirror scripts/devin_task_orchestrate.py:execution_lane and the
impact tiers mirror scripts/port_reload/ChangeClassifier.ps1.  The router is a
planner by default; --execute is explicit and still never lets a worker run a
port-mutating action directly.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import posixpath
import re
import subprocess
import sys
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Iterable, Sequence

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "awx.scoped-reload-router.v1"

STATIC_EXTS = frozenset((
    ".js", ".css", ".html", ".htm", ".svg", ".png", ".jpg", ".jpeg",
    ".webp", ".woff", ".woff2", ".map",
))
CONFIG_EXTS = frozenset((".yml", ".yaml", ".properties"))
DOC_EXTS = frozenset((".md", ".txt"))
NODE_SCRIPT_EXTS = frozenset((".js", ".cjs", ".mjs"))
SCRIPT_NONRUNTIME_EXTS = frozenset((".py", ".js", ".cjs", ".mjs"))
SELECTOR_RE = re.compile(r"[a-zA-Z0-9_.$]+")
IGNORED_SEGMENTS = frozenset((
    "build", ".git", "var", "out", "node_modules", ".gradle", "project-cache",
))
IGNORED_EXTS = frozenset((".bak", ".tmp", ".swp", ".class", ".jar"))
BAD_PATH_CHARS = re.compile(r'[<>"|?*\x00-\x1f]')
APPLY_SUFFIX_RE = re.compile(r"\.[0-9a-f]{6,64}\.apply$", re.IGNORECASE)

PYTHON_WORKER_CTL = "scripts/python_worker_ctl.py"
RATIONALE_HUB_OWNER = "scripts/rationale_hub/run_hub.ps1"
PORT_GUARD_REASON = "worker-port-restart-guard"
PORT_GUARD_NEXT = (
    "worker sessions cannot mutate service ports directly; enqueue through "
    "scripts/central_exec_coordinator.py enqueue-verify"
)

LANE_ORDER = {
    "java-scoped-test-picker": 10,
    "python-worker-isolated-restart": 20,
    "vibe-chat-refresh-dev": 30,
    "chat-patch-verify-cycle-main": 30,
    "static-sync-hmr-check": 40,
    "next-hmr-check": 50,
}


@dataclass(frozen=True)
class ClassifiedPath:
    input: str
    path: str
    status: str
    lane: str
    impact: str
    rule: str
    decision: str
    reason: str = ""


def strip_apply_suffix(value: str) -> tuple[str, str]:
    if APPLY_SUFFIX_RE.search(value):
        return APPLY_SUFFIX_RE.sub("", value), "apply-suffix"
    if value.lower().endswith(".apply"):
        return value[:-6], "apply-suffix"
    return value, ""


def normalize_changed_path(raw: str, root: Path = ROOT) -> tuple[str, str]:
    value = str(raw or "").strip().strip('"').strip("'")
    if not value:
        return "", "empty-path"
    value, _ = strip_apply_suffix(value.replace("\\", "/"))
    is_absolute = bool(re.match(r"^[A-Za-z]:/", value)) or value.startswith("//")
    if is_absolute:
        try:
            value = Path(value).resolve().relative_to(Path(root).resolve()).as_posix()
        except (OSError, ValueError):
            return "", "outside-root"
    while value.startswith("./"):
        value = value[2:]
    value = posixpath.normpath(value)
    if value in ("", "."):
        return "", "empty-path"
    if value == ".." or value.startswith("../"):
        return "", "outside-root"
    if BAD_PATH_CHARS.search(value) or ":" in value:
        return "", "invalid-path-characters"
    return value, ""


def ignored_reason(rel: str) -> str:
    parts = [part for part in rel.split("/") if part]
    if any(part in IGNORED_SEGMENTS for part in parts):
        return "ignored-segment"
    if ".bak-" in rel:
        return "ignored-bak-suffix"
    if posixpath.splitext(rel)[1] in IGNORED_EXTS:
        return "ignored-ext"
    return ""


def classifier_impact(rel: str) -> tuple[str, str]:
    """Return the ChangeClassifier.ps1 kind/rule pair for a normalized path."""
    parts = [part for part in rel.split("/") if part]
    ext = posixpath.splitext(rel)[1]
    if "docs" in parts:
        return "NONE", "doc-dir"
    if any(part in ("test", "tests") for part in parts):
        return "NONE", "test-dir"
    if ext in DOC_EXTS:
        return "NONE", "doc-ext"
    if parts[:1] == ["frontend"]:
        return "NONE", "next-owner"
    if parts[:2] == ["scripts", "rationale_hub"] and ext == ".py":
        return "NONE", "python-worker-owner"
    if ("scripts" in parts and ext == ".ps1") or (
            parts[:1] == ["scripts"] and ext in SCRIPT_NONRUNTIME_EXTS):
        return "NONE", "script-nonruntime"
    if ext == ".java":
        return "SPRING", "java-ext"
    if ext in CONFIG_EXTS:
        return "SPRING", "config-ext"
    if "static" in parts and ext in STATIC_EXTS:
        return "STATIC", "static-asset"
    if not ext:
        return "NONE", "no-ext"
    return "SPRING", "unknown-ext:" + ext


def execution_lane(rel: str) -> str:
    """Return the exact lane id used by devin_task_orchestrate.execution_lane."""
    parts = tuple(part for part in rel.split("/") if part)
    ext = posixpath.splitext(rel)[1]
    if parts[:3] == ("main", "resources", "static"):
        return "spring-static"
    if parts[:1] == ("frontend",):
        return "next-dev"
    if parts[:2] == ("scripts", "rationale_hub") and ext == ".py":
        return "python-worker"
    if parts[:1] == ("scripts",):
        if ext == ".py":
            return "python-tooling"
        if ext in NODE_SCRIPT_EXTS:
            return "node-tooling"
    if parts[:2] == ("main", "java") or (
            parts[:2] == ("main", "resources") and len(parts) == 3 and ext in CONFIG_EXTS):
        return "spring"
    return "owner-review"


def route_decision(status: str, lane: str, impact: str) -> str:
    if status != "in-scope":
        return "none"
    if lane == "next-dev":
        return "next-hmr"
    if lane == "python-worker":
        return "python-worker-restart"
    if lane == "spring-static" and impact == "STATIC":
        return "static-sync"
    if lane == "spring" and impact == "SPRING":
        return "spring-scoped-reload"
    if impact in ("SPRING", "STATIC"):
        return "owner-review"
    return "none"


def classify_path(raw: str, root: Path = ROOT) -> ClassifiedPath:
    original = str(raw or "")
    rel, error = normalize_changed_path(original, root)
    if error:
        return ClassifiedPath(original, rel, "invalid", "owner-review", "UNKNOWN", error, "none", error)
    folded = rel.lower()
    ignore = ignored_reason(folded)
    if ignore:
        return ClassifiedPath(original, rel, "ignored", "owner-review", "NONE", ignore, "none", ignore)
    impact, rule = classifier_impact(folded)
    lane = execution_lane(folded)
    decision = route_decision("in-scope", lane, impact)
    reason = rule if decision != "owner-review" else "classifier-lane-owner-review:" + rule
    return ClassifiedPath(original, rel, "in-scope", lane, impact, rule, decision, reason)


def unique_in_order(values: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(values))


def detect_role(env: dict | None = None, override: str = "") -> str:
    if override in ("worker", "coordinator"):
        return override
    env = os.environ if env is None else env
    explicit = str(env.get("AWX_EXEC_ROLE") or "").strip().lower()
    if explicit in ("worker", "coordinator"):
        return explicit
    is_devin = bool(str(env.get("DEVIN_RUN_ID") or "").strip()) or \
        str(env.get("AWX_AGY_WORKER_ORIGIN") or "").strip().lower() == "devin"
    if is_devin and not str(env.get("AWX_PORT_AUTH_TOKEN") or "").strip():
        return "worker"
    return "coordinator"


def delegation_command(worker_id: str, paths: Sequence[str], note: str) -> list[str]:
    command = [
        "python", "-B", "scripts/central_exec_coordinator.py", "enqueue-verify",
        "--worker", worker_id,
    ]
    for path in sorted(dict.fromkeys(paths)):
        command.extend(("--path", path))
    command.extend(("--note", note[:400]))
    return command


def port_action_execution(role: str) -> tuple[str, dict | None]:
    if role != "worker":
        return "planned", None
    return "denied", {
        "reason": PORT_GUARD_REASON,
        "next": PORT_GUARD_NEXT,
    }


def python_worker_mutation_policy(root: Path, port: int = 18310) -> dict:
    helper = Path(root) / PYTHON_WORKER_CTL
    if not helper.is_file():
        return {"mutable": False, "reason": "python-worker-ctl-missing", "helperPresent": False}
    module_name = "python_worker_ctl_policy_probe"
    try:
        spec = importlib.util.spec_from_file_location(module_name, helper)
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
        module.ensure_mutable_port(port)
        return {"mutable": True, "reason": "", "helperPresent": True}
    except Exception as exc:
        return {
            "mutable": False,
            "reason": str(getattr(exc, "reason", type(exc).__name__) or "python-worker-ctl-unusable"),
            "helperPresent": True,
        }
    finally:
        sys.modules.pop(module_name, None)


def action_base(action_id: str, lane: str, kind: str, paths: Sequence[str]) -> dict:
    return {
        "id": action_id,
        "order": LANE_ORDER[action_id],
        "lane": lane,
        "kind": kind,
        "paths": list(paths),
        "mutatesPort": False,
        "execution": "planned",
    }


def build_actions(rows: Sequence[ClassifiedPath], *, target: str, role: str,
                  worker_id: str, root: Path, build_host_id: str = "",
                  project_cache_dir: str = "") -> list[dict]:
    grouped: dict[str, list[str]] = {}
    for row in rows:
        if row.decision in ("spring-scoped-reload", "python-worker-restart", "static-sync", "next-hmr"):
            grouped.setdefault(row.decision, [])
            if row.path not in grouped[row.decision]:
                grouped[row.decision].append(row.path)

    actions: list[dict] = []
    spring_paths = grouped.get("spring-scoped-reload", [])
    if spring_paths:
        picker_command = [
            "python", "-B", "scripts/java_scoped_test_picker.py",
            "--target", target,
        ]
        if build_host_id:
            picker_command.extend(("--build-host-id", build_host_id))
        if project_cache_dir:
            picker_command.extend(("--project-cache-dir", project_cache_dir))
        picker_command.extend(spring_paths)
        picker = action_base(
            "java-scoped-test-picker", "spring", "test-selection", spring_paths)
        picker.update({
            "tool": "scripts/java_scoped_test_picker.py",
            "command": picker_command,
            "verify": "Emit focused Gradle --tests selectors; never a bare :test or :chatUiTest.",
        })
        actions.append(picker)

        execution, denial = port_action_execution(role)
        if target == "dev":
            refresh = action_base(
                "vibe-chat-refresh-dev", "spring", "spring-refresh", spring_paths)
            refresh.update({
                "tool": "scripts/vibe_chat_refresh.py",
                "command": ["python", "-B", "scripts/vibe_chat_refresh.py", "build"],
                "ports": [18190, 18191, 18192],
                "inputFrom": {
                    "action": "java-scoped-test-picker",
                    "jsonPath": "selectedTests[].fqcn",
                    "argvFlag": "--test",
                },
                "verify": "Build focused tests and refresh the managed dev /chat runtime.",
            })
        else:
            refresh = action_base(
                "chat-patch-verify-cycle-main", "spring", "spring-promotion", spring_paths)
            refresh.update({
                "tool": "scripts/chat_patch_verify_cycle.py",
                "command": [
                    "python", "-B", "scripts/chat_patch_verify_cycle.py",
                    "--target", "main",
                ],
                "ports": [18180, 18181, 18182],
                "coordinatorOnly": True,
                "inputFrom": {
                    "action": "java-scoped-test-picker",
                    "jsonPath": "selectedTests[].fqcn",
                    "argvFlag": "--test",
                },
                "verify": "Coordinator-only candidate identity, health, rollout and live browser proof.",
            })
        refresh["mutatesPort"] = True
        refresh["execution"] = execution
        refresh["dependsOn"] = ["java-scoped-test-picker"]
        if denial:
            refresh["denial"] = denial
            refresh["delegation"] = {
                "tool": "scripts/central_exec_coordinator.py",
                "action": "enqueue-verify",
                "command": delegation_command(
                    worker_id, spring_paths, "spring scoped reload " + target),
            }
        actions.append(refresh)

    worker_paths = grouped.get("python-worker-restart", [])
    if worker_paths:
        execution, denial = port_action_execution(role)
        policy = python_worker_mutation_policy(root)
        if role != "worker" and not policy["mutable"]:
            execution = "denied"
            denial = {
                "reason": str(policy["reason"]),
                "next": "use the owner path " + RATIONALE_HUB_OWNER + " after coordinator review",
            }
        worker = action_base(
            "python-worker-isolated-restart", "python-worker", "worker-restart", worker_paths)
        worker.update({
            "tool": PYTHON_WORKER_CTL,
            "helperPresent": policy["helperPresent"],
            "ownerFallback": RATIONALE_HUB_OWNER,
            "mutationPolicy": {"port": 18310, "mutable": policy["mutable"], "reason": policy["reason"]},
            "precheckCommand": [
                "python", "-B", PYTHON_WORKER_CTL, "status", "--port", "18310",
                "--health-url", "http://127.0.0.1:18310/healthz",
            ],
            "command": [
                "python", "-B", PYTHON_WORKER_CTL, "restart", "--port", "18310",
                "--health-url", "http://127.0.0.1:18310/healthz",
                "--cmd-contains", "hub_server.py", "--cmd-contains", "rationale_hub",
                "--log-dir", "var/python-workerctl", "--label", "rationale-hub",
                "--", "python", "-B", "scripts/rationale_hub/hub_server.py",
            ],
            "runtimeIdentityRequired": ["--pid", "--create-time"],
            "ports": [18310],
            "verify": "Restart only the verified rationale-hub worker and verify /healthz; Spring is untouched.",
        })
        worker["mutatesPort"] = True
        worker["execution"] = execution
        if denial:
            worker["denial"] = denial
            if role == "worker":
                worker["delegation"] = {
                    "tool": "scripts/central_exec_coordinator.py",
                    "action": "enqueue-verify",
                    "command": delegation_command(
                        worker_id, worker_paths, "python-worker isolated restart rationale-hub"),
                }
        actions.append(worker)

    static_paths = grouped.get("static-sync", [])
    if static_paths:
        static = action_base(
            "static-sync-hmr-check", "spring-static", "static-verify", static_paths)
        static.update({
            "tool": "scripts/port_aware_reload.ps1",
            "owner": "scripts/dev_reload_watch.ps1",
            "mode": "verify-after-spring-refresh" if spring_paths else "static-sync-check",
            "command": [
                "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                "scripts/port_aware_reload.ps1", "-Paths", *static_paths, "-Json",
            ],
            "springRestart": False,
            "verify": "Confirm the owned served overlay, asset hash and browser behavior.",
        })
        if spring_paths:
            static["dependsOn"] = [
                "vibe-chat-refresh-dev" if target == "dev" else "chat-patch-verify-cycle-main"
            ]
        actions.append(static)

    next_paths = grouped.get("next-hmr", [])
    if next_paths:
        next_action = action_base("next-hmr-check", "next-dev", "hmr-verify", next_paths)
        next_action.update({
            "tool": "frontend/package.json",
            "command": [],
            "springRestart": False,
            "execution": "manual-verify",
            "verify": "Verify browser HMR on the owned Next dev server; zero Spring restart.",
        })
        actions.append(next_action)

    return sorted(actions, key=lambda item: (item["order"], item["id"]))


def build_plan(changed_paths: Sequence[str], *, target: str = "dev",
               role: str = "", worker_id: str = "scoped-reload-router",
               root: Path = ROOT, dry_run: bool = True,
               build_host_id: str = "", project_cache_dir: str = "",
               env: dict | None = None) -> dict:
    if target not in ("dev", "main"):
        raise ValueError("target must be 'dev' or 'main'")
    root = Path(root).resolve()
    rows = [classify_path(raw, root) for raw in changed_paths]
    resolved_role = detect_role(env, role)
    scope_status = "declared" if changed_paths else "undeclared"
    if any(row.status == "invalid" for row in rows):
        scope_status = "input-path-blocked"

    has_spring_impact = any(row.impact == "SPRING" for row in rows)
    has_error = any(row.impact == "UNKNOWN" for row in rows)
    has_static_impact = any(row.impact == "STATIC" for row in rows)
    tier = "SPRING" if has_spring_impact else "UNKNOWN" if has_error else "STATIC" if has_static_impact else "NONE"

    actions = [] if scope_status == "input-path-blocked" else build_actions(
        rows, target=target, role=resolved_role, worker_id=worker_id, root=root,
        build_host_id=build_host_id, project_cache_dir=project_cache_dir)

    service_ids = []
    restart_ids = []
    static_lanes = []
    for row in rows:
        if row.decision == "spring-scoped-reload":
            service_ids.append("meta-display-spring")
            restart_ids.append("meta-display-spring")
        elif row.decision == "static-sync":
            if "g2-display" in row.path.lower().split("/"):
                service_ids.append("g2-display-static")
                static_lanes.append("g2-display-static")
            else:
                service_ids.append("meta-display-spring")

    warnings = []
    if any(item.get("tool") == PYTHON_WORKER_CTL and item.get("helperPresent") is False
           for item in actions):
        warnings.append(
            "python-worker-ctl-missing: plan routes the isolated restart "
            "but the controller helper is absent")

    return {
        "schema": SCHEMA,
        "target": target,
        "role": resolved_role,
        "dryRun": bool(dry_run),
        "scopeStatus": scope_status,
        "tier": tier,
        "inputs": [asdict(row) for row in rows],
        "executionLanes": unique_in_order(row.lane for row in rows),
        "serviceIds": sorted(set(service_ids)),
        "restartServiceIds": sorted(set(restart_ids)),
        "staticLanes": sorted(set(static_lanes)),
        "actions": actions,
        "warnings": warnings,
        "denials": [
            {"action": item["id"], **item["denial"]}
            for item in actions if item.get("denial")
        ],
        "counts": {
            "inputs": len(rows),
            "inScopeInputs": sum(row.status == "in-scope" for row in rows),
            "ignored": sum(row.status == "ignored" for row in rows),
            "invalid": sum(row.status == "invalid" for row in rows),
            "actions": len(actions),
            "portMutatingActions": sum(bool(item.get("mutatesPort")) for item in actions),
            "deniedActions": sum(item.get("execution") == "denied" for item in actions),
        },
    }


def default_runner(argv: Sequence[str], cwd: Path) -> dict:
    try:
        proc = subprocess.run(
            [str(part) for part in argv], cwd=str(cwd), capture_output=True,
            encoding="utf-8", errors="replace", timeout=900,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return {"exit": proc.returncode, "stdout": proc.stdout or "", "stderr": proc.stderr or ""}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"exit": -1, "stdout": "", "stderr": type(exc).__name__}


def runner_result(runner: Callable, argv: Sequence[str], cwd: Path) -> dict:
    raw = runner([str(part) for part in argv], cwd)
    if isinstance(raw, dict):
        return {
            "exit": int(raw.get("exit", raw.get("returncode", -1))),
            "stdout": str(raw.get("stdout") or ""),
            "stderr": str(raw.get("stderr") or ""),
        }
    return {
        "exit": int(getattr(raw, "returncode", -1)),
        "stdout": str(getattr(raw, "stdout", "") or ""),
        "stderr": str(getattr(raw, "stderr", "") or ""),
    }


def execute_plan(plan: dict, *, runner: Callable | None = None,
                 root: Path = ROOT) -> dict:
    runner = default_runner if runner is None else runner
    results = []
    selectors: list[str] = []
    executed = 0
    failed = 0
    delegated = 0
    skipped = 0
    dry_run = bool(plan.get("dryRun"))
    statuses: dict[str, str] = {}

    for action in plan.get("actions", []):
        action_id = str(action.get("id") or "")
        command = [str(part) for part in action.get("command") or []]
        if dry_run:
            results.append({"action": action_id, "status": "skipped", "reason": "dry-run"})
            statuses[action_id] = "skipped"
            skipped += 1
            continue
        unmet = [(dep, statuses.get(dep, "missing")) for dep in action.get("dependsOn", [])
                 if statuses.get(dep) != "ok"]
        if unmet:
            dep, state = unmet[0]
            reason = "dependency-delegated" if state == "delegated" else "dependency-not-ok:" + dep
            results.append({"action": action_id, "status": "skipped", "reason": reason})
            statuses[action_id] = "skipped"
            skipped += 1
            continue
        if action.get("execution") == "denied":
            delegation = action.get("delegation") or {}
            delegation_cmd = [str(part) for part in delegation.get("command") or []]
            if not delegation_cmd:
                results.append({"action": action_id, "status": "denied", "reason": PORT_GUARD_REASON})
                statuses[action_id] = "denied"
                failed += 1
                continue
            outcome = runner_result(runner, delegation_cmd, root)
            executed += 1
            status = "delegated" if outcome["exit"] == 0 else "delegation-failed"
            if outcome["exit"] == 0:
                delegated += 1
            else:
                failed += 1
            results.append({
                "action": action_id, "status": status, "directCommandExecuted": False,
                "delegationExit": outcome["exit"], "stderr": outcome["stderr"][-500:],
            })
            statuses[action_id] = status
            continue
        if not command:
            results.append({"action": action_id, "status": "skipped", "reason": "no-command-manual-verify"})
            statuses[action_id] = "manual-verify"
            skipped += 1
            continue
        if action.get("helperPresent") is False:
            results.append({"action": action_id, "status": "failed", "reason": "helper-missing"})
            statuses[action_id] = "failed"
            failed += 1
            continue
        if action_id == "chat-patch-verify-cycle-main":
            # Plans can be executed more than once. Allocate the cache at dispatch.
            cache = root / "var/chat-vibe-refresh/project-caches" / uuid.uuid4().hex
            command.extend(("--project-cache-dir", str(cache)))
        if action.get("inputFrom") and selectors:
            flag = str(action["inputFrom"].get("argvFlag") or "--test")
            for selector in selectors:
                command.extend((flag, selector))
        outcome = runner_result(runner, command, root)
        executed += 1
        row = {"action": action_id, "status": "ok" if outcome["exit"] == 0 else "failed",
               "exit": outcome["exit"], "stderr": outcome["stderr"][-500:]}
        if outcome["exit"] != 0:
            failed += 1
        if action_id == "java-scoped-test-picker" and outcome["exit"] == 0:
            try:
                picked = json.loads(outcome["stdout"])
                raw_selectors = [str(item.get("fqcn")) for item in picked.get("selectedTests", [])
                                 if item.get("fqcn")]
                selectors = [item for item in raw_selectors if SELECTOR_RE.fullmatch(item)]
                row["selectedTests"] = len(selectors)
                if len(selectors) != len(raw_selectors):
                    row["status"] = "failed"
                    row["reason"] = "invalid-test-selector"
                    selectors = []
                    failed += 1
            except ValueError:
                row["status"] = "failed"
                row["reason"] = "picker-output-not-json"
                failed += 1
        statuses[action_id] = str(row["status"])
        results.append(row)

    return {
        "schema": SCHEMA + ".execution",
        "ok": failed == 0,
        "dryRun": dry_run,
        "executedCount": executed,
        "skippedCount": skipped,
        "delegatedCount": delegated,
        "failedCount": failed,
        "results": results,
    }


def read_path_file(path: str) -> list[str]:
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ValueError("cannot read path file: " + str(exc)) from exc
    return [line.strip() for line in text.splitlines()
            if line.strip() and not line.lstrip().startswith("#")]


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="*", help="changed repo-relative paths")
    parser.add_argument("--path-file", action="append", default=[],
                        help="UTF-8 newline-delimited changed-path file; repeatable")
    parser.add_argument("--target", choices=("dev", "main"), default="dev")
    parser.add_argument("--role", choices=("worker", "coordinator"), default="")
    parser.add_argument("--worker-id", default="scoped-reload-router")
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--build-host-id", default="")
    parser.add_argument("--project-cache-dir", default="")
    parser.add_argument("--dry-run", dest="dry_run", action="store_true", default=True)
    parser.add_argument("--execute", dest="dry_run", action="store_false",
                        help="execute planned commands; worker port mutations remain delegated")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    paths = list(args.paths)
    try:
        for path_file in args.path_file:
            paths.extend(read_path_file(path_file))
        plan = build_plan(
            paths, target=args.target, role=args.role, worker_id=args.worker_id,
            root=Path(args.root), dry_run=args.dry_run,
            build_host_id=args.build_host_id.strip(),
            project_cache_dir=args.project_cache_dir,
        )
    except ValueError as exc:
        print("scoped_reload_router: " + str(exc), file=sys.stderr)
        return 2
    if not paths:
        print("scoped_reload_router: at least one changed path is required", file=sys.stderr)
        return 2
    if args.dry_run:
        print(json.dumps(plan, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    execution = execute_plan(plan, root=Path(args.root).resolve())
    output = dict(plan)
    output["executionResult"] = execution
    print(json.dumps(output, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if execution["ok"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
