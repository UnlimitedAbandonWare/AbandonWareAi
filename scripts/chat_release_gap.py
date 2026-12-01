#!/usr/bin/env python3
"""Compare a candidate chat.js sha256 with the sha256 the public chat serves.

python -B scripts/chat_release_gap.py <candidate_sha> <served_sha>

Prints one JSON object and does not touch the network.
MATCH exits 0, NOT_OBSERVED exits 2, PUBLIC_STALE exits 3.
"""
from __future__ import annotations

import json
import re
import sys

SHA256_HEX = re.compile(r"^[0-9a-fA-F]{64}$")
EXIT_FOR = {"MATCH": 0, "NOT_OBSERVED": 2, "PUBLIC_STALE": 3}


def compare_release(candidate, served):
    left = str(candidate or "").strip()
    right = str(served or "").strip()
    if not SHA256_HEX.fullmatch(left) or not SHA256_HEX.fullmatch(right):
        return {"verdict": "NOT_OBSERVED", "candidate": left, "served": right}
    left, right = left.lower(), right.lower()
    verdict = "MATCH" if left == right else "PUBLIC_STALE"
    return {"verdict": verdict, "candidate": left, "served": right}


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2:
        body = {"verdict": "NOT_OBSERVED", "candidate": "", "served": ""}
    else:
        body = compare_release(args[0], args[1])
    print(json.dumps(body, ensure_ascii=False))
    return EXIT_FOR[body["verdict"]]


if __name__ == "__main__":
    raise SystemExit(main())
