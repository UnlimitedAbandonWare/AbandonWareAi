#!/usr/bin/env python3
"""C8 log-redaction checker: find key-like material in reports/logs.

Scans text files for secret-shaped tokens (sk-, AIza, gsk_, Bearer,
api_key=, JWT, kv secrets, ...). Reports file:line + pattern name +
sha256 tail of the match -- NEVER prints the matched value or the
line content, so the checker output itself is safe to paste into
FOR_GROK/EVIDENCE reports.

Usage:
  python -B scripts/log_redact_check.py <path> [<path> ...]
    path = file or directory (dirs are walked for text-ish files)
Options:
  --glob PAT     include only basenames matching PAT (repeatable)
  --json         emit JSON summary to stdout instead of lines
Exit: 0 = clean, 1 = hits found, 2 = usage/IO error.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import re
import sys
from pathlib import Path

SCHEMA = "awx.log-redact-check.v1"
MAX_FILE_BYTES = 4 * 1024 * 1024
TEXT_EXT = {".md", ".txt", ".log", ".out", ".err", ".json", ".jsonl",
            ".ps1", ".bat", ".cmd", ".py", ".csv", ".yaml", ".yml",
            ".patch", ".diff", ".cfg", ".ini"}
# Never opened, even if passed explicitly (defense in depth).
SKIP_NAME = re.compile(
    r"(?i)(^\.env|\.env\.|\.secrets|auth\.json$|\.pem$|\.key$|"
    r"id_rsa|id_ed25519|credentials|\.keystore$)")

PATTERNS = [
    ("openai_sk", re.compile(r"(?<![A-Za-z0-9_-])sk-[A-Za-z0-9_-]{16,}")),
    ("google_key", re.compile(r"(?<![A-Za-z0-9_-])AIza[0-9A-Za-z_-]{30,}")),
    ("groq_key", re.compile(r"(?<![A-Za-z0-9_-])gsk_[0-9A-Za-z]{16,}")),
    ("anthropic_key", re.compile(r"(?<![A-Za-z0-9_-])sk-ant-[A-Za-z0-9_-]{16,}")),
    ("github_token", re.compile(
        r"(?<![A-Za-z0-9_-])(ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]{16,}")),
    ("slack_token", re.compile(r"(?<![A-Za-z0-9_-])xox[baprs]-[A-Za-z0-9-]{10,}")),
    ("bearer", re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/\-]{10,}={0,3}")),
    ("jwt", re.compile(
        r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}")),
    ("kv_secret", re.compile(
        r"(?i)\b(password|passwd|secret|api[_-]?key|apikey|client[_-]?secret|"
        r"access[_-]?token|refresh[_-]?token|private[_-]?key)"
        r"[\"'\s]*[=:][\"'\s]*(?![*<{\[?(xX]{0,4}\b|\$?\{?[A-Z_]+\}?\s*$)"
        r"([A-Za-z0-9._~+/\-]{8,})")),
    ("env_key_value", re.compile(
        r"(?im)^\s*(?:[A-Z][A-Z0-9_]{2,}(?:KEY|TOKEN|SECRET|PASSWORD))"
        r"\s*[=:]\s*[A-Za-z0-9._~+/\-]{8,}")),
    ("url_cred", re.compile(r"[a-z][a-z0-9+.-]*://[^/\s:@]+:[^/\s@]{4,}@")),
]


def iter_files(paths):
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            yield from (f for f in sorted(p.rglob("*")) if f.is_file())
        elif p.is_file():
            yield p
        else:
            print(f"warn: not found: {raw}", file=sys.stderr)


def wanted(f: Path, globs) -> bool:
    name = f.name
    if SKIP_NAME.search(name) or SKIP_NAME.search(str(f)):
        return False
    if globs and not any(fnmatch.fnmatch(name, g) for g in globs):
        return False
    if f.suffix.lower() not in TEXT_EXT and f.suffix != "":
        return False
    try:
        if f.stat().st_size > MAX_FILE_BYTES:
            return False
    except OSError:
        return False
    return True


def scan_file(f: Path):
    hits = []
    try:
        text = f.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        print(f"warn: unreadable {f}: {e}", file=sys.stderr)
        return hits
    for lineno, line in enumerate(text.splitlines(), 1):
        for name, pat in PATTERNS:
            for m in pat.finditer(line):
                digest = hashlib.sha256(m.group(0).encode()).hexdigest()[:12]
                hits.append({
                    "file": str(f),
                    "line": lineno,
                    "col": m.start() + 1,
                    "pattern": name,
                    "sha256_12": digest,
                })
    return hits


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("paths", nargs="+", help="files or dirs to scan")
    ap.add_argument("--glob", action="append", default=[],
                    help="basename glob filter, repeatable")
    ap.add_argument("--json", action="store_true", help="JSON output")
    ap.add_argument("--max-mb", type=int, default=4,
                    help="per-file size cap in MB (default 4)")
    a = ap.parse_args()
    global MAX_FILE_BYTES
    MAX_FILE_BYTES = a.max_mb * 1024 * 1024

    all_hits, scanned, skipped = [], 0, 0
    for f in iter_files(a.paths):
        if not wanted(f, a.glob):
            skipped += 1
            continue
        scanned += 1
        all_hits.extend(scan_file(f))

    if a.json:
        print(json.dumps({"schema": SCHEMA, "scanned": scanned,
                          "skipped": skipped, "hits": len(all_hits),
                          "items": all_hits}, ensure_ascii=False, indent=1))
    else:
        for h in all_hits:
            print(f"{h['file']}:{h['line']}:{h['col']} "
                  f"pattern={h['pattern']} sha256={h['sha256_12']}")
        print(f"scan: files={scanned} skipped={skipped} hits={len(all_hits)}")
    return 1 if all_hits else 0


if __name__ == "__main__":
    sys.exit(main())
