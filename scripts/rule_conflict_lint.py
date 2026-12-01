#!/usr/bin/env python3
"""Lint for stale/conflicting rule lines.

Scans AGENTS.md, docs/agents-rules/*.md, .agents/skills/*/SKILL.md, .windsurf/rules/*.md
and any PUSH_RULES.md for superseded-rule patterns. A matching line is PASS when it
carries a [SUPERSEDED ...] marker on the same line; otherwise WARN.

docs/agents-rules/DEMO1-RULE-SUPERSEDE-LEDGER.md is the pattern source (its table
documents the old text on purpose) and is excluded from scanning.

Usage: rule_conflict_lint.py [--root DIR] [--json]  exit 0 = clean, 1 = unmarked WARNs.
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

LEDGER = "DEMO1-RULE-SUPERSEDE-LEDGER.md"

# (pattern_id, [regexes]) — mirrors the ledger's 폐기 column topics.
PATTERNS = [
    ("effort-medium-ultra-ban", [
        r"(?i)기본\s*`?medium",
        r"(?i)effort[^\n]{0,40}medium",
        r"ultra[^\n]{0,15}금지",
        r"medium[^\n]{0,30}기본",
    ]),
    ("devin-single-or-sequential", [
        r"Devin[^\n]{0,6}1개",
        r"(?i)devin[^\n]{0,30}one.at.a.time",
        r"Devin[^\n]{0,15}한\s*개씩",
    ]),
    ("bypass-forbidden", [
        r"(?i)bypass[^\n]{0,40}(금지|허용\s*안|불가|not allowed|forbidden|ban\b)",
        r"(?i)(금지|허용\s*안|불가|forbidden)[^\n]{0,40}bypass",
    ]),
    ("cost-order-codex-first", [
        r"Codex\s+credits\s*→\s*paid",
    ]),
]

MARK_RE = re.compile(r"\[SUPERSEDED", re.I)


def iter_files(root):
    files = []
    for rel in ("AGENTS.md",):
        p = root / rel
        if p.exists():
            files.append(p)
    for sub in ("docs/agents-rules", ".windsurf/rules", ".grok/rules"):
        d = root / sub
        if d.is_dir():
            files.extend(sorted(d.glob("*.md")))
    sd = root / ".agents" / "skills"
    if sd.is_dir():
        files.extend(sorted(sd.glob("*/SKILL.md")))
        for extra in ("INDEX.md", "INDEX-LITE.md"):
            p = sd / extra
            if p.exists():
                files.append(p)
    for dirpath, _dirs, names in os.walk(root, onerror=lambda e: None):
        depth = Path(dirpath).relative_to(root).parts
        if len(depth) > 6:
            continue
        if "PUSH_RULES.md" in names:
            files.append(Path(dirpath) / "PUSH_RULES.md")
    return [f for f in files if f.name != LEDGER]


def scan(root):
    findings = []
    for f in iter_files(Path(root)):
        try:
            lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError as e:
            findings.append({"file": str(f), "line": 0, "pattern": "read-error",
                             "status": "SKIP", "text": str(e)[:120]})
            continue
        rel = f.relative_to(root).as_posix() if f.is_absolute() else str(f)
        for n, line in enumerate(lines, 1):
            for pid, regexes in PATTERNS:
                if any(re.search(r, line) for r in regexes):
                    findings.append({
                        "file": rel, "line": n, "pattern": pid,
                        "status": "PASS" if MARK_RE.search(line) else "WARN",
                        "text": line.strip()[:160],
                    })
                    break
    return findings


def ledger_topics(root):
    p = Path(root) / "docs" / "agents-rules" / LEDGER
    if not p.exists():
        return []
    rows = []
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    for i, line in enumerate(lines):
        if not line.startswith("|") or "---" in line or "폐기" in line:
            continue
        if i + 1 < len(lines) and "---" in lines[i + 1]:
            continue  # header row precedes the |---| separator
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) >= 3:
            rows.append(cells[0])
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    root = Path(args.root)
    findings = scan(root)
    warns = [x for x in findings if x["status"] == "WARN"]
    passes = [x for x in findings if x["status"] == "PASS"]
    result = {
        "ledgerTopics": ledger_topics(root),
        "passMarked": len(passes),
        "warnUnmarked": len(warns),
        "findings": findings,
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        print(f"ledgerTopics={result['ledgerTopics']}")
        for x in findings:
            print(f"{x['status']} {x['file']}:{x['line']} [{x['pattern']}] {x['text']}")
        print(f"passMarked={len(passes)} warnUnmarked={len(warns)}")
    return 1 if warns else 0


if __name__ == "__main__":
    sys.exit(main())
