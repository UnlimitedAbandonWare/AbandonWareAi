# -*- coding: utf-8 -*-
"""proctree impl-3 CLI.

Usage:
  python -B run.py --case <crash|zombie|timeout|permission|schema>
                   --fixture <path> --out <dir> --timeout-ms <int>
  python -B run.py --live --out <dir> [--timeout-ms 800]

항상 <out>/result.json 을 쓰고 처리된 케이스는 exit 0;
인터프리터 자체가 죽는 경우만 nonzero.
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
        doc = lib.run_live_mode(args) if args.live else lib.run_fixture_mode(args)
    except Exception as exc:  # 내부 실패여도 result.json 은 남긴다
        doc = lib.new_result(args.case or "")
        doc["errors"].append(lib.issue("crash", f"impl internal error: {type(exc).__name__}"))
        doc["error_class"] = "crash"
        doc["message"] = doc["errors"][0]["message"]
    doc["meta"]["elapsed_ms"] = int((time.perf_counter() - t0) * 1000)
    (out_dir / "result.json").write_text(
        json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
