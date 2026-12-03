#!/usr/bin/env python3
"""Grok CLI 1.0.92 provider adapter over central_exec_coordinator.py and cli_subagent_interface.py.

Supports Windows non-interactive read-only (plan + Read,Grep,Glob + pre/post workspace diff guard),
bounded edit (central_exec_coordinator claim-edit/release-edit + preimage/postimage SHA-256),
parallel-run, session-id/resume/fork, managed-agent-handoff.v1, and 1-step toggle.
Stdlib only; Windows cp949-safe.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from typing import Any

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from cli_subagent_interface import (  # noqa: E402
    ErrorClass,
    ProviderHealthSnapshot,
    SubagentProviderAdapter,
    SubagentRunReceipt,
    SubagentTaskSpec,
)
import grok_cli_policy as policy  # noqa: E402
import grok_subagent_receipt as receipt_mod  # noqa: E402

COORD_SCRIPT = SCRIPT_DIR / "central_exec_coordinator.py"
DEFAULT_STORE = REPO_ROOT / "var" / "central-coord"
DEFAULT_RUNS_DIR = REPO_ROOT / "var" / "grok-subagent-runs"
DEFAULT_MAX_TURNS = 20
DEFAULT_TIMEOUT_SEC = 300
_CREATION_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_INPROC_LOCK = threading.Lock()
_INPROC_ACTIVE: dict[str, int] = {}
_SLOT_FS_LOCK = threading.Lock()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_id(raw: str, default: str = "grok-worker") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._:-]+", "-", (raw or "").strip()).strip("-.")
    return (cleaned or default)[:64]


def _norm_rel_path(raw: str, project: Path) -> str:
    s = str(raw or "").strip().replace("\\", "/")
    if not s:
        raise ValueError("empty_path")
    cand = Path(s)
    root = project.resolve()
    if cand.is_absolute():
        rel = cand.resolve().relative_to(root).as_posix()
    else:
        rel = (root / cand).resolve().relative_to(root).as_posix()
    low = "/" + rel.lower() + "/"
    if rel == ".git" or "/.git/" in low or re.search(r"(?i)(?:^|/)(\.env|auth\.json|.*secret.*)", rel):
        raise ValueError(f"protected_or_secret_path:{rel}")
    return rel


def _paths_overlap(a: str, b: str) -> bool:
    na = a.strip("/").lower()
    nb = b.strip("/").lower()
    return bool(na and nb and (na == nb or na.startswith(nb + "/") or nb.startswith(na + "/")))


def _sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def _snapshot_hashes(project: Path, rel_paths: list[str]) -> dict[str, str | None]:
    return {rel: _sha256_file(project / rel) for rel in rel_paths}


def _git_status_snapshot(project: Path) -> dict[str, str] | None:
    """Capture tracked+untracked worktree fingerprint to prove zero mutations on read-only runs."""
    if not (project / ".git").exists():
        return None
    try:
        proc = subprocess.run(
            ["git", "--no-optional-locks", "status", "--porcelain=v1", "-uall"],
            cwd=str(project),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=_CREATION_FLAGS,
        )
        if proc.returncode != 0:
            return None
        entries: dict[str, str] = {}
        for line in proc.stdout.splitlines():
            if len(line) < 4:
                continue
            status = line[:2]
            rel = line[3:].strip().strip('"').replace("\\", "/")
            entries[rel] = f"{status}:{_sha256_file(project / rel) or 'missing'}"
        return entries
    except (OSError, subprocess.SubprocessError):
        return None


def _run_coord(args: list[str], store: Path) -> dict[str, Any]:
    cmd = [sys.executable, "-B", str(COORD_SCRIPT), *args, "--store", str(store)]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(REPO_ROOT),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            creationflags=_CREATION_FLAGS,
        )
        out = (proc.stdout or "").strip()
        if out:
            data = json.loads(out.splitlines()[-1]) if not out.startswith("{") else json.loads(out)
            if isinstance(data, dict):
                data.setdefault("exit", proc.returncode)
                return data
        return {"ok": False, "status": "error", "reason": proc.stderr or f"exit_{proc.returncode}"}
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return {"ok": False, "status": "error", "reason": f"coord_error:{type(exc).__name__}"}


def _pid_is_alive(pid: int) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        k32 = ctypes.windll.kernel32
        handle = k32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        try:
            code = ctypes.c_uint(0)
            if k32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return code.value == 259
            return True
        finally:
            k32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _slots_dir(project: Path) -> Path:
    key = hashlib.sha256(str(project.resolve()).lower().encode("utf-8")).hexdigest()[:16]
    d = Path(tempfile.gettempdir()) / "awx-grok-slots" / key
    d.mkdir(parents=True, exist_ok=True)
    return d


def _acquire_slot(project: Path, *, cap: int, worker: str, run_id: str, ttl_sec: int = 300) -> dict[str, Any] | None:
    key = str(project.resolve()).lower()
    with _INPROC_LOCK:
        cur = _INPROC_ACTIVE.get(key, 0)
        if cur >= cap:
            return None
        _INPROC_ACTIVE[key] = cur + 1
    token = f"{os.getpid()}-{uuid.uuid4().hex[:10]}"
    sdir = _slots_dir(project)
    now_ep = time.time()
    payload = json.dumps({"token": token, "pid": os.getpid(), "worker": worker, "runId": run_id,
                          "expiresEpoch": now_ep + max(60, ttl_sec)})
    with _SLOT_FS_LOCK:
        for idx in range(cap):
            spath = sdir / f"slot-{idx}.lock"
            if spath.exists():
                try:
                    meta = json.loads(spath.read_text(encoding="utf-8", errors="replace"))
                    exp = float(meta.get("expiresEpoch") or 0)
                    owner = int(meta.get("pid") or 0)
                    if (exp > 0 and now_ep >= exp) or (owner > 0 and owner != os.getpid() and not _pid_is_alive(owner)):
                        spath.unlink(missing_ok=True)
                    else:
                        continue
                except (OSError, ValueError, TypeError):
                    continue
            try:
                with spath.open("x", encoding="utf-8") as fh:
                    fh.write(payload)
                    fh.flush()
                return {"key": key, "slotPath": spath, "token": token}
            except FileExistsError:
                continue
    with _INPROC_LOCK:
        rem = max(0, _INPROC_ACTIVE.get(key, 1) - 1)
        if rem:
            _INPROC_ACTIVE[key] = rem
        else:
            _INPROC_ACTIVE.pop(key, None)
    return None


def _release_slot(slot: dict[str, Any] | None) -> None:
    if not slot:
        return
    spath = slot.get("slotPath")
    token = slot.get("token")
    if isinstance(spath, Path):
        with _SLOT_FS_LOCK:
            try:
                if spath.is_file():
                    meta = json.loads(spath.read_text(encoding="utf-8", errors="replace"))
                    if meta.get("token") == token:
                        spath.unlink(missing_ok=True)
            except (OSError, ValueError):
                pass
    key = str(slot.get("key") or "")
    if key:
        with _INPROC_LOCK:
            rem = max(0, _INPROC_ACTIVE.get(key, 1) - 1)
            if rem:
                _INPROC_ACTIVE[key] = rem
            else:
                _INPROC_ACTIVE.pop(key, None)


def build_grok_cli_argv(
    *,
    executable: str,
    brief_path: Path,
    project: Path,
    access: str,
    model: str,
    max_turns: int,
    output_format: str = "json",
    effort: str = "",
    session_id: str = "",
    resume: bool = False,
    fork_session: bool = False,
) -> list[str]:
    """Build exact Grok CLI 1.0.92 non-interactive argv for Windows/POSIX."""
    is_ro = access != "edit"
    argv = [
        executable,
        "--no-auto-update",
        "--prompt-file", str(brief_path),
        "--cwd", str(project),
        "--output-format", output_format,
        "--max-turns", str(max(1, int(max_turns))),
        "--permission-mode", "plan" if is_ro else "bypassPermissions",
        "--no-memory",
        "--no-subagents",
        "-m", model,
    ]
    if not is_ro:
        argv.append("--always-approve")
    if effort:
        argv.extend(["--reasoning-effort", effort])
    if resume:
        if session_id:
            argv.extend(["--resume", session_id])
        else:
            argv.append("--resume")
        if fork_session:
            argv.append("--fork-session")
    elif session_id:
        argv.extend(["--session-id", session_id])
    if is_ro:
        if os.name != "nt":
            argv.extend(["--sandbox", "read-only"])
        argv.extend([
            "--disable-web-search",
            "--tools", ",".join(policy.READ_ONLY_TOOLS),
            "--deny", "Write",
        ])
    return argv


def run_task(
    *,
    task: str,
    project: Path = REPO_ROOT,
    access: str = "read-only",
    allowed_paths: list[str] | None = None,
    worker: str = "",
    commander: str = "antigravity",
    model: str = "",
    effort: str = "",
    max_turns: int = DEFAULT_MAX_TURNS,
    timeout: int = DEFAULT_TIMEOUT_SEC,
    session_id: str = "",
    resume: bool = False,
    fork_session: bool = False,
    out_dir: Path | None = None,
    store: Path = DEFAULT_STORE,
    dry_run: bool = False,
    replaces_run_id: str = "",
) -> dict[str, Any]:
    """Execute one Grok CLI subagent task with full policy, ownership, and verification guards."""
    project = project.resolve()
    acc = "edit" if str(access).strip().lower() == "edit" else "read-only"
    run_id = f"grok-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    worker_id = _safe_id(worker or f"{commander}-{run_id}")
    run_dir = (out_dir or (DEFAULT_RUNS_DIR / run_id)).resolve()

    roles = policy.grok_roles_state(project)
    if not roles["enabled"]:
        return {
            "ok": False, "provider": "grok", "runId": run_id, "commander": commander,
            "state": "BLOCKED", "errorClass": ErrorClass.EXECUTION_ERROR.value,
            "reason": "grok_subagent_disabled", "providerAttempts": 0,
        }
    sunset = policy.evaluate_grok_cli_sunset(roles=roles, root=project)
    if not resume and sunset["autoDisabled"]:
        return {
            "ok": False, "provider": "grok", "runId": run_id, "commander": commander,
            "state": "BLOCKED", "errorClass": ErrorClass.EXECUTION_ERROR.value,
            "reason": policy.GROK_CLI_SUNSET_REASON,
            "sunsetCutoffKst": sunset["sunsetCutoffKst"],
            "replacementOrder": sunset["replacementOrder"],
            "retrySafe": False,
            "providerAttempts": 0,
        }
    if acc == "edit" and not roles["allowEdit"]:
        return {
            "ok": False, "provider": "grok", "runId": run_id, "commander": commander,
            "state": "BLOCKED", "errorClass": ErrorClass.SCOPE_CONFLICT.value,
            "reason": "grok_edit_disabled", "providerAttempts": 0,
        }

    groq_ok, groq_reason = policy.check_groq_prohibition(prompt=task, model=model)
    if not groq_ok:
        return {
            "ok": False, "provider": "grok", "runId": run_id, "commander": commander,
            "state": "BLOCKED", "errorClass": ErrorClass.GROQ_API_FORBIDDEN.value,
            "reason": groq_reason, "providerAttempts": 0,
        }

    model_ok, model_reason, resolved_model = policy.check_model_policy(model, roles=roles)
    if not model_ok:
        err_cls = ErrorClass.GROQ_API_FORBIDDEN if "groq" in model_reason else ErrorClass.BILLING_BLOCKED
        return {
            "ok": False, "provider": "grok", "runId": run_id, "commander": commander,
            "state": "BLOCKED", "errorClass": err_cls.value,
            "reason": model_reason, "providerAttempts": 0,
        }

    rel_paths: list[str] = []
    if acc == "edit":
        if not allowed_paths:
            return {
                "ok": False, "provider": "grok", "runId": run_id, "commander": commander,
                "state": "BLOCKED", "errorClass": ErrorClass.SCOPE_CONFLICT.value,
                "reason": "edit_requires_allowed_paths", "providerAttempts": 0,
            }
        try:
            rel_paths = sorted({_norm_rel_path(p, project) for p in allowed_paths})
        except (ValueError, RuntimeError) as exc:
            return {
                "ok": False, "provider": "grok", "runId": run_id, "commander": commander,
                "state": "BLOCKED", "errorClass": ErrorClass.SCOPE_CONFLICT.value,
                "reason": str(exc), "providerAttempts": 0,
            }

    probe = policy.probe_grok_cli(project, allow_sunset_resume=True) if resume else policy.probe_grok_cli(project)
    if not probe.get("ok"):
        cls = ErrorClass.RATE_LIMIT if probe.get("reason") == "rate_limited" else ErrorClass.AUTH_ERROR
        if not probe.get("installed"):
            cls = ErrorClass.EXECUTION_ERROR
        return {
            "ok": False, "provider": "grok", "runId": run_id, "commander": commander,
            "state": "BLOCKED", "errorClass": cls.value,
            "reason": str(probe.get("reason") or "grok_unavailable"), "providerAttempts": 0,
        }

    run_dir.mkdir(parents=True, exist_ok=True)
    brief_text = task.strip()
    if acc == "read-only":
        brief_text += (
            "\n\n## Read-only containment\n"
            "Do NOT modify, create, or delete any files. Use read-only inspection only.\n"
        )
    else:
        brief_text += (
            "\n\n## Bounded edit scope\n"
            f"Allowed files ONLY: {', '.join(rel_paths)}. Do NOT touch any other file or run git write commands.\n"
        )
    brief_path = run_dir / "BRIEF.txt"
    brief_path.write_text(brief_text, encoding="utf-8")

    argv = build_grok_cli_argv(
        executable=str(probe["cli"]),
        brief_path=brief_path,
        project=project,
        access=acc,
        model=resolved_model,
        max_turns=max_turns,
        effort=effort,
        session_id=session_id,
        resume=resume,
        fork_session=fork_session,
    )
    if dry_run:
        return {
            "ok": True, "dryRun": True, "provider": "grok", "runId": run_id,
            "commander": commander, "access": acc, "allowedPaths": rel_paths,
            "model": resolved_model, "argv": argv, "runDir": str(run_dir),
            "providerAttempts": 0,
        }

    slot = _acquire_slot(project, cap=roles["maxConcurrent"], worker=worker_id, run_id=run_id, ttl_sec=timeout + 60)
    if slot is None:
        return {
            "ok": False, "provider": "grok", "runId": run_id, "commander": commander,
            "state": "PENDING", "errorClass": ErrorClass.RATE_LIMIT.value,
            "reason": "grok_concurrency_cap_reached", "providerAttempts": 0,
        }

    claim_gen: int | None = None
    claimed = False
    preimages = _snapshot_hashes(project, rel_paths) if acc == "edit" else {}
    git_before = _git_status_snapshot(project)
    stdout_text = ""
    stderr_text = ""
    exit_code: int | None = None
    timed_out = False
    exit_confirmed = False
    env = policy.build_isolated_grok_env(project)
    iso_ok, iso_reason = policy.check_groq_prohibition(argv=argv, env=env)
    if not iso_ok:
        _release_slot(slot)
        return {
            "ok": False, "provider": "grok", "runId": run_id, "commander": commander,
            "state": "BLOCKED", "errorClass": ErrorClass.GROQ_API_FORBIDDEN.value,
            "reason": iso_reason, "providerAttempts": 0,
        }

    try:
        if acc == "edit":
            c_args = ["claim-edit", "--worker", worker_id, "--run-id", run_id, "--ttl-sec", str(max(120, timeout + 60))]
            for p in rel_paths:
                c_args.extend(["--path", p])
            claim_res = _run_coord(c_args, store)
            if claim_res.get("status") != "claimed":
                return {
                    "ok": False, "provider": "grok", "runId": run_id, "commander": commander,
                    "state": "BLOCKED", "errorClass": ErrorClass.SCOPE_CONFLICT.value,
                    "reason": f"claim_{claim_res.get('status')}:{claim_res.get('reason') or ''}",
                    "providerAttempts": 0,
                }
            claimed = True
            claim_gen = (claim_res.get("claim") or {}).get("generation")

        proc = subprocess.Popen(
            argv,
            cwd=str(project),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_CREATION_FLAGS,
        )
        try:
            stdout_text, stderr_text = proc.communicate(timeout=max(10, int(timeout)))
            exit_code = proc.returncode
            exit_confirmed = True
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            try:
                stdout_text, stderr_text = proc.communicate(timeout=5)
                exit_confirmed = proc.poll() is not None
            except subprocess.TimeoutExpired:
                exit_confirmed = False
    finally:
        if claimed:
            r_args = ["release-edit", "--worker", worker_id, "--run-id", run_id]
            if claim_gen is not None:
                r_args.extend(["--claim-gen", str(claim_gen)])
            _run_coord(r_args, store)
        _release_slot(slot)

    (run_dir / "stdout.json").write_text(stdout_text, encoding="utf-8", errors="replace")
    (run_dir / "stderr.txt").write_text(stderr_text, encoding="utf-8", errors="replace")

    parsed = receipt_mod.parse_grok_output(stdout_text, stderr_text)
    postimages = _snapshot_hashes(project, rel_paths) if acc == "edit" else {}
    changed_files = [
        {"path": p, "preimageSha256": preimages[p], "sha256": postimages[p]}
        for p in rel_paths
        if preimages.get(p) != postimages.get(p)
    ]

    ro_verified = False
    extra_reason = ""
    git_after = _git_status_snapshot(project)
    if acc == "read-only":
        if git_before is not None and git_after is not None:
            ignored_prefixes = ("var/", "data/agent-handoff/", "__patch_drop__/")
            claimed_paths: set[str] = set()
            coord_doc = {}
            coord_state = Path(store) / "state.json"
            if coord_state.is_file():
                try:
                    coord_doc = json.loads(coord_state.read_text(encoding="utf-8-sig"))
                except (OSError, ValueError):
                    coord_doc = {}
            for claim in (coord_doc.get("claims") or []):
                if isinstance(claim, dict):
                    for cp in (claim.get("paths") or []):
                        claimed_paths.add(str(cp).strip().replace("\\", "/").lower())

            def _scoped_git(snap: dict[str, str]) -> dict[str, str]:
                return {
                    k: v for k, v in snap.items()
                    if not k.lower().startswith(ignored_prefixes)
                    and k.lower() not in claimed_paths
                }

            ro_verified = (_scoped_git(git_before) == _scoped_git(git_after))
            if not ro_verified:
                extra_reason = "read_only_mutation_detected"
        else:
            ro_verified = False
            extra_reason = "read_only_verification_unavailable"
    elif git_before is not None and git_after is not None:
        allowed_set = set(rel_paths)
        changed_keys = {k for k in set(git_before) | set(git_after) if git_before.get(k) != git_after.get(k)}
        out_of_scope = [k for k in changed_keys if k not in allowed_set]
        if out_of_scope:
            extra_reason = "out_of_scope_mutation_detected"

    err_cls, http_status, retry_safe, fail_reason = receipt_mod.classify_grok_failure(
        exit_code=exit_code,
        stdout=stdout_text,
        stderr=stderr_text,
        timed_out=timed_out,
        exit_confirmed=exit_confirmed,
        is_error=bool(parsed.get("isError")),
        reason=extra_reason,
    )
    if parsed.get("isError") and err_cls == ErrorClass.NONE:
        err_cls, http_status, retry_safe, fail_reason = receipt_mod.classify_grok_failure(
            exit_code=1,
            stdout=parsed.get("errorText") or stdout_text,
            stderr=stderr_text,
            exit_confirmed=exit_confirmed,
            reason=parsed.get("errorText") or "grok_result_error",
        )

    ok = (
        err_cls == ErrorClass.NONE
        and exit_code == 0
        and exit_confirmed
        and (acc == "edit" or ro_verified)
    )
    state = "DONE" if ok else ("DELIVERY_UNKNOWN" if err_cls == ErrorClass.REMOTE_STATE_UNKNOWN else "FAILED")
    packet = receipt_mod.build_sol_evidence_packet(
        run_id=run_id,
        commander=commander,
        provider="grok",
        status=state,
        summary=parsed.get("text") or fail_reason or "completed",
        changed_files=changed_files,
        session_id=parsed.get("sessionId") or session_id,
        models=parsed.get("models") or [resolved_model],
        error_class=err_cls,
    )
    receipt = {
        "ok": ok,
        "provider": "grok",
        "runId": run_id,
        "worker": worker_id,
        "commander": commander,
        "access": acc,
        "state": state,
        "exit": exit_code,
        "exitConfirmed": exit_confirmed,
        "httpStatus": http_status,
        "errorClass": err_cls.value,
        "retrySafe": retry_safe,
        "reason": fail_reason,
        "model": resolved_model,
        "observedModels": parsed.get("models") or [],
        "sessionId": parsed.get("sessionId") or session_id,
        "requestId": parsed.get("requestId") or "",
        "stopReason": parsed.get("stopReason") or "",
        "summary": parsed.get("text") or "",
        "usage": parsed.get("usage"),
        "billing": {
            "authSource": "grok.com_oauth",
            "xaiApiKeyAllowed": roles["allowXaiApiKey"],
            "groqApiBlocked": True,
            "telemetryCostUsd": parsed.get("totalCostUsd"),
        },
        "allowedPaths": rel_paths,
        "preimages": preimages,
        "postimages": postimages,
        "changedFiles": changed_files,
        "readOnlyVerified": ro_verified,
        "claimGen": claim_gen,
        "replacesRunId": replaces_run_id,
        "providerAttempts": 1,
        "runDir": str(run_dir),
        "evidencePacket": packet,
        "recordedAtUtc": _utc_now(),
    }
    (run_dir / "receipt.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return receipt


def run_parallel_tasks(
    tasks: list[dict[str, Any]],
    *,
    concurrency: int = 2,
    project: Path = REPO_ROOT,
    store: Path = DEFAULT_STORE,
    out_dir: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Run file-disjoint Grok CLI tasks concurrently, halting waves on 401/403/429/Groq errors."""
    project = project.resolve()
    roles = policy.grok_roles_state(project)
    cap = roles["maxConcurrent"]
    req = max(1, int(concurrency))
    if req > cap:
        return {"ok": False, "reason": "concurrency_exceeds_cap", "maxConcurrent": cap, "results": []}

    claimed_edits: list[tuple[str, str]] = []
    for idx, t in enumerate(tasks):
        acc = "edit" if str(t.get("access") or "read-only").lower() == "edit" else "read-only"
        if acc != "edit":
            continue
        wid = str(t.get("worker") or f"w{idx}")
        paths = t.get("allowed_paths") or []
        if not paths:
            return {"ok": False, "reason": f"task[{idx}]_edit_requires_allowed_paths", "results": []}
        for raw_p in paths:
            rel = _norm_rel_path(str(raw_p), project)
            for pw, pp in claimed_edits:
                if _paths_overlap(rel, pp):
                    return {"ok": False, "reason": "scope_overlap", "workers": [pw, wid], "path": rel, "results": []}
            claimed_edits.append((wid, rel))

    batch_id = f"grok-batch-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    batch_dir = (out_dir or (DEFAULT_RUNS_DIR / batch_id)).resolve()
    results: list[dict[str, Any]] = []
    halted_reason = ""
    non_retry = {
        ErrorClass.AUTH_ERROR.value,
        ErrorClass.RATE_LIMIT.value,
        ErrorClass.GROQ_API_FORBIDDEN.value,
        ErrorClass.BILLING_BLOCKED.value,
    }

    for start in range(0, len(tasks), req):
        if halted_reason:
            break
        wave = tasks[start : start + req]
        with ThreadPoolExecutor(max_workers=req) as pool:
            futs = [
                pool.submit(
                    run_task,
                    task=str(t.get("task") or t.get("goal") or ""),
                    project=project,
                    access=str(t.get("access") or "read-only"),
                    allowed_paths=list(t.get("allowed_paths") or []),
                    worker=str(t.get("worker") or f"w{start + idx + 1}"),
                    commander=str(t.get("commander") or "antigravity"),
                    model=str(t.get("model") or ""),
                    max_turns=int(t.get("max_turns") or DEFAULT_MAX_TURNS),
                    timeout=int(t.get("timeout") or DEFAULT_TIMEOUT_SEC),
                    out_dir=batch_dir / _safe_id(str(t.get("worker") or f"w{start + idx + 1}")),
                    store=store,
                    dry_run=dry_run,
                )
                for idx, t in enumerate(wave)
            ]
            for fut in futs:
                res = fut.result()
                results.append(res)
                if res.get("errorClass") in non_retry:
                    halted_reason = str(res.get("reason") or res.get("errorClass"))

    return {
        "ok": (not halted_reason) and all(r.get("ok") for r in results) and len(results) == len(tasks),
        "batchId": batch_id,
        "totalTasks": len(tasks),
        "executed": len(results),
        "succeeded": sum(1 for r in results if r.get("ok")),
        "haltedReason": halted_reason or None,
        "results": results,
    }


def export_handoff(
    *,
    task_id: str,
    from_agent: str,
    to_agent: str,
    replaces_run_id: str,
    goal: str,
    acceptance: list[str],
    allowed_paths: list[str],
    project: Path = REPO_ROOT,
    context: str = "",
    verified_facts: list[str] | None = None,
    out_file: Path | None = None,
) -> dict[str, Any]:
    project = project.resolve()
    rel_paths = sorted({_norm_rel_path(p, project) for p in allowed_paths})
    preimages = _snapshot_hashes(project, rel_paths)
    compressed = receipt_mod.compress_handoff_context(
        old_run_id=replaces_run_id,
        goal=goal,
        reason=f"handoff:{from_agent}->{to_agent}",
        verified_facts=verified_facts,
        remaining_acceptance=acceptance,
        preimages=preimages,
    )
    if context:
        compressed = (compressed + "\n" + policy.redact_grok_text(context, limit=300))[:1200]
    packet = {
        "schema": "managed-agent-handoff.v1",
        "task": task_id,
        "fromAgent": from_agent,
        "owner": to_agent,
        "replaces": replaces_run_id,
        "createdAtUtc": _utc_now(),
        "worktree": str(project),
        "goal": goal,
        "context": compressed,
        "acceptance": [str(a) for a in acceptance if str(a).strip()],
        "allowedPaths": rel_paths,
        "preimageSha256": preimages,
    }
    if out_file is not None:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text(json.dumps(packet, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        packet["packetPath"] = str(out_file)
    return {"ok": True, "packet": packet}


def import_handoff(packet_path: Path, project: Path = REPO_ROOT) -> dict[str, Any]:
    project = project.resolve()
    try:
        packet = json.loads(packet_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        return {"ok": False, "reason": f"packet_unreadable:{exc}"}
    if not isinstance(packet, dict) or packet.get("schema") != "managed-agent-handoff.v1":
        return {"ok": False, "reason": "invalid_handoff_schema"}
    if not packet.get("replaces"):
        return {"ok": False, "reason": "missing_replaces_run_id"}
    pre = packet.get("preimageSha256") or {}
    if not isinstance(pre, dict):
        return {"ok": False, "reason": "invalid_preimages"}
    drifted = []
    for raw_p, expected in pre.items():
        try:
            rel = _norm_rel_path(str(raw_p), project)
        except ValueError as exc:
            return {"ok": False, "reason": f"invalid_path:{exc}"}
        actual = _sha256_file(project / rel)
        if actual != expected:
            drifted.append({"path": rel, "expected": expected, "actual": actual})
    if drifted:
        return {"ok": False, "reason": "handoff_preimage_changed", "drifted": drifted}
    return {"ok": True, "packet": packet}


def toggle_roles_config(*, enable: bool | None = None, max_concurrent: int | None = None, root: Path = REPO_ROOT) -> dict[str, Any]:
    """1-step enable/disable of grok_subagent_enabled in configs/agent-roles.yaml."""
    roles_path = Path(root) / "configs" / "agent-roles.yaml"
    if not roles_path.is_file():
        return {"ok": False, "reason": "agent_roles_missing"}
    text = roles_path.read_text(encoding="utf-8-sig")
    if enable is not None:
        val = "true" if enable else "false"
        if re.search(r"(?m)^\s*grok_subagent_enabled\s*:", text):
            text = re.sub(r"(?m)^(\s*grok_subagent_enabled\s*:\s*).*$", rf"\g<1>{val}", text)
        else:
            text += f"\ngrok_subagent_enabled: {val}\n"
    if max_concurrent is not None:
        cap = max(1, min(8, int(max_concurrent)))
        if re.search(r"(?m)^\s*grok_subagent_max_concurrent\s*:", text):
            text = re.sub(r"(?m)^(\s*grok_subagent_max_concurrent\s*:\s*).*$", rf"\g<1>{cap}", text)
        else:
            text += f"\ngrok_subagent_max_concurrent: {cap}\n"
    roles_path.write_text(text, encoding="utf-8")
    return {"ok": True, **policy.grok_roles_state(root)}


class GrokCliAdapter(SubagentProviderAdapter):
    """SubagentProviderAdapter implementation for Grok CLI 1.0.92."""

    provider_id = "grok"
    supports_edit = True
    supports_read_only = True

    def probe_health(self, root: Path) -> ProviderHealthSnapshot:
        info = policy.probe_grok_cli(root)
        ok = bool(info.get("ok"))
        reason = str(info.get("reason") or "")
        err_cls = ErrorClass.NONE if ok else (
            ErrorClass.RATE_LIMIT if reason == "rate_limited"
            else ErrorClass.EXECUTION_ERROR if reason in ("grok_subagent_disabled", policy.GROK_CLI_SUNSET_REASON, "grok_cli_missing")
            else ErrorClass.AUTH_ERROR
        )
        effective_enabled = bool(info.get("effectiveEnabled", info.get("enabled")))
        return ProviderHealthSnapshot(
            provider="grok",
            available=bool(info.get("installed")) and effective_enabled,
            healthy=ok,
            supports_edit=bool(info.get("allowEdit", True)),
            supports_read_only=True,
            cost_tier="subscription",
            occupied=0,
            limit=int(info.get("maxConcurrent") or 2),
            in_cooldown=(reason == "rate_limited"),
            auth_blocked=(not ok and err_cls == ErrorClass.AUTH_ERROR),
            error_class=err_cls,
            reason=reason,
            models=list(info.get("models") or policy.ALLOWED_GROK_MODELS),
            metadata={
                "version": info.get("version", ""),
                "groqApiBlocked": True,
                "autoDisabledBySchedule": bool(info.get("autoDisabledBySchedule", False)),
                "sunsetCutoffKst": info.get("sunsetCutoffKst", policy.GROK_CLI_AUTO_DISABLE_KST),
                "replacementOrder": info.get("replacementOrder", list(policy.DEFAULT_REPLACEMENT_ORDER)),
            },
        )

    def run_task(self, spec: SubagentTaskSpec, root: Path) -> SubagentRunReceipt:
        res = run_task(
            task=spec.goal + ("\n\n" + spec.context if spec.context else ""),
            project=root,
            access=spec.access,
            allowed_paths=spec.allowed_paths,
            commander=spec.commander,
            model=spec.model,
            effort=spec.effort,
            max_turns=spec.max_turns,
            timeout=spec.timeout_sec,
            session_id=spec.session_id,
            resume=spec.resume,
            fork_session=spec.fork_session,
            dry_run=spec.dry_run,
            replaces_run_id=spec.replaces_run_id,
        )
        return SubagentRunReceipt(
            ok=bool(res.get("ok")),
            provider="grok",
            run_id=str(res.get("runId") or ""),
            commander=str(res.get("commander") or spec.commander),
            state=str(res.get("state") or ("DRY_RUN" if res.get("dryRun") else "FAILED")),
            exit_code=res.get("exit"),
            http_status=res.get("httpStatus"),
            error_class=ErrorClass(res.get("errorClass") or ErrorClass.NONE.value),
            retry_safe=bool(res.get("retrySafe", False)),
            reason=str(res.get("reason") or ""),
            model=str(res.get("model") or ""),
            session_id=str(res.get("sessionId") or ""),
            summary=str(res.get("summary") or ""),
            changed_files=list(res.get("changedFiles") or []),
            preimages=dict(res.get("preimages") or {}),
            postimages=dict(res.get("postimages") or {}),
            usage=res.get("usage"),
            billing=dict(res.get("billing") or {}),
            evidence_path=str(res.get("runDir") or ""),
            read_only_verified=bool(res.get("readOnlyVerified", False)),
            exit_confirmed=bool(res.get("exitConfirmed", False)),
            provider_attempts=int(res.get("providerAttempts", 0)),
            replaces_run_id=str(res.get("replacesRunId") or ""),
        )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Grok CLI 1.0.92 subagent provider adapter")
    sp = ap.add_subparsers(dest="cmd")

    st = sp.add_parser("status")
    st.add_argument("--project", default=str(REPO_ROOT))
    st.add_argument("--json", action="store_true")

    rn = sp.add_parser("run")
    rn.add_argument("--task")
    rn.add_argument("--task-file")
    rn.add_argument("--project", default=str(REPO_ROOT))
    rn.add_argument("--access", choices=("read-only", "edit"), default="read-only")
    rn.add_argument("--allowed-path", action="append", default=[])
    rn.add_argument("--worker", default="")
    rn.add_argument("--commander", default="antigravity")
    rn.add_argument("--model", default="")
    rn.add_argument("--effort", default="")
    rn.add_argument("--max-turns", type=int, default=DEFAULT_MAX_TURNS)
    rn.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SEC)
    rn.add_argument("--session-id", default="")
    rn.add_argument("--resume", action="store_true")
    rn.add_argument("--fork-session", action="store_true")
    rn.add_argument("--out-dir")
    rn.add_argument("--store", default=str(DEFAULT_STORE))
    rn.add_argument("--dry-run", action="store_true")
    rn.add_argument("--replaces", default="")

    pr = sp.add_parser("parallel-run")
    pr.add_argument("--tasks-json", required=True)
    pr.add_argument("--concurrency", type=int, default=2)
    pr.add_argument("--project", default=str(REPO_ROOT))
    pr.add_argument("--store", default=str(DEFAULT_STORE))
    pr.add_argument("--out-dir")
    pr.add_argument("--dry-run", action="store_true")

    he = sp.add_parser("handoff-export")
    he.add_argument("--task-id", required=True)
    he.add_argument("--from-agent", required=True)
    he.add_argument("--to-agent", required=True)
    he.add_argument("--replaces", required=True)
    he.add_argument("--goal", required=True)
    he.add_argument("--context", default="")
    he.add_argument("--accept", action="append", default=[])
    he.add_argument("--allowed-path", action="append", default=[])
    he.add_argument("--project", default=str(REPO_ROOT))
    he.add_argument("--out")

    hi = sp.add_parser("handoff-import")
    hi.add_argument("--packet", required=True)
    hi.add_argument("--project", default=str(REPO_ROOT))

    tg = sp.add_parser("toggle")
    grp = tg.add_mutually_exclusive_group()
    grp.add_argument("--enable", action="store_true")
    grp.add_argument("--disable", action="store_true")
    tg.add_argument("--max-concurrent", type=int)
    tg.add_argument("--project", default=str(REPO_ROOT))

    args = ap.parse_args(argv)
    if args.cmd == "status":
        res = policy.probe_grok_cli(Path(args.project))
    elif args.cmd == "run":
        task_text = args.task or ""
        if args.task_file:
            task_text = Path(args.task_file).read_text(encoding="utf-8-sig")
        if not task_text.strip():
            print(json.dumps({"ok": False, "reason": "task_required"}))
            return 2
        res = run_task(
            task=task_text,
            project=Path(args.project),
            access=args.access,
            allowed_paths=args.allowed_path,
            worker=args.worker,
            commander=args.commander,
            model=args.model,
            effort=args.effort,
            max_turns=args.max_turns,
            timeout=args.timeout,
            session_id=args.session_id,
            resume=args.resume,
            fork_session=args.fork_session,
            out_dir=Path(args.out_dir) if args.out_dir else None,
            store=Path(args.store),
            dry_run=args.dry_run,
            replaces_run_id=args.replaces,
        )
    elif args.cmd == "parallel-run":
        doc = json.loads(Path(args.tasks_json).read_text(encoding="utf-8-sig"))
        tasks_list = doc.get("tasks") if isinstance(doc, dict) else doc
        res = run_parallel_tasks(
            list(tasks_list or []),
            concurrency=args.concurrency,
            project=Path(args.project),
            store=Path(args.store),
            out_dir=Path(args.out_dir) if args.out_dir else None,
            dry_run=args.dry_run,
        )
    elif args.cmd == "handoff-export":
        res = export_handoff(
            task_id=args.task_id,
            from_agent=args.from_agent,
            to_agent=args.to_agent,
            replaces_run_id=args.replaces,
            goal=args.goal,
            context=args.context,
            acceptance=args.accept or ["verify"],
            allowed_paths=args.allowed_path,
            project=Path(args.project),
            out_file=Path(args.out) if args.out else None,
        )
    elif args.cmd == "handoff-import":
        res = import_handoff(Path(args.packet), Path(args.project))
    elif args.cmd == "toggle":
        en = True if args.enable else (False if args.disable else None)
        res = toggle_roles_config(enable=en, max_concurrent=args.max_concurrent, root=Path(args.project))
    else:
        ap.print_help()
        return 2

    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
