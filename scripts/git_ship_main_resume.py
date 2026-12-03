#!/usr/bin/env python3
"""Fingerprint-verified checkpoint and resume state manager for Git-Ship-Main."""
from __future__ import annotations

import hashlib, json, os, re, time
from pathlib import Path

if __package__:
    from . import (git_conditional_push as conditional_push, git_guard_fast as guard_fast,
                   git_ship, git_ship_concurrency, git_ship_main_merge as main_merge,
                   git_ship_report, git_ship_scope)
else:
    import git_conditional_push as conditional_push, git_guard_fast as guard_fast
    import git_ship, git_ship_concurrency, git_ship_main_merge as main_merge
    import git_ship_report, git_ship_scope

RESUME_SCHEMA = "awx.git-ship-main.resume.v1"
RESUME_STATE_JSON = git_ship_report.MAIN_SHIP_DIR / "resume-state.json"
VALID_STATES = ("READY", "RUNNING", "RETRYABLE", "BLOCKED", "PARTIAL", "SUCCESS", "FAILED")
OID_RE = main_merge.OID_RE


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_digest_or_none(path: Path) -> str:
    try:
        return _sha256_bytes(path.read_bytes()) if path.is_file() else "absent"
    except OSError:
        return "unreadable"


def repo_branch_fingerprint(root: Path, remote: str, src_branch: str, target_branch: str = "main") -> dict:
    norm_root = str(Path(root).resolve()).replace("\\", "/").lower()
    return {"repoRootHash": _sha256_bytes(norm_root.encode("utf-8")), "remote": str(remote),
            "sourceBranch": str(src_branch), "targetBranch": str(target_branch)}


def compute_policy_digest(root: Path, snapshot_prefix: str, run_candidate_tests: bool) -> str:
    root = Path(root)
    payload = {"scannerVersion": guard_fast.scanner_version(),
               "allowDigest": _file_digest_or_none(root / guard_fast.ALLOW_REL),
               "legacyRemovalsDigest": _file_digest_or_none(root / git_ship_scope.LEGACY_REMOVALS_REL),
               "snapshotPrefix": snapshot_prefix or "", "runCandidateTests": bool(run_candidate_tests)}
    return _sha256_bytes(json.dumps(payload, sort_keys=True).encode("utf-8"))


def compute_ownership_digest(own: dict, can_commit: bool) -> str:
    payload = {"canCommit": bool(can_commit),
               "leases": sorted(own.get("foreignLeasePaths", [])),
               "scopeClaims": sorted(own.get("foreignScopeClaimPaths", [])),
               "coordClaims": sorted(own.get("foreignCoordinatorClaimPaths", []))}
    return _sha256_bytes(json.dumps(payload, sort_keys=True).encode("utf-8"))


def compute_scope_digest(root: Path, scope: dict, holds: dict) -> str:
    ready_paths = sorted(r["path"] for r in scope.get("ready", []))
    try:
        hashes = git_ship_concurrency.hash_worktree_files(root, ready_paths) if ready_paths else {}
    except ValueError:
        hashes = {p: "unhashable" for p in ready_paths}
    actionable_holds = {k: sorted(map(str, v)) for k, v in sorted((holds or {}).items())
                        if v != ["crlf-only"] and v != ["quarantined:bulk-delete-wave"]}
    payload = {"ready": hashes, "holds": actionable_holds, "quarantined": len(scope.get("quarantined", []))}
    return _sha256_bytes(json.dumps(payload, sort_keys=True).encode("utf-8"))


def load_resume_state(root: Path) -> dict | None:
    target = Path(root) / RESUME_STATE_JSON
    try:
        doc = json.loads(target.read_text(encoding="utf-8")) if target.is_file() else None
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict) or doc.get("schemaVersion") != RESUME_SCHEMA:
        return None
    return doc if doc.get("state") in VALID_STATES else None


def select_task_id(prev: dict | None, repo_branch: dict) -> str:
    if isinstance(prev, dict) and prev.get("repoBranch") == repo_branch:
        if prev.get("state") in ("READY", "RUNNING", "RETRYABLE", "BLOCKED", "PARTIAL") and prev.get("taskId"):
            return str(prev["taskId"])
    return f"main-sync-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}-{os.getpid()}"


def classify_failure_category(summary: dict, code: int) -> str:
    if summary.get("failureCategory"):
        return str(summary["failureCategory"])
    err = str(summary.get("error") or "")
    if code == git_ship.EXIT_LOCK or summary.get("lockFailure"):
        return "잠금 대기 초과"
    if code == git_ship.EXIT_SECRET:
        return "실제 비밀정보 또는 가드 규칙 차단"
    if "initial-integration-approval-required" in err:
        return "최초 통합 승인 대기"
    if "conflict" in err or "remote-main-changed" in err:
        return "원격 기준선 변경 또는 병합 충돌"
    if re.search(r"401|403|429|auth|credential|forbidden|rate.?limit", err, re.I):
        return "인증·권한 또는 요청 한도 제한"
    if code == git_ship.EXIT_VERIFY:
        return "원격 반영 후 검증 불일치"
    if summary.get("ownershipDeferredReason"):
        return "타 에이전트 소유권 보류"
    return "일반 실행 오류"


def terminal_resume_state(summary: dict, code: int) -> tuple[str, str]:
    err, fstep = str(summary.get("error") or ""), str(summary.get("failedStep") or "env")
    if code == 0:
        if summary.get("status") == "cancelled":
            return "BLOCKED", "initial-approval"
        if summary.get("partialShip") or summary.get("status") == "pr-branch-pushed":
            return "PARTIAL", "scope"
        return "SUCCESS", "noop"
    if code == git_ship.EXIT_SECRET:
        return "BLOCKED", ("scope" if fstep == "scope" else "candidate")
    if code == git_ship.EXIT_LOCK:
        return "RETRYABLE", ("push" if summary.get("candidateOid") else "source-sync")
    if code == git_ship.EXIT_VERIFY:
        return "RETRYABLE", "verify"
    if code == git_ship.EXIT_POLICY:
        if "remote-main-changed" in err:
            return "RETRYABLE", "compare"
        return "BLOCKED", ("initial-approval" if "initial-integration-approval" in err else fstep)
    return ("RETRYABLE", "push") if summary.get("candidateOid") else ("RETRYABLE", fstep)


def _preserved_candidate_doc(prev_resume: dict | None, state_ctx: dict, summary: dict) -> dict:
    cand_oid, cand_tree = summary.get("candidateOid"), summary.get("candidateTree")
    if cand_oid:
        return {"candidateOid": cand_oid, "candidateTree": cand_tree,
                "parents": state_ctx.get("candidateParents") or [],
                "resolvedConflicts": state_ctx.get("resolvedConflicts") or [],
                "checks": state_ctx.get("candidateChecks") or []}
    rr = prev_resume.get("remoteReflected") if isinstance(prev_resume, dict) else None
    if (isinstance(prev_resume, dict) and isinstance(prev_resume.get("taskId"), str)
            and prev_resume.get("taskId") == state_ctx.get("taskId")
            and prev_resume.get("repoBranch") == state_ctx.get("repoBranch")
            and isinstance(rr, dict) and rr.get("reflected") is False
            and prev_resume.get("lastCompletedStep") in ("candidate", "initial-approval", "push", "verify")):
        cur_local = summary.get("sourceSha") or summary.get("localSha")
        cur_remote = summary.get("mainBeforeSha") or summary.get("remoteSha")
        if (prev_resume.get("localSha") == cur_local and prev_resume.get("remoteSha") == cur_remote
                and prev_resume.get("worktreeHeadSha") == state_ctx.get("worktreeHeadSha")
                and prev_resume.get("policyDigest") == state_ctx.get("policyDigest")
                and prev_resume.get("scopeDigest") == state_ctx.get("scopeDigest")
                and prev_resume.get("ownershipDigest") == state_ctx.get("ownershipDigest")
                and isinstance(prev_resume.get("candidate"), dict)):
            return prev_resume["candidate"]
    return {"candidateOid": None, "candidateTree": None, "parents": [], "resolvedConflicts": [], "checks": []}


def save_checkpoint(root: Path, state_ctx: dict, *, state: str, last_step: str,
                    resumable_from: str, summary: dict, prev_resume: dict | None = None,
                    plan_only: bool = False) -> Path | None:
    if plan_only or not Path(root).is_dir():
        return None
    doc = {
        "schemaVersion": RESUME_SCHEMA,
        "taskId": state_ctx.get("taskId"),
        "state": state,
        "resumableFrom": resumable_from,
        "lastCompletedStep": last_step,
        "repoBranch": state_ctx.get("repoBranch"),
        "localSha": summary.get("sourceSha") or summary.get("localSha"),
        "worktreeHeadSha": state_ctx.get("worktreeHeadSha"),
        "remoteSha": summary.get("mainBeforeSha") or summary.get("remoteSha"),
        "candidate": _preserved_candidate_doc(prev_resume, state_ctx, summary),
        "scopeDigest": state_ctx.get("scopeDigest") or "",
        "policyDigest": state_ctx.get("policyDigest") or "",
        "ownershipDigest": state_ctx.get("ownershipDigest") or "",
        "remoteReflected": {"reflected": bool(summary.get("pushed") and summary.get("verified")),
                            "targetBranch": summary.get("branch") or main_merge.DEFAULT_TARGET_BRANCH,
                            "observedRemoteSha": summary.get("remoteSha"),
                            "verifiedTree": bool((summary.get("verification") or {}).get("ok"))},
        "skippedSteps": list(dict.fromkeys(summary.get("skippedSteps") or [])),
        "failureCategory": summary.get("failureCategory") or "",
        "updatedAtUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    redacted = git_ship_report._redact_value(doc, root=root)
    target = Path(root) / RESUME_STATE_JSON
    try:
        git_ship_report._write_json(target, redacted)
        return target
    except OSError:
        return None


def recover_post_push_if_reflected(g: git_ship.Git, root: Path, prev: dict | None, state_ctx: dict,
                                   remote: str, urls: tuple[str, str], is_local: bool, src_branch: str,
                                   main_sha: str | None, src_sha: str | None, scope: dict, emit, summary: dict) -> bool:
    if not isinstance(prev, dict) or prev.get("repoBranch") != state_ctx.get("repoBranch"):
        return False
    if prev.get("state") not in ("RUNNING", "RETRYABLE", "FAILED"):
        return False
    if (prev.get("remoteReflected") or {}).get("reflected") is True:
        return False
    cand_doc = prev.get("candidate")
    if not isinstance(cand_doc, dict):
        return False
    prev_cand = str(cand_doc.get("candidateOid") or "")
    if not (OID_RE.fullmatch(prev_cand) and main_sha and main_sha == prev_cand):
        return False
    if scope.get("ready"):
        return False
    if src_sha and g.run(["merge-base", "--is-ancestor", src_sha, main_sha])[0] != 0:
        return False
    local_head = (g.try_out(["rev-parse", "--verify", "HEAD"]) or "").strip()
    pub = conditional_push._load_state(root, src_branch)
    projected = bool(src_sha and pub.get("publishedOid") == src_sha and pub.get("sourceHead") == local_head)
    if local_head and not projected and g.run(["merge-base", "--is-ancestor", local_head, main_sha])[0] != 0:
        return False
    cand_tree = str(cand_doc.get("candidateTree") or "")
    summary.update(_activeStep="verify", candidateOid=prev_cand, candidateTree=cand_tree, verified=False)
    if not OID_RE.fullmatch(cand_tree):
        raise git_ship.ShipError(git_ship.EXIT_VERIFY, "checkpoint-candidate-tree-invalid")
    live_tree = (g.try_out(["--no-replace-objects", "rev-parse", "--verify", f"{prev_cand}^{{tree}}"]) or "").strip()
    if live_tree != cand_tree:
        raise git_ship.ShipError(git_ship.EXIT_VERIFY, "checkpoint-candidate-tree-mismatch")
    ver = main_merge._verify_remote_commit_and_tree(
        g, root, remote, urls[1], is_local, main_merge.DEFAULT_TARGET_BRANCH, prev_cand, cand_tree, summary=summary)
    skipped = ["source-sync", "compare", "candidate", "push"]
    emit(f"[재개] 이전 실행의 병합 후보({prev_cand[:12]})가 이미 원격 main에 반영되어 중복 푸시 없이 검증으로 복구했습니다.")
    summary.update(status="pushed", pushMode="resumed-post-push-verify", pushed=True, verified=True,
                   commitSha=prev_cand, candidateOid=prev_cand, candidateTree=cand_tree, localSha=prev_cand,
                   remoteSha=main_sha, partialShip=bool(summary["remainingChanges"]), resumed=True,
                   resumedFrom="post-push-verify", skippedSteps=skipped, verification=ver)
    return True


def try_reuse_verified_candidate(g: git_ship.Git, root: Path, prev: dict | None, state_ctx: dict,
                                 cmp_info: dict, emit, summary: dict) -> dict | None:
    if (not isinstance(prev, dict) or not isinstance(prev.get("taskId"), str)
            or not prev["taskId"].strip() or prev.get("taskId") != state_ctx.get("taskId")
            or prev.get("repoBranch") != state_ctx.get("repoBranch")):
        return None
    rr = prev.get("remoteReflected")
    if (not isinstance(rr, dict) or rr.get("reflected") is not False
            or prev.get("lastCompletedStep") not in ("candidate", "initial-approval", "push", "verify")):
        return None
    cand_doc = prev.get("candidate") or {}
    prev_cand, prev_tree = str(cand_doc.get("candidateOid") or ""), str(cand_doc.get("candidateTree") or "")
    if not (OID_RE.fullmatch(prev_cand) and OID_RE.fullmatch(prev_tree)):
        return None
    main_sha, source_sha = cmp_info.get("mainSha"), cmp_info.get("sourceSha")
    if prev.get("remoteSha") != main_sha:
        summary["invalidatedCandidate"] = prev_cand
        emit(f"[재개] 원격 main 변경 감지({str(prev.get('remoteSha') or '')[:12]} -> {str(main_sha or '')[:12]}) — 이전 후보({prev_cand[:12]})를 무효화하고 재생성합니다.")
        return None
    if (prev.get("localSha") != source_sha
            or prev.get("worktreeHeadSha") != state_ctx.get("worktreeHeadSha")
            or prev.get("policyDigest") != state_ctx.get("policyDigest")
            or prev.get("scopeDigest") != state_ctx.get("scopeDigest")
            or prev.get("ownershipDigest") != state_ctx.get("ownershipDigest")):
        return None
    if g.run(["cat-file", "-e", f"{prev_cand}^{{commit}}"])[0] != 0:
        return None
    live_tree = (g.try_out(["rev-parse", "--verify", f"{prev_cand}^{{tree}}"]) or "").strip()
    if live_tree != prev_tree:
        return None
    parents = main_merge._git_env_run(g, ["show", "-s", "--format=%P", prev_cand]).stdout.strip().split()
    expected_parents = [main_sha, source_sha] if main_sha else []
    if parents != expected_parents:
        return None
    safety = main_merge.verify_candidate_safety(g, root, cmp_info, prev_cand, prev_tree)
    tree_paths = set(main_merge._git_nul_paths(g, ["ls-tree", "-r", "--name-only", "-z", prev_cand], "candidate-ls-tree-failed"))
    curated_kept = [p for p in cmp_info.get("curatedMainPaths", []) if p in tree_paths]
    cdiff = main_merge._diff_summary(g, main_sha, prev_cand) if main_sha else cmp_info["diff"]
    diff_total = sum(cdiff[k] for k in ("addedCount", "modifiedCount", "deletedCount"))
    dom_counts = cdiff.get("domainCounts") or ({"main-merge": diff_total} if diff_total else {})
    summary.update(candidateOid=prev_cand, candidateTree=prev_tree, localSha=prev_cand, shipped=diff_total,
                   domainCounts=dom_counts, resumed=True,
                   resumedFrom=str(prev.get("lastCompletedStep") or "candidate"), reusedCandidate=True)
    summary.setdefault("skippedSteps", []).append("candidate")
    emit(f"[재개] 지문 검증 일치(후보 SHA: {prev_cand[:12]}) — 격리 후보 재생성을 건너뛰고 검증된 후보를 재사용합니다.")
    return {"ok": True, "candidateOid": prev_cand, "candidateTree": prev_tree, "parents": parents, "candidateDiff": cdiff,
            "resolvedConflicts": cand_doc.get("resolvedConflicts", []), "curatedPreserved": curated_kept,
            "safety": safety, "checks": cand_doc.get("checks", []), "reused": True}
