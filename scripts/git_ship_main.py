#!/usr/bin/env python3
"""Git-Ship-Main.bat entrypoint: low-coupling, fine-grained-lock GitHub main sync."""
from __future__ import annotations

import argparse, json, os, re, sys
from contextlib import ExitStack
from pathlib import Path

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

if __package__:
    from . import (git_ship, git_ship_concurrency, git_ship_easy, git_ship_env,
                   git_ship_main_merge as main_merge, git_ship_main_resume as main_resume,
                   git_ship_main_source as main_source, git_ship_report, git_ship_sync)
else:
    import git_ship, git_ship_concurrency, git_ship_easy, git_ship_env
    import git_ship_main_merge as main_merge, git_ship_main_resume as main_resume
    import git_ship_main_source as main_source, git_ship_report, git_ship_sync

MAIN_RECEIPT_DIR = git_ship_report.MAIN_SHIP_DIR
INITIAL_PLAN_JSON = MAIN_RECEIPT_DIR / "initial-integration-plan.json"
INITIAL_APPROVAL_JSON = main_source.INITIAL_APPROVAL_JSON
RESUME_STATE_JSON = main_resume.RESUME_STATE_JSON
MAIN_LOCK_PATHS = (git_ship_concurrency.MAIN_LOCK_REL,)
_non_ready_index_digest = main_source.non_ready_index_digest
USAGE = ("사용법: Git-Ship-Main.bat (더블클릭) 또는 python -B scripts/git_ship_main.py "
         "[--root <repo>] [--git-exe <git>] [--one-click [--plan-only] [--approve-initial] [--skip-source-sync]]\n"
         "비대화 환경에서는 --one-click 또는 --plan-only 를 지정하세요 (exit 2).")


def _worktree_snapshot(g: git_ship.Git, root: Path) -> tuple[str | None, str, str]:
    head = (g.try_out(["rev-parse", "--verify", "HEAD"]) or "").strip() or None
    return head, git_ship_easy._ship_branch(g), _non_ready_index_digest(g, root, set())


def _seed_baseline_shas(g: git_ship.Git, root: Path, remote: str, src_branch: str, summary: dict) -> tuple[str | None, str | None, str | None]:
    head_0 = (g.try_out(["rev-parse", "--verify", "HEAD"]) or "").strip() or None
    cached_main = (g.try_out(["rev-parse", "--verify", f"refs/remotes/{remote}/{main_merge.DEFAULT_TARGET_BRANCH}"])
                   or g.try_out(["rev-parse", "--verify", f"refs/heads/{main_merge.DEFAULT_TARGET_BRANCH}"]) or "").strip() or None
    cached_src = (g.try_out(["rev-parse", "--verify", f"refs/remotes/{remote}/{src_branch}"]) or "").strip() or None
    if not cached_main:
        try:
            urls = git_ship_easy._ship_remote_urls(g, remote)
            if git_ship_easy._local_bare_remote(g, root, urls):
                cached_main = git_ship_sync._ls_remote_sha(g, root, remote, main_merge.DEFAULT_TARGET_BRANCH)
                cached_src = cached_src or git_ship_sync._ls_remote_sha(g, root, remote, src_branch)
        except Exception:
            pass
    summary.update(localSha=cached_src or head_0, remoteSha=cached_main, mainBeforeSha=cached_main, sourceSha=cached_src or head_0)
    return head_0, cached_main, cached_src


def _assert_primary_worktree_healthy(g: git_ship.Git, root: Path, src_branch: str, summary: dict) -> None:
    if git_ship_easy._ship_branch(g) != src_branch or _non_ready_index_digest(g, root, set()) == "corrupt-index":
        summary["_activeStep"] = "worktree-preserve"
        raise git_ship.ShipError(git_ship.EXIT_ERROR, "primary-worktree-or-index-drifted")


def _check_main_env(g: git_ship.Git, root: Path, remote: str, src_branch: str,
                    allow_local_remote: bool, env_check, summary: dict) -> tuple[tuple[str, str], bool, str]:
    env = env_check(root, git_exe=g.exe, remote=remote)
    cur_branch = git_ship_easy._ship_branch(g) or env.get("branch") or ""
    allow_local = allow_local_remote or os.environ.get("AWX_SHIP_ALLOW_LOCAL_REMOTE") == "1"
    urls, is_local = None, False
    filtered = [row for row in (env.get("issues") or []) if row.get("code") != "PROTECTED_BRANCH"]
    if allow_local and all(row.get("code") == "WRONG_REMOTE" for row in filtered):
        try:
            urls = git_ship_easy._ship_remote_urls(g, remote)
            is_local = git_ship_easy._local_bare_remote(g, root, urls)
            filtered = [r for r in filtered if r.get("code") != "WRONG_REMOTE"] if is_local else filtered
        except (git_ship.ShipError, OSError, ValueError):
            pass
    if filtered:
        summary["nextActions"].extend(row["remediation"] for row in filtered if row.get("remediation"))
        raise git_ship.ShipError(git_ship.EXIT_POLICY, ", ".join(row["code"] for row in filtered) or "environment-blocked")
    if git_ship.repo_root(g).resolve() != root:
        raise git_ship.ShipError(git_ship.EXIT_POLICY, "runner-repo-root-mismatch")
    if cur_branch != src_branch:
        summary["nextActions"].append(f"기본 작업 공간 브랜치를 '{src_branch}'로 유지한 상태에서 실행하세요.")
        raise git_ship.ShipError(git_ship.EXIT_POLICY, f"primary-branch-mismatch:{cur_branch or 'detached'}!={src_branch}")
    urls = urls or git_ship_easy._ship_remote_urls(g, remote)
    summary.update(**({"remoteUrl": urls[1]} if not is_local else {}))
    return urls, is_local, cur_branch


def _print_initial_preview(compare_info: dict, candidate: dict, emit) -> None:
    diff = candidate.get("candidateDiff") or compare_info["diff"]
    emit("=== [최초 main 브랜치 이력 보존 통합 미리보기] ===")
    emit(f"  - 기존 main SHA: {compare_info['mainSha']} (커밋 {compare_info['mainCommitCount']}개 보존)")
    emit(f"  - 반영 개발 SHA: {compare_info['sourceSha']} (커밋 {compare_info['pendingCount']}개 보존)")
    emit(f"  - 통합 후보 SHA: {candidate['candidateOid']} (부모 2개 병합 커밋)")
    emit(f"  - 파일 변경 요약: 추가 {diff['addedCount']}개 · 수정 {diff['modifiedCount']}개 · 정리삭제 {diff['deletedCount']}개")
    if candidate.get("curatedPreserved"):
        emit(f"  - 보존된 main 전용/큐레이션 자산({len(candidate['curatedPreserved'])}개): {', '.join(candidate['curatedPreserved'][:8])}")
    if candidate.get("resolvedConflicts"):
        emit("  - 검증된 상위호환 자동 조정: " + ", ".join(f"{r['path']}({r['resolution']})" for r in candidate["resolvedConflicts"][:6]))


def _save_initial_plan(root: Path, compare_info: dict, candidate: dict) -> None:
    target = Path(root) / INITIAL_PLAN_JSON
    target.parent.mkdir(parents=True, exist_ok=True)
    cdiff = candidate.get("candidateDiff") or compare_info["diff"]
    doc = {"schemaVersion": "awx.git-ship-main.initial-plan.v1", "mainSha": compare_info.get("mainSha"),
           "sourceBranch": compare_info.get("sourceBranch"), "sourceSha": compare_info.get("sourceSha"),
           "candidateOid": candidate.get("candidateOid"), "candidateTree": candidate.get("candidateTree"),
           "parents": candidate.get("parents"), "mainCommitCount": compare_info.get("mainCommitCount"),
           "sourceCommitCount": compare_info.get("pendingCount"), "diffCounts": cdiff["counts"],
           "curatedPreserved": candidate.get("curatedPreserved", []), "resolvedConflicts": candidate.get("resolvedConflicts", [])}
    target.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _confirm_initial_integration(root: Path, compare_info: dict, candidate: dict, *,
                                 snapshot_prefix: str, approve_initial: bool, interactive: bool,
                                 input_fn, emit, summary: dict) -> bool:
    _print_initial_preview(compare_info, candidate, emit)
    _save_initial_plan(root, compare_info, candidate)
    main_sha = compare_info.get("mainSha")
    already_saved = main_source.has_persisted_initial_approval(root, main_sha, snapshot_prefix)
    if already_saved or main_source.has_initial_approval(root, main_sha, snapshot_prefix, approve_initial):
        if not already_saved:
            main_source.save_initial_approval(root, main_sha, snapshot_prefix)
        emit("[승인 확인] 최초 통합 승인이 확인되어 중복 질문 없이 원격 반영을 진행합니다.")
        return True
    if interactive:
        ans = git_ship_easy._ask(input_fn, "[최초 통합 승인] 위 계획을 GitHub main에 반영할까요? [1: 승인 / N: 취소]> ")
        if (ans or "").strip().lower() in ("1", "main", "y", "yes"):
            main_source.save_initial_approval(root, main_sha, snapshot_prefix)
            return True
        summary.update(status="cancelled", verified=False, pushed=False)
        summary["nextActions"].append("승인을 취소하여 원격 main 브랜치를 변경하지 않았습니다.")
        emit("[중단] 사용자 취소로 원격 main 반영을 건너뛰었습니다.")
        return False
    summary["nextActions"].append("최초 통합 계획(var/git-ship-main/initial-integration-plan.json)을 확인한 뒤 Git-Ship-Main.bat 더블클릭(콘솔 승인) 또는 --approve-initial 옵션으로 실행하세요.")
    raise git_ship.ShipError(git_ship.EXIT_POLICY, "initial-integration-approval-required")


def _verify_noop_main(g: git_ship.Git, root: Path, remote: str, urls: tuple[str, str],
                      is_local: bool, main_sha: str, summary: dict) -> None:
    main_tree = g.out(["rev-parse", "--verify", f"{main_sha}^{{tree}}"]).strip()
    ver = main_merge._verify_remote_commit_and_tree(g, root, remote, urls[1], is_local, main_merge.DEFAULT_TARGET_BRANCH, main_sha, main_tree, summary=summary)
    summary.update(status="noop", pushMode="noop", pushed=False, verified=True, localSha=main_sha,
                   remoteSha=main_sha, commitSha=None, shipped=0, verification=ver, partialShip=False)


def _build_verified_candidate(g: git_ship.Git, root: Path, cmp_info: dict, *,
                              run_tests: bool, plan_only: bool, summary: dict) -> dict:
    cand = main_merge.build_isolated_candidate(g, root, cmp_info, run_tests=run_tests, ephemeral_objects=plan_only)
    if not cand["ok"]:
        conflicts = cand.get("conflicts") or []
        summary["nextActions"].extend(["병합 충돌 파일(" + ", ".join(conflicts[:8]) + ")을 먼저 정리하세요."] if conflicts else [])
        raise git_ship.ShipError(git_ship.EXIT_POLICY, f"{cand['reason']}: {', '.join(conflicts[:8]) or cand.get('error', '')}")
    cdiff = cand.get("candidateDiff") or cmp_info["diff"]
    diff_total = sum(cdiff[k] for k in ("addedCount", "modifiedCount", "deletedCount"))
    dom_counts = cdiff.get("domainCounts") or ({"main-merge": diff_total} if diff_total else {})
    summary.update(candidateOid=cand["candidateOid"], candidateTree=cand["candidateTree"],
                   localSha=cand["candidateOid"], shipped=diff_total, domainCounts=dom_counts)
    return cand


def _push_under_main_lock(g: git_ship.Git, root: Path, remote: str, urls: tuple[str, str],
                          is_local: bool, src_branch: str, snapshot_prefix: str, cmp_info: dict,
                          cand: dict, state_ctx: dict, *, run_candidate_tests: bool, max_retries: int,
                          ownership_fn, emit, summary: dict, approval=None) -> str:
    max_wait = float(os.environ.get("AWX_MAIN_PUSH_LOCK_WAIT_S", "45.0"))
    for attempt in range(2):
        with ExitStack() as push_locks:
            summary["_activeStep"] = "lock"
            main_source.acquire_scoped_lock(root, push_locks, emit, summary, lock_paths=MAIN_LOCK_PATHS,
                                            max_wait_s=max_wait, slice_s=10.0, stage="main-push", step_tag="[7/8]")
            if attempt == 0 and ownership_fn is not None:
                ownership_fn(root)
            _assert_primary_worktree_healthy(g, root, src_branch, summary)
            summary["_activeStep"] = "push"
            emit("[7/8] GitHub main 전용 잠금(main.lock) 구간에서 푸시 및 원격 커밋·트리를 검증합니다...") if attempt == 0 else None
            _assert_primary_worktree_healthy(g, root, src_branch, summary)
            live_main = git_ship_easy._ls_remote_sha_bounded(g, root, remote, main_merge.DEFAULT_TARGET_BRANCH, retries=1)
            if live_main == cmp_info.get("mainSha"):
                main_resume.save_checkpoint(root, state_ctx, state="RUNNING", last_step="initial-approval",
                                            resumable_from="push", summary=summary)
                pushed = main_merge.push_and_verify_main(g, root, remote, urls[1], is_local, cmp_info, cand, max_retries=max_retries, summary=summary)
                summary.update(status=pushed["status"], branch=pushed["pushedBranch"], commitSha=pushed["publishedOid"],
                               localSha=pushed["publishedOid"], remoteSha=pushed["remoteAfter"], pushed=True, verified=True,
                               partialShip=bool(summary["remainingChanges"]), pushAttempts=pushed["pushAttempts"],
                               pushMode="pr-fallback" if pushed.get("prUrl") else "merge-fast-forward", verification=pushed["verification"])
                if pushed.get("prUrl"):
                    summary.update(prUrl=pushed["prUrl"], branchUrl=pushed["prUrl"])
                    summary["nextActions"].append(f"브랜치 보호 규칙에 따라 PR을 생성·병합하세요: {pushed['prUrl']}")
                state_ctx["lastCompletedStep"] = "verify"
                r_state, r_from = main_resume.terminal_resume_state(summary, 0)
                summary["resumeInfo"] = {"taskId": state_ctx.get("taskId"), "state": r_state, "lastCompletedStep": "verify",
                                         "resumableFrom": r_from, "skippedSteps": summary.get("skippedSteps") or []}
                main_resume.save_checkpoint(root, state_ctx, state=r_state, last_step="verify", resumable_from=r_from, summary=summary)
                git_ship_report.write_ship_receipt(root, summary, live_foreign_lock=False, receipt_dir=MAIN_RECEIPT_DIR)
                summary["_receiptWritten"] = True
                return "report"
        if approval is not None:
            raise git_ship.ShipError(git_ship.EXIT_POLICY, "remote-main-changed-before-push")
        summary["_activeStep"] = "compare"
        main_merge.ensure_commits_present(g, remote, [(main_merge.DEFAULT_TARGET_BRANCH, live_main or "")], allow_fetch=True)
        cmp_info = main_merge.compare_main_and_source(g, root, live_main, cmp_info["sourceSha"], src_branch, snapshot_prefix)
        summary.update(mainBeforeSha=live_main, remoteSha=live_main)
        if cmp_info["alreadySynced"]:
            summary["_activeStep"] = "verify"
            emit("[7/8] 앞선 main 반영 작업이 동일한 커밋을 이미 반영했습니다 — 원격 일치를 확인합니다.")
            _verify_noop_main(g, root, remote, urls, is_local, live_main, summary)
            state_ctx["lastCompletedStep"] = "verify"
            return "verify"
        if cmp_info["initialIntegration"] or attempt > 0:
            summary["nextActions"].append("원격 main 브랜치가 변경되었습니다. 변경된 기준선을 확인한 뒤 다시 실행하세요.")
            raise git_ship.ShipError(git_ship.EXIT_POLICY, "remote-main-changed-before-push")
        summary["_activeStep"] = "candidate"
        cand = _build_verified_candidate(g, root, cmp_info, run_tests=run_candidate_tests, plan_only=False, summary=summary)
        state_ctx.update(candidateParents=cand.get("parents"), resolvedConflicts=cand.get("resolvedConflicts"),
                         candidateChecks=cand.get("checks"), lastCompletedStep="candidate")
    raise git_ship.ShipError(git_ship.EXIT_POLICY, "remote-main-changed-before-push")


def _apply_easy_selection(g: git_ship.Git, root: Path, own: dict, scope: dict, summary: dict) -> dict:
    ready = {row["path"]: row for row in scope["ready"]}
    if not ready:
        return scope
    lease_paths = {*own.get("foreignLeasePaths", []), *own.get("foreignScopeClaimPaths", []),
                   *own.get("foreignCoordinatorClaimPaths", [])}
    selection = git_ship_easy.build_auto_ship_selection(g, root, lease_paths, post_scan_holds=summary["holds"])
    selected = set(selection["paths"])
    excluded = {entry["path"]: reason for entry, reason in selection["excluded"]}
    clean = [path for path in ready if path in selected]
    for path in ready.keys() - selected:
        summary["holds"][path] = selection["holds"].get(path) or [excluded.get(path, "easy-selection-changed")]
    clean = main_source._hold_scan_dependents(ready, clean, summary["holds"])
    main_source.refresh_remaining(summary, clean)
    return {**scope, "ready": [ready[path] for path in clean]}


def _prepare_scope_and_source(g: git_ship.Git, root: Path, cfg: dict, src_branch: str, *,
                              plan_only: bool, approve_initial: bool, skip_source_sync: bool,
                              run_candidate_tests: bool, interactive: bool, remote: str, allow_local_remote: bool,
                              max_retries: int, env_check, auth_check, ownership_fn, emit,
                              summary: dict, state_ctx: dict, prev_resume: dict | None, approval=None) -> tuple:
    head_0, cached_main, cached_src = _seed_baseline_shas(g, root, remote, src_branch, summary)
    state_ctx["worktreeHeadSha"] = head_0
    summary["_activeStep"] = "env"
    emit("[1/8] GitHub main 원클릭 반영을 시작합니다 — 저장소·인증·원격 SHA를 확인합니다...")
    urls, is_local, cur_branch = _check_main_env(g, root, remote, src_branch, allow_local_remote, env_check, summary)
    state_ctx["lastCompletedStep"] = "env"
    if not (plan_only or is_local or approve_initial or interactive or os.environ.get("AWX_PUBLISH_APPROVED") == "1"):
        summary["_activeStep"] = "approval"
        summary["nextActions"].append("콘솔에서 1번을 선택하거나 --approve-initial 옵션으로 실행하세요.")
        raise git_ship.ShipError(git_ship.EXIT_POLICY, "publish-approval-required")
    offline_plan = False
    if not is_local:
        summary["_activeStep"] = "auth"
        try:
            git_ship_easy._one_click_auth(g, root, remote, auth_check, summary)
            state_ctx["lastCompletedStep"] = "auth"
        except git_ship.ShipError as exc:
            if not (plan_only and cached_src and not re.search(r"401|403|429", exc.message or "")):
                raise
            offline_plan = True
            summary["nextActions"].clear()
            emit("[1/8] 미리보기 모드에서 자격 증명/네트워크 제한이 감지되어 로컬 원격 추적 참조로 비교합니다.")
    retries = 2 if max_retries > 0 else 0
    main_sha = cached_main if offline_plan else git_ship_easy._ls_remote_sha_bounded(g, root, remote, main_merge.DEFAULT_TARGET_BRANCH, retries=retries)
    src_sha = cached_src if offline_plan else git_ship_easy._ls_remote_sha_bounded(g, root, remote, src_branch, retries=retries)
    summary.update(mainBeforeSha=main_sha, remoteSha=main_sha, sourceSha=src_sha, localSha=src_sha or head_0)
    summary["_activeStep"] = "scope"
    own, can_commit, hold_reason = main_source.inspect_ownership_nonblocking(root, ownership_fn, emit, summary)
    scope = main_source.precheck_worktree_hazards(
        g, root, own, summary, can_commit=can_commit, hold_reason=hold_reason,
        check_ready_secrets=not plan_only, main_sha=main_sha, remote_src=src_sha, emit=emit)
    scope = _apply_easy_selection(g, root, own, scope, summary)
    if approval is not None:
        approval.check_base(g, src_sha, main=main_sha)
        scope = {**scope, "ready": list(approval.select({row["path"]: row for row in scope["ready"]}).values())}
    snapshot_prefix = cfg.get("snapshotSha", "")
    state_ctx.update(policyDigest=main_resume.compute_policy_digest(root, snapshot_prefix, run_candidate_tests),
                     ownershipDigest=main_resume.compute_ownership_digest(own, can_commit),
                     scopeDigest=main_resume.compute_scope_digest(root, scope, summary["holds"]),
                     lastCompletedStep="scope")
    if not plan_only:
        if main_resume.recover_post_push_if_reflected(g, root, prev_resume, state_ctx, remote, urls, is_local,
                                                      src_branch, main_sha, src_sha, scope, emit, summary):
            state_ctx["lastCompletedStep"] = "verify"
            return urls, is_local, snapshot_prefix, main_sha, src_sha, True
        main_resume.save_checkpoint(root, state_ctx, state="READY", last_step="scope", resumable_from="source-sync",
                                    summary=summary, prev_resume=prev_resume, plan_only=plan_only)
        summary["_activeStep"] = "source-sync"
        src_sha = main_source.sync_source_short_locked(
            g, root, remote, urls, src_branch, cur_branch, is_local, approve_initial, skip_source_sync,
            snapshot_prefix, max_retries, _check_main_env, env_check, ownership_fn, scope, main_sha, src_sha, emit, summary,
            approval=approval)
        main_sha = git_ship_easy._ls_remote_sha_bounded(g, root, remote, main_merge.DEFAULT_TARGET_BRANCH, retries=1)
        if approval is not None and main_sha != approval.main:
            raise git_ship.ShipError(git_ship.EXIT_POLICY, "remote-main-changed-before-push")
        state_ctx.update(worktreeHeadSha=(g.try_out(["rev-parse", "--verify", "HEAD"]) or "").strip() or head_0,
                         lastCompletedStep="source-sync")
        summary.update(mainBeforeSha=main_sha, remoteSha=main_sha, sourceSha=src_sha)
        main_resume.save_checkpoint(root, state_ctx, state="RUNNING", last_step="source-sync", resumable_from="compare",
                                    summary=summary, prev_resume=prev_resume, plan_only=plan_only)
    return urls, is_local, snapshot_prefix, main_sha, src_sha, False


def _run_pipeline_core(g: git_ship.Git, root: Path, cfg: dict, src_branch: str, *,
                       plan_only: bool, approve_initial: bool, skip_source_sync: bool,
                       run_candidate_tests: bool, interactive: bool, input_fn, remote: str,
                       allow_local_remote: bool, max_retries: int, env_check, auth_check,
                       ownership_fn, emit, summary: dict, state_ctx: dict, prev_resume: dict | None, approval=None) -> str:
    urls, is_local, snapshot_prefix, main_sha, src_sha, recovered = _prepare_scope_and_source(
        g, root, cfg, src_branch, plan_only=plan_only, approve_initial=approve_initial, skip_source_sync=skip_source_sync,
        run_candidate_tests=run_candidate_tests, interactive=interactive, remote=remote, allow_local_remote=allow_local_remote,
        max_retries=max_retries, env_check=env_check, auth_check=auth_check, ownership_fn=ownership_fn,
        emit=emit, summary=summary, state_ctx=state_ctx, prev_resume=prev_resume, approval=approval)
    if recovered:
        return "verify"
    summary["_activeStep"] = "compare"
    emit(f"[4/8] 원격 main 브랜치와 확정된 {src_branch} 스냅샷을 비교합니다...")
    if not src_sha:
        raise git_ship.ShipError(git_ship.EXIT_POLICY, f"remote-source-branch-missing:{src_branch}")
    main_merge.ensure_commits_present(g, remote, [(main_merge.DEFAULT_TARGET_BRANCH, main_sha or ""), (src_branch, src_sha)], allow_fetch=not plan_only)
    cmp_info = main_merge.compare_main_and_source(g, root, main_sha, src_sha, src_branch, snapshot_prefix)
    summary.update(sourceSha=src_sha, mainBeforeSha=main_sha, localSha=src_sha, remoteSha=main_sha,
                   commonAncestor=cmp_info["commonAncestor"], initialIntegration=cmp_info["initialIntegration"])
    state_ctx["lastCompletedStep"] = "compare"
    if cmp_info["alreadySynced"]:
        summary["_activeStep"] = "verify"
        emit("[5/8] 추가 커밋 없음 — 원격 main 브랜치가 이미 확정된 소스를 포함하고 있습니다.")
        if plan_only:
            summary.update(status="plan", commitSha=None, pushed=False, verified=None)
            return "plan"
        summary.setdefault("skippedSteps", []).extend(["candidate", "push"])
        _verify_noop_main(g, root, remote, urls, is_local, cmp_info["mainSha"], summary)
        state_ctx["lastCompletedStep"] = "verify"
        return "verify"
    summary["_activeStep"] = "candidate"
    cand = None if plan_only else main_resume.try_reuse_verified_candidate(g, root, prev_resume, state_ctx, cmp_info, emit, summary)
    if cand is None:
        emit("[5/8] 잠금 없이 격리된 임시 환경에서 main 병합 후보를 생성하고 보안·충돌을 검사합니다...")
        cand = _build_verified_candidate(g, root, cmp_info, run_tests=run_candidate_tests, plan_only=plan_only, summary=summary)
        if (cand.get("safety") or {}).get("mode") == "readonly-sandbox":
            emit(f"[6/8] 읽기 전용 샌드박스 미리보기 스캔 완료 (임시 디렉터리 쓰기 제한 — 실제 반영 시 전체 병합·충돌 검증 수행, 트리: {cand['candidateTree'][:12]}).")
        else:
            emit(f"[6/8] 격리 후보 검증 통과 (후보 SHA: {cand['candidateOid'][:12]}, 트리: {cand['candidateTree'][:12]}).")
    state_ctx.update(candidateParents=cand.get("parents"), resolvedConflicts=cand.get("resolvedConflicts"),
                     candidateChecks=cand.get("checks"), lastCompletedStep="candidate")
    main_resume.save_checkpoint(root, state_ctx, state="RUNNING", last_step="candidate", resumable_from="push",
                                summary=summary, plan_only=plan_only)
    if plan_only:
        _print_initial_preview(cmp_info, cand, emit) if cmp_info["initialIntegration"] else None
        summary.update(status="plan", commitSha=None, pushed=False, verified=None)
        return "plan"
    summary["_activeStep"] = "initial-approval"
    if cmp_info["initialIntegration"] and not _confirm_initial_integration(
        root, cmp_info, cand, snapshot_prefix=snapshot_prefix, approve_initial=approve_initial,
        interactive=interactive, input_fn=input_fn, emit=emit, summary=summary,
    ):
        return "initial-approval"
    state_ctx["lastCompletedStep"] = "initial-approval"
    return _push_under_main_lock(
        g, root, remote, urls, is_local, src_branch, snapshot_prefix, cmp_info, cand, state_ctx,
        run_candidate_tests=run_candidate_tests, max_retries=max_retries, ownership_fn=ownership_fn, emit=emit,
        summary=summary, approval=approval)


def _init_main_summary(root: Path, src_branch: str, plan_only: bool) -> dict:
    return {"root": str(root), "branch": main_merge.DEFAULT_TARGET_BRANCH, "sourceBranch": src_branch,
            "planOnly": plan_only, "compactReceipt": True, "status": "plan" if plan_only else "error",
            "scopeInspected": False, "holds": {}, "excluded": [], "remainingChanges": [], "nextActions": [],
            "shipped": 0, "partialShip": False, "domainCounts": {}, "commitSha": None, "pushed": False,
            "verified": None, "failedStep": None, "error": "", "skippedSteps": []}


def _acquire_receipt_guard(root: Path, locks: ExitStack, plan_only: bool, failed_step: str | None) -> bool:
    if plan_only:
        return False
    if failed_step == "lock":
        return True
    try:
        if git_ship_concurrency.inspect_locks(root, lock_paths=MAIN_LOCK_PATHS).get("category") in (
            "active_owner", "sharing_violation", "lingering_child_handle",
        ):
            return True
        locks.enter_context(git_ship_concurrency.ShipLock(root, timeout_s=0.0, lock_paths=MAIN_LOCK_PATHS))
        return False
    except (git_ship_concurrency.ShipLockTimeout, git_ship_concurrency.GitConcurrencyError, OSError):
        return True


def _finish_main_ship(root: Path, summary: dict, state_ctx: dict, emit, code: int, *, live_foreign_lock: bool = False) -> int:
    summary["excludedCount"] = len(summary["excluded"])
    receipt_written = bool(summary.pop("_receiptWritten", False))
    if code:
        summary["failureCategory"] = main_resume.classify_failure_category(summary, code)
    if not summary["planOnly"]:
        r_state, r_from = main_resume.terminal_resume_state(summary, code)
        last_done = str(state_ctx.get("lastCompletedStep") or "none")
        summary["resumeInfo"] = {"taskId": state_ctx.get("taskId"), "state": r_state,
                                 "lastCompletedStep": last_done, "resumableFrom": r_from,
                                 "skippedSteps": list(dict.fromkeys(summary.get("skippedSteps") or []))}
        if not receipt_written and root.is_dir():
            main_resume.save_checkpoint(root, state_ctx, state=r_state, last_step=last_done,
                                        resumable_from=r_from, summary=summary)
    if summary["holds"] and not summary["failedStep"]:
        summary["nextActions"].append("보류된 작업 중 변경의 사유를 확인한 뒤 완료 후 다시 실행하세요.")
    if summary["failedStep"] and not summary["nextActions"] and not summary.get("lockFailure"):
        summary["nextActions"].append("실패 단계의 사유를 확인한 뒤 다시 실행하세요.")
    if not summary["planOnly"] and summary.get("status") != "cancelled" and not receipt_written and root.is_dir():
        try:
            git_ship_report.write_ship_receipt(root, summary, live_foreign_lock=live_foreign_lock, receipt_dir=MAIN_RECEIPT_DIR)
        except OSError:
            summary["nextActions"].append("var/git-ship-main 영수증 쓰기 권한을 확인하세요.")
            if not code:
                summary.update(failedStep="report", error="receipt-write-failed")
                code = git_ship.EXIT_ERROR
    try:
        emit("[8/8] 모든 단계 처리 완료 — main 브랜치 반영 보고서를 출력합니다.")
        git_ship_report.print_final_summary(summary, out=emit)
    except OSError:
        pass
    return code


def one_click_main_flow(g: git_ship.Git, root, *, plan_only: bool = False, approve_initial: bool = False,
                        skip_source_sync: bool = False, run_candidate_tests: bool = True, interactive: bool = False,
                        input_fn=input, out=print, remote: str = "origin", source_branch: str | None = None,
                        allow_local_remote: bool = False, max_retries: int = 2, env_check_fn=None,
                        auth_check_fn=None, ownership_fn=None, approval=None, result_out=None) -> int:
    """Safely integrate and push verified source snapshots to main with minimal lock coupling."""
    if remote != "origin":
        out("반영 대상은 origin/main으로 고정되어 있습니다.")
        return git_ship.EXIT_POLICY
    root = Path(root).resolve()
    cfg = main_merge.load_branch_config(root)
    src_branch = source_branch or cfg["workBranch"]
    if not (plan_only or skip_source_sync) and src_branch.casefold() == main_merge.DEFAULT_TARGET_BRANCH:
        out("main을 소스 브랜치로 동기화할 수 없습니다. 작업 브랜치에서 실행하세요.")
        return git_ship.EXIT_POLICY
    summary, step, code = _init_main_summary(root, src_branch, plan_only), "main-pipeline", 0
    plan_snap = _worktree_snapshot(g, root) if plan_only else None
    repo_branch = main_resume.repo_branch_fingerprint(root, remote, src_branch)
    prev_resume = None if plan_only or approval is not None else main_resume.load_resume_state(root)
    state_ctx = {"taskId": main_resume.select_task_id(prev_resume, repo_branch),
                 "repoBranch": repo_branch, "lastCompletedStep": "init"}

    def _emit(text: str) -> None:
        try:
            out(git_ship_report.redact_text(text, root=root))
            sys.stdout.flush() if out is print else None
        except OSError:
            pass

    try:
        step = _run_pipeline_core(
            g, root, cfg, src_branch, plan_only=plan_only, approve_initial=approve_initial, skip_source_sync=skip_source_sync,
            run_candidate_tests=run_candidate_tests, interactive=interactive, input_fn=input_fn, remote=remote,
            allow_local_remote=allow_local_remote, max_retries=max_retries, env_check=env_check_fn or git_ship_env.check_environment,
            auth_check=auth_check_fn or git_ship_env.check_github_auth, ownership_fn=ownership_fn, emit=_emit,
            summary=summary, state_ctx=state_ctx, prev_resume=prev_resume, approval=approval)
    except git_ship_concurrency.ShipLockTimeout as exc:
        code, step = git_ship.EXIT_LOCK, "lock"
        summary["error"] = str(exc).partition(":")[0] or "ship-lock-timeout"
        summary["lockFailure"] = summary.get("lockFailure") or getattr(exc, "diagnostics", None) or {}
        _emit("[잠금] " + git_ship_report.format_lock_failure(summary["lockFailure"], root=root))
    except git_ship.ShipError as exc:
        code, summary["error"] = exc.code, git_ship_env.sanitize_error(exc.message, root=root)
    except git_ship_sync.SyncFailure as exc:
        code = git_ship.EXIT_POLICY if exc.status == "auth-error" else git_ship.EXIT_ERROR
        summary["error"] = exc.reason
    except (OSError, ValueError, RuntimeError) as exc:
        code, summary["error"] = git_ship.EXIT_ERROR, type(exc).__name__
    finally:
        if plan_only and _worktree_snapshot(g, root) != plan_snap:
            code = code or git_ship.EXIT_ERROR
            summary["_activeStep"], summary["error"] = "worktree-preserve", summary["error"] or "primary-worktree-or-index-drifted"
    if code:
        summary["failedStep"] = summary.get("_activeStep") or step
    summary.pop("_activeStep", None)
    with ExitStack() as receipt_locks:
        contended = False if summary.get("_receiptWritten") else _acquire_receipt_guard(root, receipt_locks, plan_only, summary.get("failedStep"))
        code = _finish_main_ship(root, summary, state_ctx, _emit, code, live_foreign_lock=contended)
        if result_out is not None:
            result_out.update(summary)
        return code


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="git_ship_main.py")
    for flag, kw in (("--root", {"default": "."}), ("--git-exe", {"default": None}), ("--remote", {"default": "origin"}), ("--source", {"default": None})):
        p.add_argument(flag, **kw)
    for flag in ("--one-click", "--plan-only", "--approve-initial", "--skip-source-sync", "--skip-candidate-tests"):
        p.add_argument(flag, action="store_true")
    p.add_argument("--non-interactive", "-NonInteractive", dest="non_interactive", action="store_true")
    return p


def main(argv=None) -> int:
    args = build_arg_parser().parse_args(argv)
    git_ship_easy._force_utf8()
    if not (args.one_click or args.plan_only):
        print(USAGE)
        return 2
    root, git_exe = os.path.abspath(args.root), git_ship_easy.resolve_git_exe(args.git_exe)
    os.environ["AWX_GIT_EXE"] = git_exe
    return one_click_main_flow(git_ship_easy._OneClickGit(root, git_exe), root, plan_only=args.plan_only,
                               approve_initial=args.approve_initial, skip_source_sync=args.skip_source_sync,
                               run_candidate_tests=not args.skip_candidate_tests,
                               interactive=not git_ship_easy._agent_session() and git_ship_easy._interactive_ok(args),
                               remote=args.remote, source_branch=args.source)


if __name__ == "__main__":
    raise SystemExit(main())
