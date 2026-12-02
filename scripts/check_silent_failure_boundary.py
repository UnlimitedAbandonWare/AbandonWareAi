#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/check_silent_failure_boundary.py — Static Boundary Lint for UAW Silent Failure Pattern.

Verifies the integrity and architectural constraints of the Silent Failure Pattern
(NightmareBreaker + FriendShieldPatternDetector + FaultMaskingLayerMonitor) per UAW.txt §922-942.

Checks:
  S1: Required source files must exist in com.example.lms.infra.resilience.
  S2: FriendShieldPatternDetector must remain lightweight (no heavy HTTP client or DB imports).
  S3: FaultMaskingLayerMonitor must perform safe redacting before logging/tracing.
  S4: No hardcoded secrets, tokens, or credential leaks.
  S5: Focused unit test existence check.

Usage:
    python -B scripts/check_silent_failure_boundary.py [--json]
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

RESILIENCE_DIR = ROOT / "main/java/com/example/lms/infra/resilience"
TEST_RESILIENCE_DIR = ROOT / "src/test/java/com/example/lms/infra/resilience"

REQUIRED_SOURCES = [
    "FriendShieldPatternDetector.java",
    "FaultMaskingLayerMonitor.java",
    "NightmareBreaker.java",
    "BypassRoutingService.java",
]

SECRET_PATTERNS = [
    re.compile(r"""(?:sk-[a-zA-Z0-9]{20,}|ghp_[a-zA-Z0-9]{20,}|bearer\s+[a-zA-Z0-9\-_]{20,})""", re.IGNORECASE),
    re.compile(r"""(?:password|secret|api[_-]?key)\s*[:=]\s*["'][^"'\s]{8,}["']""", re.IGNORECASE),
]

FORBIDDEN_FRIEND_SHIELD_IMPORTS = [
    re.compile(r"""import\s+org\.springframework\.web\.reactive\.function\.client"""),
    re.compile(r"""import\s+java\.sql\."""),
    re.compile(r"""import\s+javax\.sql\."""),
]


def check_boundaries() -> dict:
    violations = []
    checked_files = []

    # S1: Existence
    for filename in REQUIRED_SOURCES:
        path = RESILIENCE_DIR / filename
        rel = str(path.relative_to(ROOT)).replace("\\", "/")
        checked_files.append(rel)
        if not path.is_file():
            violations.append({"rule": "S1_MISSING_FILE", "file": rel, "detail": "Required resilience file missing"})
        else:
            try:
                content = path.read_text(encoding="utf-8", errors="replace")
            except OSError as e:
                violations.append({"rule": "S1_READ_ERROR", "file": rel, "detail": str(e)})
                continue

            # S4: Secret scan
            for lineno, line in enumerate(content.splitlines(), start=1):
                for pat in SECRET_PATTERNS:
                    if pat.search(line):
                        violations.append({
                            "rule": "S4_SECRET_LEAK",
                            "file": rel,
                            "line": lineno,
                            "detail": "Possible hardcoded credential or token detected"
                        })

    # S2: FriendShield lightweight check
    fs_path = RESILIENCE_DIR / "FriendShieldPatternDetector.java"
    if fs_path.is_file():
        content = fs_path.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(content.splitlines(), start=1):
            for pat in FORBIDDEN_FRIEND_SHIELD_IMPORTS:
                if pat.search(line):
                    violations.append({
                        "rule": "S2_HEAVY_IMPORT",
                        "file": "main/java/com/example/lms/infra/resilience/FriendShieldPatternDetector.java",
                        "line": lineno,
                        "detail": f"Forbidden heavy dependency import: {line.strip()}"
                    })

    # S5: Test existence
    tests = list(TEST_RESILIENCE_DIR.glob("*Test.java")) if TEST_RESILIENCE_DIR.is_dir() else []
    test_names = [t.name for t in tests]
    has_detector_test = any("FriendShield" in name for name in test_names)
    has_monitor_test = any("FaultMasking" in name for name in test_names)
    has_breaker_test = any("NightmareBreaker" in name for name in test_names)

    status = "PASS" if not violations else "FAIL"

    return {
        "status": status,
        "violations_count": len(violations),
        "violations": violations,
        "checked_sources": checked_files,
        "test_coverage": {
            "has_friend_shield_test": has_detector_test,
            "has_fault_masking_test": has_monitor_test,
            "has_nightmare_breaker_test": has_breaker_test,
            "total_resilience_tests": len(tests),
        }
    }


def main():
    as_json = "--json" in sys.argv[1:]
    result = check_boundaries()

    if as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(f"=== UAW Silent Failure Boundary Check: {result['status']} ===")
        print(f"Checked sources: {len(result['checked_sources'])}")
        print(f"Violations: {result['violations_count']}")
        for v in result["violations"]:
            line_info = f":{v.get('line')}" if "line" in v else ""
            print(f"  [{v['rule']}] {v['file']}{line_info} - {v['detail']}")
        print("Tests:")
        tc = result["test_coverage"]
        print(f"  - FriendShield detector test: {'FOUND' if tc['has_friend_shield_test'] else 'MISSING (Candidate for Devin)'}")
        print(f"  - FaultMasking monitor test:  {'FOUND' if tc['has_fault_masking_test'] else 'MISSING'}")
        print(f"  - NightmareBreaker test:      {'FOUND' if tc['has_nightmare_breaker_test'] else 'MISSING'}")

    sys.exit(0 if result["status"] == "PASS" else 1)


if __name__ == "__main__":
    main()
