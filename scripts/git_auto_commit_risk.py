#!/usr/bin/env python3
"""Risk, performance, and recoverability engine for conditional Git auto-commit.

Implements the 8-stage conditional workflow:
  detect_changes -> confirm_scope -> evaluate_risk -> decide_backup
  -> run_verification -> decide_commit -> selective_commit_or_checkpoint -> link_history
"""
from __future__ import annotations

import argparse
import ctypes
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import subprocess
import sys
import tempfile
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_git_snapshot as snapshot  # noqa: E402
from agent_git_vibe_commit import assess_lock, journal_note, task_id_safe  # noqa: E402
from central_exec_coordinator import CoordError, Store  # noqa: E402
import conditional_local_git as gate  # noqa: E402
from git_auto_commit_orchestrator import hooks_active, reuse_verification, selected_diff, verify  # noqa: E402
from git_auto_commit_policy import (  # noqa: E402
    CycleError, MAX_PATHS, OID, classify_path, emit, exact_root, format_commit_message,
    git, git_text, infer_verify_commands, postimages, safe_regular, staged_guard,
    tool_json, valid_path, write_json,
)
from git_backlog_triage import overlap, ownership  # noqa: E402

SCHEMA = "awx.git-auto-commit-risk.v1"
HELPER_TIMEOUT = 270
DEDUPE_MAX = 256
RISK_TIERS = (
    "forbidden", "transient_ephemeral", "high_risk_core",
    "medium_risk_integration", "experimental_progressive", "low_risk_verified",
)
TIER_PRECEDENCE = {tier: idx for idx, tier in enumerate(RISK_TIERS)}
TRANSITIONS = (
    "pre_high_risk_backup", "verified_feature_complete", "phase_milestone",
    "interruption_checkpoint", "verified_perf_gain", "tooling_rule_change",
)
HIGH_RISK_PREFIXES = (
    ("main/java/com/example/lms/service/rag/", "rag_search_rerank"),
    ("main/java/com/example/lms/search/", "rag_search_rerank"),
    ("main/java/com/example/lms/service/guard/", "rag_search_rerank"),
    ("main/java/com/example/lms/llm/", "model_routing_llm"),
    ("main/java/com/example/lms/gateway/", "model_routing_llm"),
    ("main/java/com/example/lms/repository/", "database_vector"),
    ("main/java/com/example/lms/entity/", "database_vector"),
    ("main/java/com/example/lms/vector/", "database_vector"),
    ("main/java/com/example/lms/embedding/", "database_vector"),
    ("main/java/com/example/lms/auth/", "auth_security"),
    ("main/java/com/example/lms/security/", "auth_security"),
    ("main/java/com/example/lms/oauth/", "auth_security"),
)
HIGH_RISK_EXACT_OR_LEAF = {
    "chatworkflow.java": "rag_search_rerank", "chatservice.java": "rag_search_rerank",
    "promptbuilder.java": "rag_search_rerank", "dynamiccontextcompressor.java": "rag_search_rerank",
    "factverifierservice.java": "rag_search_rerank", "claimverifierservice.java": "rag_search_rerank",
    "searchdecisionservice.java": "rag_search_rerank", "dynamicragroutepolicy.java": "rag_search_rerank",
    "biencoderreranker.java": "rag_search_rerank", "openairesponseschatmodel.java": "model_routing_llm",
    "geminigateway.java": "model_routing_llm", "routerpolicy.java": "model_routing_llm",
    "querycomplexitygate.java": "model_routing_llm", "pineconevectorstoreadapter.java": "database_vector",
    "runtimeconfigguard.java": "auth_security", "admintokenguardinterceptor.java": "auth_security",
    "scripts/db_agent.py": "database_vector", "scripts/check_vector_checkpoint_receipt.py": "database_vector",
    "scripts/conditional_local_git.py": "agent_execution_control",
    "scripts/agent_git_vibe_commit.py": "agent_execution_control",
    "scripts/central_exec_coordinator.py": "agent_execution_control",
    "scripts/agy_continuous_engine.py": "agent_execution_control",
    "scripts/devin_fleet_orchestrate.py": "agent_execution_control",
    "scripts/devin_fleet_progress.py": "agent_execution_control",
    "scripts/agent_scope_lease.py": "agent_execution_control",
    "scripts/codex_work_checkpoint.py": "agent_execution_control",
    "configs/vibe-open.yaml": "auth_security",
}
MEDIUM_RISK_PREFIXES = (
    ("main/java/com/example/lms/api/", "api_integration"),
    ("main/java/com/example/lms/device/", "api_integration"),
    ("main/java/com/example/lms/g2/", "api_integration"),
    ("frontend/", "api_integration"), ("main/resources/static/", "api_integration"),
    (".agents/plugins/", "mcp_plugin_wiring"), (".codex/", "mcp_plugin_wiring"),
    (".agents/skills/", "skill_execution_rule"), ("docs/agents-rules/", "skill_execution_rule"),
    ("configs/", "skill_execution_rule"),
)
TRANSIENT_SUFFIXES = (".log", ".tmp", ".temp", ".pid", ".swp", ".bak", ".pyc")
HIGHER_METRICS = ("accuracy", "passRate", "ndcg", "recall", "throughput")
LOWER_METRICS = ("regressionFailures", "latencyP95Ms", "elapsedMs", "costUnits", "memoryMb")
TOLERANCE_BOUNDS = {
    "maxRegressionFailures": (0.0, 0.0),
    **{f"{k}MaxDrop": (0.0, 0.005) for k in HIGHER_METRICS},
    **{f"{k}MaxIncreasePct": (0.0, 10.0) for k in LOWER_METRICS if k != "regressionFailures"},
    **{f"{k}MaxAbs": (0.0, 1.0) for k in LOWER_METRICS if k != "regressionFailures"},
}


def _canon_sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _as_finite_float(val, err_code: str) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise CycleError(err_code)
    try:
        out = float(val)
    except OverflowError as exc:
        raise CycleError(err_code) from exc
    if not math.isfinite(out):
        raise CycleError(err_code)
    return out


def classify_risk_path(path: str) -> tuple[str, str]:
    norm = str(path or "").replace("\\", "/").strip()
    low, leaf = norm.lower(), PurePosixPath(str(path or "").replace("\\", "/").lower()).name
    if not valid_path(norm) or low.startswith(".githooks/") or leaf in {"agents.md", "agents.override.md"}:
        return "forbidden", "protected_boundary"
    if low.endswith(TRANSIENT_SUFFIXES) or low.startswith(("scratch/", "logs/", "tmp/")):
        return "transient_ephemeral", "ephemeral_artifact"
    base_cls = classify_path(norm)
    if base_cls in {"forbidden", "temp_junk", "test"}:
        return ({"forbidden": ("forbidden", "protected_boundary"),
                 "temp_junk": ("transient_ephemeral", "ephemeral_artifact"),
                 "test": ("low_risk_verified", "verified_test")}[base_cls])
    if low in HIGH_RISK_EXACT_OR_LEAF or leaf in HIGH_RISK_EXACT_OR_LEAF:
        return "high_risk_core", HIGH_RISK_EXACT_OR_LEAF.get(low) or HIGH_RISK_EXACT_OR_LEAF[leaf]
    if low.startswith("main/resources/application") and low.endswith((".yml", ".yaml", ".properties")):
        return "high_risk_core", "auth_security"
    for prefix, domain in HIGH_RISK_PREFIXES:
        if low.startswith(prefix):
            return "high_risk_core", domain
    if (low.startswith(("scripts/bench_", "scripts/benchmark_", "scripts/probe_",
                        "scripts/orch/ablation_", "scripts/orch/dyn/ablation_", "experiments/"))
            or "/bench_" in low):
        return "experimental_progressive", "perf_experiment_algorithm"
    if low in {".agents/hooks.json", ".agents/skills-intent-index.yaml",
               "scripts/dot_tool_pick.py", "scripts/awx_auto_trigger_engine.py"} or "mcp" in leaf:
        return "medium_risk_integration", "mcp_plugin_wiring"
    if "cache" in leaf and base_cls == "source":
        return "medium_risk_integration", "cache_layer"
    for prefix, domain in MEDIUM_RISK_PREFIXES:
        if low.startswith(prefix):
            return "medium_risk_integration", domain
    if low.startswith("main/java/"):
        return "medium_risk_integration", "application_java"
    return "low_risk_verified", ("docs_alignment" if base_cls == "docs_skill" else "narrow_script_fix")


def evaluate_risk(
    paths: list[str], *, transition: str = "verified_feature_complete",
    experimental: bool = False, has_pre_backup: bool = False,
    has_perf_receipt: bool = False, branch: str = "", head_before: str = "", images: dict | None = None,
) -> dict:
    if transition not in TRANSITIONS or not paths:
        raise CycleError("invalid-transition" if transition not in TRANSITIONS else "selection-required")
    by_path, domains = {}, []
    for p in sorted(paths):
        tier, dom = classify_risk_path(p)
        by_path[p] = {"tier": tier, "domain": dom}
        if dom not in domains:
            domains.append(dom)
    tiers_present = {row["tier"] for row in by_path.values()}
    agg = min(tiers_present, key=lambda t: TIER_PRECEDENCE[t])
    if (experimental or transition == "verified_perf_gain") and agg == "low_risk_verified":
        agg = "experimental_progressive"
    requires_pre = bool(tiers_present & {"high_risk_core", "experimental_progressive"}) or experimental or transition == "verified_perf_gain"
    requires_perf = transition == "verified_perf_gain"
    backup_only = transition in {"pre_high_risk_backup", "interruption_checkpoint"}
    state_key = _canon_sha([sorted(paths), sorted((p, (images or {}).get(p)) for p in sorted(paths))])
    hold = ("forbidden-or-temp-path" if agg == "forbidden" else
            "transient-artifact-no-commit" if agg == "transient_ephemeral" else
            "high-risk-pre-backup-required" if (not backup_only and requires_pre and not has_pre_backup) else
            "perf-receipt-required" if (not backup_only and requires_perf and not has_perf_receipt) else None)
    return {
        "riskTier": agg, "transition": transition, "affectedDomains": domains, "byPath": by_path,
        "requiresPreBackup": requires_pre, "hasPreBackup": has_pre_backup,
        "requiresPerfReceipt": requires_perf, "backupNeeded": backup_only or (requires_pre and not has_pre_backup),
        "backupStage": "pre" if transition == "pre_high_risk_backup" else "post",
        "branchCommitAllowed": hold is None and not backup_only, "holdReason": hold,
        "stateKey": state_key, "backupKey": f"backup:{branch}:{state_key}",
        "commitKey": f"commit:{branch}:{head_before}:{state_key}",
    }


def recovery_manifest_path(repo: Path, agent: str, task_id: str, stage: str = "pre") -> Path:
    return repo / "var" / "git-autocommit" / "recovery" / f"{agent}__{task_id}__{stage}.json"


def _verify_snapshot_baseline(repo: Path, snap_commit: str, existing: set[str], absent: set[str],
                              current_images: dict[str, str | None] | None) -> bool:
    if not current_images:
        return True
    has_head = bool(git_text(repo, "rev-parse", "--verify", "-q", "HEAD"))
    for p, cur_sha in current_images.items():
        if p in absent:
            if cur_sha is None or (has_head and git_text(repo, "rev-parse", "--verify", "-q", f"HEAD:{p}")):
                return False
            continue
        if p not in existing or not snap_commit:
            return False
        blob = snapshot.run_git(repo, ["cat-file", "blob", f"{snap_commit}:{p}"])
        if blob.returncode != 0:
            return False
        snap_sha = hashlib.sha256(blob.stdout).hexdigest()
        if cur_sha is not None and snap_sha == cur_sha:
            return False
    return True


def _direct_commit_ref_oid(repo: Path, expected_ref: str) -> str:
    row = git_text(repo, "for-each-ref", "--format=%(refname)%00%(objectname)%00%(objecttype)%00%(symref)", expected_ref)
    parts = row.split("\0") if row else []
    if len(parts) == 4 and parts[0] == expected_ref and parts[2] == "commit" and not parts[3] and OID.fullmatch(parts[1]):
        return parts[1]
    return ""


def has_valid_pre_backup(
    repo: Path, agent: str, task_id: str, paths: list[str], *, current_images: dict[str, str | None] | None = None,
) -> tuple[bool, dict | None]:
    expected_ref = f"{snapshot.REF_PREFIX}/{agent}/{task_id}/pre"
    mpath = recovery_manifest_path(repo, agent, task_id, "pre")
    if os.path.lexists(mpath):
        if not safe_regular(repo, mpath.relative_to(repo).as_posix()):
            return False, None
        try:
            doc = json.loads(mpath.read_text(encoding="utf-8"))
            existing = list(doc.get("existingPaths") or [])
            absent = list(doc.get("preAbsentPaths") or [])
            ex_set, ab_set = set(existing), set(absent)
            if len(ex_set) != len(existing) or len(ab_set) != len(absent) or not ex_set.isdisjoint(ab_set):
                return False, None
            ref, commit = str(doc.get("ref") or ""), str(doc.get("commit") or "")
            ref_ok = (not ex_set and not ref and not commit) or (
                ref == expected_ref and bool(OID.fullmatch(commit))
                and _direct_commit_ref_oid(repo, expected_ref) == commit
                and ex_set == set(snapshot.snapshot_paths(repo, commit))
            )
            if ref_ok and set(paths).issubset(ex_set | ab_set) and _verify_snapshot_baseline(repo, commit, ex_set, ab_set, current_images):
                return True, doc
        except (OSError, ValueError, TypeError):
            pass
        return False, None
    oid = _direct_commit_ref_oid(repo, expected_ref)
    if oid:
        snapped = set(snapshot.snapshot_paths(repo, oid))
        if set(paths).issubset(snapped) and _verify_snapshot_baseline(repo, oid, snapped, set(), current_images):
            return True, {"ref": expected_ref, "commit": oid, "existingPaths": sorted(snapped), "preAbsentPaths": []}
    return False, None


def _scan_raw_bytes(repo: Path, path: str, body: bytes) -> None:
    if len(body) > min(staged_guard.MAX_BYTES, snapshot.MAX_SNAPSHOT_BYTES):
        raise CycleError("candidate-oversized")
    matched = [name for name, pat in staged_guard.PATTERNS if re.search(pat, body)]
    if matched:
        import git_guard_fast as guard_fast
        blob_oid = guard_fast._blob_oid("sha1", body)
        if not (blob_oid and guard_fast.is_allowed({"path": path, "rule": ",".join(matched), "oid": blob_oid},
                                                   guard_fast.load_allow(repo))):
            raise CycleError("secret-scan-blocked")


def _write_scanned_snapshot(repo: Path, agent: str, task_id: str, stage: str, payloads: dict[str, bytes]) -> dict:
    """Write pre-scanned in-memory bytes via `hash-object -w --stdin` so unscanned bytes never touch .git/objects."""
    ref = snapshot.ref_name(agent, task_id, stage)
    directory = gate.git_dir(repo)
    idx_before = gate.index_sha256(directory) if directory else None
    tmpdir = Path(tempfile.mkdtemp(prefix="awx-risk-snap-"))
    idx_env = {"GIT_INDEX_FILE": str(tmpdir / "index")}
    try:
        for rel, body in sorted(payloads.items()):
            proc = subprocess.run([gate.git_exe(), "--no-optional-locks", "-C", str(repo),
                                   "hash-object", "-w", "--stdin", "--no-filters"],
                                  input=body, capture_output=True, timeout=30, check=False)
            if proc.returncode != 0:
                raise CycleError("snapshot-hash-object-failed")
            blob_sha = gate.text(proc.stdout)
            upd = snapshot.run_git(repo, ["update-index", "--add", "--cacheinfo", "100644", blob_sha, rel], env_extra=idx_env)
            if upd.returncode != 0:
                raise CycleError("snapshot-update-index-failed")
        tree_p = snapshot.run_git(repo, ["write-tree"], env_extra=idx_env)
        if tree_p.returncode != 0:
            raise CycleError("snapshot-write-tree-failed")
        tree = gate.text(tree_p.stdout)
    finally:
        snapshot.drop_tmpdir(tmpdir)
    saved = snapshot.existing_snapshot(repo, ref, tree)
    if saved is None:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        c_env = dict(snapshot.AUTHOR_ENV, GIT_AUTHOR_DATE=now, GIT_COMMITTER_DATE=now)
        head = snapshot.head_commit(repo)
        argv = ["commit-tree", tree, *(["-p", head] if head else []), "-m", f"awx-snapshot: {agent}/{task_id}/{stage}"]
        cp = snapshot.run_git(repo, argv, env_extra=c_env)
        if cp.returncode != 0:
            raise CycleError("snapshot-commit-tree-failed")
        commit = gate.text(cp.stdout)
        rp = snapshot.run_git(repo, ["update-ref", "--no-deref", ref, commit, "0" * len(commit)])
        if rp.returncode != 0 and snapshot.existing_snapshot(repo, ref, tree) is None:
            raise CycleError("snapshot-update-ref-failed")
    else:
        commit = saved[0]
    idx_after = gate.index_sha256(directory) if directory else None
    return {"ref": ref, "commit": commit, "mainIndexUnchanged": idx_before == idx_after}


def ensure_recovery_point(repo: Path, task_id: str, agent: str, paths: list[str], *, stage: str = "pre") -> dict:
    if not task_id_safe(task_id) or not task_id_safe(agent):
        raise CycleError("invalid-task-or-agent")
    for p in paths:
        if classify_risk_path(p)[0] in {"forbidden", "transient_ephemeral"} or not safe_regular(repo, p, missing=True):
            raise CycleError("forbidden-or-temp-path")
    payloads, absent = {}, []
    for p in sorted(paths):
        target = repo / p
        if target.is_file():
            body = target.read_bytes()
            _scan_raw_bytes(repo, p, body)
            payloads[p] = body
        elif not target.exists():
            absent.append(p)
        else:
            raise CycleError("unsafe-path")
    try:
        snap_info = _write_scanned_snapshot(repo, agent, task_id, stage, payloads) if payloads else {
            "ref": None, "commit": None, "mainIndexUnchanged": True}
    except snapshot.Deferred as exc:
        raise CycleError(f"snapshot-{exc.reason}") from exc
    doc = {
        "schemaVersion": "awx.git-recovery-point.v1", "createdAtUtc": datetime.now(timezone.utc).isoformat(),
        "taskId": task_id, "agent": agent, "stage": stage,
        "headAtSnapshot": git_text(repo, "rev-parse", "--verify", "HEAD"),
        "ref": snap_info["ref"], "commit": snap_info["commit"], "mainIndexUnchanged": snap_info["mainIndexUnchanged"],
        "existingPaths": sorted(payloads), "preAbsentPaths": absent,
        "preimages": {p: hashlib.sha256(b).hexdigest() for p, b in payloads.items()},
    }
    mpath = recovery_manifest_path(repo, agent, task_id, stage)
    if not safe_regular(repo, mpath.relative_to(repo).as_posix(), missing=True):
        raise CycleError("recovery-manifest-unsafe")
    write_json(mpath, doc)
    doc["manifest"] = mpath.relative_to(repo).as_posix()
    return doc


def _win_write_all(k32, handle, payload: bytes) -> bool:
    if not k32.SetFilePointerEx(handle, ctypes.c_longlong(0), None, 0):
        return False
    mv, offset, total = memoryview(payload), 0, len(payload)
    while offset < total:
        chunk = bytes(mv[offset:offset + 65536])
        buf = ctypes.create_string_buffer(chunk, len(chunk))
        wrote = ctypes.c_ulong(0)
        if not k32.WriteFile(handle, buf, len(chunk), ctypes.byref(wrote), None) or wrote.value == 0:
            return False
        offset += wrote.value
    return bool(k32.SetEndOfFile(handle) and k32.FlushFileBuffers(handle))


def _exclusive_cas_apply(dest: Path, sealed_sha: str | None, new_bytes: bytes | None) -> tuple[bool, str]:
    if not dest.exists():
        if sealed_sha is None and new_bytes is not None:
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as fh:
                fh.write(new_bytes)
                fh.flush()
                os.fsync(fh.fileno())
            return True, "restored"
        return False, "missing-target"
    if os.name != "nt":
        live = hashlib.sha256(dest.read_bytes()).hexdigest()
        if live != sealed_sha:
            return False, "postimage-changed"
        if new_bytes is None:
            dest.unlink()
        else:
            dest.write_bytes(new_bytes)
        return True, "ok"
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    access = 0x80000000 | (0x40000000 if new_bytes is not None else 0x00010000)
    handle = k32.CreateFileW(str(dest), access, 0, None, 3, 0x80, None)
    if handle in (-1, 0xFFFFFFFFFFFFFFFF):
        return False, "file-busy"
    try:
        size = ctypes.c_longlong(0)
        if not k32.GetFileSizeEx(handle, ctypes.byref(size)) or size.value > 8 * 1024 * 1024:
            return False, "oversized-or-unreadable"
        buf = ctypes.create_string_buffer(size.value)
        read_n = ctypes.c_ulong(0)
        if size.value and (not k32.ReadFile(handle, buf, size.value, ctypes.byref(read_n), None) or read_n.value != size.value):
            return False, "read-failed"
        orig_bytes = buf.raw[:size.value]
        if hashlib.sha256(orig_bytes).hexdigest() != sealed_sha:
            return False, "postimage-changed"
        if new_bytes is None:
            disp = ctypes.c_byte(1)
            ok = bool(k32.SetFileInformationByHandle(handle, 4, ctypes.byref(disp), ctypes.sizeof(disp)))
            return (True, "deleted") if ok else (False, "delete-failed")
        if _win_write_all(k32, handle, new_bytes):
            return True, "restored"
        if _win_write_all(k32, handle, orig_bytes):
            return False, "write-failed-restored-candidate"
        return False, "write-failed-partial-unrecovered"
    finally:
        k32.CloseHandle(handle)


def selective_rollback(repo: Path, task_id: str, agent: str, *, sealed_postimages: dict[str, str | None]) -> dict:
    ok, rec = has_valid_pre_backup(repo, agent, task_id, list(sealed_postimages))
    if not ok or rec is None:
        return {"outcome": "rollback-skipped", "reason": "pre-backup-missing", "restored": [], "removed": [], "held": list(sealed_postimages)}
    blocked_foreign, _, _ = ownership(repo, task_id, agent, live=True)
    git_dir = gate.git_dir(repo)
    idx_before = gate.index_sha256(git_dir) if git_dir else None
    restored, removed, held = [], [], []
    snap_commit, absent_set = rec.get("commit"), set(rec.get("preAbsentPaths") or [])
    for path, sealed_sha in sorted(sealed_postimages.items()):
        if any(overlap(path, f) for f in blocked_foreign) or not safe_regular(repo, path, missing=True):
            held.append({"path": path, "reason": "foreign-lease-or-unsafe"})
            continue
        target = repo / path
        if path in absent_set:
            if not target.exists() and sealed_sha is None:
                continue
            applied, reason = _exclusive_cas_apply(target, sealed_sha, None)
            (removed.append(path)) if applied else held.append({"path": path, "reason": reason})
            continue
        proc = snapshot.run_git(repo, ["cat-file", "blob", f"{snap_commit}:{path}"]) if snap_commit else None
        if proc is None or proc.returncode != 0:
            held.append({"path": path, "reason": "snapshot-blob-missing"})
            continue
        applied, reason = _exclusive_cas_apply(target, sealed_sha, proc.stdout)
        (restored.append(path)) if applied else held.append({"path": path, "reason": reason})
    idx_after = gate.index_sha256(git_dir) if git_dir else None
    state = "rolled_back" if (restored or removed) and not held else ("partial_rollback" if (restored or removed) else "held")
    return {"outcome": state, "ref": rec.get("ref"), "commit": snap_commit,
            "restored": restored, "removed": removed, "held": held, "mainIndexUnchanged": idx_before == idx_after}


def validate_perf_receipt(repo: Path, receipt_path: Path, selected_images: dict[str, str | None]) -> dict:
    rel = (repo / receipt_path).resolve().relative_to(repo).as_posix()
    if not valid_path(rel) or not safe_regular(repo, rel):
        raise CycleError("perf-receipt-unsafe-or-missing")
    try:
        doc = json.loads((repo / rel).read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise CycleError("perf-receipt-unreadable") from exc
    if not isinstance(doc, dict):
        raise CycleError("perf-receipt-unreadable")
    cand_imgs = doc.get("candidatePostimages")
    if (not isinstance(cand_imgs, dict) or set(cand_imgs.keys()) != set(selected_images.keys())
            or any(cand_imgs[p] != selected_images[p] for p in selected_images)):
        raise CycleError("perf-receipt-postimage-mismatch")
    base, cand = doc.get("baseline"), doc.get("candidate")
    tol = {} if "tolerances" not in doc or doc["tolerances"] is None else doc["tolerances"]
    if not isinstance(base, dict) or not isinstance(cand, dict) or not isinstance(tol, dict) or not base or not cand:
        raise CycleError("perf-receipt-metrics-missing")
    checked_tol: dict[str, float] = {}
    for tk, tv in tol.items():
        if tk not in TOLERANCE_BOUNDS:
            raise CycleError("perf-receipt-unknown-tolerance")
        f_tv = _as_finite_float(tv, "perf-receipt-invalid-tolerance")
        lo, hi = TOLERANCE_BOUNDS[tk]
        if not lo <= f_tv <= hi:
            raise CycleError("perf-receipt-tolerance-out-of-bounds")
        checked_tol[tk] = f_tv
    if not OID.fullmatch(str(doc.get("baselineRef") or "")):
        raise CycleError("perf-receipt-baseline-missing")
    required = {"accuracy", "regressionFailures", "latencyP95Ms", "costUnits"}
    if not required.issubset(base.keys() & cand.keys()):
        raise CycleError("perf-receipt-metrics-missing")
    for key in ("workload", "workloadId", "benchmarkId", "environment", "sampleCount", "units"):
        if key not in base and key not in cand:
            continue
        value = base.get(key)
        if (value is None or isinstance(value, bool) or type(value) is not type(cand.get(key))
                or value != cand[key] or (key == "sampleCount" and (type(value) is not int or value < 1))):
            raise CycleError("perf-receipt-incomparable")
    improved, deltas = [], []
    for key in (*HIGHER_METRICS, *LOWER_METRICS):
        if key not in base and key not in cand:
            continue
        if key not in base or key not in cand:
            raise CycleError("perf-receipt-asymmetric-metric")
        b_f = _as_finite_float(base[key], "perf-receipt-nonfinite-metric")
        c_f = _as_finite_float(cand[key], "perf-receipt-nonfinite-metric")
        if min(b_f, c_f) < 0 or (key in ("accuracy", "recall", "passRate", "ndcg") and max(b_f, c_f) > 1):
            raise CycleError("perf-receipt-metric-out-of-range")
        if key == "regressionFailures":
            if c_f > b_f or c_f > checked_tol.get("maxRegressionFailures", 0.0):
                raise CycleError("perf-regression-failures")
        elif key in HIGHER_METRICS:
            if c_f < b_f - checked_tol.get(f"{key}MaxDrop", 0.0):
                raise CycleError(f"perf-regression-{key}")
            if c_f > b_f:
                improved.append(key)
        else:
            limit = (b_f * (1.0 + checked_tol.get(f"{key}MaxIncreasePct", 5.0) / 100.0)
                     if b_f > 0 else checked_tol.get(f"{key}MaxAbs", 0.0))
            if c_f > limit:
                raise CycleError(f"perf-regression-{key}")
            if c_f < b_f:
                improved.append(key)
        deltas.append(f"{key}:{base[key]}->{cand[key]}")
    if not improved:
        raise CycleError("perf-no-measured-improvement")
    return {"receiptPath": rel, "baselineRef": str(doc.get("baselineRef") or ""), "improvedMetrics": improved, "metricDeltas": deltas[:4]}


def heal_or_wait_index_lock(repo: Path, receipt: dict, *, dry_run: bool = False) -> None:
    directory = gate.git_dir(repo)
    if directory is None:
        raise CycleError("index-lock")
    lock = directory / "index.lock"
    started = time.monotonic()
    deadline = started + gate.DEFAULT_LOCK_WAIT_MS / 1000.0
    while lock.exists() and (rem := deadline - time.monotonic()) > 0:
        time.sleep(min(gate.LOCK_WAIT_POLL_SECONDS, rem))
    receipt["indexLockWaitMs"] = round((time.monotonic() - started) * 1000)
    if not lock.exists():
        return
    assessed = assess_lock(repo, directory, gate.DEFAULT_STALE_LOCK_DAYS)
    receipt["staleLockAssessment"] = assessed
    if assessed.get("action") != "would-clear" or assessed.get("reason") != "stale-lock" or assessed.get("lockSizeBytes") != 0:
        raise CycleError("index-lock")
    if dry_run:
        return
    cleared = gate.clear_stale_lock(repo, gate.DEFAULT_STALE_LOCK_DAYS,
                                    repo / "data" / "agent-handoff" / "stale-index-lock", empty_only=True)
    receipt["staleLockRecovery"] = cleared
    if cleared.get("action") in ("absent", "cleared", "moved") and not lock.exists():
        return
    raise CycleError("index-lock")


def check_or_record_dedupe(repo: Path, key: str, *, record: bool = False, meta: dict | None = None) -> dict | None:
    lpath = repo / "var" / "git-autocommit" / "dedupe-ledger.json"
    if not safe_regular(repo, lpath.relative_to(repo).as_posix(), missing=True):
        return None
    entries = []
    if lpath.is_file():
        try:
            entries = json.loads(lpath.read_text(encoding="utf-8")).get("entries") or []
        except (OSError, ValueError, AttributeError):
            entries = []
    found = None
    for row in reversed(entries):
        if isinstance(row, dict) and row.get("key") == key:
            sha = str(row.get("committed") or "")
            if OID.fullmatch(sha) and git(repo, "merge-base", "--is-ancestor", sha, "HEAD").returncode == 0:
                found = row
                break
    if record and found is None:
        entries.append({"key": key, "recordedAtUtc": datetime.now(timezone.utc).isoformat(), **(meta or {})})
        write_json(lpath, {"schemaVersion": "awx.git-dedupe-ledger.v1", "entries": entries[-DEDUPE_MAX:]})
    return found


def extract_journal_experience(repo: Path, task_id: str, agent: str, selected: list[str]) -> dict[str, str | list[str]]:
    jpath = repo / "data" / "agent-handoff" / "codex-autonomy" / task_id / "journal.json"
    rel = jpath.relative_to(repo).as_posix()
    if not valid_path(rel) or not jpath.is_file() or not safe_regular(repo, rel):
        return {}
    try:
        import work_journal as wj
        _, journal = wj.load(repo, task_id, locked=False)
    except Exception:
        return {}
    if journal.get("agent") != agent:
        return {}
    planned = {str(p).casefold() for p in (journal.get("plannedScope") or [])}
    if planned and not ({p.casefold() for p in selected} & planned):
        return {}
    exp = wj._handoff_experience(journal, "PASS")
    out: dict[str, str | list[str]] = {}
    for src, dst in (("designIntent", "Decision"), ("reusablePatterns", "Pattern"),
                     ("failedApproaches", "Failed-Approach"), ("followUps", "Follow-Up")):
        vals = [x[:240] for x in (exp.get(src) or []) if x]
        if vals:
            out[dst] = vals[-1] if dst == "Decision" else vals[:4]
    return out


def _guard_and_prepare(repo: Path, args, paths: list[str], receipt: dict) -> None:
    heal_or_wait_index_lock(repo, receipt, dry_run=args.dry_run)
    if gate.user_commit_window_open(repo) is not None:
        raise CycleError("user-commit-window-open")
    remote = gate.remote_status(repo)
    if remote["forbiddenRemote"] or remote["originMismatch"]:
        raise CycleError("repository-remote-policy")
    if not hooks_active(repo, "pre-commit"):
        raise CycleError("commit-hook-inactive")
    blocked, _, _ = ownership(repo, args.task_id, args.agent, live=True)
    if any(overlap(p, foreign) for p in paths for foreign in blocked):
        raise CycleError("foreign-lease-or-claim")


def _commit_with_metadata(repo: Path, args, selected: list[str], message: str, trailers: dict, deltas: list[str], receipt: dict) -> None:
    with tempfile.TemporaryDirectory(prefix="awx-risk-commit-") as folder:
        msg = Path(folder) / "message.txt"
        msg.write_text(message, encoding="utf-8", newline="\n")
        cmd = ["--repo", str(repo), "--message-file", str(msg), "--task-id", args.task_id,
               "--agent", args.agent, "--preserve-foreign-staged", "--no-stale-lock-clear"]
        if trailers:
            cmd.extend(("--experience-json", json.dumps(trailers, ensure_ascii=False)))
        for delta in deltas:
            cmd.extend(("--metric-delta", delta))
        for p in selected:
            cmd.extend(("--path", p))
        code, result = tool_json(repo, "agent_git_vibe_commit.py", cmd, HELPER_TIMEOUT)
    sha = result.get("committed") or (result.get("detail") or {}).get("commit")
    receipt.update(committed=sha, helperExit=code, foreignStagingPreserved=result.get("foreignStagingPreserved"),
                   journalNote=result.get("journalNote"))
    if code or result.get("outcome") not in {"committed", "noop"}:
        raise CycleError("commit-recorded-needs-reconciliation" if sha else result.get("deferred", "commit-helper-deferred"))
    receipt["outcome"] = result["outcome"]


def _handle_failure_recovery(repo: Path, args, sealed: dict, receipt: dict, reason: str) -> None:
    if getattr(args, "checkpoint_on_defer", False) and sealed:
        try:
            cp = ensure_recovery_point(repo, args.task_id, args.agent, list(sealed), stage="post")
            receipt["deferredCheckpoint"] = {"ref": cp.get("ref"), "commit": cp.get("commit"), "manifest": cp.get("manifest")}
        except CycleError:
            pass
    if getattr(args, "rollback_on_verify_fail", False) and sealed:
        rb = selective_rollback(repo, args.task_id, args.agent, sealed_postimages=sealed)
        receipt["rollback"] = rb
        journal_note(repo, args.task_id, f"AUTO:rollback reason={reason} outcome={rb['outcome']}")


def run_conditional_unit(repo: Path, args, receipt: dict) -> None:
    raw_paths = sorted(dict.fromkeys(p.replace("\\", "/").strip() for p in (args.path or []) if p))
    if not raw_paths or len(raw_paths) > MAX_PATHS:
        raise CycleError("invalid-selected-paths" if not raw_paths else "blast-radius-paths")
    if not task_id_safe(args.task_id) or not task_id_safe(args.agent):
        raise CycleError("invalid-task-or-agent")
    tiers = {p: classify_risk_path(p)[0] for p in raw_paths}
    if any(t == "forbidden" for t in tiers.values()):
        raise CycleError("forbidden-or-temp-path")
    transient = [p for p, t in tiers.items() if t == "transient_ephemeral"]
    active_paths = [p for p in raw_paths if p not in transient]
    if transient:
        receipt["transientSkippedPaths"] = transient
    if not active_paths:
        receipt.update(outcome="noop", statusClass="transient_skipped", reason="transient-artifact-no-commit")
        return
    branch = git_text(repo, "branch", "--show-current")
    head = git_text(repo, "rev-parse", "--verify", "HEAD")
    if not branch:
        raise CycleError("branch-changed-or-detached")
    receipt.update(branch=branch, headBefore=head)
    if args.transition in {"pre_high_risk_backup", "interruption_checkpoint"}:
        blocked, _, _ = ownership(repo, args.task_id, args.agent, live=True)
        if any(overlap(p, f) for p in active_paths for f in blocked):
            raise CycleError("foreign-lease-or-claim")
        stage = "pre" if args.transition == "pre_high_risk_backup" else "post"
        rec = {"dryRun": True, "stage": stage, "paths": active_paths} if args.dry_run else ensure_recovery_point(
            repo, args.task_id, args.agent, active_paths, stage=stage)
        kind = "backed_up" if stage == "pre" else "checkpointed"
        if not args.dry_run:
            journal_note(repo, args.task_id, f"AUTO:{kind} ref={rec.get('ref')} manifest={rec.get('manifest')}")
        receipt.update(outcome="plan" if args.dry_run else kind, statusClass="shadow_checkpoint", recovery=rec)
        return
    images = postimages(repo, active_paths, scan=True)
    selected = selected_diff(repo, active_paths, images)
    receipt["paths"] = selected
    if not selected:
        receipt.update(outcome="noop", statusClass="noop")
        return
    sealed = {p: images[p] for p in selected}
    pre_ok, pre_doc = has_valid_pre_backup(repo, args.agent, args.task_id, selected, current_images=sealed)
    risk = evaluate_risk(selected, transition=args.transition, experimental=args.experimental,
                         has_pre_backup=pre_ok, has_perf_receipt=bool(args.perf_receipt),
                         branch=branch, head_before=head, images=sealed)
    receipt["risk"] = risk
    if pre_doc:
        receipt["recovery"] = {"ref": pre_doc.get("ref"), "commit": pre_doc.get("commit")}
    if risk["holdReason"]:
        raise CycleError(risk["holdReason"])
    if check_or_record_dedupe(repo, risk["commitKey"]) is not None:
        receipt.update(outcome="noop", statusClass="duplicate_skipped", reason="duplicate-state-skipped")
        return
    purpose = (args.purpose or "").strip()
    if not 1 <= len(purpose) <= 260:
        raise CycleError("purpose-required")
    commands = list(dict.fromkeys([*(args.verify_cmd or []), *(infer_verify_commands(repo, selected) if args.auto_verify else [])]))
    if not commands or len(commands) > 24:
        raise CycleError("verification-required")
    parsed = [[sys.executable if i == 0 and tok == "python" else tok for i, tok in enumerate(shlex.split(c))] for c in commands]
    scripts = sorted({tok for cmd in parsed for tok in cmd[1:] if tok.startswith("scripts/") and valid_path(tok)})
    v_imgs = postimages(repo, scripts, scan=True)
    receipt.update(postimages=sealed, verificationCount=len(commands), verificationContext=_canon_sha([parsed, v_imgs]))
    _guard_and_prepare(repo, args, selected, receipt)
    if args.dry_run:
        receipt.update(outcome="plan", statusClass="plan_only")
        return
    deltas = list(args.metric_delta or [])
    try:
        if args.perf_receipt:
            perf = validate_perf_receipt(repo, args.perf_receipt, sealed)
            if perf["baselineRef"] != head:
                raise CycleError("perf-receipt-baseline-mismatch")
            receipt["performance"] = perf
            deltas.extend(d for d in perf["metricDeltas"] if d not in deltas)
        if not reuse_verification(repo, args.reuse_verify_receipt, receipt):
            verify(repo, parsed, receipt)
    except CycleError as exc:
        _handle_failure_recovery(repo, args, sealed, receipt, str(exc))
        raise
    _guard_and_prepare(repo, args, selected, receipt)
    if (postimages(repo, active_paths, scan=True) != images or postimages(repo, scripts, scan=True) != v_imgs
            or selected_diff(repo, active_paths, images) != selected
            or git_text(repo, "rev-parse", "--verify", "HEAD") != head
            or git_text(repo, "branch", "--show-current") != branch):
        raise CycleError("candidate-changed-after-verification")
    rec_tag = f"; recovery={pre_doc.get('ref')}" if pre_doc and pre_doc.get("ref") else ""
    msg = format_commit_message(
        purpose, purpose, f"{len(commands)} focused check(s) passed (audit {receipt['runId']})",
        f"Owned paths only; risk={risk['riskTier']}; transition={args.transition}{rec_tag}.",
    )
    trailers = extract_journal_experience(repo, args.task_id, args.agent, selected)
    _commit_with_metadata(repo, args, selected, msg, trailers, deltas, receipt)
    receipt["statusClass"] = "committed_local" if receipt["outcome"] == "committed" else "noop"
    if receipt["outcome"] == "committed":
        check_or_record_dedupe(repo, risk["commitKey"], record=True, meta={"committed": receipt["committed"], "taskId": args.task_id, "branch": branch})


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("classify")
    c.add_argument("--path", action="append", required=True)
    c.add_argument("--transition", default="verified_feature_complete", choices=TRANSITIONS)
    c.add_argument("--experimental", action="store_true")
    b = sub.add_parser("backup")
    b.add_argument("--repo", default=".", type=Path)
    b.add_argument("--task-id", required=True)
    b.add_argument("--agent", default="codex")
    b.add_argument("--stage", default="pre", choices=("pre", "post"))
    b.add_argument("--path", action="append", required=True)
    rs = sub.add_parser("restore")
    rs.add_argument("--repo", default=".", type=Path)
    rs.add_argument("--task-id", required=True)
    rs.add_argument("--agent", default="codex")
    rs.add_argument("--sealed-json", required=True)
    rn = sub.add_parser("run")
    rn.add_argument("--repo", default=".", type=Path)
    rn.add_argument("--path", action="append", required=True)
    rn.add_argument("--task-id", required=True)
    rn.add_argument("--agent", default="codex")
    rn.add_argument("--purpose", default="")
    rn.add_argument("--transition", default="verified_feature_complete", choices=TRANSITIONS)
    rn.add_argument("--experimental", action="store_true")
    rn.add_argument("--verify-cmd", action="append")
    rn.add_argument("--auto-verify", action="store_true")
    rn.add_argument("--reuse-verify-receipt", type=Path)
    rn.add_argument("--perf-receipt", type=Path)
    rn.add_argument("--metric-delta", action="append")
    rn.add_argument("--rollback-on-verify-fail", action="store_true")
    rn.add_argument("--checkpoint-on-defer", action="store_true")
    rn.add_argument("--non-blocking", action="store_true")
    rn.add_argument("--dry-run", action="store_true")
    rn.add_argument("--json", action="store_true")
    return p


def main(argv=None) -> int:
    args = _build_parser().parse_args(argv)
    if args.cmd == "classify":
        t0 = time.perf_counter()
        res = evaluate_risk(args.path, transition=args.transition, experimental=args.experimental)
        res["classifyElapsedMs"] = round((time.perf_counter() - t0) * 1000, 3)
        return emit({"schemaVersion": SCHEMA, "outcome": "classified", **res}, 0)
    repo = args.repo.resolve()
    if args.cmd in {"backup", "restore"}:
        try:
            if not exact_root(repo) or not gate.repo_allowed(repo):
                raise CycleError("repo-not-allowed")
            if args.cmd == "backup":
                res = ensure_recovery_point(repo, args.task_id, args.agent, args.path, stage=args.stage)
                return emit({"schemaVersion": SCHEMA, "outcome": "backed_up", **res}, 0)
            raw = args.sealed_json.strip()
            sealed = json.loads(raw if raw.startswith("{") else Path(raw).read_text(encoding="utf-8"))
            res = selective_rollback(repo, args.task_id, args.agent, sealed_postimages=sealed)
            return emit({"schemaVersion": SCHEMA, **res}, 0 if res["outcome"] == "rolled_back" else 2)
        except (CycleError, OSError, ValueError) as exc:
            return emit({"schemaVersion": SCHEMA, "outcome": "deferred", "deferred": str(exc) if isinstance(exc, CycleError) else "risk-io-error"}, 2)
    receipt = {"schemaVersion": SCHEMA, "runId": uuid.uuid4().hex, "startedAtUtc": datetime.now(timezone.utc).isoformat(),
               "dryRun": args.dry_run, "verification": [], "paths": [], "committed": None, "deferred": None}
    code, log = 0, None
    try:
        if not exact_root(repo) or not gate.repo_allowed(repo):
            raise CycleError("repo-not-allowed")
        log = repo / "var" / "git-autocommit" / "runs" / f"{receipt['runId']}.json"
        if not safe_regular(repo, log.relative_to(repo).as_posix(), missing=True) or not safe_regular(repo, "var/git-autocommit/state.lock", missing=True):
            raise CycleError("audit-or-lock-path-unsafe")
        write_json(log, {**receipt, "outcome": "started"})
        with Store(log.parent.parent).mutex():
            run_conditional_unit(repo, args, receipt)
    except CycleError as exc:
        receipt.update(outcome="deferred", deferred=str(exc), statusClass="deferred_hold")
        code = 2
    except (CoordError, OSError, ValueError):
        receipt.update(outcome="deferred", deferred="cycle-lock-or-io-error", statusClass="deferred_hold")
        code = 2
    if log is not None and log.exists():
        receipt["receipt"] = log.relative_to(repo).as_posix()
        write_json(log, receipt)
    if code != 0 and getattr(args, "non_blocking", False):
        receipt.update(nonBlocking=True, deferredExit=code)
        code = 0
    return emit(receipt, code)


if __name__ == "__main__":
    raise SystemExit(main())
