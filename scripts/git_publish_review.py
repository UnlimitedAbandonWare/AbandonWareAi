#!/usr/bin/env python3
"""Read-only publish-review: candidate tree + outgoing history + push target.

Verifies the *actual* bytes a future approved push would send -- the candidate
tree AND the new versions of files in each outgoing commit -- plus the effective
push URL (host/owner/repo after url.*.insteadOf rewrites), the ref/OID pairs
from pre-push stdin when in hook mode, and ancestry (fast-forward) against
the recorded remote OID. Never fetches, never pushes, never prints secret
values: findings carry a path hash and rule id only.

Verdicts: CLEAN (all checks pass), BLOCKED (a hard check failed),
UNKNOWN (a required check could not complete -- never treated as pass).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from git_staged_guard import MAX_BYTES, PATTERNS, _small_report_image, path_rule  # noqa: E402
from git_guard_fast import load_allow, is_allowed  # noqa: E402

SCHEMA = "awx.publish-review.v1"
GIT_TIMEOUT = 20
HISTORY_COMMIT_LIMIT = 500
ZERO_OID = "0" * 40
SAFE_ENV = {
    "GIT_OPTIONAL_LOCKS": "0",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_NO_LAZY_FETCH": "1",
}


def sanitize_stderr(data: bytes) -> str:
    text = re.sub(r"(://|//)[^/@\s]+@", r"\1***@",
                  data.decode("utf-8", errors="replace"))
    return " | ".join(ln for ln in text.splitlines() if ln.strip())[:200]


class ReviewError(Exception):
    pass


def _git_exe() -> str:
    return os.environ.get("AWX_GIT_EXE") or "git"


def git(root: Path, *args: str, timeout: int = GIT_TIMEOUT) -> bytes:
    env = dict(os.environ)
    env.update(SAFE_ENV)
    try:
        proc = subprocess.run([_git_exe(), "--no-optional-locks", *args],
                              cwd=root, capture_output=True,
                              timeout=timeout, env=env, check=False)
    except subprocess.TimeoutExpired:
        raise ReviewError("git-timeout") from None
    except OSError:
        raise ReviewError("git-unavailable") from None
    if proc.returncode:
        raise ReviewError(
            f"git-exit-{proc.returncode}:{sanitize_stderr(proc.stderr)}")
    return proc.stdout


def git_optional(root: Path, *args: str) -> bytes:
    """For commands where exit 1 is a normal answer (config --get-regexp)."""
    env = dict(os.environ)
    env.update(SAFE_ENV)
    try:
        proc = subprocess.run([_git_exe(), "--no-optional-locks", *args],
                              cwd=root, capture_output=True,
                              timeout=GIT_TIMEOUT, env=env, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return b""
    return proc.stdout if proc.returncode in (0, 1) else b""


def mask_url(url: str) -> str:
    return re.sub(r"(://|//)[^/@\s]+@", r"\1***@", url.strip())


class CatFileBatch:
    """One persistent `git cat-file --batch` reader shared by every blob in a
    scan (same pattern as git_secret_guard.ps1 Start-GitReader +
    Read-CommittedTextOrNull): write the oid, read '<oid> blob <size>' header,
    then <size> content bytes, then a trailing LF."""

    def __init__(self, root: Path):
        env = dict(os.environ)
        env.update(SAFE_ENV)
        try:
            self.proc = subprocess.Popen(
                [_git_exe(), "--no-optional-locks", "cat-file", "--batch"],
                cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, env=env)
        except OSError:
            raise ReviewError("git-unavailable") from None

    def read(self, oid: str, max_keep: int | None = None) -> tuple[int, bytes | None]:
        """Return (size, blob); blob is None when size > max_keep, in which
        case the oversized content is drained in chunks, not retained."""
        self.proc.stdin.write(oid.encode("ascii") + b"\n")
        self.proc.stdin.flush()
        parts = self.proc.stdout.readline().split()
        if len(parts) == 2 and parts[1] == b"missing":
            raise ReviewError("git-missing-object")
        if (len(parts) != 3 or parts[0] != oid.encode("ascii")
                or parts[1] != b"blob"):
            raise ReviewError("bad-batch-header")
        size = int(parts[2])
        if max_keep is not None and size > max_keep:
            remaining = size
            while remaining:
                chunk = self.proc.stdout.read(min(remaining, 65536))
                if not chunk:
                    raise ReviewError("incomplete-blob-read")
                remaining -= len(chunk)
            blob = None
        else:
            blob = self.proc.stdout.read(size)
            if len(blob) != size:
                raise ReviewError("incomplete-blob-read")
        if self.proc.stdout.read(1) != b"\n":
            raise ReviewError("incomplete-blob-read")
        return size, blob

    def close(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
            self.proc.wait(timeout=GIT_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.kill()
        finally:
            if self.proc.stdout:
                self.proc.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def parse_target(url: str) -> dict:
    """Effective host/owner/repo from a push URL; credentials flagged."""
    url = url.strip()
    parsed = urlsplit(url if "://" in url else f"ssh://{url.replace(':', '/', 1)}")
    parts = [p for p in parsed.path.split("/") if p]
    repo = parts[-1][:-4] if parts and parts[-1].endswith(".git") else (parts[-1] if parts else "")
    owner = parts[-2] if len(parts) >= 2 else ""
    return {"urlMasked": mask_url(url),
            "scheme": parsed.scheme or "file",
            "host": (parsed.hostname or "").lower(),
            "owner": owner, "repo": repo,
            "hasCredentials": bool(parsed.username or parsed.password)}


def is_private_chat_path(path: str) -> bool:
    return (path.lower() + "/").startswith(("uploads/chat/", "src/uploads/chat/"))


def scan_blob(reader: CatFileBatch, oid: str, path: str, findings: list,
              scanned: set, allowed=None, allow_entries=None) -> int:
    identity = (path, oid)  # Allowances and path restrictions are path-specific.
    if identity in scanned or oid == ZERO_OID:
        return 0
    scanned.add(identity)
    def record(rule):
        finding = {"pathHash": hashlib.sha256(path.encode()).hexdigest(), "rule": rule}
        metadata = {"path": path, "rule": rule, "oid": oid}
        if allowed is not None and is_allowed(metadata, allow_entries or []):
            allowed.append(finding)
        else:
            findings.append(finding)
    rule = path_rule(path)
    if rule is None and is_private_chat_path(path):
        rule = "private-chat-upload-path"
    if rule:
        # Existing private/path gates retain precedence and never read values.
        findings.append({"pathHash": hashlib.sha256(path.encode()).hexdigest(), "rule": rule})
        return 0
    size, blob = reader.read(oid, max_keep=MAX_BYTES)
    if size > MAX_BYTES:
        findings.append({"pathHash": hashlib.sha256(path.encode()).hexdigest(),
                         "rule": "blob-size-limit"})
        return 0
    rules = [name for name, pattern in PATTERNS if re.search(pattern, blob)]
    if b"\0" in blob and not _small_report_image(path, size):
        rules.append("binary-scan-unavailable")
    if rules:
        record(",".join(rules))
    return 1


def load_allowlist(root: Path, allowlist_file: str | None,
                   allowlist_sha256: str | None) -> tuple[list, dict]:
    """One allowlist snapshot for the whole review.

    Default: configs/git-guard-allow.json under root (same contract as
    load_allow). A manual override requires BOTH --allowlist-file and
    --allowlist-sha256: the raw file bytes are SHA256-verified against the
    supplied hex (case-insensitive) and only those verified bytes are
    parsed -- never a re-read. Incomplete, unreadable, mismatched, or
    malformed explicit input raises ReviewError with a fixed redacted
    reason; the path, digest values, and file content are never echoed.
    """
    if (allowlist_file is None) != (allowlist_sha256 is None):
        raise ReviewError("allowlist-explicit-incomplete")
    if allowlist_file is None:
        return load_allow(root), {"source": "repo-config"}
    expected_digest = allowlist_sha256.strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected_digest):
        raise ReviewError("allowlist-sha256-invalid")
    try:
        raw = Path(allowlist_file).read_bytes()
    except OSError:
        raise ReviewError("allowlist-file-unreadable") from None
    digest = hashlib.sha256(raw).hexdigest()
    if digest != expected_digest:
        raise ReviewError("allowlist-sha256-mismatch") from None
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ReviewError("allowlist-malformed") from None
    entries = doc.get("entries") if isinstance(doc, dict) else None
    if not isinstance(entries, list) or not all(
            isinstance(entry, dict) for entry in entries):
        raise ReviewError("allowlist-malformed") from None
    return entries, {"source": "explicit-file", "sha256": digest}


def scan_tree(root: Path, candidate: str,
              allow_entries: list | None = None) -> dict:
    raw = git(root, "ls-tree", "-r", "-z", "--full-tree", candidate)
    findings: list = []
    allowed: list = []
    if allow_entries is None:
        allow_entries = load_allow(root)
    scanned: set = set()
    files = blobs = 0
    with CatFileBatch(root) as reader:
        for row in raw.split(b"\0"):
            if not row:
                continue
            header, _, path_b = row.partition(b"\t")
            fields = header.decode("ascii").split()
            if len(fields) != 3:
                continue
            path = path_b.decode("utf-8", errors="surrogateescape")
            if fields[1] != "blob" and not is_private_chat_path(path):
                continue
            files += 1
            blobs += scan_blob(reader, fields[2], path, findings, scanned,
                               allowed, allow_entries)
    return {"scope": "candidate-tree", "commit": candidate,
            "fileCount": files, "scannedBlobCount": blobs,
            "findings": findings, "allowed": allowed, "ok": not findings}


def scan_history(root: Path, base: str | None, candidate: str,
                 allow_entries: list | None = None,
                 extra_not: list[str] | None = None) -> dict:
    """Scan each outgoing commit's added and changed file versions."""
    if extra_not:
        not_refs = ([base] if base else []) + list(extra_not)
        rev_args = [f"--max-count={HISTORY_COMMIT_LIMIT + 1}", candidate, "--not", *not_refs]
    else:
        rev_args = [f"--max-count={HISTORY_COMMIT_LIMIT + 1}",
                    f"{base}..{candidate}" if base else candidate]
    commits = git(root, "rev-list", *rev_args).decode().splitlines()
    truncated = len(commits) > HISTORY_COMMIT_LIMIT
    commits = commits[:HISTORY_COMMIT_LIMIT]
    findings: list = []
    allowed: list = []
    if allow_entries is None:
        allow_entries = load_allow(root)
    scanned: set = set()
    blobs = 0
    with CatFileBatch(root) as reader:
        for oid in commits:
            # An unchanged version is either covered by the first parent's
            # history or already reachable from base. Side commits are scanned too.
            raw = git(root, "diff-tree", "-r", "--root", "--no-commit-id",
                      "--diff-merges=first-parent", "--no-renames",
                      "--ignore-submodules=none", "--diff-filter=AMT", "-z", oid)
            # -z layout: ':om nm ooid noid S\0path\0[:next...]' -- record pairs.
            records = raw.split(b"\0")
            idx = 0
            while idx < len(records):
                rec = records[idx]
                idx += 1
                if not rec.startswith(b":"):
                    continue
                fields = rec.decode("ascii", "replace").split()
                if len(fields) < 5:
                    continue
                new_oid = fields[3]
                if idx < len(records):
                    path = records[idx].decode("utf-8", "surrogateescape")
                    idx += 1
                else:
                    path = ""
                if fields[1] == "160000" and not is_private_chat_path(path):
                    raise ReviewError("history-submodule-unverified")
                blobs += scan_blob(reader, new_oid, path, findings, scanned,
                                   allowed, allow_entries)
    return {"scope": "outgoing-history", "base": base, "candidate": candidate,
            "commitCount": len(commits), "truncated": truncated,
            "scannedBlobCount": blobs, "findings": findings, "allowed": allowed,
            "ok": not findings and not truncated}


def review_remote(root: Path, name: str, allow_target: str) -> dict:
    fetch_url = git(root, "remote", "get-url", name).decode().strip()
    push_urls = [u.strip() for u in
                 git(root, "remote", "get-url", "--push", "--all", name)
                 .decode().splitlines() if u.strip()]
    rewrites = [ln for ln in
                git_optional(root, "config", "--get-regexp",
                             r"^url\..*\.(insteadof|pushinsteadof)")
                .decode().splitlines()]
    targets = [parse_target(u) for u in push_urls or [fetch_url]]
    reasons = []
    if len(push_urls) > 1:
        reasons.append("multiple-pushurls")
    for t in targets:
        if t["hasCredentials"]:
            reasons.append("url-has-credentials")
        actual = f"{t['host']}/{t['owner']}/{t['repo']}".lower()
        if not allow_target:
            reasons.append(f"target-unverified:{actual}")
        elif actual != allow_target.lower():
            reasons.append(f"push-target-mismatch:{actual}")
    if rewrites:
        reasons.append("url-rewrite-present")
    return {"remote": name, "targets": targets,
            "urlRewrites": [mask_url(r) for r in rewrites],
            "reasons": reasons, "ok": not reasons}


def review_refs(root: Path, lines: list[str], allow_ref: str) -> dict:
    rows = []
    reasons = []
    if len(lines) > 1:
        reasons.append("multi-ref-push")
    for line in lines:
        fields = line.split()
        if len(fields) != 4:
            reasons.append("hook-stdin-unparseable")
            continue
        local_ref, local_oid, remote_ref, remote_oid = fields
        row = {"localRef": local_ref, "localOid": local_oid,
               "remoteRef": remote_ref, "remoteOid": remote_oid}
        if local_oid == ZERO_OID:
            row["verdict"] = "push-delete-blocked"
            reasons.append("push-delete")
        elif allow_ref and remote_ref != allow_ref:
            row["verdict"] = "unexpected-ref"
            reasons.append(f"unexpected-ref:{remote_ref}")
        elif remote_oid != ZERO_OID:
            try:
                git(root, "cat-file", "-e", remote_oid)
                res = subprocess.run(
                    [_git_exe(), "--no-optional-locks", "merge-base", "--is-ancestor",
                     remote_oid, local_oid], cwd=root, capture_output=True,
                    timeout=GIT_TIMEOUT, env={**os.environ, **SAFE_ENV})
                if res.returncode == 0:
                    row["verdict"] = "fast-forward"
                elif res.returncode == 1:
                    row["verdict"] = "non-fast-forward"
                    reasons.append("non-fast-forward")
                else:
                    row["verdict"] = "ancestry-unknown"
                    reasons.append("ancestry-check-failed")
            except ReviewError:
                row["verdict"] = "remote-oid-unknown-locally"
                reasons.append("remote-oid-unknown")
        else:
            row["verdict"] = "new-remote-ref"
        rows.append(row)
    return {"refs": rows, "reasons": sorted(set(reasons)),
            "ok": not reasons}


def review_context_parent(root: Path, args, fields: list[str], candidate: str) -> bool:
    from git_shared_context import ContextError, REPO, SHA, VALIDATION_BRANCH, WORK_BRANCH, metadata_tree

    expected = args.expect_context_parent
    allowed_refs = {f"refs/heads/ai-context/{branch}" for branch in (WORK_BRANCH, VALIDATION_BRANCH)}
    if (not args.hook_stdin or len(fields) != 4 or not SHA.fullmatch(expected)
            or args.allow_ref not in allowed_refs or args.allow_target != REPO.removeprefix("https://")
            or fields[2] != args.allow_ref or args.remote != "origin"):
        raise ReviewError("context-push-outside-approved-target")
    if os.environ.get("AWX_PUBLISH_APPROVED") != "1":
        raise ReviewError("approval-env-absent")
    if fields[3] != expected:
        raise ReviewError("context-parent-changed")
    parents = git(root, "rev-list", "--parents", "-n", "1", candidate).decode().split()[1:]
    seed = expected == ZERO_OID
    if args.base != (None if seed else expected) or parents != ([] if seed else [expected]):
        raise ReviewError("context-parent-mismatch")
    if seed:
        try:
            metadata_tree(root, candidate)
        except ContextError:
            raise ReviewError("context-new-ref-outside-generated-scope") from None
        source_sha = os.environ.get("AWX_CONTEXT_SEED_SHA", "")
        validator = git(root, "rev-parse", "--verify", "HEAD").decode().strip()
        checkpoint = json.loads(git(root, "show", f"{candidate}:CHECKPOINT.json"))
        if (os.environ.get("GITHUB_ACTIONS") != "true" or not SHA.fullmatch(source_sha)
                or source_sha != validator or not isinstance(checkpoint, dict)
                or checkpoint.get("branch") != args.allow_ref.removeprefix("refs/heads/ai-context/")
                or checkpoint.get("sourceSha") != source_sha
                or checkpoint.get("validatorSha") != validator
                or checkpoint.get("state") != "published"):
            raise ReviewError("context-seed-approval-mismatch")
    return seed


def verify_known_remote_parent(root: Path, args, candidate: str,
                               allow_entries: list) -> str:
    oid = (args.known_remote_parent or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{40}", oid) or oid == ZERO_OID:
        raise ReviewError("known-remote-parent-invalid")
    allowed_ref = args.allow_ref or ""
    if not (allowed_ref == "refs/heads/main"
            or allowed_ref.startswith("refs/heads/release/main-sync-")):
        raise ReviewError("known-remote-parent-disallowed-ref")
    if not args.remote:
        raise ReviewError("known-remote-parent-missing-remote")
    parents = git(root, "rev-list", "--parents", "-n", "1", candidate).decode().split()[1:]
    if len(parents) != 2 or parents[1] != oid:
        raise ReviewError("known-remote-parent-not-merge-parent")
    if args.base and parents[0] != args.base:
        anc = subprocess.run(
            [_git_exe(), "--no-optional-locks", "merge-base", "--is-ancestor",
             args.base, parents[0]],
            cwd=root, capture_output=True, timeout=GIT_TIMEOUT,
            env={**os.environ, **SAFE_ENV},
        )
        if anc.returncode != 0:
            raise ReviewError("known-remote-parent-base-mismatch")
    remote_heads = git(root, "ls-remote", "--heads", args.remote, timeout=30).decode().splitlines()
    advertised = False
    for line in remote_heads:
        cols = line.split()
        if (len(cols) == 2 and cols[0].lower() == oid
                and cols[1].startswith("refs/heads/")
                and cols[1] not in ("refs/heads/main", "refs/heads/master")):
            advertised = True
            break
    if not advertised:
        raise ReviewError("known-remote-parent-not-on-remote")
    parent_tree_scan = scan_tree(root, oid, allow_entries)
    if not parent_tree_scan.get("ok"):
        raise ReviewError("known-remote-parent-tree-finding")
    return oid


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--candidate", default="HEAD")
    parser.add_argument("--base", default=None,
                        help="remote tip OID the outgoing history starts from")
    parser.add_argument("--remote", default=None)
    parser.add_argument("--allow-target", default="",
                        help="expected host/owner/repo, e.g. github.com/org/repo")
    parser.add_argument("--allow-ref", default="",
                        help="only remote ref permitted, e.g. refs/heads/main")
    parser.add_argument("--hook-stdin", action="store_true",
                        help="read pre-push stdin ref lines and evaluate them")
    parser.add_argument("--approval-env", default="AWX_PUBLISH_APPROVED")
    parser.add_argument("--expect-context-parent",
                        help="require the expected remote OID for a shared context push")
    parser.add_argument("--known-remote-parent", default=None,
                        help="verified second-parent OID already published on remote for main merge")
    parser.add_argument("--expected-remote-oid", default=None,
                        help="exact remote OID required on pre-push ref advertisement (CAS)")
    parser.add_argument("--allowlist-file", default=None,
                        help="manual-only explicit allowlist JSON; requires "
                             "--allowlist-sha256 and is rejected with "
                             "--hook-stdin")
    parser.add_argument("--allowlist-sha256", default=None,
                        help="expected SHA256 hex of the --allowlist-file "
                             "bytes (case-insensitive)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    root = Path(args.root).resolve()

    result: dict = {"schemaVersion": SCHEMA, "observedAtUtc":
                    time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "root": str(root), "candidate": args.candidate,
                    "reasons": []}
    incomplete = False
    try:
        if args.hook_stdin and (args.allowlist_file is not None
                                or args.allowlist_sha256 is not None):
            raise ReviewError("allowlist-override-in-hook-mode")
        allow_entries, allow_source = load_allowlist(
            root, args.allowlist_file, args.allowlist_sha256)
        result["allowlist"] = allow_source
        stdin_lines: list[str] = []
        fields: list[str] = []
        if args.hook_stdin:
            stdin_lines = [ln for ln in sys.stdin.read().splitlines() if ln.strip()]
            fields = stdin_lines[0].split() if len(stdin_lines) == 1 else []
            if len(fields) == 4 and fields[1] != ZERO_OID:
                args.candidate = fields[1]
                result["candidateSource"] = "hook-stdin"
            if len(fields) == 4 and not args.base and fields[3] != ZERO_OID:
                args.base = fields[3]
                result["baseSource"] = "hook-stdin-remote-oid"
        candidate_oid = git(root, "rev-parse", "--verify",
                            f"{args.candidate}^{{commit}}").decode().strip()
        result["candidateOid"] = candidate_oid
        seed = args.expect_context_parent is not None and review_context_parent(
            root, args, fields, candidate_oid)
        if args.known_remote_parent is None and args.hook_stdin:
            cfg_parent = git_optional(root, "config", "--get", "publish.knownRemoteParent").decode().strip()
            if cfg_parent:
                args.known_remote_parent = cfg_parent
        if args.expected_remote_oid is None and args.hook_stdin:
            cfg_exp = git_optional(root, "config", "--get", "publish.expectedRemoteOid").decode().strip()
            if cfg_exp:
                args.expected_remote_oid = cfg_exp
        if args.expected_remote_oid is not None:
            exp_oid = args.expected_remote_oid.strip().lower()
            if not re.fullmatch(r"[0-9a-f]{40}", exp_oid):
                raise ReviewError("push-expected-remote-oid-invalid")
            if args.hook_stdin and (len(fields) != 4 or fields[3].lower() != exp_oid):
                result["reasons"].append("push-expected-remote-oid-mismatch")
        extra_not: list[str] = []
        if args.known_remote_parent is not None:
            verified_parent = verify_known_remote_parent(
                root, args, candidate_oid, allow_entries)
            extra_not.append(verified_parent)
            result["knownRemoteParent"] = verified_parent
        result["treeScan"] = scan_tree(root, candidate_oid, allow_entries)
        if not result["treeScan"]["ok"]:
            result["reasons"].append("tree-secret-or-path-finding")
        if seed:
            result["historyScan"] = scan_history(root, None, candidate_oid, allow_entries)
            if not result["historyScan"]["ok"]:
                result["reasons"].append("history-secret-or-truncated")
        elif args.base:
            if subprocess.run([_git_exe(), "--no-optional-locks", "cat-file", "-e",
                               args.base], cwd=root, capture_output=True).returncode:
                result["historyScan"] = {"status": "not-run",
                                         "reason": "base-oid-not-in-object-store"}
                result["reasons"].append("history-not-verifiable")
                incomplete = True
            else:
                result["historyScan"] = scan_history(root, args.base,
                                                     candidate_oid,
                                                     allow_entries,
                                                     extra_not=extra_not or None)
                if not result["historyScan"]["ok"]:
                    result["reasons"].append("history-secret-or-truncated")
        else:
            result["historyScan"] = {"status": "skipped", "reason": "no-base"}
            incomplete = True
        if args.remote:
            result["remoteCheck"] = review_remote(root, args.remote,
                                                 args.allow_target)
            result["reasons"] += result["remoteCheck"]["reasons"]
        if args.hook_stdin:
            result["refCheck"] = review_refs(root, stdin_lines, args.allow_ref)
            result["reasons"] += result["refCheck"]["reasons"]
            result["approvalEnvPresent"] = bool(os.environ.get(args.approval_env))
            if not result["approvalEnvPresent"]:
                result["reasons"].append("approval-env-absent")
    except ReviewError as failure:
        result["reasons"].append(str(failure))
        incomplete = True
    except (OSError, ValueError):
        result["reasons"].append("review-input-error")
        incomplete = True

    result["reasons"] = sorted(set(result["reasons"]))
    if result["reasons"]:
        result["verdict"] = "UNKNOWN" if incomplete and not any(
            r.startswith(("tree-secret", "history-secret", "push-",
                          "multi-ref", "unexpected-ref", "non-fast",
                          "url-", "approval-env"))
            for r in result["reasons"]) else "BLOCKED"
    else:
        result["verdict"] = "UNKNOWN" if incomplete else "CLEAN"
    if args.json:
        print(json.dumps(result, ensure_ascii=True, indent=1, sort_keys=True))
    else:
        print(f"[publish-review] verdict={result['verdict']} "
              f"candidate={result.get('candidateOid', args.candidate)[:12]}")
        for reason in result["reasons"]:
            print(f"[publish-review][reason] {reason}")
        for scope in ("treeScan", "historyScan"):
            scan = result.get(scope, {})
            for finding in scan.get("findings", []):
                print(f"[publish-review][finding] scope={scope} "
                      f"pathHash={finding['pathHash'][:16]} rule={finding['rule']}")
    return {"CLEAN": 0, "BLOCKED": 1}.get(result["verdict"], 3)


if __name__ == "__main__":
    sys.exit(main())
