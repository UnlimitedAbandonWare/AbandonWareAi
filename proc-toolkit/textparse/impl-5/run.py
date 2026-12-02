# -*- coding: utf-8 -*-
"""textparse impl-5 CLI.

Usage:
  python -B run.py --case <crash|zombie|timeout|permission|schema>
                   --fixture <path> --out <dir> --timeout-ms <int>
  python -B run.py --live --out <dir> [--timeout-ms 800]

Always writes <out>/result.json and <out>/snapshot.tsv (atomic temp+replace);
exits 0 for every handled case. When fixture hang_ms > timeout-ms it emits a
timeout error immediately instead of sleeping.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lib  # noqa: E402


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--case", default="")
    p.add_argument("--fixture", default="")
    p.add_argument("--out", required=True)
    p.add_argument("--timeout-ms", type=int, default=800)
    p.add_argument("--live", action="store_true")
    args = p.parse_args(argv)

    t0 = time.perf_counter()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        if args.live:
            doc = lib.run_live(out_dir)
        else:
            doc = lib.run_fixture_case(args.case, args.fixture, out_dir, args.timeout_ms)
    except Exception as exc:
        # result.json must still be written even on an internal bug
        doc = lib.new_result(args.case or "")
        doc["errors"].append(lib.issue("crash", f"impl internal error: {type(exc).__name__}"))
        doc["error_class"] = "crash"
        doc["message"] = doc["errors"][0]["message"]
        try:
            lib.write_snapshot(out_dir, [])
        except Exception:
            pass
    doc["meta"]["elapsed_ms"] = int((time.perf_counter() - t0) * 1000)
    lib.atomic_write_text(out_dir / "result.json",
                          json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
