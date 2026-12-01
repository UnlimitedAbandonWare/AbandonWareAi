#!/usr/bin/env python3
"""devin_usage_limit_receipt.py — refusal/usage-limit receipt for the dispatcher.

Classifies a Devin/provider refusal message into a stop receipt the next
conductor can act on. Every outcome is {"retry": false, ...} — a refused
call is never relaunched.

Reasons:
  http_429 / http_401 / http_403 — a standalone 401/403/429 token appears in
      the text (the earliest one wins when several are present); a real
      status code is more specific than limit wording, so "HTTP 429" and
      "rate limit (HTTP 429)" both classify to http_429.
  usage_limit                    — usage-limit / rate-limit / quota wording
      with no 401/403/429 token.
  other                          — any other refusal (context length, model
      missing, server error, empty input, ...).

  python -B scripts/devin_usage_limit_receipt.py "HTTP 429 Too Many Requests"
  echo usage limit reached | python -B scripts/devin_usage_limit_receipt.py -

Prints one JSON receipt line. Exit 0 always — classification never fails.
"""
from __future__ import annotations

import argparse
import json
import re
import sys

SCHEMA = "awx.devin-usage-limit-receipt.v1"

RE_STATUS = re.compile(r"(?<![\d.])(401|403|429)(?![\d.])")
RE_USAGE_LIMIT = re.compile(
    r"usage[\s_-]*(?:limit|cap)"
    r"|rate[\s_-]*limit"
    r"|ratelimit"
    r"|quota"
    r"|(?:spend|spending)[\s_-]*limit"
    r"|too[\s_-]*many[\s_-]*requests"
    r"|throttl",
    re.IGNORECASE)


def classify_reason(message: str | None) -> str:
    text = message or ""
    m = RE_STATUS.search(text)
    if m:
        return "http_" + m.group(1)
    if RE_USAGE_LIMIT.search(text):
        return "usage_limit"
    return "other"


def build_receipt(message: str | None) -> dict:
    return {"schemaVersion": SCHEMA,
            "retry": False,
            "reason": classify_reason(message)}


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("message", nargs="?",
                        help="refusal text; '-' or omitted reads stdin")
    args = parser.parse_args(argv)
    text = sys.stdin.read() if args.message in (None, "-") else args.message
    print(json.dumps(build_receipt(text), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
