"""Plan an approved non-main publication or apply it with explicit authorization."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

from codex_git_inspect import MESSAGE_LABEL_KEYS
from git_auto_commit_orchestrator import hooks_active
from git_auto_commit_policy import (
    CycleError, OID, emit, exact_root, gate, git, git_text, run, safe_regular, tool_json,
    valid_path, write_json,
)
from git_publish_review import parse_target

REASON = re.compile(r"[a-z0-9-]{1,72}\Z")
STATE_REL = "var/git-autocommit/publish-state.json"
PUSH_TIMEOUT_S = 1500
REMOTE_RETRIES = 2
REMOTE_RETRY_SLEEP_S = 1.0
AUTH_ERR_RE = re.compile(
    r"401|403|authentication failed|could not read username|permission|denied|repository not found",
    re.IGNORECASE,
)
TRANSIENT_ERR_RE = re.compile(
    r"timed out|timeout|could not resolve|failed to connect|connection|network|ssl|tls|502|503|504|eof|unable to access",
    re.IGNORECASE,
)
GITHUB_API_TIMEOUT_S = 20


def targets_match(repo, allowed):
    fetch = git_text(repo, "remote", "get-url", "--all", "origin").splitlines()
    push = git_text(repo, "remote", "get-url", "--push", "--all", "origin").splitlines()
    if len(fetch) != 1 or len(push) != 1:
        return False
    for url in fetch + push:
        target = parse_target(url)
        if target["hasCredentials"] or "/".join(target[k] for k in ("host", "owner", "repo")).lower() != allowed.lower():
            return False
    rewrites = git(repo, "config", "--get-regexp", r"^url\..*\.(insteadof|pushinsteadof)$")
    mirror = git(repo, "config", "--type=bool", "--get", "remote.origin.mirror")
    return rewrites.returncode == 1 and (mirror.returncode == 1 or mirror.stdout.strip() == b"false")


def _stderr_text(proc) -> str:
    err = getattr(proc, "stderr", b"") or b""
    if isinstance(err, bytes):
        return err.decode("utf-8", errors="replace")
    return str(err)


def remote_oid(repo, branch, offline):
    if offline:
        oid = git_text(repo, "rev-parse", "--verify", "refs/remotes/origin/" + branch)
        if not OID.fullmatch(oid):
            raise CycleError("remote-ref-unavailable")
        return oid
    ref = "refs/heads/" + branch
    last_reason = "remote-unreachable"
    for attempt in range(REMOTE_RETRIES + 1):
        try:
            proc = git(repo, "ls-remote", "--refs", "origin", ref, timeout=30)
        except CycleError as exc:
            if str(exc) == "command-timeout" and attempt < REMOTE_RETRIES:
                last_reason = "remote-unreachable"
                time.sleep(REMOTE_RETRY_SLEEP_S)
                continue
            raise CycleError("remote-unreachable") from exc
        if proc.returncode:
            msg = _stderr_text(proc)
            if AUTH_ERR_RE.search(msg):
                raise CycleError("remote-auth-or-permission")
            if attempt < REMOTE_RETRIES and (not msg.strip() or TRANSIENT_ERR_RE.search(msg)):
                last_reason = "remote-unreachable"
                time.sleep(REMOTE_RETRY_SLEEP_S)
                continue
            raise CycleError("remote-unreachable")
        lines = [ln for ln in proc.stdout.decode("utf-8", errors="replace").splitlines() if ln.strip()]
        if not lines:
            raise CycleError("remote-branch-missing")
        record = lines[0].split("\t") if len(lines) == 1 else []
        if len(record) != 2 or record[1] != ref or not OID.fullmatch(record[0]):
            raise CycleError("remote-ref-unavailable")
        return record[0]
    raise CycleError(last_reason)


def _load_state(repo: Path, branch: str) -> dict:
    if not safe_regular(repo, STATE_REL, missing=True):
        return {}
    path = repo / STATE_REL
    if not path.is_file():
        return {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(doc, dict):
        return {}
    branches = doc.get("branches")
    if isinstance(branches, dict) and isinstance(branches.get(branch), dict):
        return dict(branches[branch])
    if doc.get("branch") == branch:
        return dict(doc)
    return {}


def _save_state(repo: Path, branch: str, entry: dict) -> None:
    if not safe_regular(repo, STATE_REL, missing=True):
        raise CycleError("publish-state-path-unsafe")
    path = repo / STATE_REL
    doc = {"schemaVersion": "awx.git-publish-state.v1", "branches": {}}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                doc.update({k: v for k, v in loaded.items() if k != "branches"})
                if isinstance(loaded.get("branches"), dict):
                    doc["branches"] = dict(loaded["branches"])
        except (OSError, ValueError):
            pass
    doc["branches"][branch] = entry
    write_json(path, doc)


def _remote_ff_absorbed(repo: Path, prev_pub: str, base: str, head: str) -> bool:
    if prev_pub == base:
        return True
    if not (OID.fullmatch(prev_pub) and OID.fullmatch(base)
            and git_text(repo, "cat-file", "-t", prev_pub) == "commit"
            and git_text(repo, "cat-file", "-t", base) == "commit"
            and git(repo, "merge-base", "--is-ancestor", prev_pub, base).returncode == 0):
        return False
    diff_proc = git(repo, "diff-tree", "-r", "--no-commit-id", "--name-only", "-z", prev_pub, base)
    if diff_proc.returncode:
        return False
    changed = [raw.decode("utf-8", errors="surrogateescape") for raw in diff_proc.stdout.split(b"\0") if raw]
    for path in changed:
        if git_text(repo, "rev-parse", "--verify", f"{head}:{path}") != git_text(repo, "rev-parse", "--verify", f"{base}:{path}"):
            return False
    return True


def _collect_sanitized_head_blobs(repo: Path, commits: list[str], head: str) -> list[tuple[str, str, str]]:
    """Collect (path, mode, head_blob) for paths declared via Sanitize-Push-Protection-Path trailers."""
    declared: list[str] = []
    seen: set[str] = set()
    for c_oid in commits:
        msg = git_text(repo, "show", "-s", "--format=%B", c_oid)
        for line in msg.splitlines():
            m = re.match(r"^Sanitize-Push-Protection-Path:\s*(.+?)\s*$", line)
            if not m:
                continue
            rel = m.group(1)
            if rel not in seen and valid_path(rel):
                seen.add(rel)
                declared.append(rel)
    resolved: list[tuple[str, str, str]] = []
    for rel in declared:
        raw = git(repo, "ls-tree", "-z", head, "--", rel).stdout
        for row in raw.split(b"\0"):
            if not row or b"\t" not in row:
                continue
            hdr, _ = row.split(b"\t", 1)
            fields = hdr.decode("ascii", errors="replace").split()
            if len(fields) == 3 and fields[1] == "blob" and OID.fullmatch(fields[2]):
                resolved.append((rel, fields[0], fields[2]))
                break
    return resolved


def _apply_sanitized_blobs(repo: Path, tree_oid: str, overlays: list[tuple[str, str, str]], base_env: dict[str, str]) -> str | None:
    """Replace any present legacy blob in tree_oid with its sanitized HEAD blob using an isolated index."""
    needed = []
    for rel, mode, head_blob in overlays:
        cur_blob = git_text(repo, "rev-parse", "--verify", f"{tree_oid}:{rel}")
        if cur_blob and cur_blob != head_blob:
            needed.append((rel, mode, head_blob))
    if not needed:
        return tree_oid
    with tempfile.TemporaryDirectory(prefix="awx-sanitize-tree-") as td:
        env = {**base_env, "GIT_INDEX_FILE": str(Path(td) / "idx")}
        if subprocess.run([gate.git_exe(), "--no-optional-locks", "read-tree", tree_oid],
                          cwd=repo, env=env, capture_output=True, timeout=60, check=False).returncode != 0:
            return None
        for rel, mode, head_blob in needed:
            if subprocess.run([gate.git_exe(), "--no-optional-locks", "update-index", "--cacheinfo", f"{mode},{head_blob},{rel}"],
                              cwd=repo, env=env, capture_output=True, timeout=60, check=False).returncode != 0:
                return None
        wt = subprocess.run([gate.git_exe(), "--no-optional-locks", "write-tree"],
                            cwd=repo, env=env, capture_output=True, text=True, timeout=60, check=False)
        out_tree = wt.stdout.strip() if wt.returncode == 0 else ""
        return out_tree if OID.fullmatch(out_tree) else None


def _projection_message(body: str, parsed_trailers: str, source: str) -> str:
    """Append the source SHA to the existing Git-parsed trailer block."""
    keys = {}
    for line in parsed_trailers.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            keys.setdefault(key.strip().casefold(), set()).add(value.strip())
    previous = keys.get("source-commit")
    if keys.get("source-head") or (previous and previous != {source}):
        raise CycleError("projection-source-trailer-conflict")
    newline = "\r\n" if "\r\n" in body else "\n"
    if previous:
        return body.rstrip() + newline
    separator = newline if keys.keys() - MESSAGE_LABEL_KEYS else newline * 2
    return body.rstrip() + separator + f"Source-Commit: {source}" + newline


def _create_or_reuse_projection(repo: Path, branch: str, base: str, head: str,
                                 head_tree: str, state: dict, receipt: dict | None = None) -> str:
    existing = state.get("pendingCandidateOid")
    if (isinstance(existing, str) and OID.fullmatch(existing)
            and state.get("pendingBaseOid") == base
            and state.get("pendingTreeOid") == head_tree
            and state.get("pendingSourceHead") == head
            and git_text(repo, "rev-parse", "--verify", f"{existing}^{{tree}}") == head_tree
            and (git_text(repo, "rev-parse", "--verify", f"{existing}^") == base
                 or git(repo, "merge-base", "--is-ancestor", base, existing).returncode == 0)):
        if receipt is not None:
            receipt["projectionMode"] = state.get("pendingProjectionMode", "reused-projection")
            if state.get("pendingCommitCount") is not None:
                receipt["projectedCommitCount"] = state["pendingCommitCount"]
        return existing

    prev_pub = str(state.get("publishedOid", ""))
    src_head = state.get("sourceHead")
    if (_remote_ff_absorbed(repo, prev_pub, base, head)
            and isinstance(src_head, str) and OID.fullmatch(src_head)
            and git(repo, "merge-base", "--is-ancestor", src_head, head).returncode == 0):
        commits = [c for c in git_text(repo, "rev-list", "--reverse", "--first-parent",
                                       f"{src_head}..{head}").splitlines() if OID.fullmatch(c)]
        if 1 <= len(commits) <= 250:
            try:
                from git_guard_fast import load_allow
                from git_publish_review import scan_history, scan_tree
                allow_entries = load_allow(repo)
                hist_ok = scan_history(repo, src_head, head, allow_entries).get("ok") is True
                tree_ok = scan_tree(repo, head, allow_entries).get("ok") is True
            except Exception:
                hist_ok = tree_ok = False
            if hist_ok and tree_ok:
                parent = base
                parent_tree = git_text(repo, "rev-parse", "--verify", f"{parent}^{{tree}}")
                base_env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
                base_env["PYTHONIOENCODING"] = "utf-8"
                base_env["GIT_TERMINAL_PROMPT"] = "0"
                sanitized_overlays = _collect_sanitized_head_blobs(repo, commits, head)
                chain_ok = True
                projected_count = 0
                for c_oid in commits:
                    fmt = "%an%x00%ae%x00%aI%x00%cn%x00%ce%x00%cI%x00%T%x00%(trailers:only,unfold)%x00%B"
                    meta_proc = git(repo, "show", "-s", "--no-notes", "--no-show-signature",
                                    f"--format={fmt}", c_oid)
                    parts = meta_proc.stdout.decode("utf-8", errors="replace").split("\0", 8) if meta_proc.returncode == 0 else []
                    if len(parts) != 9 or not OID.fullmatch(parts[6]):
                        chain_ok = False
                        break
                    an, ae, ad, cn, ce, cd, c_tree, trailers, body = parts
                    if prev_pub != base:
                        mt = git(repo, "merge-tree", "--write-tree", f"--merge-base={prev_pub}", base, c_oid)
                        mt_tree = mt.stdout.decode("utf-8", errors="replace").splitlines()[0].strip() if mt.returncode == 0 and mt.stdout else ""
                        if not OID.fullmatch(mt_tree):
                            chain_ok = False
                            break
                        c_tree = mt_tree
                    if sanitized_overlays:
                        san_tree = _apply_sanitized_blobs(repo, c_tree, sanitized_overlays, base_env)
                        if not san_tree:
                            chain_ok = False
                            break
                        c_tree = san_tree
                    if c_tree == parent_tree:
                        continue
                    msg = _projection_message(body, trailers, c_oid)
                    c_env = {
                        **base_env,
                        "GIT_AUTHOR_NAME": an or "codex",
                        "GIT_AUTHOR_EMAIL": ae or "codex@local.invalid",
                        "GIT_AUTHOR_DATE": ad,
                        "GIT_COMMITTER_NAME": cn or an or "codex",
                        "GIT_COMMITTER_EMAIL": ce or ae or "codex@local.invalid",
                        "GIT_COMMITTER_DATE": cd,
                    }
                    ct_proc = subprocess.run(
                        [gate.git_exe(), "--no-optional-locks", "commit-tree", c_tree, "-p", parent, "-F", "-"],
                        cwd=repo, env=c_env, input=msg.encode("utf-8"), capture_output=True, timeout=60, check=False,
                    )
                    new_oid = ct_proc.stdout.decode("utf-8", errors="replace").strip() if ct_proc.returncode == 0 else ""
                    if not OID.fullmatch(new_oid):
                        chain_ok = False
                        break
                    parent = new_oid
                    parent_tree = c_tree
                    projected_count += 1
                if chain_ok and projected_count > 0 and git_text(repo, "rev-parse", "--verify", f"{parent}^{{tree}}") == head_tree:
                    updated = dict(state)
                    updated.update({
                        "pendingCandidateOid": parent,
                        "pendingBaseOid": base,
                        "pendingTreeOid": head_tree,
                        "pendingSourceHead": head,
                        "pendingProjectionMode": "commit-chain-1to1",
                        "pendingCommitCount": projected_count,
                        "updatedAtUtc": datetime.now(timezone.utc).isoformat(),
                    })
                    _save_state(repo, branch, updated)
                    state.update(updated)
                    if receipt is not None:
                        receipt["projectionMode"] = "commit-chain-1to1"
                        receipt["projectedCommitCount"] = projected_count
                    return parent

    message = (
        f"Publish verified canonical snapshot from {head[:12]}\n\n"
        f"Reason: Publish verified canonical tree onto approved branch without rewriting local history\n"
        f"Verify: git_publish_review tree and projected history CLEAN; tree OID matches HEAD\n"
        f"Constraint: Fast-forward only on approved branch; local HEAD and index untouched\n\n"
        f"Source-Head: {head}\n"
    )
    proc = run([gate.git_exe(), "--no-optional-locks", "commit-tree", head_tree, "-p", base, "-F", "-"],
               repo, data=message.encode("utf-8"))
    if proc.returncode:
        raise CycleError("projection-commit-failed")
    candidate = proc.stdout.decode("utf-8", errors="replace").strip()
    if not OID.fullmatch(candidate):
        raise CycleError("projection-commit-failed")
    updated = dict(state)
    updated.update({
        "pendingCandidateOid": candidate,
        "pendingBaseOid": base,
        "pendingTreeOid": head_tree,
        "pendingSourceHead": head,
        "pendingProjectionMode": "snapshot-fallback",
        "pendingCommitCount": 1,
        "updatedAtUtc": datetime.now(timezone.utc).isoformat(),
    })
    _save_state(repo, branch, updated)
    state.update(updated)
    if receipt is not None:
        receipt["projectionMode"] = "snapshot-fallback"
        receipt["projectedCommitCount"] = 1
    return candidate


def _github_get_json(url: str) -> dict:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "Cache-Control": "no-cache",
            "User-Agent": "awx-git-conditional-push/1.1",
        },
    )
    with urllib.request.urlopen(req, timeout=GITHUB_API_TIMEOUT_S) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _github_get_bytes(url: str) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "Cache-Control": "no-cache",
            "User-Agent": "awx-git-conditional-push/1.1",
        },
    )
    with urllib.request.urlopen(req, timeout=GITHUB_API_TIMEOUT_S) as resp:
        return resp.read()


def _github_retry_call(fn, *, attempts: int = 4, delay_s: float = 1.5):
    limit = max(1, int(attempts))
    for attempt in range(limit):
        try:
            return fn()
        except urllib.error.HTTPError as exc:
            if (exc.code in (401, 403, 429)
                    or exc.code not in (404, 422, 500, 502, 503, 504)
                    or attempt + 1 >= limit):
                raise
        except (urllib.error.URLError, TimeoutError, OSError):
            if attempt + 1 >= limit:
                raise
        time.sleep(delay_s)


def _verify_github_rate_limit_fallback(repo: Path, owner: str, repo_name: str, branch: str,
                                      candidate_oid: str, paths_to_check: list[str], summary: dict) -> dict:
    branch_sha = remote_oid(repo, branch, False)
    summary["remoteBranchSha"] = branch_sha
    if branch_sha != candidate_oid:
        summary["reason"] = "remote-branch-mismatch"
        return summary
    patch_head = _github_retry_call(lambda: _github_get_bytes(
        f"https://github.com/{owner}/{repo_name}/commit/{candidate_oid}.patch"
    ))[:120].decode("utf-8", errors="replace")
    if not patch_head.startswith(f"From {candidate_oid} "):
        summary["reason"] = "remote-commit-or-tree-mismatch"
        return summary
    summary["remoteCommitSha"] = candidate_oid
    for rel in paths_to_check:
        local_blob = git_text(repo, "rev-parse", "--verify", f"{candidate_oid}:{rel}")
        encoded = urllib.parse.quote(rel, safe="/")
        raw_bytes = _github_retry_call(lambda enc=encoded: _github_get_bytes(
            f"https://raw.githubusercontent.com/{owner}/{repo_name}/{candidate_oid}/{enc}"
        ))
        remote_blob = hashlib.sha1(f"blob {len(raw_bytes)}\0".encode("ascii") + raw_bytes).hexdigest()
        matched = bool(OID.fullmatch(local_blob) and remote_blob == local_blob)
        summary["pathChecks"].append({"path": rel, "localBlob": local_blob,
                                      "remoteBlob": remote_blob, "ok": matched})
        if not matched:
            summary["reason"] = "remote-blob-mismatch"
            return summary
    summary["verificationMethod"] = "github-raw-and-ls-remote-rate-limit-fallback"
    summary["ok"] = True
    return summary


def verify_github_api(repo: Path, target: str, branch: str, candidate_oid: str,
                      verify_paths: list[str]) -> dict:
    parts = target.split("/")
    if len(parts) != 3 or parts[0].lower() != "github.com":
        return {"ok": False, "reason": "non-github-target"}
    owner, repo_name = parts[1], parts[2]
    local_tree = git_text(repo, "rev-parse", "--verify", f"{candidate_oid}^{{tree}}")
    paths_to_check = list(verify_paths)
    if not paths_to_check:
        sampled = git_text(repo, "diff-tree", "--no-commit-id", "--name-only", "--diff-filter=AM", "-r", candidate_oid)
        paths_to_check = [ln.strip() for ln in sampled.splitlines() if ln.strip()][:5]
    summary: dict = {"owner": owner, "repo": repo_name, "branch": branch,
                     "commitOid": candidate_oid, "pathChecks": [], "ok": False}
    try:
        commit_doc = _github_retry_call(lambda: _github_get_json(
            f"https://api.github.com/repos/{owner}/{repo_name}/commits/{candidate_oid}"
        ))
        remote_tree = ((commit_doc.get("commit") or {}).get("tree") or {}).get("sha")
        branch_sha = None
        for attempt in range(4):
            try:
                ref_doc = _github_get_json(
                    f"https://api.github.com/repos/{owner}/{repo_name}/git/ref/heads/{urllib.parse.quote(branch, safe='/')}"
                )
                branch_sha = ((ref_doc.get("object") or {}).get("sha")) if isinstance(ref_doc, dict) else None
            except urllib.error.HTTPError as exc:
                if exc.code in (401, 403, 429):
                    raise
                branch_doc = _github_get_json(
                    f"https://api.github.com/repos/{owner}/{repo_name}/branches/{urllib.parse.quote(branch, safe='')}"
                )
                branch_sha = ((branch_doc.get("commit") or {}).get("sha")) if isinstance(branch_doc, dict) else None
            except urllib.error.URLError:
                branch_doc = _github_get_json(
                    f"https://api.github.com/repos/{owner}/{repo_name}/branches/{urllib.parse.quote(branch, safe='')}"
                )
                branch_sha = ((branch_doc.get("commit") or {}).get("sha")) if isinstance(branch_doc, dict) else None
            if branch_sha == candidate_oid:
                break
            if attempt < 3:
                time.sleep(2.0)
        summary["remoteCommitSha"] = commit_doc.get("sha")
        summary["remoteTreeSha"] = remote_tree
        summary["remoteBranchSha"] = branch_sha
        if (commit_doc.get("sha") != candidate_oid
                or branch_sha != candidate_oid
                or (OID.fullmatch(local_tree) and remote_tree != local_tree)):
            summary["reason"] = "remote-commit-or-tree-mismatch"
            return summary
        for rel in paths_to_check:
            local_blob = git_text(repo, "rev-parse", "--verify", f"{candidate_oid}:{rel}")
            encoded = urllib.parse.quote(rel, safe="/")
            content_doc = _github_retry_call(lambda enc=encoded: _github_get_json(
                f"https://api.github.com/repos/{owner}/{repo_name}/contents/{enc}?ref={candidate_oid}"
            ))
            remote_blob = content_doc.get("sha") if isinstance(content_doc, dict) else None
            matched = bool(OID.fullmatch(local_blob) and remote_blob == local_blob)
            summary["pathChecks"].append({"path": rel, "localBlob": local_blob,
                                          "remoteBlob": remote_blob, "ok": matched})
            if not matched:
                summary["reason"] = "remote-blob-mismatch"
                return summary
        summary["ok"] = True
        return summary
    except urllib.error.HTTPError as exc:
        rem = exc.headers.get("X-RateLimit-Remaining") if exc.headers else None
        if exc.code in (403, 429) and rem == "0":
            try:
                return _verify_github_rate_limit_fallback(
                    repo, owner, repo_name, branch, candidate_oid, paths_to_check, summary
                )
            except (CycleError, urllib.error.URLError, TimeoutError, ValueError, OSError) as fb_exc:
                summary["reason"] = "github-api-rate-limited-fallback-failed"
                summary["errorType"] = type(fb_exc).__name__
                return summary
        summary["reason"] = f"github-api-http-{exc.code}"
        summary["errorType"] = type(exc).__name__
        return summary
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        summary["reason"] = "github-api-unavailable"
        summary["errorType"] = type(exc).__name__
        return summary


def push(repo, args, receipt):
    allow_projection = bool(getattr(args, "allow_clean_projection", False))
    verify_api = bool(getattr(args, "verify_remote_api", False))
    verify_paths = list(getattr(args, "verify_path", None) or [])

    if not exact_root(repo):
        raise CycleError("not-repo-root")
    branch = git_text(repo, "branch", "--show-current")
    receipt["branch"] = branch
    if not branch or branch.casefold() in {"main", "master"}:
        raise CycleError("protected-branch")
    ref = "refs/heads/" + branch
    target = git_text(repo, "config", "--local", "--get", "publish.allowTarget")
    allowed_ref = git_text(repo, "config", "--local", "--get", "publish.allowRef")
    if not target or allowed_ref != ref or not targets_match(repo, target):
        raise CycleError("branch-not-approved")
    if args.apply and (args.offline_check or os.environ.get("AWX_PUBLISH_APPROVED") != "1"):
        raise CycleError("approval-required")
    head = git_text(repo, "rev-parse", "--verify", "HEAD")
    head_tree = git_text(repo, "rev-parse", "--verify", "HEAD^{tree}")
    has_real_tree = bool(OID.fullmatch(head_tree))
    state = _load_state(repo, branch) if has_real_tree else {}
    base = remote_oid(repo, branch, args.offline_check)
    receipt.update(head=head, remoteOid=base)

    if head == base:
        receipt["outcome"] = "noop"
        receipt["statusClass"] = "noop"
        receipt["publishedOid"] = base
        if args.apply and (verify_api or verify_paths):
            api_result = verify_github_api(repo, target, branch, base, verify_paths)
            receipt["githubVerify"] = api_result
            if not api_result.get("ok"):
                receipt["outcome"] = "pushed_verify_incomplete"
                receipt["statusClass"] = "pushed_verify_incomplete"
                raise CycleError("remote-verify-incomplete")
        return
    if (allow_projection and has_real_tree
            and state.get("publishedOid") == base
            and state.get("treeOid") == head_tree
            and git_text(repo, "rev-parse", "--verify", f"{base}^{{tree}}") == head_tree):
        receipt["outcome"] = "noop"
        receipt["statusClass"] = "noop"
        receipt["publishedOid"] = base
        receipt["projectedFromHead"] = head
        if args.apply and (verify_api or verify_paths):
            api_result = verify_github_api(repo, target, branch, base, verify_paths)
            receipt["githubVerify"] = api_result
            if not api_result.get("ok"):
                receipt["outcome"] = "pushed_verify_incomplete"
                receipt["statusClass"] = "pushed_verify_incomplete"
                raise CycleError("remote-verify-incomplete")
        return

    if not OID.fullmatch(head):
        raise CycleError("remote-conflict")
    direct_ff = git(repo, "merge-base", "--is-ancestor", base, head).returncode == 0
    projected_ff = (
        not direct_ff and allow_projection and has_real_tree
        and _remote_ff_absorbed(repo, str(state.get("publishedOid", "")), base, head)
        and OID.fullmatch(str(state.get("sourceHead", "")))
        and git(repo, "merge-base", "--is-ancestor", state["sourceHead"], head).returncode == 0
        and git_text(repo, "cat-file", "-t", base) == "commit"
    )
    if not direct_ff and not projected_ff:
        receipt["remoteDetail"] = "remote-diverged"
        raise CycleError("remote-conflict")

    candidate_oid = head
    review = {}
    code = 1
    if direct_ff:
        code, review = tool_json(repo, "git_publish_review.py", ["--root", str(repo),
                                 "--candidate", "HEAD", "--base", base, "--remote", "origin",
                                 "--allow-target", target, "--allow-ref", allowed_ref, "--json"], 180)
        raw_reasons = review.get("reasons")
        codes = {str(r).split(":", 1)[0] for r in raw_reasons} if isinstance(raw_reasons, list) else set()
    else:
        codes = {"history-secret-or-truncated"}

    need_projection = (
        allow_projection and has_real_tree and (
            projected_ff
            or (review.get("treeScan", {}).get("ok") is True and codes == {"history-secret-or-truncated"})
        )
    )
    if need_projection:
        candidate_oid = _create_or_reuse_projection(repo, branch, base, head, head_tree, state, receipt)
        code, review = tool_json(repo, "git_publish_review.py", ["--root", str(repo),
                                 "--candidate", candidate_oid, "--base", base, "--remote", "origin",
                                 "--allow-target", target, "--allow-ref", allowed_ref, "--json"], 180)
        raw_reasons = review.get("reasons")
        codes = {str(r).split(":", 1)[0] for r in raw_reasons} if isinstance(raw_reasons, list) else set()
        if git_text(repo, "rev-parse", "--verify", f"{candidate_oid}^{{tree}}") != head_tree:
            raise CycleError("projection-tree-mismatch")

    receipt["publishReview"] = review.get("verdict", "UNKNOWN")
    receipt["reviewReasonCodes"] = sorted(c for c in codes if REASON.fullmatch(c))[:20]
    receipt["candidateOid"] = candidate_oid
    if candidate_oid != head:
        receipt["projectedFromHead"] = head
    if code or review.get("verdict") != "CLEAN" or review.get("candidateOid") != candidate_oid:
        raise CycleError("publish-review-blocked")

    if not args.apply:
        receipt["outcome"] = "plan"
        receipt["statusClass"] = "plan_only"
        return
    if not hooks_active(repo, "pre-push"):
        raise CycleError("push-hook-inactive")
    if (git_text(repo, "symbolic-ref", "--quiet", "HEAD") != ref
            or git_text(repo, "rev-parse", "--verify", ref) != head
            or remote_oid(repo, branch, False) != base):
        raise CycleError("remote-or-head-changed")
    # With an explicit full refspec and no force flag, Git and the pre-push
    # hook independently reject an intervening non-fast-forward update.
    refspec = f"{ref}:{ref}" if candidate_oid == head else f"{candidate_oid}:{ref}"
    try:
        proc = git(repo, "push", "--no-follow-tags", "--recurse-submodules=no", "origin",
                   refspec, timeout=PUSH_TIMEOUT_S)
    except CycleError as exc:
        if str(exc) == "command-timeout":
            raise CycleError("remote-unreachable") from exc
        raise
    if proc.returncode:
        msg = _stderr_text(proc)
        receipt["pushErrorTail"] = re.sub(r"https?://[^@\s]+@", "https://***@", msg.strip())[-400:]
        if AUTH_ERR_RE.search(msg):
            raise CycleError("remote-auth-or-permission")
        if "non-fast-forward" in msg.lower() or "fetch first" in msg.lower():
            raise CycleError("remote-conflict")
        raise CycleError("push-failed")
    receipt["pushAttemptAccepted"] = True
    if remote_oid(repo, branch, False) != candidate_oid:
        raise CycleError("remote-postimage-mismatch")
    if has_real_tree:
        _save_state(repo, branch, {
            "publishedOid": candidate_oid,
            "sourceHead": head,
            "treeOid": head_tree,
            "branch": branch,
            "publishedAtUtc": datetime.now(timezone.utc).isoformat(),
        })
    receipt["publishedOid"] = candidate_oid
    receipt["outcome"] = "pushed"
    receipt["statusClass"] = "published_verified"
    if verify_api or verify_paths:
        api_result = verify_github_api(repo, target, branch, candidate_oid, verify_paths)
        receipt["githubVerify"] = api_result
        if not api_result.get("ok"):
            receipt["outcome"] = "pushed_verify_incomplete"
            receipt["statusClass"] = "pushed_verify_incomplete"
            raise CycleError("remote-verify-incomplete")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".", type=Path)
    parser.add_argument("--offline-check", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--allow-clean-projection", action="store_true")
    parser.add_argument("--verify-remote-api", action="store_true")
    parser.add_argument("--verify-path", action="append", default=[])
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    receipt = {"schemaVersion": "awx.git-conditional-push.v1", "dryRun": not args.apply,
               "offlineCheck": args.offline_check, "publishReview": "NOT_RUN"}
    try:
        push(args.repo.resolve(), args, receipt)
        return emit(receipt, 0)
    except (CycleError, OSError, ValueError) as exc:
        reason = str(exc) if isinstance(exc, CycleError) else "publication-input-unavailable"
        status_class = "pushed_verify_incomplete" if reason == "remote-verify-incomplete" else "publish_failed"
        outcome = "pushed_verify_incomplete" if reason == "remote-verify-incomplete" else "deferred"
        return emit({**receipt, "outcome": outcome, "statusClass": status_class, "deferred": reason}, 2)


if __name__ == "__main__":
    raise SystemExit(main())
