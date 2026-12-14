#!/usr/bin/env python3
"""Lint for stale/conflicting rule lines.

Scans AGENTS.md, docs/agents-rules/*.md, .agents/skills/*/SKILL.md, .windsurf/rules/*.md
and any PUSH_RULES.md for superseded-rule patterns. A matching line is PASS when it
carries a [SUPERSEDED ...] marker on the same line; otherwise WARN.

docs/agents-rules/DEMO1-RULE-SUPERSEDE-LEDGER.md is the pattern source (its table
documents the old text on purpose) and is excluded from scanning.

Usage: rule_conflict_lint.py [--root DIR] [--json]  exit 0 = clean, 1 = review findings.
"""
import argparse
import json
import os
import re
import stat
import sys
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

from rule_revision_review import evaluate_revisions, plan_roles, read_json, review_html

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
        r"(?i)(?:-?ExecutionPolicy\s+Bypass|RemoteSigned/Bypass)[^\n]{0,40}(금지|허용\s*안|불가|not allowed|forbidden|ban\b)",
        r"(?i)(금지|허용\s*안|불가|forbidden|\bno\b)[^\n]{0,40}(?:-?ExecutionPolicy\s+Bypass|RemoteSigned/Bypass)",
    ]),
    ("cost-order-codex-first", [
        r"Codex\s+credits\s*→\s*paid",
    ]),
    ("fixed-live-cap", [
        r"(?i)pc_codex_gate(?:\.ps1)?[^\n]{0,70}\bcap\s+is\s+fixed\s+at\s+\d+",
    ]),
]

MARK_RE = re.compile(r"\[SUPERSEDED|\bis\s+SUPERSEDED\s*:", re.I)
EFFORT_CHOICES = "`-Effort low|medium|high|ultra`"
GENERATED_DIRS = {".git", ".gradle", ".pytest_cache", "__pycache__", "node_modules", "build", "target",
                  "var", "scratch", "backups"}


def reparse(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) &
                                             getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def safe_path(root, path):
    try:
        return path.is_relative_to(root) and not reparse(path) and path.resolve(strict=True) == path
    except (OSError, RuntimeError):
        return False


def walk_directory(path):
    try:
        return path.name not in GENERATED_DIRS and not reparse(path)
    except OSError:
        return False


def iter_files(root):
    files = []
    for rel in ("AGENTS.md", "data/agent-handoff/DOT_MEMORY_PACK.md"):
        p = root / rel
        if p.exists():
            files.append(p)
    for sub in ("docs/agents-rules", ".windsurf/rules", ".grok/rules"):
        d = root / sub
        if d.is_dir() and safe_path(root, d):
            files.extend(sorted(d.glob("*.md")))
    sd = root / ".agents" / "skills"
    if sd.is_dir() and safe_path(root, sd):
        files.extend(sorted(sd.glob("*/SKILL.md")))
        for extra in ("INDEX.md", "INDEX-LITE.md"):
            p = sd / extra
            if p.exists():
                files.append(p)
    for dirpath, dirs, names in os.walk(root, onerror=lambda e: None):
        depth = Path(dirpath).relative_to(root).parts
        dirs[:] = ([name for name in dirs if walk_directory(Path(dirpath) / name)]
                   if len(depth) < 6 else [])
        if "PUSH_RULES.md" in names:
            files.append(Path(dirpath) / "PUSH_RULES.md")
    return [f for f in files if f.name != LEDGER]


def scan(root, superseded=None):
    root = Path(root).resolve()
    superseded = superseded or {}
    findings = []
    for f in iter_files(root):
        if not safe_path(root, f):
            findings.append({"file": f.relative_to(root).as_posix(), "line": 0, "pattern": "unsafe-path",
                             "status": "SKIP", "text": "out-of-scope or unreadable rule path"})
            continue
        try:
            lines = f.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        except OSError as e:
            findings.append({"file": str(f), "line": 0, "pattern": "read-error",
                             "status": "SKIP", "text": str(e)[:120]})
            continue
        rel = f.relative_to(root).as_posix() if f.is_absolute() else str(f)
        for n, line in enumerate(lines, 1):
            # Mask only the listed choice. Keep distances, adjacent bans and the original digest intact.
            effort_line = line.replace(EFFORT_CHOICES, EFFORT_CHOICES.replace("medium", " " * 6))
            for pid, regexes in PATTERNS:
                text = effort_line if pid == "effort-medium-ultra-ban" else line
                if any(re.search(r, text) for r in regexes):
                    expected = superseded.get((rel, n))
                    marked = MARK_RE.search(line) or (expected and sha256(line.encode("utf-8")).hexdigest() == expected)
                    findings.append({
                        "file": rel, "line": n, "pattern": pid,
                        "status": "PASS" if marked else "WARN",
                        "text": line.strip()[:160],
                    })
                    break
    return findings


def ledger_topics(root):
    p = Path(root) / "docs" / "agents-rules" / LEDGER
    if not safe_path(root, p):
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
    ap.add_argument("--registry", type=Path, help="read a specific versioned rule inventory")
    ap.add_argument("--review-html", action="store_true", help="print the review table as HTML")
    ap.add_argument("--runtime", type=Path, help="local LIVE_STATE.json snapshot")
    ap.add_argument("--cooldown", type=Path, help="current Devin cooldown metadata")
    ap.add_argument("--roster", type=Path, help="task-specific eligibility, active counts and limits")
    ap.add_argument("--max-age-min", type=int, default=30)
    args = ap.parse_args()
    root = Path(args.root).resolve()
    registry = args.registry or (root / "docs/agents-rules/rule-revisions.json")
    if args.registry is None and (registry.exists() or registry.is_symlink()) and not safe_path(root, registry):
        ap.error("default rule registry must be inside the project")
    if (args.registry or args.review_html) and not registry.is_file():
        ap.error("a readable rule registry is required")
    runtime_paths = (args.runtime, args.cooldown, args.roster)
    if (any(runtime_paths) and not all(runtime_paths)) or args.max_age_min < 1:
        ap.error("runtime, cooldown, and roster must be supplied together with a positive max age")
    try:
        revisions = evaluate_revisions(root, read_json(registry)) if registry.is_file() else None
        roles = plan_roles(*(read_json(path) for path in runtime_paths),
                           datetime.now(timezone.utc), args.max_age_min) if all(runtime_paths) else None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        ap.error(f"invalid rule review input ({type(exc).__name__})")

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.review_html:
        print(review_html(revisions))
        return 0

    superseded = {(row["ref"]["source"], row["ref"]["line"]): row["ref"]["sha256"]
                  for row in (revisions or {}).get("rules", [])
                  if row["status"] == "SUPERSEDED"}
    findings = scan(root, superseded)
    warns = [x for x in findings if x["status"] == "WARN"]
    passes = [x for x in findings if x["status"] == "PASS"]
    result = {
        "ledgerTopics": ledger_topics(root),
        "passMarked": len(passes),
        "warnUnmarked": len(warns),
        "findings": findings,
    }
    if revisions is not None:
        result["revisions"] = revisions
    if roles is not None:
        result["rolePlan"] = roles
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        print(f"ledgerTopics={result['ledgerTopics']}")
        for x in findings:
            print(f"{x['status']} {x['file']}:{x['line']} [{x['pattern']}] {x['text']}")
        print(f"passMarked={len(passes)} warnUnmarked={len(warns)}")
        if revisions is not None:
            for row in revisions["rules"]:
                print(f"{row['status']} {row['id']} ({row['scope']}/{row['key']})")
            for edge in revisions["edges"]:
                print(f"{edge['status']} {edge['from']} -> {edge['to']}")
        if roles is not None:
            print(json.dumps(roles, ensure_ascii=False))
    return int(bool(warns) or bool(revisions and revisions["reviewRequired"]))


if __name__ == "__main__":
    sys.exit(main())
