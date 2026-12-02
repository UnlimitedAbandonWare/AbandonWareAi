"""Self-check for devin_usage_limit_receipt.py — refusal fixture strings.

Each fixture must classify to its expected reason and every receipt must
carry retry=false: the dispatcher must never relaunch a refused call.

Run: python -B scripts/test_devin_usage_limit_receipt.py
Exit 0 = all cases behaved; 1 = a case disagreed.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import devin_usage_limit_receipt as tool  # noqa: E402

FIXTURES = [
    # usage-limit / rate-limit wording, no 401/403/429 token -> usage_limit
    ("devin dispatcher: usage limit reached for this window", "usage_limit"),
    ("API refused: rate limit exceeded, try later", "usage_limit"),
    ("usage_limit reached on chatgpt-oauth route", "usage_limit"),
    ("RATE-LIMIT hit", "usage_limit"),
    ("quota exceeded for gpt-5.6-luna", "usage_limit"),
    ("spend limit reached for this key", "usage_limit"),
    ("upstream throttled the request", "usage_limit"),
    ("Too Many Requests", "usage_limit"),
    # standalone 401/403/429 token -> http_<code>; code beats limit wording
    ("HTTP 429", "http_429"),
    ("HTTP/1.1 429 Too Many Requests", "http_429"),
    ("got 429 from /v1/chat completions", "http_429"),
    ("rate limit (HTTP 429)", "http_429"),
    ("401 Unauthorized", "http_401"),
    ("HTTP 403 Forbidden", "http_403"),
    ("status=403 from api gateway", "http_403"),
    ("401 then later 429", "http_401"),
    # not a real status token / not a refusal category -> other
    ("model not found", "other"),
    ("context length exceeded", "other"),
    ("server returned 404", "other"),
    ("status 4290", "other"),
    ("code 1401", "other"),
    ("", "other"),
]


def main() -> int:
    cases = []
    for text, expected in FIXTURES:
        reason = tool.classify_reason(text)
        receipt = tool.build_receipt(text)
        cases.append((
            f"classify {expected} <- {text!r:.60}",
            reason == expected
            and receipt.get("retry") is False
            and receipt.get("reason") == expected,
            receipt))
        cases.append((
            f"never-retry {text!r:.40}",
            receipt.get("retry") is False
            and receipt.get("schemaVersion") == tool.SCHEMA,
            receipt))

    # CLI smoke: message arg and stdin both emit the JSON receipt
    proc = subprocess.run(
        [sys.executable, "-B", str(ROOT / "scripts" /
                                    "devin_usage_limit_receipt.py"),
         "HTTP 429 Too Many Requests"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(ROOT))
    try:
        payload = json.loads(proc.stdout.strip().splitlines()[0])
    except (json.JSONDecodeError, IndexError):
        payload = {"parse_error": proc.stdout[:160],
                   "stderr": proc.stderr[:160]}
    cases.append(("cli-arg http_429",
                  proc.returncode == 0
                  and payload.get("reason") == "http_429"
                  and payload.get("retry") is False,
                  payload))
    proc = subprocess.run(
        [sys.executable, "-B", str(ROOT / "scripts" /
                                    "devin_usage_limit_receipt.py"), "-"],
        input="usage limit reached for this window",
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(ROOT))
    try:
        payload = json.loads(proc.stdout.strip().splitlines()[0])
    except (json.JSONDecodeError, IndexError):
        payload = {"parse_error": proc.stdout[:160],
                   "stderr": proc.stderr[:160]}
    cases.append(("cli-stdin usage_limit",
                  proc.returncode == 0
                  and payload.get("reason") == "usage_limit"
                  and payload.get("retry") is False,
                  payload))

    failed = [n for n, ok, _ in cases if not ok]
    for name, ok, out in cases:
        print(f"{'PASS' if ok else 'FAIL'} {name} :: "
              f"{json.dumps(out, ensure_ascii=False)[:140]}")
    print(f"{len(cases) - len(failed)}/{len(cases)} cases behaved")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
