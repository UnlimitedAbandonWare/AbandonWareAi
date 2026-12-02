"""Small reproducible precision/speed comparison; sanitized structural scan."""
import argparse
from collections import Counter
import json
from pathlib import Path
import statistics
import subprocess
import tempfile
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SG = HERE / ".venv/Scripts/ast-grep.exe"


def scan(paths, rule_filter=None):
    command = [str(SG), "scan", "--config", str(ROOT / ".ast-grep/sgconfig.yml"), "--json=compact"]
    if rule_filter:
        command += ["--filter", rule_filter]
    result = subprocess.run(command + [str(p) for p in paths], capture_output=True, text=True, encoding="utf-8")
    if result.returncode not in (0, 1):
        raise ValueError("structural-scan-failed")
    rows = json.loads(result.stdout or "[]")
    return {"status": "OBSERVED", "exit": result.returncode, "count": len(rows),
            "byRule": dict(Counter(r["ruleId"] for r in rows)),
            "findings": [{"rule": r["ruleId"], "file": r["file"],
                          "line": r["range"]["start"]["line"] + 1} for r in rows]}


def measure():
    with tempfile.TemporaryDirectory(prefix="tb-search-") as tmp:
        fixture = Path(tmp) / "Fixture.java"
        fixture.write_text('class Fixture { void run() {\n'
                           '// System.out.println("comment");\n'
                           'String text = "System.out.println(example)";\n'
                           'System.out.println("synthetic");\n} }\n', encoding="utf-8")
        sg, rg_times, sg_times = None, [], []
        rg_count = 0
        for _ in range(5):
            start = time.perf_counter()
            sg = scan([fixture], "system-out-candidate")
            sg_times.append((time.perf_counter() - start) * 1000)
            start = time.perf_counter()
            rg = subprocess.run(["rg", "--count", "--fixed-strings", "System.out.println", str(fixture)],
                                capture_output=True, text=True, check=True)
            rg_count = int(rg.stdout.strip())
            rg_times.append((time.perf_counter() - start) * 1000)
        return {"fixture": "one executable call plus comment/string decoys", "expected": 1,
                "sg": {"matches": sg["count"], "falsePositives": sg["count"] - 1,
                       "medianMs": round(statistics.median(sg_times), 3)},
                "rg": {"matches": rg_count, "falsePositives": rg_count - 1,
                       "medianMs": round(statistics.median(rg_times), 3)}, "runs": 5}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scan", action="store_true")
    args = ap.parse_args()
    print(json.dumps(scan([ROOT / "main/java"]) if args.scan else measure(), ensure_ascii=False))


if __name__ == "__main__":
    main()
