"""Read-only staged-blob gate used by git_secret_guard.ps1; never prints content."""
from __future__ import annotations
import argparse
import hashlib
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys

MAX_BYTES = 2 * 1024 * 1024
BATCH_BYTES = 8 * 1024 * 1024
REPORT_IMAGE_MAX = 1 * 1024 * 1024
REPORT_IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp")
PATTERNS = (
    ("aws-access-key", rb"\bAKIA[0-9A-Z]{16}\b"),
    ("github-token", rb"\b(?:github_pat_|ghp_)[A-Za-z0-9_]{20,}\b"),
    ("slack-token", rb"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    ("provider-key", rb"(?<![A-Za-z0-9_-])(?:sk-|gsk_|pcsk_|AIza)[A-Za-z0-9_-]{20,}"),
    ("supabase-key", rb"(?<![A-Za-z0-9_-])(?:sb_secret_|sb_publishable_|sbp_)[A-Za-z0-9_-]{10,}"),
    ("private-key", rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    ("sensitive-assignment", rb"(?i)(?:api[-_]?key|client[-_]?secret|owner[-_]?token|password|authorization)[ \t]*[:=][ \t]*['\x22]?(?!\$\{|dummy\b|test\b|changeme\b|sk-local\b)[A-Za-z0-9_./+=:-]{24,}"),
)


class GuardFailure(Exception):
    pass


def git(root, *args):
    return _run_git(root, *args)


def _run_git(root, *args, data=None):
    try:
        result = subprocess.run(["git", "--no-optional-locks", *args], cwd=root,
                                input=data, capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        raise GuardFailure("git-unavailable-or-timeout") from None
    if result.returncode:
        raise GuardFailure("git-command-failed")
    return result.stdout


def _batch_input(oids):
    return ("\n".join(oids) + "\n").encode("ascii")


def _read_blob_batch(root, sizes):
    stream = BytesIO(_run_git(root, "cat-file", "--batch", data=_batch_input(sizes)))
    for oid, size in sizes.items():
        header = f"{oid} blob {size}\n".encode("ascii")
        if stream.readline() != header:
            raise GuardFailure("incomplete-blob-read")
        blob = stream.read(size)
        if len(blob) != size or stream.read(1) != b"\n":
            raise GuardFailure("incomplete-blob-read")
        yield oid, size, blob
    if stream.read(1):
        raise GuardFailure("incomplete-blob-read")


def _staged_blobs(root, oids):
    if not oids:
        return
    headers = _run_git(root, "cat-file", "--batch-check", data=_batch_input(oids)).splitlines()
    if len(headers) != len(oids):
        raise GuardFailure("incomplete-blob-read")
    batch = {}
    batch_bytes = 0
    for oid, header in zip(oids, headers):
        fields = header.split(b" ")
        if len(fields) != 3 or fields[:2] != [oid.encode("ascii"), b"blob"] or not fields[2].isdigit():
            raise GuardFailure("git-command-failed")
        size = int(fields[2])
        if size > MAX_BYTES:
            yield oid, size, None
            continue
        record_bytes = size + len(header) + 2  # Header and payload each end in LF.
        if batch_bytes + record_bytes > BATCH_BYTES:
            yield from _read_blob_batch(root, batch)
            batch = {}
            batch_bytes = 0
        batch[oid] = size
        batch_bytes += record_bytes
    if batch:
        yield from _read_blob_batch(root, batch)


def path_rule(path):
    parts = PurePosixPath(path).parts
    lower = tuple(p.lower() for p in parts)
    leaf = lower[-1] if lower else ""
    if not parts or path.startswith("/") or "\\" in path or ":" in path or any(p in (".", "..", "") for p in parts):
        return "invalid-index-path"
    readme_doc = leaf == "readme.md" or leaf.endswith("_readme.md")
    if readme_doc and ".secrets" not in lower and not path.lower().startswith("config/secrets/"):
        return None
    if any(p in (".git", ".secrets", ".gradle", "build", "logs", "node_modules", "__patch_drop__", "models") for p in lower):
        return "private-or-generated-path"
    if path.lower().startswith(("data/", "var/", "config/secrets/")):
        return "runtime-data-path"
    template = leaf.endswith((".example", ".sample", ".template")) or any(x in leaf for x in ("example.", "sample.", "template."))
    if (leaf.startswith((".env", "shared.env")) and not template) or leaf.startswith(("apikey", "api-key")):
        return "credential-path"
    if leaf.endswith((".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".der", ".db", ".sqlite", ".sqlite3")):
        return "credential-or-database-path"
    if re.match(r"application-(?:secrets?|local|dev|prod|machine|private).*\.(?:ya?ml|properties)$", leaf) and not template:
        return "private-profile"
    if leaf in ("application.properties", "bootstrap.properties"):
        return "private-profile"
    return None


def _small_report_image(path, size):
    """docs/reports 아래 1MB 이하 이미지는 커밋 가능한 증거 스크린샷.

    비밀 패턴 검사는 이미 적용됐다 -- 여기서는 '바이너리라 읽지 못함'
    보류만 건너뛴다."""
    lower = path.lower()
    return (lower.startswith("docs/reports/")
            and lower.endswith(REPORT_IMAGE_EXT)
            and size <= REPORT_IMAGE_MAX)


def snapshot(root):
    raw = git(root, "ls-files", "--stage", "-z")
    entries = {}
    for row in raw.split(b"\0"):
        if not row:
            continue
        header, path = row.split(b"\t", 1)
        mode, oid, stage = header.decode("ascii").split()
        if stage != "0":
            raise GuardFailure("unmerged-index")
        name = path.decode("utf-8", errors="strict")
        if name in entries:
            raise GuardFailure("duplicate-index-path")
        entries[name] = (mode, oid)
    return hashlib.sha256(raw).hexdigest(), entries


def _scan_blobs(root, blob_paths, rules_by_path):
    allowed_count = 0
    scanned = 0
    allow_entries = None
    for oid, size, blob in _staged_blobs(root, blob_paths):
        paths = blob_paths[oid]
        if blob is None:
            rules_by_path.update(dict.fromkeys(paths, "blob-size-limit"))
            continue
        scanned += len(paths)
        rules = [name for name, pattern in PATTERNS if re.search(pattern, blob)]
        rule_key = ",".join(rules)
        binary_rule_key = ",".join([*rules, "binary-scan-unavailable"]) if b"\0" in blob else None
        for path in paths:
            rule = rule_key
            if binary_rule_key and not _small_report_image(path, size):
                rule = binary_rule_key
            if not rule:
                continue
            if allow_entries is None:
                import git_guard_fast as guard_fast
                allow_entries = guard_fast.load_allow(root)
            if guard_fast.is_allowed({"path": path, "rule": rule, "oid": oid}, allow_entries):
                allowed_count += 1
            else:
                rules_by_path[path] = rule
    return scanned, allowed_count


def scan(root, expected_paths=None, expected_index=None):
    root = Path(root).resolve()
    actual = Path(git(root, "rev-parse", "--show-toplevel").decode("utf-8").strip()).resolve()
    if actual != root:
        raise GuardFailure("repository-root-mismatch")
    identity, entries = snapshot(root)
    if expected_index is not None and identity != expected_index:
        raise GuardFailure("index-changed-before-scan")
    changed = set(p.decode("utf-8") for p in git(root, "diff", "--cached", "--name-only", "-z").split(b"\0") if p)
    if expected_paths is not None and changed != set(expected_paths):
        raise GuardFailure("staged-scope-mismatch")
    rules_by_path = {}
    blob_paths = {}
    for path in sorted(changed):
        rule = path_rule(path)
        entry = entries.get(path)  # A staged deletion has no blob to inspect.
        if rule:
            rules_by_path[path] = rule
        elif entry is not None:
            mode, oid = entry
            if mode not in ("100644", "100755"):
                rules_by_path[path] = "symlink-or-submodule"
            else:
                blob_paths.setdefault(oid, []).append(path)
    scanned, allowed_count = _scan_blobs(root, blob_paths, rules_by_path)
    findings = [{"pathHash": hashlib.sha256(path.encode()).hexdigest(), "rule": rule}
                for path, rule in sorted(rules_by_path.items())]
    after, _ = snapshot(root)
    if after != identity:
        raise GuardFailure("index-changed-during-scan")
    return {"schema": "awx.git-staged-scan.v1", "scanner": "builtin-patterns-v1",
            "scope": "changed-staged-full-blobs", "indexIdentity": identity,
            "changedCount": len(changed), "scannedBlobCount": scanned,
            "allowedCount": allowed_count,
            "findings": findings, "ok": not findings}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--expected-paths-file")
    parser.add_argument("--expected-index")
    args = parser.parse_args()
    try:
        expected = json.loads(Path(args.expected_paths_file).read_text(encoding="utf-8")) if args.expected_paths_file else None
        if expected is not None and (not isinstance(expected, list) or not all(isinstance(p, str) for p in expected)):
            raise GuardFailure("invalid-expected-paths")
        result = scan(args.root, expected, args.expected_index)
    except (GuardFailure, OSError, ValueError) as failure:
        result = {"ok": False, "reason": str(failure) if isinstance(failure, GuardFailure) else "scan-input-unreadable"}
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
