"""Apply only exact, line-local Finding.fix edits with exclusive backups.

Used only when run.py receives --fix; the default runner never changes inputs.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from collection import InputError, safe_path


def apply(findings, root: Path) -> list[str]:
    groups = defaultdict(list)
    for f in findings:
        if f.fix:
            groups[f.file].append(f.fix)
    changed = []
    for name, fixes in groups.items():
        path, problem = safe_path(root, name)
        if problem:
            raise InputError("unsafe-fix-target")
        p = root / path
        if p.stat().st_nlink > 1:
            raise InputError("linked-fix-target")
        before = p.read_bytes()
        text = before.decode("utf-8")
        lines = text.splitlines(keepends=True)
        touched, accepted = set(), True
        for fix in sorted(fixes, key=lambda f: f.line, reverse=True):
            pos = fix.line - 1
            if (fix.line in touched or pos < 0 or pos >= len(lines) or
                    lines[pos].rstrip("\r\n") != fix.old or "\n" in fix.new or "\r" in fix.new):
                accepted = False
                break
            touched.add(fix.line)
            ending = "\r\n" if lines[pos].endswith("\r\n") else ("\n" if lines[pos].endswith("\n") else "")
            if fix.kind == "replace_line":
                lines[pos] = fix.new + ending
            elif fix.kind == "delete_line":
                del lines[pos]
            elif fix.kind == "insert_after":
                lines[pos] = lines[pos].rstrip("\r\n") + (ending or "\n")
                lines.insert(pos + 1, fix.new + ending)
            else:
                accepted = False
                break
        if not accepted:
            continue
        after = "".join(lines).encode("utf-8")
        if after == before:
            continue
        # Refuse drift between inspection and write. Never reuse a backup name.
        if p.read_bytes() != before:
            raise InputError("fix-preimage-changed")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        with p.with_name(p.name + ".bak-rulecheck-" + stamp).open("xb") as backup:
            backup.write(before)
        p.write_bytes(after)
        changed.append(path)
    return changed
