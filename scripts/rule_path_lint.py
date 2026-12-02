#!/usr/bin/env python3
"""Dead-path lint: report referenced paths that do not exist.

Scans rule/skill docs for references to docs/agents-rules/*.md,
.agents/skills/<name>/SKILL.md (also \$skill-name mentions) and scripts/* —
then reports the ones missing on disk. Report only; never edits.

Usage: rule_path_lint.py [--root DIR] [--json]  exit 0 = no dead refs, 1 = dead refs.
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

REF_RES = [
    re.compile(r"docs/agents-rules/[A-Za-z0-9_.\-/]+\.md", re.I),
    re.compile(r"\.agents/skills/[A-Za-z0-9_.\-]+/SKILL\.md", re.I),
    re.compile(r"scripts/[A-Za-z0-9_.\-/]+\.(?:py|ps1|bat|cmd|cjs|js)", re.I),
    re.compile(r"\$([a-z0-9][a-z0-9\-]{3,})"),  # $skill-name mentions
]
SKIP_DIRS = {".git", "node_modules", "var", "data", "__patch_drop__", "main", "bin", "obj"}

# $-mentions that are template placeholders, not skill names.
DOLLAR_STOPWORDS = {
    "owner", "task", "skill", "index", "gate", "false", "true", "verified",
    "toolkit", "items", "code", "exit", "defaults", "display", "headers",
    "hits", "null", "line", "parts", "file", "expected", "actual", "secret",
    "active", "cycle", "session", "target", "evidence", "fingerprint",
    "self-ask-query-rewrite-safe-patch",
}


def source_files(root):
    files = []
    pats = ("*.md",)
    roots = [root / "docs" / "agents-rules", root / ".windsurf" / "rules",
             root / ".grok" / "rules", root / ".agents" / "skills"]
    for d in roots:
        if d.is_dir():
            files.extend(d.rglob("*.md"))
    for extra in (root / "AGENTS.md",):
        if extra.exists():
            files.append(extra)
    return files


def scan(root):
    root = Path(root)
    dead, checked = [], 0
    for f in source_files(root):
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rel = f.relative_to(root).as_posix()
        for n, line in enumerate(text.splitlines(), 1):
            seen = set()
            for rx in REF_RES:
                for m in rx.finditer(line):
                    if rx.pattern.startswith("\\$"):
                        if m.group(1) in DOLLAR_STOPWORDS:
                            continue
                        cand = f".agents/skills/{m.group(1)}/SKILL.md"
                    else:
                        cand = m.group(0).replace("\\", "/")
                    # strip trailing punctuation glued by markdown
                    cand = cand.rstrip("`').,;:)")
                    if cand in seen:
                        continue
                    seen.add(cand)
                    checked += 1
                    if not (root / cand).exists():
                        dead.append({"file": rel, "line": n, "ref": cand})
    return {"checked": checked, "dead": dead}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    res = scan(args.root)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        for d in res["dead"]:
            print(f"DEAD {d['file']}:{d['line']} -> {d['ref']}")
        print(f"checked={res['checked']} dead={len(res['dead'])}")
    return 1 if res["dead"] else 0


if __name__ == "__main__":
    sys.exit(main())
