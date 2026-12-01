"""Collect rulecheck inputs without opening protected paths.

Used by run.py; Git calls are local reads with bounded timeouts.
"""
from __future__ import annotations

import difflib
from pathlib import Path, PureWindowsPath
import re
import stat
import subprocess

import core


class InputError(Exception):
    """An input could not be inspected; the runner must report ERROR, not PASS."""


def protected(path: str) -> bool:
    """Check path names only, before stat/read/Git blob access."""
    parts = [p.rstrip(" .") for p in path.replace("\\", "/").lower().split("/")]
    for part in parts:
        if part.startswith((".env", ".secrets", "auth.json", "credentials.json")):
            return True
        if re.fullmatch(r"(?:.*[-_.])?(?:access[-_]?token|refresh[-_]?token|tokens?|credentials)(?:\..*)?", part):
            return True
        if part.endswith((".pem", ".p12", ".pfx", ".key")):
            return True
    return False


def external_root(raw: str) -> Path:
    """Validate an explicitly authorized inspection root without following links."""
    candidate = Path(raw)
    if (protected(raw) or not candidate.is_absolute() or
            any(ord(c) < 32 for c in raw) or
            any(p == ".." or p.rstrip(" .").lower() == ".git" for p in candidate.parts)):
        raise InputError("unsafe-external-root")
    # Check the supplied spelling before resolve() can erase a junction/symlink.
    for path in reversed((candidate, *candidate.parents)):
        if path.is_symlink() or (path.exists() and
                getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise InputError("linked-external-root")
    if not candidate.is_dir():
        raise InputError("missing-external-root")
    return candidate.resolve(strict=True)


def safe_path(root: Path, raw: str) -> tuple[str | None, core.Finding | None]:
    """Return a root-relative path, or a value-free policy finding."""
    raw = str(raw).replace("\\", "/")
    if protected(raw):
        return None, core.Finding("SECRET-NO-SECRET-FILES", "BLOCK", "<input>", 0,
                                  "Protected input was rejected before opening it.")
    windows = PureWindowsPath(raw)
    if (not raw or any(ord(c) < 32 for c in raw) or ":" in raw or windows.drive or
            windows.is_absolute() or Path(raw).is_absolute() or
            any(p == ".." or p.rstrip(" .") == ".git" for p in raw.lower().split("/"))):
        return None, core.Finding("AGENT-INPUT-BOUNDARY", "BLOCK", "<input>", 0,
                                  "Input must remain inside the project root.")
    relative = Path(raw).as_posix()
    current = root
    try:
        for part in Path(relative).parts:
            current /= part
            if current.is_symlink() or (current.exists() and
                    getattr(current.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise InputError("linked-path")
        (root / relative).resolve().relative_to(root.resolve())
    except (OSError, ValueError, InputError):
        return None, core.Finding("AGENT-INPUT-BOUNDARY", "BLOCK", "<input>", 0,
                                  "Linked or unresolved input was rejected.")
    return relative, None


def git_read(root: Path, args: list[str]) -> str:
    """Only this module constructs Git read commands; stderr is never echoed."""
    if not args or args[0] not in ("diff", "show", "ls-files"):
        raise InputError("git-command-not-read-only")
    result = subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=root,
                            capture_output=True, timeout=30)
    if result.returncode:
        raise InputError("git-read-failed")
    return result.stdout.decode("utf-8", errors="strict")


def changed_file(path: str, old: str | None, new: str | None) -> core.ChangedFile:
    """Use actual opcodes so deletions and renamed paths retain removed lines."""
    before, after = (old or "").splitlines(), (new or "").splitlines()
    added, removed = {}, []
    for kind, a, b, c, d in difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        if kind in ("delete", "replace"):
            removed.extend(before[a:b])
        if kind in ("insert", "replace"):
            added.update({n + 1: after[n] for n in range(c, d)})
    return core.ChangedFile(path, old, new, added, removed)


def _worktree_text(root: Path, path: str) -> str:
    target = root / path
    if not target.is_file() or target.stat().st_size > 4 * 1024 * 1024:
        raise InputError("missing-non-file-or-oversize-input")
    return target.read_text(encoding="utf-8-sig", errors="strict")


def collect(root: Path, mode: str, files: list[str]) -> tuple[list[core.ChangedFile], list[core.Finding]]:
    """--files follows the frozen whole-file contract; diff modes preserve baselines."""
    candidates = [("A", f) for f in files]
    if mode != "files":
        args = ["diff", "--cached"] if mode == "staged" else ["diff", "HEAD"]
        raw = git_read(root, [*args, "--name-status", "--no-renames", "-z", "--"])
        fields = raw.rstrip("\0").split("\0") if raw else []
        if len(fields) % 2:
            raise InputError("invalid-git-path-list")
        candidates = list(zip(fields[::2], fields[1::2]))
        if mode == "worktree":
            candidates.extend(("A", f) for f in git_read(root, ["ls-files", "--others",
                               "--exclude-standard", "-z"]).split("\0") if f)
    changes, findings, seen = [], [], set()
    for status, raw in candidates:
        path, finding = safe_path(root, raw)
        if finding:
            findings.append(finding)
            continue
        if path in seen:
            continue
        seen.add(path)
        if status not in ("A", "M", "D", "T"):
            raise InputError("unsupported-git-status")
        old = None if status == "A" else git_read(root, ["show", "HEAD:" + path])
        if status == "D":
            new = None
        elif mode == "staged":
            new = git_read(root, ["show", ":" + path])
        else:
            new = _worktree_text(root, path)
        changes.append(changed_file(path, old, new))
    return changes, findings
