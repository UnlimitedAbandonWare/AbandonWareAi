# -*- coding: utf-8 -*-
"""portscan impl-3 CLI.

사용: python -B run.py --case <case> --fixture <json> --out <dir> --timeout-ms <int>
      python -B run.py --live --out <dir>
항상 <out>/result.json 을 남기고, 케이스를 처리했으면(exr 포함) exit 0.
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
    p.add_argument("--case", default="schema")
    p.add_argument("--fixture")
    p.add_argument("--out", required=True)
    p.add_argument("--timeout-ms", type=int, default=800)
    p.add_argument("--live", action="store_true")
    args = p.parse_args(argv)

    t0 = time.perf_counter()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        if args.live:
            doc = lib.scan_live(args.timeout_ms)
        else:
            data = json.loads(Path(args.fixture).read_text(encoding="utf-8"))
            doc = lib.scan_fixture(args.case, data, args.timeout_ms)
        doc["meta"]["elapsed_ms"] = int((time.perf_counter() - t0) * 1000)
    except Exception as exc:  # 어떤 실패든 result.json 은 남긴다
        doc = lib.fallback_result(args.case, exc)
    (out_dir / "result.json").write_text(
        json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
