#!/usr/bin/env python3
"""Synthetic 20-item, 30-round reproduction. No login or engine calls.

--input prints a fabricated fixture for engine_preparation.py --now 1800000000.
Default output is a NEW measurement, never an operational speedup claim.
"""
import copy
import hashlib
import json
from pathlib import Path
import statistics
import sys
import time

import engine_preparation as engine


def main(argv=None):
    parser = engine._SafeArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--input", action="store_true", help="print synthetic input only")
    try:
        args = parser.parse_args(argv)
    except ValueError:
        print(json.dumps({"schemaVersion": engine.SCHEMA, **engine._unknown("input_invalid")}))
        return 2
    root = args.root.resolve()
    sys.path.insert(0, str(root / "scripts"))
    import dot_tool_pick

    names = ("scripts/dot_tool_pick.py", "scripts/chatgpt_oauth_flow.py",
             "scripts/engine_preparation.py")
    sources = {name: (root / name).read_bytes() for name in names}
    request = {"tool": "oauth-check", "provider": "chatgpt_oauth",
               "account": "a" * 64, "session": "b" * 64,
               "generation": hashlib.sha256(sources[names[0]] + sources[names[1]]).hexdigest(),
               "scopes": ["resource.invoke"], "model": "gpt-6.2-sol", "mode": "chat"}
    now = 1800000000
    item = {"request": request, "evidence": {
        "binding": copy.deepcopy(request), "status": "valid",
        "proofKind": "session_validated", "checkedAt": now - 10,
        "expiresAt": now + 3600, "httpStatus": None}}
    items = [copy.deepcopy(item) for _ in range(20)]
    if args.input:
        print(json.dumps({"items": items}, indent=2))
        return 0

    rows = []
    for round_number in range(30):
        row = {"round": round_number}
        def before():
            routes = [dot_tool_pick.pick(root, "oauth") for _ in items]
            row["beforeRouteLookups"] = len(routes)
        def after():
            row["afterRouteLookups"] = 0
            def counted(tool):
                row["afterRouteLookups"] += 1
                return engine.existing_route(tool)
            result = engine.prepare_many(items, now, counted)
            if (result["evaluationCount"], result["reusedDecisions"]) != (1, 19) or any(
                    x["state"] != "READY" or x["executionAuthorized"] for x in result["decisions"]):
                raise RuntimeError("synthetic_contract_failed")
        calls = [("before", before), ("after", after)]
        if round_number % 2:
            calls.reverse()
        for name, call in calls:
            start = time.perf_counter_ns()
            call()
            row[name + "Ns"] = time.perf_counter_ns() - start
        rows.append(row)
    if any((root / name).read_bytes() != value for name, value in sources.items()):
        raise RuntimeError("source_changed_during_measurement")
    print(json.dumps({
        "scope": "synthetic preparation only; imports and fixture creation excluded",
        "executionStatus": "NOT_RUN", "proofProvenance": "SYNTHETIC_FIXTURE",
        "beforeMedianMs": statistics.median(x["beforeNs"] for x in rows) / 1e6,
        "afterMedianMs": statistics.median(x["afterNs"] for x in rows) / 1e6,
        "sourceSha256": {name: hashlib.sha256(value).hexdigest() for name, value in sources.items()},
        "rawRounds": rows,
    }, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
