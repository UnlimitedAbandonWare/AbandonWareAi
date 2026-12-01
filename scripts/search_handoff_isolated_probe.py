"""Isolated handoff self-test. Does not bind 18180 or enable the public Grok flag."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRIDGE = ROOT / "main" / "java" / "com" / "example" / "lms" / "agent" / "search" / "GrokCliSearchBridge.java"
CHAIN = ROOT / "main" / "java" / "com" / "example" / "lms" / "agent" / "search" / "SearchFallbackChain.java"


def self_test() -> int:
    bridge = BRIDGE.read_text(encoding="utf-8")
    chain = CHAIN.read_text(encoding="utf-8")
    if "grok_public_disabled" not in bridge:
        return 1
    if "usableAdapter" not in bridge or "return false" not in bridge:
        return 1
    if "ProcessBuilder" in bridge or "HttpClient" in bridge or "Socket" in bridge:
        return 1
    if "quotaOnly" not in chain or "usableAdapter()" not in chain:
        return 1
    if "SearchFallbackChain(Backends backends, CliSearchBridge cli" not in chain:
        return 1
    return 0


def main(argv: list[str]) -> int:
    if argv == ["--self-test"]:
        code = self_test()
        print("SELF_TEST", "PASS" if code == 0 else "FAIL")
        return code
    print("refusing to bind 18180; use --self-test")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
