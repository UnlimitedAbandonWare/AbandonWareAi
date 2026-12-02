#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""commit_trailer_lint - non-blocking lint for commit message files (awx.commit-trailer-lint.v1).

Usage:
    python -B scripts/rationale_hub/commit_trailer_lint.py <message-file>

Checks the message a caller such as agent_git_vibe_commit.py --message-file would consume:
  - an 이유:/Why:/rationale: reason line exists and is >= 10 chars (rat_core.WHY_RX)
  - the reason is not a bare restatement of the subject line (incl. "(추정)" backfills)
  - Agent: and Brief: trailers exist (rat_core.TRAILER_RX)
  - no secret patterns (rat_core.redact kinds) -> verdict ERROR

Exit codes: 0 = OK, 1 = WARN or ERROR.  The lint never blocks a commit and never
calls git; stdout is exactly one ASCII-safe JSON line, already redacted.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import rat_core  # noqa: E402  (read-only reuse: parse_commit_message, redact, sha12_bytes)

SCHEMA = "awx.commit-trailer-lint.v1"
MIN_WHY_LEN = 10

_INFER_RX = re.compile(r"^[\(\[]?(?:추정|infer(?:red)?|backfill)[\)\]]?\s*", re.I)
_NORM_RX = re.compile(r"[^\w]+")


def _norm(s: str) -> str:
    s = _INFER_RX.sub("", (s or "").strip().lower())
    return _NORM_RX.sub("", s)


def _subject(text: str) -> str:
    for line in (text or "").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            return line
    return ""


def lint_text(text: str, sha12: str = "", file: str = "") -> dict:
    clean, kinds = rat_core.redact(text or "")
    parsed = rat_core.parse_commit_message(clean)
    trailers = parsed["trailers"]
    why = (parsed["why"] or "").strip()
    subject = _subject(clean)

    problems: list[str] = []
    repeats = bool(why) and bool(subject) and _norm(why) == _norm(subject)
    if not why:
        problems.append("why-missing")
    elif len(why) < MIN_WHY_LEN:
        problems.append("why-short")
    if repeats:
        problems.append("why-repeats-subject")
    if not trailers.get("Agent"):
        problems.append("agent-missing")
    if not trailers.get("Brief"):
        problems.append("brief-missing")
    for kind in kinds:
        problems.append(f"secret:{kind}")

    verdict = "ERROR" if kinds else ("WARN" if problems else "OK")
    return {
        "schema": SCHEMA,
        "file": file,
        "sha12": sha12,
        "verdict": verdict,
        "exit": 0 if verdict == "OK" else 1,
        "subject": subject[:80],
        "checks": {
            "why": {"present": bool(why), "len": len(why), "min_len": MIN_WHY_LEN,
                    "repeats_subject": repeats},
            "agent": bool(trailers.get("Agent")),
            "brief": bool(trailers.get("Brief")),
            "secrets": {"clean": not kinds, "kinds": kinds},
        },
        "problems": problems,
    }


def lint_file(path: Path) -> dict:
    p = Path(path)
    try:
        raw = p.read_bytes()
    except OSError:
        return {"schema": SCHEMA, "file": str(path), "sha12": None, "verdict": "ERROR",
                "exit": 1, "subject": "",
                "checks": {"why": {"present": False, "len": 0, "min_len": MIN_WHY_LEN,
                                   "repeats_subject": False},
                           "agent": False, "brief": False,
                           "secrets": {"clean": True, "kinds": []}},
                "problems": ["file-missing"]}
    text = raw.decode("utf-8-sig", errors="replace")
    return lint_text(text, sha12=rat_core.sha12_bytes(raw), file=str(path))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="non-blocking lint of a commit message file")
    ap.add_argument("message_file", help="path to the commit message file to check")
    args = ap.parse_args(argv)
    res = lint_file(Path(args.message_file))
    print(json.dumps(res, ensure_ascii=True, sort_keys=True))
    return res["exit"]


if __name__ == "__main__":
    sys.exit(main())
