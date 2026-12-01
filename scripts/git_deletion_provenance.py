"""Report evidence for tracked worktree and staged deletions without restoring files."""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

from git_auto_commit_policy import gate, safe_regular, valid_path, write_json
from git_publish_review import SAFE_ENV, is_private_chat_path
from git_staged_guard import MAX_BYTES, path_rule

CAMPAIGNS = (
    "cleanup-20261126", "uaw-clean-20261121-0828",
    "uaw-source-cleanup-20261119", "abandonware-backups",
)
ARCHIVED = "ARCHIVED_CLEANUP_CAMPAIGN"
MOVED = "PATH_MOVED_OR_REPLACED"
UNCONFIRMED = "UNCONFIRMED_DELETION"
REPARSE_POINT = 0x400
SECRET_STORE_PARTS = {".aws", ".codex", ".kube", ".ssh", ".secrets",
                      "auth.json", "credentials.json", "secrets.json"}


def git_query(root, diagnostics, *args, input_bytes=None):
    result = subprocess.run(
        ["git", "--no-optional-locks", *args], cwd=root, input=input_bytes,
        capture_output=True, env={**os.environ, **SAFE_ENV}, timeout=120, check=False,
    )
    if result.stderr:
        diagnostics[args[0]] += len(result.stderr.splitlines())
    if result.returncode:
        raise ValueError("git-query-failed")
    return result.stdout


def nul_rows(raw):
    return (row for row in raw.split(b"\0") if row)


def path_text(raw):
    return raw.decode("utf-8", "surrogateescape")


def deleted_blobs(query, head):
    deleted = {}
    for row in nul_rows(query("ls-files", "--deleted", "-z")):
        deleted[path_text(row)] = None
    for row in nul_rows(query("ls-files", "--stage", "-z")):
        header, raw_path = row.split(b"\t", 1)
        mode, oid, stage = header.split()
        path = path_text(raw_path)
        if path in deleted and stage == b"0" and mode in (b"100644", b"100755"):
            deleted[path] = oid.decode("ascii")
    raw = query("diff", "--cached", "--no-renames", "--diff-filter=D", "--raw",
                "--no-abbrev", "-z", head)
    rows = iter(nul_rows(raw))
    for header, raw_path in zip(rows, rows):
        mode, _, oid, _, _ = header.split()
        deleted[path_text(raw_path)] = (
            oid.decode("ascii") if mode in (b":100644", b":100755") else None
        )
    return deleted


def archive_manifest(repo, campaign, manifest, targets):
    if not safe_regular(campaign, manifest.name):
        return {}, "missing" if not manifest.exists() else "unreadable"
    try:
        doc = json.loads(manifest.read_text(encoding="utf-8-sig"))
        rows = doc["files"]
        if Path(doc.get("sourceRoot") or doc["originalRoot"]).resolve() != repo:
            return {}, "different-source-root"
        if not isinstance(rows, list):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        return {}, "unreadable"
    found = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        path, archived = row.get("repoRelativePath"), row.get("archivedTo")
        size = row.get("sizeBytes")
        if not isinstance(path, str) or path not in targets or not isinstance(archived, str):
            continue
        try:
            member = Path(archived)
            relative = member.relative_to(campaign).as_posix()
            if (valid_path(relative) and safe_regular(campaign, relative)
                    and member.stat().st_size == size):
                found[path] = {"campaign": campaign.name, "archivePath": relative,
                               "kind": "restore-manifest-and-file-metadata"}
        except (OSError, ValueError):
            continue
    return found, "checked"


def archive_files(campaign, targets, sizes, errors):
    """Match full repository-relative suffixes, using Git blob size as corroboration."""
    wanted = defaultdict(list)
    for path, oid in targets.items():
        if valid_path(path) and oid in sizes:
            wanted[Path(path).name.casefold()].append((path, sizes[oid]))
    found = {}
    if not wanted:
        return found
    stack = [campaign]
    while stack:
        directory = stack.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    try:
                        if entry.is_symlink() or entry.name.casefold() == ".git":
                            continue
                        if not entry.is_dir(follow_symlinks=False) and entry.name.casefold() not in wanted:
                            continue
                        info = entry.stat(follow_symlinks=False)
                        if getattr(info, "st_file_attributes", 0) & REPARSE_POINT:
                            continue
                        if stat.S_ISDIR(info.st_mode):
                            stack.append(Path(entry.path))
                        elif stat.S_ISREG(info.st_mode):
                            relative = Path(entry.path).relative_to(campaign).as_posix()
                            for path, size in wanted[entry.name.casefold()]:
                                if size != info.st_size or path in found:
                                    continue
                                parts = relative.split("/")
                                suffix = relative == path or relative.endswith("/" + path)
                                anchored = "/" in path or len(parts) == 1 or parts[0] == "archive"
                                if suffix and anchored:
                                    found[path] = {"campaign": campaign.name, "archivePath": relative,
                                                   "kind": "archive-relative-path-and-git-blob-size"}
                    except OSError:
                        errors[campaign.name] += 1
        except OSError:
            errors[campaign.name] += 1
    return found


def worktree_evidence(root, query, targets, sizes, errors):
    found = {}
    by_size = defaultdict(lambda: defaultdict(list))
    for path, oid in targets.items():
        if oid in sizes:
            by_size[sizes[oid]][oid].append(path)
    raw = query("ls-files", "--others", "--exclude-standard", "-z")
    for row in nul_rows(raw):
        path = path_text(row)
        if not valid_path(path) or not safe_regular(root, path):
            continue
        if path in targets:
            found[path] = {"worktreePath": path, "kind": "untracked-same-path-replacement"}
        parts = path.lower().split("/")
        if (path_rule(path) or gate.path_forbidden(path) or is_private_chat_path(path)
                or SECRET_STORE_PARTS.intersection(parts)
                or any(part.startswith(".env") for part in parts)):
            continue
        try:
            size = (root / path).stat().st_size
            if size > MAX_BYTES or size not in by_size or size == 0:
                continue
            with (root / path).open("rb") as stream:
                body = stream.read(size + 1)
            if len(body) != size:
                continue
            header = b"blob " + str(size).encode("ascii") + b"\0"
            oids = by_size[size]
            digest = hashlib.sha256 if len(next(iter(oids))) == 64 else hashlib.sha1
            for deleted_path in oids.get(digest(header + body).hexdigest(), ()):
                found.setdefault(deleted_path, {"worktreePath": path, "kind": "exact-untracked-blob"})
        except OSError:
            errors["untracked-hash"] += 1
    return found


def build_report(repo, archive_base):
    git_errors, archive_errors = Counter(), Counter()

    def query(*args, **kwargs):
        return git_query(repo, git_errors, *args, **kwargs)

    head = query("rev-parse", "--verify", "HEAD").decode("ascii").strip()
    deleted = deleted_blobs(query, head)
    object_ids = sorted({oid for oid in deleted.values() if oid})
    data = ("\n".join(object_ids) + "\n").encode("ascii") if object_ids else b""
    raw_sizes = query("cat-file", "--batch-check=%(objectname) %(objectsize)", input_bytes=data)
    sizes = {oid: int(size) for oid, size in (line.split() for line in raw_sizes.decode().splitlines())
             if size.isdecimal()}
    archives, inputs = {}, {}
    for campaign in [*(archive_base / name for name in CAMPAIGNS), repo / ".archive"]:
        anchor = Path(campaign.anchor)
        available = safe_regular(anchor, campaign.relative_to(anchor).as_posix(), directory=True)
        inputs[campaign.name] = {"available": available}
        if not available:
            continue
        if campaign.name == CAMPAIGNS[0]:
            for name in ("RESTORE-INDEX.json", "RESTORE-MANIFEST.json"):
                hits, status = archive_manifest(repo, campaign, campaign / name, deleted)
                inputs[campaign.name][name] = status
                archives.update(hits)
        pending = {p: oid for p, oid in deleted.items() if p not in archives}
        archives.update(archive_files(campaign, pending, sizes, archive_errors))
    moves = worktree_evidence(repo, query, {p: oid for p, oid in deleted.items() if p not in archives},
                              sizes, git_errors)
    if query("rev-parse", "--verify", "HEAD").decode("ascii").strip() != head:
        raise ValueError("head-changed-during-scan")
    by_top = defaultdict(Counter)
    totals = Counter({kind: 0 for kind in (ARCHIVED, MOVED, UNCONFIRMED)})
    rows = []
    for path in sorted(deleted):
        kind = ARCHIVED if path in archives else MOVED if path in moves else UNCONFIRMED
        totals[kind] += 1
        by_top[path.split("/", 1)[0] if "/" in path else "(root)"][kind] += 1
        rows.append({"path": path, "classification": kind, "evidence": archives.get(path) or moves.get(path)})
    return {"schemaVersion": "awx.git-deletion-provenance.v1", "head": head,
            "total": len(rows), "totals": dict(totals), "byTopDirectory": dict(by_top),
            "archiveInputs": inputs, "gitDiagnosticCounts": dict(git_errors),
            "archiveReadErrorCounts": dict(archive_errors), "deletions": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--archive-base", type=Path, default=Path("D:/auto"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = build_report(args.root.resolve(), args.archive_base.absolute())
        write_json(args.output, report)
    except (OSError, ValueError, subprocess.SubprocessError):
        print("deletion-provenance: evidence unavailable", file=sys.stderr)
        return 2
    print(json.dumps({"total": report["total"], "totals": report["totals"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
