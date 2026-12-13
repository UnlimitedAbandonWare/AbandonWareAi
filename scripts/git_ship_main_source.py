#!/usr/bin/env python3
"""Scoped lock, non-blocking coordinator ownership, and short source-sync helpers for Git-Ship-Main."""
from __future__ import annotations

import functools, hashlib, json, os, struct, time
from contextlib import ExitStack
from pathlib import Path

if __package__:
    from . import (git_conditional_push as conditional_push, git_ship, git_ship_concurrency,
                   git_ship_easy, git_ship_main_merge as main_merge, git_ship_report,
                   git_ship_scope, git_ship_sync)
else:
    import git_conditional_push as conditional_push, git_ship, git_ship_concurrency
    import git_ship_easy, git_ship_main_merge as main_merge, git_ship_report
    import git_ship_scope, git_ship_sync

MAIN_RECEIPT_DIR = git_ship_report.MAIN_SHIP_DIR
INITIAL_APPROVAL_JSON = MAIN_RECEIPT_DIR / "initial-approval.json"


def non_ready_index_digest(g: git_ship.Git, root: Path, exclude_paths: set[str]) -> str:
    idx = Path(root) / ".git" / "index"
    if not idx.is_file():
        return "no-index"
    try:
        raw = idx.read_bytes()
        sig, ver, cnt = struct.unpack_from(">4sII", raw, 0)
        if sig == b"DIRC" and ver in (2, 3):
            pos, h = 12, hashlib.sha256(f"v{ver}\0".encode("ascii"))
            for _ in range(cnt):
                flags = struct.unpack_from(">H", raw, pos + 60)[0]
                hlen = 64 if (flags & 0x4000) else 62
                nul = raw.index(b"\0", pos + hlen)
                path = raw[pos + hlen:nul].decode("utf-8", "surrogateescape")
                if path not in exclude_paths:
                    h.update(raw[pos + 24:pos + 28] + raw[pos + 40:nul + 1])
                pos += (nul - pos + 8) & ~7
            return h.hexdigest()
    except (OSError, ValueError, struct.error):
        return "corrupt-index"
    return "corrupt-index"


def acquire_scoped_lock(root: Path, locks: ExitStack, emit, summary: dict, *,
                        lock_paths: tuple[str, ...] | None = None, max_wait_s: float = 30.0,
                        slice_s: float = 10.0, stage: str = "lock", step_tag: str = "[3/8]"):
    started, elapsed, recovered, seen = time.monotonic(), 0.0, [], set()

    def on_wait(diag: dict) -> None:
        key = (diag.get("lockPath"), diag.get("ownerPid"), diag.get("category"))
        if key not in seen:
            seen.add(key)
            path, pid, stg = (diag.get(k) or "미확인" for k in ("lockPath", "ownerPid", "ownerStage"))
            msg = (f"[대기] {step_tag} 다른 Git 작업({path}, PID {pid}, 단계: {stg}) 종료를 짧게 확인합니다..."
                   if diag.get("category") == "active_owner" else f"[대기] {step_tag} 잠금({path}) 상태를 확인합니다...")
            emit(msg)

    while True:
        lock = git_ship_concurrency.ShipLock(root, timeout_s=max(0.0, min(slice_s, max_wait_s - elapsed)), lock_paths=lock_paths)
        lock.configure(on_wait=on_wait, wait_report_interval_s=5.0, stage=stage, mode="one-click-main")
        try:
            locks.enter_context(lock)
        except git_ship_concurrency.ShipLockTimeout as exc:
            recovered.extend(getattr(lock, "recovered_orphans", None) or [])
            diag = getattr(exc, "diagnostics", None) or git_ship_concurrency.inspect_locks(root, lock_paths=lock_paths)
            diag = {**diag, "lockPath": exc.lock_path or diag.get("lockPath"), "category": exc.category or diag.get("category")}
            elapsed = time.monotonic() - started
            if diag.get("category") == "active_owner" and diag.get("ownerPid") not in (None, os.getpid()) and slice_s > 0 and elapsed < max_wait_s:
                continue
            summary["lockFailure"] = {**diag, "waitedSeconds": round(elapsed, 3)}
            raise
        recovered.extend(getattr(lock, "recovered_orphans", None) or [])
        if recovered:
            summary.setdefault("recoveredOrphanLocks", []).extend(recovered)
            emit("[복구] 비정상 종료된 이전 잠금 기록(" + ", ".join(f"{i['lockPath']}, PID {i['deadPid']}" for i in recovered) + ")을 안전하게 복구했습니다.")
        return lock, elapsed + (getattr(lock, "waited_s", 0.0) or 0.0)


def inspect_ownership_nonblocking(root: Path, ownership_fn, emit, summary: dict) -> tuple[dict, bool, str | None]:
    own = (ownership_fn or functools.partial(git_ship_concurrency.load_unified_ownership, allow_writer_fence=True))(root)
    if own.get("writerFence"):
        owner = own.get("fenceOwner") or {}
        summary["coordinatorFence"] = owner
        emit(f"[2/8] 코디네이터 작업(PID {owner.get('pid', '미확인')}) 실행 감지 — 확정 스냅샷 기반 Git 반영과 충돌하지 않아 대기 없이 진행합니다.")
    if not own.get("ok"):
        reason = own.get("state") or "ownership-deferred"
        summary["ownershipDeferredReason"] = reason
        emit(f"[2/8] 에이전트 잠금 상태({reason}) 감지 — 작업 중인 로컬 변경은 보류하고 확정 커밋 기준으로 진행합니다.")
        return own, False, reason
    return own, True, None


def refresh_remaining(summary: dict, unshipped_ready: list[str] | None = None) -> None:
    summary["remainingChanges"] = list(dict.fromkeys([*(unshipped_ready or []), *summary["holds"].keys()]))


def _classify_isolated_scan_hits(scan_res: dict, clean_paths: list[str]) -> dict[str, tuple[str, list[str]]]:
    import git_guard_fast as guard_fast
    real_secrets = [f for f in scan_res.get("findings", []) if f.get("class") == "real"]
    junk = scan_res.get("junk", [])
    guard = scan_res.get("guard", [])
    if scan_res.get("reason") or (not scan_res.get("ok") and not real_secrets and not junk and not guard):
        raise git_ship.ShipError(git_ship.EXIT_SECRET, scan_res.get("reason") or "isolated-scan-failed")
    clean_set, real_paths, blocked = set(clean_paths), {f.get("path") for f in real_secrets}, {}
    for rows, prefix, kind in ((real_secrets, "secret-blocked", "real-secret"), (junk, "junk-scan", "junk")):
        for row in rows:
            path = row.get("path")
            if path not in clean_set:
                raise git_ship.ShipError(git_ship.EXIT_SECRET, "isolated-scan-path-unresolved")
            prev_kind, reasons = blocked.get(path, (kind, []))
            blocked[path] = ("real-secret" if "real-secret" in (prev_kind, kind) else kind, [*reasons, f"{prefix}:{row['rule']}"])
    for row in guard:
        path = row.get("path")
        if path not in clean_set:
            raise git_ship.ShipError(git_ship.EXIT_SECRET, "isolated-scan-path-unresolved")
        if path not in blocked:
            is_fixture = guard_fast._allow_path_ok(path) and path not in real_paths
            tag = f"{'guard-fixture-held' if is_fixture else 'secret-blocked'}:{row['rule']}"
            blocked[path] = ("guard-fixture" if is_fixture else "real-secret", [tag])
    return blocked


def _isolate_ready_hazards(g: git_ship.Git, root: Path, ready_paths: list[str]) -> tuple[list[str], dict[str, dict]]:
    clean, blocked_meta = list(ready_paths), {}
    while clean:
        scan_res = git_ship_concurrency.scan_in_isolated_index(g, root, clean, max_mb=2.0)
        blocked = _classify_isolated_scan_hits(scan_res, clean)
        if not blocked:
            if len(scan_res.get("findings", [])) >= git_ship.MAX_FINDINGS:
                raise git_ship.ShipError(git_ship.EXIT_SECRET, "isolated-scan-finding-limit")
            break
        for path, (kind, reasons) in blocked.items():
            blocked_meta[path] = {"kind": kind, "reasons": list(dict.fromkeys(reasons))}
        clean = [p for p in clean if p not in blocked]
    return clean, blocked_meta


def _hold_scan_dependents(ready: dict, clean: list[str], holds: dict) -> list[str]:
    blocked = ready.keys() - set(clean)
    if not blocked:
        return clean
    # Scope classification attaches the verified replacement to each eligible removal.
    groups = [(path, row["detail"]) for path, row in ready.items()
              if row.get("reason") == "verified-legacy-removal"]
    still_ready = dict(ready)
    held = dict.fromkeys(blocked, "")
    git_ship_scope.hold_dependent_paths(still_ready, held, groups)
    for path, reason in held.items():
        if path not in blocked:
            holds.setdefault(path, []).append(reason)
    return [path for path in clean if path in still_ready]


def precheck_worktree_hazards(g: git_ship.Git, root: Path, own: dict, summary: dict, *,
                              can_commit: bool, hold_reason: str | None, check_ready_secrets: bool,
                              main_sha: str | None = None, remote_src: str | None = None, emit=None) -> dict:
    scope = git_ship_scope.collect_and_classify(
        g, root, lease_paths=[*own.get("foreignLeasePaths", []), *own.get("foreignScopeClaimPaths", [])],
        coord_paths=own.get("foreignCoordinatorClaimPaths", []), max_mb=2.0)
    if not scope.get("ok"):
        raise git_ship.ShipError(git_ship.EXIT_POLICY, scope.get("reason") or "scope-unavailable")
    summary["scopeInspected"] = True
    quarantined = [(row["path"], f"quarantined:{row['reason']}") for row in scope["quarantined"]]
    summary["quarantinedCount"] = len(quarantined)
    summary["excluded"] = [(row["path"], row["reason"]) for row in scope["excluded"]]
    for p, r in [(row["path"], row["reason"]) for row in scope["deferred"]] + quarantined:
        summary["holds"].setdefault(p, []).append(r)
    ready_paths = [row["path"] for row in scope["ready"]]
    if not can_commit and ready_paths:
        for path in ready_paths:
            summary["holds"].setdefault(path, []).append(hold_reason or "ownership-deferred")
        scope, ready_paths = {**scope, "ready": []}, []
    elif check_ready_secrets and ready_paths:
        clean_paths, blocked_meta = _isolate_ready_hazards(g, root, ready_paths)
        if blocked_meta:
            summary["blockedWorktreeFiles"] = blocked_meta
            for path, info in blocked_meta.items():
                summary["holds"][path] = info["reasons"]
            ready = {row["path"]: row for row in scope["ready"]}
            ready_paths = _hold_scan_dependents(ready, clean_paths, summary["holds"])
            scope = {**scope, "ready": [ready[path] for path in ready_paths]}
            local_head = (g.try_out(["rev-parse", "--verify", "HEAD"]) or "").strip() or None
            has_commits = _has_unshipped_commits(g, main_sha, remote_src) or _has_unshipped_commits(g, main_sha, local_head)
            real_cnt = sum(1 for v in blocked_meta.values() if v["kind"] == "real-secret")
            fix_cnt = sum(1 for v in blocked_meta.values() if v["kind"] == "guard-fixture")
            if not ready_paths and not has_commits:
                rules = sorted({r.split(":", 1)[-1] for v in blocked_meta.values() for r in v["reasons"]})
                summary["failureCategory"] = "실제 비밀정보 차단" if real_cnt else "예제·테스트 픽스처 가드 보류"
                summary["nextActions"].append("차단된 작업 트리 파일의 비밀정보 또는 가드 규칙 위반을 정리한 뒤 다시 실행하세요.")
                refresh_remaining(summary, ready_paths)
                raise git_ship.ShipError(git_ship.EXIT_SECRET, f"worktree-secret-or-guard-blocked: {','.join(rules)}")
            if emit is not None:
                emit(f"[2/8] 작업 트리 주의 파일 {len(blocked_meta)}건(비밀정보 의심 {real_cnt}건, 픽스처·가드 {fix_cnt}건)만 보류하고 정상 변경·확정 커밋 반영을 계속합니다.")
            summary["nextActions"].append(f"보류된 주의 파일 {len(blocked_meta)}건의 사유(비밀정보 vs 픽스처 가드)를 확인 후 재실행하면 반영됩니다.")
    refresh_remaining(summary, ready_paths)
    return scope


def has_persisted_initial_approval(root: Path, main_sha: str | None, snapshot_prefix: str) -> bool:
    target = Path(root) / INITIAL_APPROVAL_JSON
    try:
        doc = json.loads(target.read_text(encoding="utf-8")) if target.is_file() else {}
        return bool(doc.get("approved") is True and doc.get("mainSha") == main_sha and doc.get("snapshotPrefix", "") == (snapshot_prefix or ""))
    except (OSError, ValueError):
        return False


def has_initial_approval(root: Path, main_sha: str | None, snapshot_prefix: str, approve_initial: bool) -> bool:
    return bool(approve_initial or os.environ.get("AWX_APPROVE_INITIAL_MAIN") == "1"
                or has_persisted_initial_approval(root, main_sha, snapshot_prefix))


def save_initial_approval(root: Path, main_sha: str | None, snapshot_prefix: str) -> None:
    target = Path(root) / INITIAL_APPROVAL_JSON
    target.parent.mkdir(parents=True, exist_ok=True)
    doc = {"schemaVersion": "awx.git-ship-main.initial-approval.v1", "approved": True, "mainSha": main_sha,
           "snapshotPrefix": snapshot_prefix or "", "approvedAtUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    target.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _has_unshipped_commits(g: git_ship.Git, main_sha: str | None, src_sha: str | None) -> bool:
    return bool(src_sha and (not main_sha or (main_sha != src_sha and g.run(["merge-base", "--is-ancestor", src_sha, main_sha])[0] != 0)))


def _push_fast_forward_local_head(g: git_ship.Git, remote: str, push_url: str, is_local: bool,
                                  src_branch: str, local_head: str, remote_src: str | None, max_retries: int) -> str | None:
    prev, prev_git = os.environ.get("AWX_PUBLISH_APPROVED"), os.environ.get("AWX_GIT_EXE")
    os.environ.update(AWX_PUBLISH_APPROVED="1", AWX_GIT_EXE=g.exe)
    try:
        res = main_merge._push_ref_with_hooks(g, remote, push_url, is_local, local_head, f"refs/heads/{src_branch}",
                                              None, max_retries, expected_remote_oid=remote_src or ("0" * 40))
    finally:
        os.environ.pop("AWX_PUBLISH_APPROVED", None) if prev is None else os.environ.__setitem__("AWX_PUBLISH_APPROVED", prev)
        os.environ.pop("AWX_GIT_EXE", None) if prev_git is None else os.environ.__setitem__("AWX_GIT_EXE", prev_git)
    return local_head if res.get("ok") else git_ship_easy._ls_remote_sha_bounded(g, Path(g.root), remote, src_branch, retries=1)


def _handle_busy_source_lock(g: git_ship.Git, remote: str, urls: tuple[str, str], is_local: bool,
                             src_branch: str, main_sha: str | None, local_head: str, remote_src: str | None,
                             ready_map: dict, local_ahead: bool, direct_advance: bool,
                             unshipped_ahead: bool, max_retries: int,
                             emit, summary: dict) -> str | None:
    if not unshipped_ahead and local_ahead and direct_advance and _has_unshipped_commits(g, main_sha, local_head):
        pushed_src = _push_fast_forward_local_head(g, remote, urls[1], is_local, src_branch, local_head, remote_src, max_retries)
        if _has_unshipped_commits(g, main_sha, pushed_src):
            remote_src, local_ahead, unshipped_ahead = pushed_src, (pushed_src != local_head), True
    if not unshipped_ahead:
        raise
    summary.pop("lockFailure", None)
    deferred = list(ready_map) + (main_merge._git_nul_paths(g, ["diff", "--name-only", "-z", remote_src, local_head], "unpushed-diff") if local_ahead and remote_src else [])
    for path in dict.fromkeys(deferred):
        summary["holds"].setdefault(path, []).append("source-lock-busy-deferred")
    refresh_remaining(summary)
    emit(f"[3/8] 개발 브랜치 잠금 사용 중 — 미확정 로컬 변경은 보류하고 확정 커밋({remote_src[:12]})을 먼저 main에 반영합니다.")
    return remote_src


def _commit_and_push_source_locked(g: git_ship.Git, root: Path, remote: str, urls: tuple[str, str],
                                   src_branch: str, cur_branch: str, is_local: bool, max_retries: int,
                                   env_check, ownership, ready_map: dict, local_ahead: bool,
                                   remote_src: str | None, unshipped_ahead: bool, summary: dict, *, approval=None) -> str | None:
    local_head = git_ship.head_sha(g)
    src_sum = {"branch": cur_branch, "localSha": local_head, "remoteSha": remote_src, "holds": summary["holds"],
               "excluded": summary["excluded"], "quarantined": {}, "remainingChanges": summary["remainingChanges"],
               "nextActions": summary["nextActions"], "shipped": 0, "domainCounts": {}}
    clean_set, non_ready_before = set(), non_ready_index_digest(g, root, set())
    if ready_map:
        clean, hashes = git_ship_easy._one_click_scan(g, root, ready_map, git_ship_concurrency.scan_in_isolated_index, src_sum)
        clean = _hold_scan_dependents(ready_map, clean, summary["holds"])
        if approval is not None:
            approval.require_paths(clean)
        if clean:
            clean_set, non_ready_before = set(clean), non_ready_index_digest(g, root, set(clean))
            fast_commit = (functools.partial(git_ship_concurrency.safe_commit_paths, max_retries=1, wait_s=0.2)
                           if (local_ahead or unshipped_ahead) else None)
            try:
                git_ship_easy._commit_one_click_paths(g, root, remote, urls, is_local, env_check, ownership,
                                                      clean, hashes, ready_map, fast_commit, src_sum, approval=approval)
            except git_ship.ShipError as exc:
                if approval is not None and src_sum.get("commitSha"):
                    summary["sourceLocalSha"] = src_sum["commitSha"]
                if approval is None and exc.code in (git_ship.EXIT_LOCK, git_ship.EXIT_POLICY) and (local_ahead or unshipped_ahead):
                    for p in clean:
                        summary["holds"].setdefault(p, []).append("index-or-claim-busy-deferred")
                    clean_set = set()
                else:
                    raise
    if git_ship.head_sha(g) != local_head or local_ahead:
        if approval is not None:
            git_ship_easy._check_ship_refs(g, root, remote, urls, is_local, env_check, src_sum)
        try:
            git_ship_easy._one_click_sync(g, root, remote, max_retries, is_local, git_ship_sync.sync_and_push, src_sum,
                                         approval=approval)
        finally:
            if approval is not None:
                summary.update(sourceLocalSha=src_sum.get("localSha"), shipped=src_sum["shipped"])
                if src_sum.get("verified"):
                    summary["sourceRemoteSha"] = src_sum.get("remoteSha")
    new_head = git_ship.head_sha(g)
    if (git_ship_easy._ship_branch(g) != cur_branch or g.run(["merge-base", "--is-ancestor", local_head, new_head])[0] != 0
            or non_ready_index_digest(g, root, clean_set) != non_ready_before):
        raise git_ship.ShipError(git_ship.EXIT_ERROR, "source-sync-mutated-branch-or-foreign-staging")
    new_remote = src_sum.get("remoteSha") or git_ship_easy._ls_remote_sha_bounded(g, root, remote, src_branch, retries=1)
    main_merge.ensure_commits_present(g, remote, [(src_branch, new_remote or "")], allow_fetch=True)
    refresh_remaining(summary)
    return new_remote


def _wait_or_recover_source_lock(g: git_ship.Git, root: Path, remote: str, src_branch: str,
                                 remote_src: str | None, unshipped_ahead: bool, emit, summary: dict) -> str | None:
    cat = git_ship_concurrency.inspect_locks(root).get("category")
    if cat == "orphan_lock" or (not unshipped_ahead and cat == "active_owner"):
        max_w, sl = float(os.environ.get("AWX_SHIP_LOCK_MAX_WAIT_S", "30.0")), float(os.environ.get("AWX_SHIP_LOCK_SLICE_S", "5.0"))
        with ExitStack() as wait_locks:
            acquire_scoped_lock(root, wait_locks, emit, summary, max_wait_s=max_w, slice_s=sl, stage="source-wait")
        return git_ship_easy._ls_remote_sha_bounded(g, root, remote, src_branch, retries=1)
    return remote_src


def sync_source_short_locked(g: git_ship.Git, root: Path, remote: str, urls: tuple[str, str],
                             src_branch: str, cur_branch: str, is_local: bool, approve_initial: bool,
                             skip_source_sync: bool, snapshot_prefix: str, max_retries: int,
                             check_env_fn, env_check, ownership, scope: dict, main_sha: str | None,
                             remote_src: str | None, emit, summary: dict, *, approval=None) -> str | None:
    local_head = git_ship.head_sha(g)
    main_merge.ensure_commits_present(g, remote, [(main_merge.DEFAULT_TARGET_BRANCH, main_sha or ""), (src_branch, remote_src or "")], allow_fetch=True)
    unshipped_ahead = _has_unshipped_commits(g, main_sha, remote_src)
    if approval is not None and (not main_sha or g.run(["merge-base", main_sha, remote_src])[0] != 0):
        raise git_ship.ShipError(git_ship.EXIT_POLICY, "initial-integration-requires-local-review")
    if skip_source_sync:
        return _wait_or_recover_source_lock(g, root, remote, src_branch, remote_src, unshipped_ahead, emit, summary)
    if main_sha and not has_initial_approval(root, main_sha, snapshot_prefix, approve_initial):
        if g.run(["merge-base", main_sha, remote_src or local_head])[0] != 0:
            return remote_src
    ready_map = {row["path"]: row for row in scope["ready"]}
    if approval is not None and not ready_map:
        approval.check_base(g, remote_src)
        return remote_src
    pub_state = conditional_push._load_state(root, src_branch)
    projected_head, published = pub_state.get("sourceHead"), pub_state.get("publishedOid")
    already_projected = bool(remote_src and published == remote_src and projected_head == local_head)
    direct_advance = projected_advance = False
    if local_head and local_head != remote_src and not already_projected:
        direct_advance = not remote_src or g.run(["merge-base", "--is-ancestor", remote_src, local_head])[0] == 0
        if remote_src and not direct_advance:
            projected_advance = bool(
                isinstance(projected_head, str) and isinstance(published, str)
                and conditional_push.OID.fullmatch(projected_head) and conditional_push.OID.fullmatch(published)
                and projected_head != local_head
                and g.run(["merge-base", "--is-ancestor", projected_head, local_head])[0] == 0
                and conditional_push._remote_ff_absorbed(root, published, remote_src, local_head))
    local_ahead = direct_advance or projected_advance
    if not ready_map and not local_ahead:
        remote_src = _wait_or_recover_source_lock(g, root, remote, src_branch, remote_src, unshipped_ahead, emit, summary)
        emit(f"[3/8] 개발 브랜치({src_branch})가 이미 최신 확정 커밋 상태입니다.")
        return remote_src
    max_w, sl = float(os.environ.get("AWX_SHIP_LOCK_MAX_WAIT_S", "30.0")), float(os.environ.get("AWX_SHIP_LOCK_SLICE_S", "5.0"))
    can_fallback = approval is None and (unshipped_ahead or (direct_advance and _has_unshipped_commits(g, main_sha, local_head)))
    probe_s = float(os.environ.get("AWX_MAIN_SOURCE_LOCK_PROBE_S", "1.5")) if can_fallback else max_w
    emit(f"[3/8] 개발 브랜치({src_branch})의 변경 사항을 짧은 범위 잠금으로 동기화합니다...")
    try:
        with ExitStack() as src_locks:
            _lock, waited_s = acquire_scoped_lock(root, src_locks, emit, summary, max_wait_s=probe_s, slice_s=min(sl, max(0.2, probe_s)), stage="source-sync")
            check_env_fn(g, root, remote, src_branch, is_local, env_check, summary) if waited_s > 0 else None
            if approval is not None:
                live_source = git_ship_easy._ls_remote_sha_bounded(g, root, remote, src_branch, retries=0)
                approval.check_base(g, live_source)
            own_fn = ownership or functools.partial(git_ship_concurrency.load_unified_ownership, allow_writer_fence=True)
            return _commit_and_push_source_locked(g, root, remote, urls, src_branch, cur_branch, is_local, max_retries, env_check, own_fn, ready_map, local_ahead, remote_src, unshipped_ahead, summary,
                                                  approval=approval)
    except git_ship_concurrency.ShipLockTimeout:
        if approval is not None:
            raise
        return _handle_busy_source_lock(g, remote, urls, is_local, src_branch, main_sha, local_head, remote_src,
                                        ready_map, local_ahead, direct_advance, unshipped_ahead, max_retries, emit, summary)
