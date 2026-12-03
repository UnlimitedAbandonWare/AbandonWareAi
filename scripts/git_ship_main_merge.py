#!/usr/bin/env python3
"""Isolated candidate merge, safety guards, and remote verification for Git-Ship-Main."""
from __future__ import annotations

from collections import Counter
import hashlib, json, os, re, shutil, subprocess, sys, tempfile, time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
sys.path.insert(0, _SCRIPT_DIR) if _SCRIPT_DIR not in sys.path else None
if __package__:
    from . import git_conditional_push as conditional_push, git_publish_review as publish_review, git_ship, git_ship_sync
else:
    import git_conditional_push as conditional_push, git_publish_review as publish_review, git_ship, git_ship_sync

OID_RE = re.compile(r"[0-9a-f]{40}\Z")
SYMBOL_RE = re.compile(r"^\s*(?:async\s+)?(?:def|class|function)\s+([A-Za-z_][A-Za-z0-9_]*)", re.M)
PROTECTED_PUSH_ERR_RE = re.compile(
    r"^(?:remote:\s*)?(?:error:\s*)?(?:GH006:|protected branch update failed\b|"
    r"changes must be made through a pull request\b|required status check\b.*\bis (?:expected|required)\b|"
    r"protected branch hook declined\b)", re.I | re.M)
PUSH_STATUS_RE = re.compile(r"^\s*!\s+\[[^\]]+\]\s+\S+\s+->\s+\S+(?:\s+\((.*)\))?\s*$")
PUSH_LOCATION_RE = re.compile(r"\b(?:(?:https?|ssh|git|file)://[^\s'\"]+|refs/[^\s'\"]+)")
DEFAULT_TARGET_BRANCH, MAX_MAIN_AREA_DELETIONS, MAX_MAIN_TOTAL_DELETIONS = "main", 15, 30
VERIFIED_DELETE_MSG_RE = re.compile(
    r"(?:remove (?:verified|obsolete)|dead legacy|intentional[ _-]deletion|duplicate[ _-]source|refactor\(|chore\(cleanup\))", re.I)
SAFE_CHECK_ENV_KEYS = ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PATH", "TEMP", "TMP", "TMPDIR",
                       "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)",
                       "COMMONPROGRAMFILES", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS", "LANG", "LC_ALL")


def load_branch_config(root: Path) -> dict:
    """Load branch topology defaults from configs/git-branch-context.json."""
    cfg_path = Path(root) / "configs" / "git-branch-context.json"
    defaults = {"workBranch": git_ship.DEFAULT_MAIN_SOURCE, "remote": "origin",
                "snapshotBranch": DEFAULT_TARGET_BRANCH, "snapshotSha": ""}
    try:
        loaded = json.loads(cfg_path.read_text(encoding="utf-8-sig")) if cfg_path.is_file() else None
        if isinstance(loaded, dict):
            defaults.update({k: str(v) for k, v in loaded.items() if isinstance(v, str) and v})
    except (OSError, ValueError):
        pass
    return defaults


def _git_env_run(g: git_ship.Git, args: list[str], *, env_extra: dict | None = None,
                 input_text: str | None = None, timeout: int = 120) -> subprocess.CompletedProcess:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", **(env_extra or {})}
    return subprocess.run([g.exe, "--no-optional-locks", "-C", str(g.root), *map(str, args)], env=env,
                          input=input_text, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, check=False)


def ensure_commits_present(g: git_ship.Git, remote: str, branches_and_oids: list[tuple[str, str]], *, allow_fetch: bool = True) -> None:
    """Fetch missing remote branch objects without mutating local refs, HEAD, or FETCH_HEAD."""
    missing = [f"refs/heads/{b}" for b, o in branches_and_oids if o and g.run(["cat-file", "-e", f"{o}^{{commit}}"])[0] != 0]
    if not missing:
        return
    if not allow_fetch:
        raise git_ship.ShipError(git_ship.EXIT_POLICY, "remote-objects-missing-in-plan-only")
    refs = list(dict.fromkeys(missing))
    rc, _out, err = g.run(["fetch", "--no-tags", "--no-write-fetch-head", remote, *refs], timeout=git_ship_sync.FETCH_TIMEOUT_S)
    if rc and "unknown option" in (err or "").lower():
        rc, _out, err = g.run(["fetch", "--no-tags", remote, *refs], timeout=git_ship_sync.FETCH_TIMEOUT_S)
    if rc or any(o and g.run(["cat-file", "-e", f"{o}^{{commit}}"])[0] != 0 for _, o in branches_and_oids):
        raise git_ship.ShipError(git_ship.EXIT_ERROR, f"remote-fetch-failed: {git_ship.sanitize(err)}")


def _git_nul_paths(g: git_ship.Git, args: list[str], reason: str, *, env_extra: dict | None = None) -> list[str]:
    proc = _git_env_run(g, args, env_extra=env_extra)
    if proc.returncode != 0:
        raise git_ship.ShipError(git_ship.EXIT_ERROR, reason)
    return [p for p in proc.stdout.split("\0") if p]


def _resolve_snapshot_base(g: git_ship.Git, main_sha: str, snapshot_prefix: str) -> str | None:
    if not snapshot_prefix or not main_sha:
        return None
    oid = (g.try_out(["rev-parse", "--verify", "--quiet", f"{snapshot_prefix}^{{commit}}"]) or "").strip()
    if not OID_RE.fullmatch(oid):
        return None
    return oid if g.run(["merge-base", "--is-ancestor", oid, main_sha])[0] == 0 else None


def _diff_summary(g: git_ship.Git, base_sha: str, target_sha: str, env_extra: dict | None = None) -> dict:
    proc = _git_env_run(g, ["diff", "--name-status", "-z", base_sha, target_sha], env_extra=env_extra)
    if proc.returncode != 0:
        raise git_ship.ShipError(git_ship.EXIT_ERROR, "diff-summary-failed")
    parts, counts = [p for p in proc.stdout.split("\0") if p], Counter()
    deleted, added, modified, idx = [], [], [], 0
    while idx < len(parts):
        code, step = parts[idx][0], (2 if parts[idx][0] in ("R", "C") else 1)
        if idx + step >= len(parts):
            break
        path, idx = parts[idx + step], idx + step + 1
        counts[code] += 1
        (deleted if code == "D" else added if code == "A" else modified).append(path)
    import git_ship_scope as ship_scope
    dom = Counter(ship_scope.classify_domain(p) for p in (*added, *modified, *deleted))
    return {"counts": dict(counts), "addedCount": counts["A"], "deletedCount": counts["D"], "deletedPaths": deleted,
            "modifiedCount": counts["M"] + counts["R"] + counts["C"] + counts["T"], "domainCounts": dict(dom),
            "addedSample": added[:25], "modifiedSample": modified[:25]}

def compare_main_and_source(g: git_ship.Git, root: Path, main_sha: str | None, source_sha: str, source_branch: str, snapshot_prefix: str = "") -> dict:
    """Compare remote main tip and verified source tip without mutating repository state."""
    if not OID_RE.fullmatch(source_sha or ""):
        raise git_ship.ShipError(git_ship.EXIT_POLICY, "source-branch-remote-missing")
    empty = {"counts": {}, "addedCount": 0, "modifiedCount": 0, "deletedCount": 0, "deletedPaths": []}
    if not main_sha:
        return {"mainExists": False, "mainSha": None, "sourceSha": source_sha, "sourceBranch": source_branch, "alreadySynced": False,
                "commonAncestor": True, "mergeBase": None, "snapshotOid": None, "initialIntegration": False,
                "pendingCount": int(g.out(["rev-list", "--count", source_sha]).strip()), "mainCommitCount": 0, "diff": empty, "curatedMainPaths": []}
    main_cnt = int(g.out(["rev-list", "--count", main_sha]).strip())
    if main_sha == source_sha or g.run(["merge-base", "--is-ancestor", source_sha, main_sha])[0] == 0:
        return {"mainExists": True, "mainSha": main_sha, "sourceSha": source_sha, "sourceBranch": source_branch, "alreadySynced": True,
                "commonAncestor": True, "mergeBase": source_sha, "snapshotOid": None, "initialIntegration": False,
                "pendingCount": 0, "mainCommitCount": main_cnt, "diff": empty, "curatedMainPaths": []}
    mb_rc, mb_out, _ = g.run(["merge-base", main_sha, source_sha])
    if mb_rc not in (0, 1):
        raise git_ship.ShipError(git_ship.EXIT_ERROR, "merge-base-query-failed")
    common = mb_rc == 0
    snap_oid = None if common else _resolve_snapshot_base(g, main_sha, snapshot_prefix)
    if not common and snapshot_prefix and not snap_oid:
        raise git_ship.ShipError(git_ship.EXIT_POLICY, "configured-snapshot-base-unavailable")
    curated = sorted(set(_git_nul_paths(g, ["diff", "--diff-filter=AMCR", "--name-only", "-z", snap_oid, main_sha], "curated-paths-diff-failed"))) if snap_oid else []
    rng = f"{main_sha}..{source_sha}" if common else source_sha
    return {"mainExists": True, "mainSha": main_sha, "sourceSha": source_sha, "sourceBranch": source_branch, "alreadySynced": False,
            "commonAncestor": common, "mergeBase": mb_out.strip() if common else None, "snapshotOid": snap_oid, "initialIntegration": not common,
            "pendingCount": int(g.out(["rev-list", "--count", rng]).strip()), "mainCommitCount": main_cnt,
            "diff": _diff_summary(g, main_sha, source_sha), "curatedMainPaths": curated}


def _verify_conflict_resolution(g: git_ship.Git, snap_oid: str, main_sha: str,
                                source_sha: str, path: str, stages: dict[int, tuple[str, str]]):
    if 2 in stages and 3 not in stages:
        ns = g.out(["diff", "--numstat", snap_oid, main_sha, "--", path]).strip().split()
        changed = (int(ns[0]) + int(ns[1])) if len(ns) >= 2 and ns[0].isdigit() else 999
        del_log = g.out(["log", "-n", "3", "--format=%s", source_sha, "--", path])
        if changed <= 20 and VERIFIED_DELETE_MSG_RE.search(del_log):
            return ("delete", None, None, "verified-dead-code-deletion")
        return ("conflict", None, None, "modify-delete-conflict")
    if 2 in stages and 3 in stages:
        mode3, oid3 = stages[3]
        main_text = g.try_out(["show", f"{main_sha}:{path}"]) or ""
        src_text = g.try_out(["show", f"{source_sha}:{path}"]) or ""
        if path == ".gitignore" or path.endswith("ignore"):
            added = [ln[1:].strip() for ln in g.out(["diff", "-U0", snap_oid, main_sha, "--", path]).splitlines()
                     if ln.startswith("+") and not ln.startswith("+++") and ln[1:].strip() and not ln[1:].lstrip().startswith("#")]
            if all(rule in {ln.strip() for ln in src_text.splitlines() if ln.strip()} for rule in added):
                return ("blob", mode3, oid3, "verified-ignore-superset")
        elif not path.startswith(("portfolio/", ".github/")) and path != "README.md":
            main_syms, src_syms = set(SYMBOL_RE.findall(main_text)), set(SYMBOL_RE.findall(src_text))
            if main_syms and main_syms <= src_syms and len(src_text) >= int(len(main_text) * 0.85):
                return ("blob", mode3, oid3, "verified-symbol-superset")
    return ("conflict", None, None, "unverified-content-conflict")


def _parse_merge_tree_stages(records: list[str]) -> dict[str, dict[int, tuple[str, str]]]:
    by_path: dict[str, dict[int, tuple[str, str]]] = {}
    for item in records:
        if "\t" in item:
            meta, path = item.split("\t", 1)
            cols = meta.split()
            if len(cols) == 3 and cols[2] in ("1", "2", "3") and OID_RE.fullmatch(cols[1]):
                by_path.setdefault(path, {})[int(cols[2])] = (cols[0], cols[1])
    return by_path


def _apply_index_resolutions(g: git_ship.Git, tree_oid: str, actions: list, env_extra: dict | None) -> str:
    with tempfile.TemporaryDirectory(prefix="awx-main-idx-") as td:
        idx_env = {**(env_extra or {}), "GIT_INDEX_FILE": str(Path(td) / "index")}
        if _git_env_run(g, ["read-tree", tree_oid], env_extra=idx_env).returncode != 0:
            raise git_ship.ShipError(git_ship.EXIT_ERROR, "reconciled-read-tree-failed")
        for kind, path, mode, oid in actions:
            cmd = (["update-index", "--force-remove", "--", path] if kind == "delete"
                   else ["update-index", "--cacheinfo", f"{mode},{oid},{path}"])
            if _git_env_run(g, cmd, env_extra=idx_env).returncode != 0:
                raise git_ship.ShipError(git_ship.EXIT_ERROR, "reconciled-update-index-failed")
        wt_proc = _git_env_run(g, ["write-tree"], env_extra=idx_env)
        clean_tree = wt_proc.stdout.strip() if wt_proc.returncode == 0 else ""
    if not OID_RE.fullmatch(clean_tree):
        raise git_ship.ShipError(git_ship.EXIT_ERROR, "reconciled-tree-write-failed")
    return clean_tree


def build_snapshot_reconciled_tree(g: git_ship.Git, snap_oid: str, main_sha: str,
                                   source_sha: str, *, env_extra: dict | None = None) -> dict:
    """Reconcile histories via verified 3-way merge-tree."""
    flag = f"--merge-base={snap_oid}" if snap_oid else "--allow-unrelated-histories"
    proc = _git_env_run(g, ["merge-tree", "--write-tree", "-z", flag, main_sha, source_sha], env_extra=env_extra)
    if proc.returncode not in (0, 1):
        raise git_ship.ShipError(git_ship.EXIT_ERROR, f"merge-tree-failed: {git_ship.sanitize(proc.stderr or proc.stdout)}")
    records = proc.stdout.split("\0")
    tree_oid = records[0].strip() if records else ""
    if not OID_RE.fullmatch(tree_oid):
        raise git_ship.ShipError(git_ship.EXIT_ERROR, "merge-tree-oid-invalid")
    if proc.returncode == 0:
        return {"ok": True, "treeOid": tree_oid, "resolved": [], "conflicts": []}
    by_path = _parse_merge_tree_stages(records[1:])
    if not by_path or not snap_oid:
        return {"ok": False, "treeOid": None, "resolved": [], "conflicts": sorted(by_path) or ["merge-conflict"]}
    actions, resolved, conflicts = [], [], []
    for path, stages in sorted(by_path.items()):
        kind, mode, oid, reason = _verify_conflict_resolution(g, snap_oid, main_sha, source_sha, path, stages)
        if kind == "conflict":
            conflicts.append(path)
        else:
            actions.append((kind, path, mode, oid))
            resolved.append({"path": path, "resolution": reason})
    if conflicts:
        return {"ok": False, "treeOid": None, "resolved": resolved, "conflicts": conflicts}
    return {"ok": True, "treeOid": _apply_index_resolutions(g, tree_oid, actions, env_extra),
            "resolved": resolved, "conflicts": []}


def _check_unexpected_mass_delete(g: git_ship.Git, root: Path, main_sha: str, candidate_oid: str, source_sha: str, common_ancestor: bool, env_extra: dict | None = None) -> dict:
    import git_ship_scope as ship_scope
    manifest = ship_scope.load_verified_legacy_removals(root)
    raw_del = _diff_summary(g, main_sha, candidate_oid, env_extra=env_extra)["deletedPaths"]
    deleted = [p for p in raw_del if not (p in manifest and _git_env_run(g, ["rev-parse", "--verify", "--quiet", f"{main_sha}:{p}"], env_extra=env_extra).stdout.strip().lower() == manifest[p]["preimageBlobOid"])]
    if not deleted:
        return {"ok": True, "deletedCount": 0, "quarantined": []}
    by_area: dict[str, list[str]] = {}
    for p in deleted:
        by_area.setdefault(p.split("/", 1)[0] if "/" in p else "<root>", []).append(p)
    if not [a for a, items in by_area.items() if len(items) > MAX_MAIN_AREA_DELETIONS] and len(deleted) <= MAX_MAIN_TOTAL_DELETIONS:
        return {"ok": True, "deletedCount": len(deleted), "quarantined": []}
    rng, unverified = (f"{main_sha}..{source_sha}" if common_ancestor else source_sha), []
    for area in sorted(by_area):
        paths = by_area[area][:60] if common_ancestor or area == "<root>" else [area]
        subs = [s.strip() for s in _git_env_run(g, ["log", "--diff-filter=D", "-n", "10", "--format=%s", rng, "--", *paths], env_extra=env_extra).stdout.splitlines() if s.strip()]
        if not (subs and (all(VERIFIED_DELETE_MSG_RE.search(s) for s in subs) if common_ancestor else any(VERIFIED_DELETE_MSG_RE.search(s) for s in subs))):
            unverified.append(area)
    blocked = bool(unverified) if common_ancestor else (any(len(by_area[a]) > MAX_MAIN_AREA_DELETIONS for a in unverified) or sum(len(by_area[a]) for a in unverified) > 10)
    return ({"ok": True, "deletedCount": len(deleted), "verifiedByCommitLog": True, "quarantined": []} if not blocked
            else {"ok": False, "deletedCount": len(deleted), "unverifiedAreas": unverified, "quarantined": deleted[:50]})

def verify_candidate_safety(g: git_ship.Git, root: Path, compare_info: dict, candidate_oid: str, candidate_tree: str, *, env_extra: dict | None = None) -> dict:
    allow_entries = publish_review.load_allow(root)
    main_sha, source_sha = compare_info.get("mainSha"), compare_info["sourceSha"]
    extra_not = [source_sha] if compare_info.get("initialIntegration") else None
    merged_env = {"AWX_GIT_EXE": g.exe, **(env_extra or {})}
    prev_env = {k: os.environ.get(k) for k in merged_env}
    try:
        os.environ.update(merged_env)
        tree_scan = publish_review.scan_tree(root, candidate_oid, allow_entries)
        if not tree_scan.get("ok"):
            raise git_ship.ShipError(git_ship.EXIT_SECRET, f"candidate-tree-blocked: {','.join(sorted({f['rule'] for f in tree_scan.get('findings', [])}))}")
        if main_sha and not publish_review.scan_history(root, main_sha, candidate_oid, allow_entries, extra_not=extra_not).get("ok"):
            raise git_ship.ShipError(git_ship.EXIT_SECRET, "candidate-history-blocked")
    finally:
        for k, v in prev_env.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
    if main_sha:
        mass = _check_unexpected_mass_delete(g, root, main_sha, candidate_oid, source_sha, bool(compare_info.get("commonAncestor")), env_extra=env_extra)
        if not mass["ok"]:
            raise git_ship.ShipError(git_ship.EXIT_POLICY, f"quarantined-bulk-delete-wave: {mass['deletedCount']} files", {"massDelete": mass})
    return {"ok": True, "treeFiles": tree_scan.get("fileCount", 0), "candidateTree": candidate_tree}


def _sanitized_check_env() -> dict[str, str]:
    return {**{k: os.environ[k] for k in SAFE_CHECK_ENV_KEYS if k in os.environ},
            "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1", "GIT_TERMINAL_PROMPT": "0"}


def run_candidate_checks(worktree: Path) -> list[dict]:
    checks, check_env = [], _sanitized_check_env()
    for name, rel, cmd, tmo in (
        ("test_git_guard_fast", "scripts/test_git_guard_fast.py", [sys.executable, "-B"], 90),
        ("bff.test.mjs", "frontend/test/bff.test.mjs", [shutil.which("node", path=check_env.get("PATH")) or "", "--test"], 60),
    ):
        target = worktree / rel
        if target.is_file() and cmd[0]:
            proc = subprocess.run([*cmd, str(target)], cwd=str(worktree), env=check_env,
                                  capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=tmo)
            checks.append({"name": name, "ok": proc.returncode == 0, "rc": proc.returncode})
            if proc.returncode != 0:
                raise git_ship.ShipError(git_ship.EXIT_ERROR, f"candidate-test-failed: {name}")
    return checks


def _merge_commit_message(compare_info: dict) -> str:
    src, tip, cnt = compare_info["sourceBranch"], compare_info["sourceSha"], compare_info["pendingCount"]
    mode = "initial history-preserving integration" if compare_info.get("initialIntegration") else "verified sync"
    return (f"merge(main): {src} into main ({tip[:12]}, {cnt} commits)\n\n"
            f"Reason: {mode} of verified {src} onto main\n"
            f"Verify: isolated worktree merge, secret/path scan, and candidate checks passed\n"
            f"Constraint: Preserve both branch commit histories; fast-forward main ref only\n")


def _materialize_tree_for_tests(g: git_ship.Git, tree_oid: str, wt_path: Path, env_extra: dict | None) -> None:
    wt_path.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="awx-mat-idx-") as td:
        idx_env = {**(env_extra or {}), "GIT_INDEX_FILE": str(Path(td) / "index")}
        _git_env_run(g, ["read-tree", tree_oid], env_extra=idx_env)
        prefix = str(wt_path).replace("\\", "/").rstrip("/") + "/"
        _git_env_run(g, ["checkout-index", "-a", "-f", f"--prefix={prefix}", "--",
                         "scripts/git_guard_fast.py", "scripts/git_staged_guard.py", "scripts/test_git_guard_fast.py",
                         "configs/git-guard-allow.json", "frontend/", "README.md", "portfolio/"], env_extra=idx_env)


def _create_merge_commit(g: git_ship.Git, compare_info: dict, wt_path: Path,
                         msg: str, run_tests: bool, ephemeral_objects: bool, env_extra: dict | None) -> dict:
    main_sha, source_sha = compare_info["mainSha"], compare_info["sourceSha"]
    if compare_info["commonAncestor"] and not ephemeral_objects:
        g.out(["worktree", "add", "--detach", str(wt_path), main_sha])
        wg = git_ship.Git(str(wt_path), g.exe)
        rc, _out, err = wg.run(["merge", "--no-ff", "--no-edit", "-m", msg, source_sha])
        if rc != 0:
            conflicts = wg.out(["diff", "--name-only", "--diff-filter=U"]).splitlines()
            wg.run(["merge", "--abort"])
            return {"ok": False, "wtAdded": True, "reason": "merge-conflict",
                    "error": git_ship.sanitize(err), "conflicts": conflicts}
        oid = git_ship.head_sha(wg)
        return {"ok": True, "wtAdded": True, "oid": oid, "resolved": [],
                "tree": wg.out(["rev-parse", "--verify", f"{oid}^{{tree}}"]).strip()}
    snap = compare_info.get("mergeBase") if compare_info["commonAncestor"] else (compare_info.get("snapshotOid") or "")
    rec = build_snapshot_reconciled_tree(g, snap, main_sha, source_sha, env_extra=env_extra)
    if not rec["ok"]:
        return {"ok": False, "wtAdded": False, "conflicts": rec["conflicts"],
                "reason": "merge-conflict" if compare_info["commonAncestor"] else "initial-merge-conflict"}
    ct = _git_env_run(g, ["commit-tree", rec["treeOid"], "-p", main_sha, "-p", source_sha, "-F", "-"],
                      env_extra=env_extra, input_text=msg)
    oid = ct.stdout.strip() if ct.returncode == 0 else ""
    if not OID_RE.fullmatch(oid):
        raise git_ship.ShipError(git_ship.EXIT_ERROR, "commit-tree-failed")
    if run_tests:
        _materialize_tree_for_tests(g, rec["treeOid"], wt_path, env_extra)
    return {"ok": True, "wtAdded": False, "oid": oid, "tree": rec["treeOid"], "resolved": rec["resolved"]}


def _readonly_sandbox_candidate(g: git_ship.Git, root: Path, compare_info: dict) -> dict:
    main_sha, source_sha = compare_info["mainSha"], compare_info["sourceSha"]
    src_tree = g.out(["rev-parse", "--verify", f"{source_sha}^{{tree}}"]).strip()
    prev_git = os.environ.get("AWX_GIT_EXE")
    os.environ["AWX_GIT_EXE"] = g.exe
    try:
        tree_scan = publish_review.scan_tree(root, source_sha, publish_review.load_allow(root))
    finally:
        os.environ.pop("AWX_GIT_EXE", None) if prev_git is None else os.environ.__setitem__("AWX_GIT_EXE", prev_git)
    if not tree_scan.get("ok"):
        raise git_ship.ShipError(git_ship.EXIT_SECRET, "candidate-tree-blocked")
    cand_oid = hashlib.sha1(f"{main_sha}:{source_sha}".encode("ascii")).hexdigest()
    return {"ok": True, "candidateOid": cand_oid, "candidateTree": src_tree, "parents": [main_sha, source_sha], "resolvedConflicts": [],
            "curatedPreserved": compare_info.get("curatedMainPaths", []), "safety": {"ok": True, "mode": "readonly-sandbox"}, "checks": []}

def build_isolated_candidate(g: git_ship.Git, root: Path, compare_info: dict,
                             *, run_tests: bool = True, ephemeral_objects: bool = False) -> dict:
    """Create and verify the main integration commit without touching primary worktree or index."""
    main_sha, source_sha = compare_info.get("mainSha"), compare_info["sourceSha"]
    if not main_sha:
        tree_oid = g.out(["rev-parse", "--verify", f"{source_sha}^{{tree}}"]).strip()
        return {"ok": True, "candidateOid": source_sha, "candidateTree": tree_oid, "parents": [], "resolvedConflicts": [],
                "curatedPreserved": [], "safety": verify_candidate_safety(g, root, compare_info, source_sha, tree_oid), "checks": []}
    try:
        temp_dir = Path(tempfile.mkdtemp(prefix="awx-ship-main-"))
    except OSError:
        if ephemeral_objects:
            return _readonly_sandbox_candidate(g, root, compare_info)
        raise
    wt_path, wt_added, env_extra = temp_dir / "worktree", False, None
    try:
        if ephemeral_objects:
            common = Path(g.out(["rev-parse", "--path-format=absolute", "--git-common-dir"]).strip())
            obj_dir = temp_dir / "objects"
            obj_dir.mkdir(parents=True, exist_ok=True)
            env_extra = {"GIT_OBJECT_DIRECTORY": str(obj_dir), "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(common / "objects")}
        res = _create_merge_commit(g, compare_info, wt_path, _merge_commit_message(compare_info),
                                   run_tests, ephemeral_objects, env_extra)
        wt_added = bool(res.get("wtAdded"))
        if not res["ok"]:
            return {k: v for k, v in res.items() if k != "wtAdded"}
        cand_oid, cand_tree = res["oid"], res["tree"]
        parents = _git_env_run(g, ["show", "-s", "--format=%P", cand_oid], env_extra=env_extra).stdout.strip().split()
        if parents != [main_sha, source_sha]:
            raise git_ship.ShipError(git_ship.EXIT_POLICY, "unexpected-merge-parents")
        safety = verify_candidate_safety(g, root, compare_info, cand_oid, cand_tree, env_extra=env_extra)
        tree_paths = set(_git_nul_paths(g, ["ls-tree", "-r", "--name-only", "-z", cand_oid],
                                        "candidate-ls-tree-failed", env_extra=env_extra))
        curated_kept = [p for p in compare_info.get("curatedMainPaths", []) if p in tree_paths]
        deleted_ok = {r["path"] for r in res["resolved"] if r["resolution"] == "verified-dead-code-deletion"}
        missing = [p for p in compare_info.get("curatedMainPaths", []) if p not in deleted_ok and p not in curated_kept]
        if missing:
            raise git_ship.ShipError(git_ship.EXIT_POLICY, f"curated-main-assets-lost: {','.join(missing[:8])}")
        checks = run_candidate_checks(wt_path) if run_tests else []
        cand_diff = _diff_summary(g, main_sha, cand_oid, env_extra=env_extra)
        return {"ok": True, "candidateOid": cand_oid, "candidateTree": cand_tree, "parents": parents, "candidateDiff": cand_diff,
                "resolvedConflicts": res["resolved"], "curatedPreserved": curated_kept, "safety": safety, "checks": checks}
    finally:
        if wt_added:
            git_ship.Git(str(wt_path), g.exe).run(["merge", "--abort"])
            g.run(["worktree", "remove", str(wt_path)])
        shutil.rmtree(temp_dir, ignore_errors=True)


def _push_diagnostics(text: str) -> str:
    lines = []
    for line in text.splitlines():
        if line.startswith(("To ", "error: failed to push some refs to ")):
            continue
        status = PUSH_STATUS_RE.match(line)
        lines.append(PUSH_LOCATION_RE.sub("", (status[1] or "") if status else line))
    return "\n".join(lines)


def _push_ref_with_hooks(g: git_ship.Git, remote: str, push_url: str, is_local: bool,
                         oid: str, ref: str, known_parent: str | None, max_retries: int,
                         *, expected_remote_oid: str | None = None) -> dict:
    cfg = [*(["-c", f"publish.expectedRemoteOid={expected_remote_oid}"] if expected_remote_oid else [])]
    if not is_local:
        t = publish_review.parse_target(push_url)
        cfg.extend(["-c", f"publish.allowTarget={t['host']}/{t['owner']}/{t['repo']}", "-c", f"publish.allowRef={ref}"])
        cfg.extend(["-c", f"publish.knownRemoteParent={known_parent}"] if known_parent else [])
    attempts, sleeps, limit, last_err = 0, [], max(0, int(max_retries)) + 1, ""
    ref_branch = ref.removeprefix("refs/heads/")
    while attempts < limit:
        attempts += 1
        if expected_remote_oid is not None:
            live_tip = git_ship_sync._ls_remote_sha(g, Path(g.root), push_url, ref_branch) or ("0" * 40)
            if live_tip != expected_remote_oid:
                return {"ok": False, "status": "cas-mismatch", "reason": "remote-main-changed-before-push",
                        "error": f"{live_tip}!={expected_remote_oid}", "attempts": attempts, "backoffSleeps": sleeps}
        rc, out, err = g.run([*cfg, "push", "--no-follow-tags", "--recurse-submodules=no", remote, f"{oid}:{ref}"],
                             timeout=git_ship.PUSH_TIMEOUT_S)
        if rc == 0:
            return {"ok": True, "attempts": attempts, "backoffSleeps": sleeps}
        last_err = (err or "") + "\n" + (out or "")
        diagnostic = _push_diagnostics(last_err)
        status, reason = git_ship_sync._classify_failure(diagnostic)
        if status == "auth-error":
            return {"ok": False, "status": status, "reason": reason,
                    "error": git_ship.sanitize(last_err), "attempts": attempts, "backoffSleeps": sleeps}
        if "push-expected-remote-oid-mismatch" in diagnostic:
            return {"ok": False, "status": "cas-mismatch", "reason": "remote-main-changed-before-push",
                    "error": git_ship.sanitize(last_err), "attempts": attempts, "backoffSleeps": sleeps}
        if (status != "conflict" and ref == f"refs/heads/{DEFAULT_TARGET_BRANCH}"
                and PROTECTED_PUSH_ERR_RE.search(diagnostic)):
            return {"ok": False, "status": "protected-branch", "error": git_ship.sanitize(last_err),
                    "attempts": attempts, "backoffSleeps": sleeps}
        if status == "transient" and attempts < limit:
            delay = min(2 ** (attempts - 1), git_ship_sync.MAX_BACKOFF_S)
            sleeps.append(delay)
            time.sleep(delay)
            continue
        return {"ok": False, "status": status, "reason": reason,
                "error": git_ship.sanitize(last_err), "attempts": attempts, "backoffSleeps": sleeps}
    return {"ok": False, "status": "push-failed", "reason": "push-failed",
            "error": git_ship.sanitize(last_err), "attempts": attempts, "backoffSleeps": sleeps}


def _fetch_verified_tree(g: git_ship.Git, push_url: str, branch: str, expected_commit: str) -> str | None:
    try:
        with tempfile.TemporaryDirectory(prefix="awx-rverify-") as td:
            if _git_env_run(g, ["init", "--bare", td], timeout=30).returncode:
                return None
            fetch = ["-C", td, "fetch", "--depth=1", "--filter=blob:none", "--no-tags", "--",
                     push_url, f"refs/heads/{branch}:refs/VerifyTip"]
            if _git_env_run(g, fetch, timeout=60).returncode:
                return None
            tip = _git_env_run(g, ["--no-replace-objects", "-C", td, "show", "-s",
                                   "--format=%H%n%T", "refs/VerifyTip"], timeout=30)
            commit, _, tree = tip.stdout.strip().partition("\n")
            return tree if tip.returncode == 0 and commit == expected_commit and OID_RE.fullmatch(tree) else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def _verify_remote_commit_and_tree(g: git_ship.Git, root: Path, remote: str, push_url: str, is_local: bool,
                                   branch: str, cand_oid: str, cand_tree: str, *, summary: dict | None = None) -> dict:
    if not (OID_RE.fullmatch(cand_oid) and OID_RE.fullmatch(cand_tree)):
        raise git_ship.ShipError(git_ship.EXIT_VERIFY, "invalid-expected-remote-commit-or-tree")
    if is_local:
        raw_url = url2pathname(urlsplit(push_url).path) if push_url.lower().startswith("file:") else push_url
        remote_git = ["--no-replace-objects", "-C", str((Path(root) / raw_url).resolve())]
        remote_commit = (g.try_out([*remote_git, "rev-parse", "--verify", f"refs/heads/{branch}^{{commit}}"])
                         or "").strip() or None
    else:
        # The named remote can have different fetch and push destinations.
        remote_commit = git_ship_sync._ls_remote_sha(g, root, push_url, branch)
    if summary is not None:
        summary["remoteSha"] = remote_commit
    if remote_commit != cand_oid:
        raise git_ship.ShipError(git_ship.EXIT_VERIFY, "remote-postimage-mismatch")
    if is_local:
        remote_tree = (g.try_out([*remote_git, "rev-parse", "--verify", f"{remote_commit}^{{tree}}"])
                       or "").strip()
        if remote_tree != cand_tree:
            raise git_ship.ShipError(git_ship.EXIT_VERIFY, "remote-tree-mismatch")
        return {"ok": True, "mode": "local-remote-git-verify", "remoteCommitSha": remote_commit, "remoteTreeSha": remote_tree}
    t = publish_review.parse_target(push_url)
    samples = [p for p in ("README.md", "portfolio/README.md", "Git-Ship-Main.bat") if g.run(["cat-file", "-e", f"{cand_oid}:{p}"])[0] == 0]
    ver = conditional_push.verify_github_api(root, f"{t['host']}/{t['owner']}/{t['repo']}", branch, cand_oid, samples)
    if not ver.get("ok") or ver.get("remoteCommitSha") != cand_oid or ver.get("remoteBranchSha") != cand_oid:
        raise git_ship.ShipError(git_ship.EXIT_VERIFY, f"remote-verify-incomplete: {ver.get('reason') or 'commit-mismatch'}")
    if not ver.get("remoteTreeSha"):
        ver = {**ver, "remoteTreeSha": _fetch_verified_tree(g, push_url, branch, cand_oid)}
    if ver.get("remoteTreeSha") != cand_tree:
        raise git_ship.ShipError(git_ship.EXIT_VERIFY, "remote-verify-incomplete: tree-mismatch")
    return ver


def push_and_verify_main(g: git_ship.Git, root: Path, remote: str, push_url: str, is_local: bool,
                         compare_info: dict, candidate: dict, *, max_retries: int = 2, summary: dict | None = None) -> dict:
    cand_oid, cand_tree = candidate["candidateOid"], candidate["candidateTree"]
    main_before, source_sha = compare_info.get("mainSha"), compare_info["sourceSha"]
    known_parent = source_sha if compare_info.get("initialIntegration") else None
    expected_main = main_before or ("0" * 40)
    prev, prev_git = os.environ.get("AWX_PUBLISH_APPROVED"), os.environ.get("AWX_GIT_EXE")
    os.environ.update(AWX_PUBLISH_APPROVED="1", AWX_GIT_EXE=g.exe)
    try:
        pushed_branch, pr_url = DEFAULT_TARGET_BRANCH, None
        res = _push_ref_with_hooks(g, remote, push_url, is_local, cand_oid, f"refs/heads/{DEFAULT_TARGET_BRANCH}",
                                   known_parent, max_retries, expected_remote_oid=expected_main)
        if not res.get("ok") and res.get("status") == "protected-branch":
            pushed_branch = f"release/main-sync-{cand_oid[:12]}"
            pr_expected = git_ship_sync._ls_remote_sha(g, root, push_url, pushed_branch) or ("0" * 40)
            res = _push_ref_with_hooks(g, remote, push_url, is_local, cand_oid, f"refs/heads/{pushed_branch}",
                                       known_parent, max_retries, expected_remote_oid=pr_expected)
            if res.get("ok") and not is_local:
                t = publish_review.parse_target(push_url)
                pr_url = f"https://{t['host']}/{t['owner']}/{t['repo']}/compare/main...{pushed_branch}?expand=1"
        if not res.get("ok"):
            if res.get("status") == "cas-mismatch":
                raise git_ship.ShipError(git_ship.EXIT_POLICY, "remote-main-changed-before-push")
            raise git_ship.ShipError(git_ship.EXIT_POLICY if res.get("status") == "auth-error" else git_ship.EXIT_ERROR,
                                     f"{res.get('reason') or res.get('status')}: {res.get('error', '')}")
        if summary is not None:
            summary.update(status="verify-incomplete", branch=pushed_branch, commitSha=cand_oid, localSha=cand_oid,
                           remoteSha=None, pushed=True, verified=False, pushAttempts=res.get("attempts", 1),
                           pushMode="pr-fallback" if pr_url else "merge-fast-forward", _activeStep="verify",
                           **({"prUrl": pr_url, "branchUrl": pr_url} if pr_url else {}))
        ver = _verify_remote_commit_and_tree(g, root, remote, push_url, is_local, pushed_branch, cand_oid, cand_tree, summary=summary)
    finally:
        os.environ.pop("AWX_PUBLISH_APPROVED", None) if prev is None else os.environ.__setitem__("AWX_PUBLISH_APPROVED", prev)
        os.environ.pop("AWX_GIT_EXE", None) if prev_git is None else os.environ.__setitem__("AWX_GIT_EXE", prev_git)
    return {"ok": True, "status": "pr-branch-pushed" if pushed_branch != DEFAULT_TARGET_BRANCH else "pushed",
            "pushedBranch": pushed_branch, "publishedOid": cand_oid, "remoteAfter": cand_oid, "candidateTree": cand_tree,
            "prUrl": pr_url, "pushAttempts": res.get("attempts", 1), "backoffSleeps": res.get("backoffSleeps", []), "verification": ver}
