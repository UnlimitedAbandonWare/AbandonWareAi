#!/usr/bin/env python3
"""ExtremeZTrigger 32-condition matrix simulation runner.

Mirrors the decision semantics of:
  - main/java/com/example/lms/service/rag/burst/ExtremeZTrigger.java
  - main/java/com/example/lms/orchestration/StrategyConflictResolver.java

Thresholds are anchored at runtime by parsing ExtremeZProperties.java defaults
(minBaseDocs, minAuthority, contradictionThreshold). If the source cannot be
parsed, the runner fails soft to the documented defaults and reports the
anchor as degraded rather than skipping verification.

Signal semantics (Java truth):
  lowRecall     = max(0, baseDocCount) < minBaseDocs
  lowAuthority  = clamp01(authorityScore) < minAuthority
  contradiction = clamp01(contradictionScore) >= contradictionThreshold
                  && raw contradictionScore > 0.0   (raw NaN/Inf semantics kept)
  urgency       = isUrgentQuery(query)   (keyword containment, enabled assumed)
  highRiskTail  = input flag

Resolver priority (StrategyConflictResolver.resolve):
  lowRecall -> EXTREMEZ
  else highRiskTail -> HYPERNOVA
  else (lowAuthority || contradiction) -> OVERDRIVE
  else NORMAL
  urgency on a NORMAL plan upgrades it to EXTREMEZ (withUrgency).
  activated = primaryMode != NORMAL

Exit 0 = every matrix + fail-soft scenario matches its declared expectation.
"""
from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURE_PATH = ROOT / "scripts" / "fixtures" / "extremez" / "trigger_scenarios.json"
PROPS_JAVA = (
    ROOT / "main" / "java" / "com" / "example" / "lms" / "service" / "rag" / "burst" / "ExtremeZProperties.java"
)

URGENCY_HINTS = [
    "지금 당장", "당장", "긴급", "즉시", "서둘러",
    "urgent", "urgency", "asap", "immediately", "emergency", "right now",
]

DEFAULT_THRESHOLDS = {"minBaseDocs": 3, "minAuthority": 0.45, "contradictionThreshold": 0.60}
SIGNAL_ORDER = ["lowRecall", "lowAuthority", "contradiction", "urgency", "highRiskTail"]


def anchor_thresholds() -> tuple[dict, bool]:
    """Parse ExtremeZProperties.java field initializers; fail soft to defaults."""
    th = dict(DEFAULT_THRESHOLDS)
    try:
        src = PROPS_JAVA.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return th, False
    m_docs = re.search(r"private int minBaseDocs = (\d+);", src)
    m_auth = re.search(r"private double minAuthority = ([\d.eE+-]+)d?;", src)
    m_con = re.search(r"private double contradictionThreshold = ([\d.eE+-]+)d?;", src)
    ok = bool(m_docs and m_auth and m_con)
    if m_docs:
        th["minBaseDocs"] = int(m_docs.group(1))
    if m_auth:
        th["minAuthority"] = float(m_auth.group(1))
    if m_con:
        th["contradictionThreshold"] = float(m_con.group(1))
    return th, ok


def clamp01(value) -> float:
    """Mirror of ExtremeZTrigger.clamp01: NaN/Inf/non-numeric -> 0.0, else [0,1]."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.0
    if math.isnan(v) or math.isinf(v):
        return 0.0
    return max(0.0, min(1.0, v))


def raw_float(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def is_urgent_query(query) -> bool:
    if not isinstance(query, str) or not query.strip():
        return False
    lower = query.lower()
    return any(hint in lower for hint in URGENCY_HINTS)


def simulate(inputs: dict, th: dict) -> dict:
    """Reproduce ExtremeZTrigger.evaluate + StrategyConflictResolver.resolve."""
    query = inputs.get("query")
    docs = raw_float(inputs.get("docs"), 0.0)
    base_docs = max(0, int(docs)) if not (math.isnan(docs) or math.isinf(docs)) else 0
    authority_raw = raw_float(inputs.get("authority"), 0.0)
    contra_raw = raw_float(inputs.get("contra"), 0.0)
    high_risk_tail = bool(inputs.get("highRiskTail", False))

    low_recall = base_docs < th["minBaseDocs"]
    low_authority = clamp01(authority_raw) < th["minAuthority"]
    contradiction = clamp01(contra_raw) >= th["contradictionThreshold"] and contra_raw > 0.0
    urgency = is_urgent_query(query)

    # StrategyConflictResolver.resolve: EXTREMEZ > HYPERNOVA > OVERDRIVE > NORMAL
    if low_recall:
        mode = "EXTREMEZ"
    elif high_risk_tail:
        mode = "HYPERNOVA"
    elif low_authority or contradiction:
        mode = "OVERDRIVE"
    else:
        mode = "NORMAL"

    # ExtremeZTrigger.withUrgency: NORMAL + urgent query -> EXTREMEZ
    if urgency and mode == "NORMAL":
        mode = "EXTREMEZ"

    activated = mode != "NORMAL"
    return {
        "primaryMode": mode,
        "mode": "EXTREMEZ_BURST" if activated else "NORMAL",
        "activated": activated,
        "signals": {
            "lowRecall": low_recall,
            "lowAuthority": low_authority,
            "contradiction": contradiction,
            "urgency": urgency,
            "highRiskTail": high_risk_tail,
        },
    }


def check_case(case: dict, th: dict) -> list[str]:
    """Return list of mismatch messages (empty = PASS). Never raises."""
    errs: list[str] = []
    cid = case.get("id", "<no-id>")
    inputs = case.get("inputs", {})
    try:
        got = simulate(inputs, th)
    except Exception as exc:  # simulation must be fail-soft itself
        return [f"{cid}: simulate raised {type(exc).__name__}: {exc}"]

    declared = case.get("signals", {})
    for sig in SIGNAL_ORDER:
        if sig in declared and declared[sig] != got["signals"][sig]:
            errs.append(f"{cid}: signal {sig} declared={declared[sig]} derived={got['signals'][sig]}")
        if sig not in declared:
            errs.append(f"{cid}: signal {sig} missing from fixture declaration")

    if got["primaryMode"] != case.get("expectedPrimaryMode"):
        errs.append(f"{cid}: primaryMode expected={case.get('expectedPrimaryMode')} got={got['primaryMode']}")
    if got["mode"] != case.get("expectedMode"):
        errs.append(f"{cid}: mode expected={case.get('expectedMode')} got={got['mode']}")
    if got["activated"] != case.get("expectedActivated"):
        errs.append(f"{cid}: activated expected={case.get('expectedActivated')} got={got['activated']}")
    return errs


def main() -> int:
    if not FIXTURE_PATH.is_file():
        print(f"FAIL: fixture not found at {FIXTURE_PATH}", file=sys.stderr)
        return 1
    try:
        data = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"FAIL: fixture parse error: {exc}", file=sys.stderr)
        return 1

    th, anchored = anchor_thresholds()
    print("=== ExtremeZTrigger 32-condition matrix simulation ===")
    print(
        f"  thresholds (anchor={'ExtremeZProperties.java' if anchored else 'DEFAULTS-degraded'}): "
        f"minBaseDocs={th['minBaseDocs']} minAuthority={th['minAuthority']} "
        f"contradictionThreshold={th['contradictionThreshold']}"
    )
    if not anchored:
        print("  WARN: could not parse ExtremeZProperties.java; using documented defaults", file=sys.stderr)

    # fixture-declared anchor must match live source values
    anchor_errs: list[str] = []
    decl_anchor = data.get("thresholdAnchor", {})
    for key in ("minBaseDocs", "minAuthority", "contradictionThreshold"):
        if key in decl_anchor and float(decl_anchor[key]) != float(th[key]):
            anchor_errs.append(f"anchor {key}: fixture={decl_anchor[key]} source={th[key]}")

    scenarios = data.get("scenarios", [])
    fail_soft = data.get("failSoftScenarios", [])

    # matrix completeness: exactly 32 unique signal tuples
    seen = {}
    for case in scenarios:
        sig = case.get("signals", {})
        key = tuple(bool(sig.get(s, False)) for s in SIGNAL_ORDER)
        seen.setdefault(key, []).append(case.get("id", "?"))

    matrix_errs: list[str] = []
    if len(scenarios) != 32:
        matrix_errs.append(f"scenario count {len(scenarios)} != 32")
    if len(seen) != 32:
        matrix_errs.append(f"unique signal tuples {len(seen)} != 32")
    for key, ids in seen.items():
        if len(ids) > 1:
            matrix_errs.append(f"duplicate signal tuple {key}: {ids}")

    print(f"\n-- matrix scenarios ({len(scenarios)}) --")
    passed = failed = 0
    for case in scenarios:
        errs = check_case(case, th)
        if errs:
            failed += 1
            for e in errs:
                print(f"  [FAIL] {e}", file=sys.stderr)
        else:
            passed += 1
            print(f"  [PASS] {case.get('id')} {case.get('bits','')}: {case.get('name')} -> {simulate(case.get('inputs', {}), th)['primaryMode']}")

    print(f"\n-- fail-soft scenarios ({len(fail_soft)}) --")
    fs_passed = fs_failed = 0
    for case in fail_soft:
        errs = check_case(case, th)
        if errs:
            fs_failed += 1
            for e in errs:
                print(f"  [FAIL] {e}", file=sys.stderr)
        else:
            fs_passed += 1
            print(f"  [PASS] {case.get('id')}: {case.get('name')}")

    for e in matrix_errs + anchor_errs:
        print(f"  [FAIL] {e}", file=sys.stderr)

    total_fail = failed + fs_failed + len(matrix_errs) + len(anchor_errs)
    total_pass = passed + fs_passed
    print(f"\nResult: {total_pass} PASSED, {total_fail} FAILED")
    return 0 if total_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
