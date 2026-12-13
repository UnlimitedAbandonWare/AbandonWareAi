"""Safe non-destructive remote synchronization, projection push, and verification.

The public entry point is sync_and_push().  It never force-pushes, resets,
rebases, merges, or moves the caller's local branch.  Remote state is queried
with ls-remote; remote objects needed only for ancestry/projection decisions
are fetched without writing FETCH_HEAD or remote-tracking refs.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import sys
import time
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import url2pathname

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

try:  # pragma: no cover - package import is not the normal scripts/ path mode
    from . import git_conditional_push as conditional_push
    from .git_publish_review import parse_target
except ImportError:
    import git_conditional_push as conditional_push
    from git_publish_review import parse_target

OID = re.compile(r"[0-9a-f]{40}\Z")
REMOTE_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*\Z")
PROTECTED_BRANCHES = {"main", "master"}
PUSH_TIMEOUT_S = 1500
GIT_TIMEOUT_S = 180
FETCH_TIMEOUT_S = 180
LS_REMOTE_TIMEOUT_S = 60
MAX_RETRY_LIMIT = 10
MAX_BACKOFF_S = 8
DEFAULT_GIT = os.environ.get("AWX_GIT_EXE", "git")

AUTH_ERR_RE = re.compile(
    r"\b(?:401|403|429)\b|authentication failed|could not read username|"
    r"permission denied|access denied|forbidden|repository not found|rate limit",
    re.IGNORECASE,
)
CONFLICT_ERR_RE = re.compile(
    r"non-fast-forward|fetch first|remote contains work|stale info|"
    r"remote ref updated since|push-expected-remote-oid-mismatch|failed to push some refs.*non-fast-forward",
    re.IGNORECASE | re.DOTALL,
)
TRANSIENT_ERR_RE = re.compile(
    r"timed out|timeout|could not resolve|temporary failure|failed to connect|"
    r"connection(?: reset| refused| closed)?|network|ssl|tls|eof|502|503|504|unable to access",
    re.IGNORECASE,
)


class SyncFailure(Exception):
    """Controlled sync outcome carried through the public result contract."""

    def __init__(self, status: str, reason: str, **fields):
        super().__init__(reason)
        self.status = status
        self.reason = reason
        self.fields = fields


def _decode(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _sanitize(text: str, limit: int = 320) -> str:
    text = re.sub(r"(://|//)[^/@\s]+@", r"\1***@", text or "")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return " | ".join(lines)[:limit]


def _run_git(g, root: Path, args, timeout: int = GIT_TIMEOUT_S):
    """Run a git command through a git_ship.Git-like object or subprocess fallback."""
    argv = [str(a) for a in args]
    try:
        if g is not None and hasattr(g, "run"):
            raw = g.run(argv, timeout=timeout)
            if isinstance(raw, tuple):
                rc = raw[0] if len(raw) > 0 else 1
                out = raw[1] if len(raw) > 1 else ""
                err = raw[2] if len(raw) > 2 else ""
            else:
                rc = getattr(raw, "returncode", 1)
                out = getattr(raw, "stdout", "")
                err = getattr(raw, "stderr", "")
            return SimpleNamespace(returncode=int(rc), stdout=_decode(out), stderr=_decode(err))
        proc = subprocess.run(
            [DEFAULT_GIT, "--no-optional-locks", "-C", str(root), *argv],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"},
            check=False,
        )
        return SimpleNamespace(returncode=proc.returncode, stdout=proc.stdout, stderr=proc.stderr)
    except subprocess.TimeoutExpired:
        return SimpleNamespace(returncode=124, stdout="", stderr="git-timeout")
    except Exception as exc:  # runner boundary: convert transport/policy wrapper failures
        msg = str(exc) or type(exc).__name__
        rc = 124 if "timeout" in msg.lower() else 125
        return SimpleNamespace(returncode=rc, stdout="", stderr=_sanitize(msg))


def _required_stdout(g, root: Path, args, *, reason: str, timeout: int = GIT_TIMEOUT_S) -> str:
    proc = _run_git(g, root, args, timeout=timeout)
    if proc.returncode:
        raise SyncFailure("error", reason, error=_sanitize(proc.stderr or proc.stdout))
    return proc.stdout.strip()


def _classify_failure(text: str) -> tuple[str, str]:
    if AUTH_ERR_RE.search(text):
        return "auth-error", "remote-auth-or-permission"
    if CONFLICT_ERR_RE.search(text):
        return "conflict", "remote-conflict"
    if TRANSIENT_ERR_RE.search(text):
        return "transient", "remote-transient"
    return "push-failed", "push-failed"


def _transport_output(proc) -> str:
    return "\n".join(part for part in (proc.stderr, proc.stdout) if part)


def _same_path(left, right) -> bool:
    try:
        return os.path.normcase(os.path.realpath(str(left))) == os.path.normcase(os.path.realpath(str(right)))
    except (OSError, ValueError):
        return False


def _ls_remote_sha(g, root: Path, remote: str, branch: str) -> str | None:
    ref = f"refs/heads/{branch}"
    proc = _run_git(g, root, ["ls-remote", "--refs", remote, ref], timeout=LS_REMOTE_TIMEOUT_S)
    if proc.returncode:
        text = _transport_output(proc)
        status, reason = _classify_failure(text)
        if status == "transient":
            status, reason = "error", "remote-unreachable"
        raise SyncFailure(status, reason, error=_sanitize(text))
    lines = proc.stdout.splitlines()
    if not lines:
        return None
    cols = lines[0].split()
    if len(lines) == 1 and len(cols) == 2 and cols[1] == ref and OID.fullmatch(cols[0]):
        return cols[0]
    raise SyncFailure("error", "remote-ref-response-invalid")


def _ensure_remote_commit(g, root: Path, remote: str, branch: str, remote_sha: str) -> None:
    if _run_git(g, root, ["cat-file", "-e", f"{remote_sha}^{{commit}}"]).returncode == 0:
        return
    args = ["fetch", "--no-tags", "--no-write-fetch-head", remote, f"refs/heads/{branch}"]
    proc = _run_git(g, root, args, timeout=FETCH_TIMEOUT_S)
    text = _transport_output(proc)
    if (proc.returncode and "unknown option" in text.lower()
            and _classify_failure(text)[0] != "auth-error"):
        proc = _run_git(g, root, ["fetch", "--no-tags", remote, f"refs/heads/{branch}"], timeout=FETCH_TIMEOUT_S)
    if proc.returncode:
        text = _transport_output(proc)
        status, reason = _classify_failure(text)
        if status not in {"auth-error", "conflict"}:
            status, reason = "error", "remote-fetch-failed"
        raise SyncFailure(status, reason, error=_sanitize(text))
    if _run_git(g, root, ["cat-file", "-e", f"{remote_sha}^{{commit}}"]).returncode:
        raise SyncFailure("error", "remote-object-unavailable")


def _integration_steps(remote: str, branch: str) -> list[str]:
    return [
        "Preserve the current local branch; do not reset, rebase, or force-push.",
        f"Fetch {remote}/{branch} and merge it in a disposable integration branch or worktree.",
        "Resolve any conflicts there and run focused verification.",
        "Rerun sync_and_push only after the integration merge head contains the remote commit.",
    ]


def _conflict(reason: str, remote: str, branch: str, **fields) -> SyncFailure:
    return SyncFailure("conflict", reason, steps=_integration_steps(remote, branch), **fields)


def _is_ancestor(g, root: Path, ancestor: str, descendant: str) -> bool:
    proc = _run_git(g, root, ["merge-base", "--is-ancestor", ancestor, descendant])
    if proc.returncode == 0:
        return True
    if proc.returncode == 1:
        return False
    raise SyncFailure("error", "merge-base-query-failed", error=_sanitize(proc.stderr or proc.stdout))


def _single_remote_url(g, root: Path, remote: str, *, push: bool) -> str | None:
    flags = ["--push", "--all"] if push else ["--all"]
    proc = _run_git(g, root, ["remote", "get-url", *flags, "--", remote], timeout=30)
    if proc.returncode:
        return None
    lines = proc.stdout.splitlines()
    if len(lines) != 1 or not lines[0] or lines[0] != lines[0].strip():
        return None
    return lines[0]


def _remote_identity(root: Path, url: str):
    low = url.lower()
    if low.startswith("file://"):
        parsed = urlsplit(url)
        raw_path = url2pathname(parsed.path or "")
        if parsed.netloc and parsed.netloc.lower() != "localhost":
            raw_path = f"//{parsed.netloc}{raw_path}"
        return ("local", os.path.normcase(os.path.realpath(raw_path)))
    if "://" not in url and "@" not in url:
        candidate = Path(url) if Path(url).is_absolute() else (root / url)
        return ("local", os.path.normcase(os.path.realpath(str(candidate))))
    try:
        target = parse_target(url)
        if "://" in url:
            parsed = urlsplit(url)
            scheme = parsed.scheme.lower()
            default_port = {"https": 443, "http": 80, "ssh": 22, "git": 9418}.get(scheme)
            port = default_port if parsed.port is None else parsed.port
        else:
            scheme = "ssh"
            port = 22
        return (
            "git",
            scheme,
            str(target.get("host") or "").lower(),
            port,
            str(target.get("owner") or "").lower(),
            str(target.get("repo") or "").lower(),
        )
    except Exception:
        cleaned = url[:-4] if url.lower().endswith(".git") else url
        return ("raw", cleaned.rstrip("/").casefold())


def _validate_remote_urls(g, root: Path, remote: str) -> None:
    fetch_url = _single_remote_url(g, root, remote, push=False)
    push_url = _single_remote_url(g, root, remote, push=True)
    if not fetch_url or not push_url or _remote_identity(root, fetch_url) != _remote_identity(root, push_url):
        raise SyncFailure("error", "remote-url-mismatch")


def _verification_target(g, root: Path, remote: str) -> tuple[str | None, str | None]:
    url = _single_remote_url(g, root, remote, push=True)
    if not url:
        return None, "push-url-unavailable"
    try:
        target = parse_target(url)
    except Exception:
        return None, "push-url-unparseable"
    if target.get("hasCredentials"):
        return None, "credentials-in-push-url"
    host = str(target.get("host") or "").lower()
    owner = str(target.get("owner") or "")
    repo_name = str(target.get("repo") or "")
    if host != "github.com" or not owner or not repo_name:
        return None, "non-github-target"
    return f"{host}/{owner}/{repo_name}", None


def _verify_candidate(g, root: Path, remote: str, branch: str, candidate_oid: str) -> dict:
    target, skip_reason = _verification_target(g, root, remote)
    if target is None:
        return {"ok": False, "skipped": True, "reason": skip_reason}
    _, owner, repo_name = target.split("/")
    api = f"https://api.github.com/repos/{owner}/{repo_name}"
    ref = quote(branch, safe="/")
    verification = {"owner": owner, "repo": repo_name, "branch": branch,
                    "commitOid": candidate_oid, "pathChecks": [], "ok": False}
    # Use one request per check so a terminal HTTP error cannot trigger another
    # transport, and a moved ref cannot be polled back into a successful result.
    get_json = conditional_push._github_get_json
    try:
        commit = get_json(f"{api}/commits/{candidate_oid}")
        remote_tree = ((commit.get("commit") or {}).get("tree") or {}).get("sha")
        tip = get_json(f"{api}/git/ref/heads/{ref}")
        remote_branch = (tip.get("object") or {}).get("sha")
        local_tree = _required_stdout(g, root, ["rev-parse", "--verify", f"{candidate_oid}^{{tree}}"],
                                      reason="verify-local-tree-unavailable")
        verification.update(remoteCommitSha=commit.get("sha"), remoteTreeSha=remote_tree,
                            remoteBranchSha=remote_branch)
        if (commit.get("sha") != candidate_oid or remote_branch != candidate_oid
                or not OID.fullmatch(local_tree) or remote_tree != local_tree):
            return {**verification, "reason": "remote-commit-or-tree-mismatch"}
        sampled = _run_git(
            g, root, ["diff-tree", "--no-commit-id", "--name-only", "-z", "--diff-filter=AM", "-r", candidate_oid])
        if sampled.returncode:
            return {**verification, "reason": "verify-local-paths-unavailable"}
        paths = sampled.stdout.rstrip("\0").split("\0") if sampled.stdout else []
        for path in paths[:5]:
            local_blob = _required_stdout(g, root, ["rev-parse", "--verify", f"{candidate_oid}:{path}"],
                                          reason="verify-local-blob-unavailable")
            encoded = quote(path, safe="/")
            remote_blob = get_json(f"{api}/contents/{encoded}?ref={candidate_oid}").get("sha")
            matched = bool(OID.fullmatch(local_blob) and remote_blob == local_blob)
            verification["pathChecks"].append({"path": path, "localBlob": local_blob,
                                               "remoteBlob": remote_blob, "ok": matched})
            if not matched:
                return {**verification, "reason": "remote-blob-mismatch"}
    except HTTPError as exc:
        return {**verification, "reason": f"github-api-http-{exc.code}", "errorType": type(exc).__name__}
    except (OSError, ValueError, AttributeError, SyncFailure) as exc:
        return {**verification, "reason": "github-api-unavailable", "errorType": type(exc).__name__}
    return {**verification, "ok": True}


def _record_noop(g, root, remote, branch, published, verify_api, result):
    result.update(ok=True, status="noop", publishedOid=published, candidateOid=published)
    if verify_api:
        verification = _verify_candidate(g, root, remote, branch, published)
        result["verification"] = verification
        if not verification.get("ok"):
            result.update(ok=False, status="verify-incomplete", reason="remote-verify-incomplete")
            observed = verification.get("remoteBranchSha")
            if isinstance(observed, str) and OID.fullmatch(observed) and observed != published:
                result["remoteAfter"] = observed
    return result


def _same_published_projection(g, root, branch, base, head, head_tree):
    state = conditional_push._load_state(root, branch)
    pairs = ((state.get("publishedOid"), state.get("sourceHead")),
             (state.get("pendingCandidateOid"), state.get("pendingSourceHead")))
    return (base, head) in pairs and _required_stdout(
        g, root, ["rev-parse", "--verify", f"{base}^{{tree}}"], reason="remote-tree-unavailable"
    ) == head_tree


def _projection_candidate(root: Path, branch: str, base: str, head: str, head_tree: str,
                          remote: str) -> tuple[str, dict]:
    state = conditional_push._load_state(root, branch)
    prev_pub = str(state.get("publishedOid", ""))
    absorbed = bool(prev_pub) and conditional_push._remote_ff_absorbed(root, prev_pub, base, head)
    if not absorbed:
        raise _conflict("remote-diverged-not-absorbed", remote, branch, remoteDetail="remote-diverged")
    receipt: dict = {}
    try:
        candidate = conditional_push._create_or_reuse_projection(root, branch, base, head, head_tree, state, receipt)
    except Exception as exc:
        raise SyncFailure("error", "projection-failed", error=_sanitize(str(exc) or type(exc).__name__)) from exc
    if not OID.fullmatch(candidate):
        raise SyncFailure("error", "projection-failed")
    return candidate, receipt


def sync_and_push(g, root, branch, remote='origin', head=None, max_retries=3,
                  verify_api=True, allow_projection=True, sleep_fn=time.sleep, *, expected_remote=None):
    """Synchronize a branch to a remote and push it fast-forward only.

    Returns a JSON-serializable result dictionary.  A real divergence returns
    status="conflict" with non-destructive integration steps; auth/rate-limit
    failures and conflicts are never retried.  Transient push transport errors
    are retried with bounded exponential backoff.
    """
    repo = Path(root).resolve()
    result = {
        "ok": False,
        "status": "error",
        "branch": branch,
        "remote": remote,
        "pushAttempts": 0,
        "backoffSleeps": [],
    }
    local_head_before = None
    try:
        try:
            retry_limit = int(max_retries)
        except (TypeError, ValueError):
            raise SyncFailure("error", "invalid-retry-bound") from None
        if retry_limit < 0 or retry_limit > MAX_RETRY_LIMIT:
            raise SyncFailure("error", "invalid-retry-bound")
        result["retryLimit"] = retry_limit

        if not isinstance(branch, str) or not branch or branch.casefold() in PROTECTED_BRANCHES:
            raise SyncFailure("error", "protected-or-invalid-branch")
        if not isinstance(remote, str) or not REMOTE_NAME_RE.fullmatch(remote):
            raise SyncFailure("error", "invalid-remote-name")
        if _run_git(g, repo, ["check-ref-format", f"refs/heads/{branch}"]).returncode:
            raise SyncFailure("error", "invalid-branch-name")

        top = _required_stdout(g, repo, ["rev-parse", "--show-toplevel"], reason="repo-root-unavailable")
        if not _same_path(top, repo):
            raise SyncFailure("error", "not-repo-root")
        local_head_before = _required_stdout(g, repo, ["rev-parse", "--verify", "HEAD"], reason="local-head-unavailable")

        head_expr = head or "HEAD"
        source_head = _required_stdout(
            g, repo, ["rev-parse", "--verify", f"{head_expr}^{{commit}}"], reason="source-head-unavailable"
        )
        if not OID.fullmatch(source_head):
            raise SyncFailure("error", "source-head-unavailable")
        head_tree = _required_stdout(
            g, repo, ["rev-parse", "--verify", f"{source_head}^{{tree}}"], reason="source-tree-unavailable"
        )
        result.update(head=source_head, localHead=local_head_before)

        _validate_remote_urls(g, repo, remote)
        base = _ls_remote_sha(g, repo, remote, branch)
        result["remoteBefore"] = base
        if expected_remote is not None and base != expected_remote:
            raise _conflict("remote-source-changed", remote, branch)

        if base == source_head:
            return _record_noop(g, repo, remote, branch, base, verify_api, result)

        if base:
            _ensure_remote_commit(g, repo, remote, branch, base)
            if allow_projection and _same_published_projection(g, repo, branch, base, source_head, head_tree):
                return _record_noop(g, repo, remote, branch, base, verify_api, result)
            direct_ff = _is_ancestor(g, repo, base, source_head)
        else:
            direct_ff = True

        candidate_oid = source_head
        if direct_ff:
            result["pushMode"] = "direct-fast-forward"
        else:
            if not allow_projection:
                raise _conflict("remote-diverged", remote, branch, remoteDetail="remote-diverged")
            candidate_oid, projection = _projection_candidate(repo, branch, base, source_head, head_tree, remote)
            result["pushMode"] = "clean-projection"
            result["projection"] = projection
            result["projectedFromHead"] = source_head
        result["candidateOid"] = candidate_oid

        args = ["push", "--no-follow-tags", "--recurse-submodules=no",
                remote, f"{candidate_oid}:refs/heads/{branch}"]
        hooks_path = _run_git(g, repo, ["config", "--get", "core.hooksPath"])
        if hooks_path.returncode == 0 and _same_path(repo / hooks_path.stdout.strip(), repo / ".githooks"):
            try:
                hook_text = (repo / hooks_path.stdout.strip() / "pre-push").read_text(
                    encoding="utf-8", errors="replace"
                )
            except OSError:
                hook_text = ""
            if "git_publish_review" in hook_text or "expectedRemoteOid" in hook_text:
                args[:0] = ["-c", f"publish.expectedRemoteOid={base or '0' * 40}"]
        current_remote = _ls_remote_sha(g, repo, remote, branch)
        if current_remote != base:
            raise _conflict(
                "remote-changed-before-push", remote, branch,
                remoteBefore=base, remoteCurrent=current_remote,
            )

        attempt_limit = retry_limit + 1
        push_error = ""
        while result["pushAttempts"] < attempt_limit:
            if result["pushAttempts"] > 0:
                retry_remote = _ls_remote_sha(g, repo, remote, branch)
                if retry_remote == candidate_oid:
                    result["pushAccepted"] = True
                    break
                if retry_remote != base:
                    raise _conflict(
                        "remote-changed-during-retry", remote, branch,
                        remoteBefore=base, remoteCurrent=retry_remote,
                    )
            result["pushAttempts"] += 1
            proc = _run_git(g, repo, args, timeout=PUSH_TIMEOUT_S)
            if proc.returncode == 0:
                result["pushAccepted"] = True
                break
            push_error = _transport_output(proc)
            status, reason = _classify_failure(push_error)
            if status == "transient" and result["pushAttempts"] < attempt_limit:
                delay = min(2 ** (result["pushAttempts"] - 1), MAX_BACKOFF_S)
                result["backoffSleeps"].append(delay)
                sleep_fn(delay)
                continue
            if status == "transient":
                status, reason = "push-failed", "remote-transient-exhausted"
            if status == "conflict":
                raise _conflict(reason, remote, branch, error=_sanitize(push_error))
            raise SyncFailure(status, reason, error=_sanitize(push_error))
        else:
            raise SyncFailure("push-failed", "push-failed", error=_sanitize(push_error))

        try:
            remote_after = _ls_remote_sha(g, repo, remote, branch)
        except SyncFailure as exc:
            raise SyncFailure("verify-incomplete", "remote-postimage-unavailable",
                              verification={"ok": False, "status": exc.status, "reason": exc.reason},
                              **exc.fields) from exc
        result["remoteAfter"] = remote_after
        if remote_after != candidate_oid:
            raise SyncFailure(
                "verify-incomplete", "remote-postimage-mismatch",
            )
        result["publishedOid"] = remote_after

        if result["pushMode"] in {"clean-projection", "direct-fast-forward"} and allow_projection:
            try:
                conditional_push._save_state(repo, branch, {
                    "publishedOid": candidate_oid, "sourceHead": source_head,
                    "treeOid": head_tree, "branch": branch,
                    "publishedAtUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                })
            except (OSError, conditional_push.CycleError, ValueError) as exc:
                raise SyncFailure("verify-incomplete", "projection-state-write-failed") from exc

        result.update(ok=True, status="pushed")
        if verify_api:
            verification = _verify_candidate(g, repo, remote, branch, candidate_oid)
            result["verification"] = verification
            if not verification.get("ok"):
                result.update(ok=False, status="verify-incomplete", reason="remote-verify-incomplete")
                observed = verification.get("remoteBranchSha")
                if isinstance(observed, str) and OID.fullmatch(observed):
                    result["remoteAfter"] = observed
        return result
    except SyncFailure as exc:
        result.update(exc.fields)
        result.update(ok=False, status=exc.status, reason=exc.reason)
        return result
    except Exception as exc:  # defensive boundary: report, never mutate recovery refs
        result.update(
            ok=False,
            status="error",
            reason="sync-internal-error",
            errorType=type(exc).__name__,
            error=_sanitize(str(exc)),
        )
        return result
    finally:
        if local_head_before:
            after_proc = _run_git(g, repo, ["rev-parse", "--verify", "HEAD"])
            local_head_after = after_proc.stdout.strip() if after_proc.returncode == 0 else ""
            result["localHeadBefore"] = local_head_before
            result["localHeadAfter"] = local_head_after
            result["localHeadPreserved"] = bool(local_head_after) and local_head_after == local_head_before
            if not result["localHeadPreserved"]:
                result.update(ok=False, status="error", reason="local-head-drifted")
