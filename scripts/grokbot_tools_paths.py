"""Validate the single supported Windows tools relocation, preserving receipt identity."""
import os
from pathlib import Path
import stat

LEGACY = Path(r'C:\Users\nninn\grokbot-tools')
CANONICAL = Path(r'D:\auto\grokbot-tools')


def _plain(path):
    """No reparse points, including links that lead back to the expected tree."""
    for item in (path, *path.parents):
        try:
            if item.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return False
        except FileNotFoundError:
            continue  # An original run can already be in the archive.
    return True


def _connected(old, new):
    try:
        if (getattr(old.lstat(), 'st_reparse_tag', None) != stat.IO_REPARSE_TAG_MOUNT_POINT
                or not _plain(old.parent) or not _plain(new)):
            return False
        target = os.readlink(old).removeprefix('\\\\?\\')
        return (os.path.normcase(target) == os.path.normcase(str(new))
                and new.is_dir() and old.samefile(new) and old.resolve(strict=True) == new)
    except (OSError, ValueError, RuntimeError):
        return False


def _paired(path):
    # During a live cutover a process can pin its working directory on C.
    # Only one direct junction may be crossed, never a chain or a run leaf.
    for suffix in ('', 'devin-dispatch', 'devin-sub', 'auto-route',
                   'devin-dispatch/runs', 'devin-sub/runs'):
        old, new = LEGACY / suffix, CANONICAL / suffix
        if (path.is_relative_to(old) or path.is_relative_to(new)) and _connected(old, new):
            return True
    return False


def checked(value):
    """Return the expected physical name or None. A missing leaf is allowed."""
    try:
        path = Path(value).absolute()
        if '..' in path.parts or any(':' in p or p.endswith((' ', '.')) for p in path.parts[1:]):
            return None
        physical = path
        if path.is_relative_to(LEGACY) and not _plain(path):
            if not _paired(path):
                return None
            physical = CANONICAL / path.relative_to(LEGACY)
        if physical.is_relative_to(CANONICAL) or physical.is_relative_to(LEGACY):
            if not _plain(physical):
                return None
        return physical if path.resolve() == physical else None
    except (OSError, TypeError, ValueError, RuntimeError):
        return None


def same_brief(value, expected):
    """Allow a drive change only across a validated root, never by basename."""
    if not all(isinstance(p, str) and os.path.isabs(p) for p in (value, expected)):
        return False
    actual = checked(value)
    return actual is not None and actual == checked(expected)


def logical(value):
    """Keep historical registration hashes and ticker argv stable across both launchers."""
    path = Path(value).absolute()
    if path.is_relative_to(CANONICAL) and _paired(path) and checked(path) is not None:
        return LEGACY / path.relative_to(CANONICAL)
    return path


def receipt_root(runs, pinned):
    """Compare inside one trusted root, retaining the recorded launch drive."""
    root = Path(runs).absolute()
    candidate = Path(pinned)
    if root.is_relative_to(LEGACY) and candidate.is_relative_to(CANONICAL) and _paired(root):
        root = CANONICAL / root.relative_to(LEGACY)
    elif root.is_relative_to(CANONICAL) and candidate.is_relative_to(LEGACY) and _paired(root):
        root = LEGACY / root.relative_to(CANONICAL)
    if not candidate.is_relative_to(root) or checked(candidate) is None:
        return None
    return os.path.normcase(str(root))
