"""Prepare and review a local publication candidate from approved Git blobs."""

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from git_auto_commit_policy import valid_path, write_json
import git_publish_review as review
from git_staged_guard import path_rule

TARGET = "github.com/unlimitedabandonware/abandonwareai"
OID = re.compile(r"[0-9a-f]{40}")
SLUG = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,78}[a-z0-9])?")
ZERO_OID = "0" * 40
TREE_PATH_BATCH_SIZE = 75
TREE_PATH_ARG_UNITS = 24_000  # Leave room for Git and the fixed arguments on Windows.
BLOB_BATCH_SIZE = 16  # Bound each captured response to 16 * review.MAX_BYTES plus headers.
REDIRECTS = {"GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE",
             "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE",
             "GIT_PREFIX", "GIT_CONFIG", "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS"}
EXCLUDED = {".git", ".githooks", ".github", ".secrets", "uploads"}


class CandidateError(Exception):
    pass


def git_env(index=None):
    env = {key: value for key, value in os.environ.items() if key.upper() not in REDIRECTS}
    env.update(review.SAFE_ENV, GIT_NO_REPLACE_OBJECTS="1")
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    return env


def run_git(root, *args, index=None, payload=None, timeout=60, env_extra=None, literal=True):
    options = ["--no-optional-locks"]
    if literal:
        options.append("--literal-pathspecs")
    return subprocess.run(
        [os.environ.get("AWX_GIT_EXE") or "git", *options, *args], cwd=root,
        input=payload, capture_output=True, timeout=timeout,
        env={**git_env(index), **(env_extra or {})}, check=False,
    )


def git(root, *args, **kwargs):
    result = run_git(root, *args, **kwargs)
    if result.returncode:
        raise CandidateError("git-command-failed-" + args[0])
    return result.stdout


def commit_oid(root, ref):
    oid = git(root, "rev-parse", "--verify", "--end-of-options",
              f"{ref}^{{commit}}").decode("ascii").strip()
    if not OID.fullmatch(oid):
        raise CandidateError("unsupported-object-format")
    return oid


def tree_path_batches(paths):
    batch = []
    batch_units = 0
    for path in paths:
        quoted = subprocess.list2cmdline([path])
        arg_units = len(quoted.encode("utf-16-le", errors="surrogatepass")) // 2 + 1
        if batch and (len(batch) >= TREE_PATH_BATCH_SIZE
                      or batch_units + arg_units > TREE_PATH_ARG_UNITS):
            yield batch
            batch = []
            batch_units = 0
        batch.append(path)
        batch_units += arg_units
    # A pathless ls-tree lists the entire tree.
    yield batch


def tree_entries(root, commit, paths):
    entries = {}
    for batch in tree_path_batches(paths):
        raw = git(root, "ls-tree", "-r", "-z", "--full-tree", commit, "--", *batch)
        for row in raw.rstrip(b"\0").split(b"\0") if raw else ():
            header, path = row.split(b"\t", 1)
            mode, kind, oid = header.decode("ascii").split()
            entries[path.decode("utf-8")] = (mode, kind, oid)
    return entries


class SelectedBlobReader:
    def __init__(self, root):
        self.root = root
        self.blobs = {}

    def _query(self, mode, oids):
        payload = "".join(f"{oid}\n" for oid in oids).encode("ascii")
        return git(self.root, "cat-file", mode, payload=payload)

    def _read_batch(self, oids, max_keep):
        oids = list(dict.fromkeys(oids))
        if not oids:
            return {}
        if any(not OID.fullmatch(oid) for oid in oids):
            raise CandidateError("invalid-blob-oid")

        headers = self._query("--batch-check", oids).split(b"\n")
        if len(headers) != len(oids) + 1 or headers[-1] != b"":
            raise CandidateError("invalid-blob-batch-header")
        blobs = {}
        keep = {}
        for oid, header in zip(oids, headers[:-1]):
            fields = header.split(b" ")
            if len(fields) != 3 or fields[:2] != [oid.encode("ascii"), b"blob"] or not fields[2].isdigit():
                raise CandidateError("invalid-blob-batch-header")
            size = int(fields[2])
            blobs[oid] = (size, None)
            if size <= max_keep:
                keep[oid] = size

        if keep:
            response = io.BytesIO(self._query("--batch", keep))
            for oid, size in keep.items():
                if response.readline() != f"{oid} blob {size}\n".encode("ascii"):
                    raise CandidateError("invalid-blob-batch-header")
                body = response.read(size)
                if len(body) != size or response.read(1) != b"\n":
                    raise CandidateError("invalid-blob-batch-content")
                blobs[oid] = (size, body)
            if response.read(1):
                raise CandidateError("invalid-blob-batch-content")
        return blobs

    def prefetch(self, oids, max_keep):
        self.blobs.clear()
        self.blobs = self._read_batch(oids, max_keep)

    def read(self, oid, max_keep):
        if oid in self.blobs:
            size, body = self.blobs[oid]
            if size > max_keep:
                return size, None
            if body is not None:
                return size, body
        return self._read_batch([oid], max_keep)[oid]


def approved_entries(root, source, approved):
    if not approved or len({path.casefold() for path in approved}) != len(approved):
        raise CandidateError("missing-or-duplicate-approval")
    for path, oid in approved.items():
        if (not valid_path(path) or not OID.fullmatch(oid) or path_rule(path)
                or EXCLUDED.intersection(path.lower().split("/"))
                or any(part.startswith(".env") or part == "auth.json"
                       for part in path.lower().split("/"))):
            raise CandidateError("unpublishable-path-or-oid")
    entries = tree_entries(root, source, sorted(approved))
    if set(entries) != set(approved):
        raise CandidateError("approved-paths-differ-from-source")
    for path, (mode, kind, oid) in entries.items():
        if kind != "blob" or mode not in {"100644", "100755"} or oid != approved[path]:
            raise CandidateError("approved-blob-mismatch")
    findings, scanned = [], set()
    reader = SelectedBlobReader(root)
    paths = list(entries)
    for start in range(0, len(paths), BLOB_BATCH_SIZE):
        batch = paths[start:start + BLOB_BATCH_SIZE]
        reader.prefetch((entries[path][2] for path in batch), review.MAX_BYTES)
        for path in batch:
            review.scan_blob(reader, entries[path][2], path, findings, scanned)
    if findings:
        raise CandidateError("approved-blob-failed-guard")
    return entries


def prepare_tree(root, base, entries):
    records = []
    for path, (mode, _, oid) in sorted(entries.items()):
        records.append(f"{mode} {oid}\t{path}\0".encode("utf-8"))
    with tempfile.TemporaryDirectory(prefix="awx-publish-index-") as folder:
        index = Path(folder) / "index"
        git(root, "read-tree", base, index=index)
        git(root, "update-index", "-z", "--index-info", index=index, payload=b"".join(records))
        return git(root, "write-tree", index=index).decode("ascii").strip()


def verify_delta(root, base, tree, entries):
    raw = git(root, "diff-tree", "-r", "--no-commit-id", "--no-renames", "--name-status",
              "-z", base, tree)
    fields = iter(raw.rstrip(b"\0").split(b"\0")) if raw else iter(())
    changed = {}
    for status, path in zip(fields, fields):
        changed[path.decode("utf-8")] = status
    if (not changed or not set(changed).issubset(entries)
            or any(status not in {b"A", b"M"} for status in changed.values())
            or tree_entries(root, tree, sorted(entries)) != entries):
        raise CandidateError("candidate-delta-outside-approval-or-empty")
    return sorted(changed)


def verify_review(root, base, oid, intended_ref, entries):
    guard = Path(__file__).with_name("git_publish_review.py").resolve()
    result = subprocess.run(
        [sys.executable, "-B", str(guard), "--root", str(root), "--candidate", oid,
         "--base", base, "--remote", "origin", "--allow-target", TARGET,
         "--allow-ref", intended_ref, "--json"],
        cwd=root, capture_output=True, env=git_env(), timeout=180, check=False,
    )
    try:
        report = json.loads(result.stdout)
        tree = report["treeScan"]["findings"]
        history = report["historyScan"]["findings"]
        if (report["candidateOid"] != oid or report["historyScan"]["base"] != base
                or report["historyScan"]["commitCount"] != 1 or report["historyScan"]["truncated"]):
            raise ValueError
    except (ValueError, TypeError, KeyError):
        raise CandidateError("publish-review-incomplete") from None
    selected_hashes = {hashlib.sha256(path.encode()).hexdigest() for path in entries}
    return {
        "exitCode": result.returncode, "verdict": report["verdict"],
        "treeFindingCount": len(tree), "historyFindingCount": len(history),
        "inheritedTreeFindingCount": sum(x["pathHash"] not in selected_hashes for x in tree),
        "remoteTargetVerified": report.get("remoteCheck", {}).get("ok") is True,
        "allowedFindingCount": len(report["treeScan"]["allowed"]) + len(report["historyScan"]["allowed"]),
        "newAllowedFindingCount": len(report["historyScan"]["allowed"]) + sum(
            row["pathHash"] in selected_hashes for row in report["treeScan"]["allowed"]),
    }


def existing_ref(root, ref):
    if run_git(root, "symbolic-ref", "--quiet", ref).returncode == 0:
        raise CandidateError("candidate-ref-is-symbolic")
    result = run_git(root, "show-ref", "--verify", "--hash", ref)
    if result.returncode == 128 and not result.stdout:
        return None
    if result.returncode:
        raise CandidateError("candidate-ref-state-unknown")
    return result.stdout.decode("ascii").strip()


def build_candidate(root, base, source, slug, approved, receipt, *, worktree_entries=None,
                    message=None):
    if not SLUG.fullmatch(slug):
        raise CandidateError("invalid-slug")
    if base != "origin/main" and not OID.fullmatch(base):
        raise CandidateError("base-must-be-origin-main-or-full-oid")
    base, source = commit_oid(root, base), commit_oid(root, source)
    ref = f"refs/publish-candidates/{slug}"
    receipt.update(baseSha=base, sourceSha=source, requestedLocalRef=ref)
    current = existing_ref(root, ref)
    entries = approved_entries(root, source, approved) if worktree_entries is None else worktree_entries
    receipt["approvedBlobs"] = {path: {"mode": mode, "oid": oid}
                                for path, (mode, _, oid) in sorted(entries.items())}
    tree = prepare_tree(root, base, entries)
    receipt["changedPaths"] = verify_delta(root, base, tree, entries)
    if current is None:
        oid = git(root, "commit-tree", tree, "-p", base, "-m",
                  message or f"Prepare local publication candidate {slug}").decode("ascii").strip()
    else:
        lineage = git(root, "rev-list", "--parents", "-n", "1", current).decode("ascii").split()
        if lineage != [current, base] or git(root, "rev-parse", current + "^{tree}").decode().strip() != tree:
            raise CandidateError("candidate-ref-already-exists")
        oid = current
    intended_ref = f"refs/heads/publish/approved/{base}/{oid}"
    receipt.update(candidateSha=oid, intendedGitHubRef=intended_ref)
    checked = verify_review(root, base, oid, intended_ref, entries)
    receipt["publishReview"] = checked
    if (checked["exitCode"] != 0 or checked["verdict"] != "CLEAN"
            or checked["treeFindingCount"] or checked["historyFindingCount"]
            or checked["newAllowedFindingCount"] or not checked["remoteTargetVerified"]):
        raise CandidateError("publish-review-did-not-pass")
    if not current:
        git(root, "update-ref", "--no-deref", ref, oid, ZERO_OID)
    if existing_ref(root, ref) != oid:
        raise CandidateError("candidate-ref-verification-failed")
    receipt["localRef"] = ref


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--source", required=True)
    parser.add_argument("--slug", required=True)
    parser.add_argument("--approve", action="append", default=[], metavar="PATH=OID")
    parser.add_argument("--approve-file", type=Path,
                        help="UTF-8 file with one PATH=OID approval per line")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not args.approve and args.approve_file is None:
        parser.error("at least one --approve or an --approve-file is required")
    receipt = {"schemaVersion": "awx.git-safe-publish-candidate.v1", "localRef": None,
               "remainingHumanApprovals": ["GitHub push to the approved candidate branch", "GitHub main merge"]}
    code = 0
    try:
        approved = {}
        items = args.approve
        if args.approve_file is not None:
            items += args.approve_file.read_text(encoding="utf-8").rstrip("\n").split("\n")
        for item in items:
            path, separator, oid = item.rpartition("=")
            if not separator or not path or path in approved:
                raise CandidateError("invalid-approval")
            approved[path] = oid
        build_candidate(args.root.resolve(), args.base, args.source, args.slug, approved, receipt)
        receipt["outcome"] = "CLEAN"
    except CandidateError as failure:
        receipt.update(outcome="BLOCKED", reason=str(failure))
        code = 1
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        receipt.update(outcome="UNKNOWN", reason="candidate-io-or-input-failure")
        code = 2
    try:
        write_json(args.output, receipt)
    except OSError:
        print("safe-publish-candidate: receipt unavailable", file=sys.stderr)
        return 2
    print(json.dumps({key: receipt[key] for key in ("outcome", "localRef")}))
    return code


if __name__ == "__main__":
    sys.exit(main())
