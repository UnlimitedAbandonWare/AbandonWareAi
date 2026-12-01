# -*- coding: utf-8 -*-
"""textparse impl-1 CLI.

Usage:
  python -B run.py --case <crash|zombie|timeout|permission|schema>
                   --fixture <path> --out <dir> --timeout-ms <int>
  python -B run.py --live --out <dir> [--timeout-ms 800]

Always writes <out>/result.json (and <out>/snapshot.tsv) and exits 0 for
handled cases; nonzero only if the interpreter itself dies before writing.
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
        doc = lib.run_live_mode(args, out_dir) if args.live \
            else lib.run_fixture_mode(args, out_dir)
    except Exception as exc:  # result.json must exist even on internal failure
        doc = lib.new_result(args.case or "")
        doc["errors"].append(lib.issue("crash", f"impl internal error: {type(exc).__name__}"))
        doc["error_class"] = "crash"
        doc["message"] = doc["errors"][0]["message"]
        try:
            lib.write_snapshot(out_dir, [])
        except Exception:
            pass
    doc["meta"]["elapsed_ms"] = int((time.perf_counter() - t0) * 1000)
    (out_dir / "result.json").write_text(
        json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
