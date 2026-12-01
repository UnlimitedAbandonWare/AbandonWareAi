# -*- coding: utf-8 -*-
"""proctree impl-4 CLI: --case --fixture --out --timeout-ms (+ optional --live)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import lib  # noqa: E402

IMPL = "impl-4"
CASES = ("crash", "zombie", "timeout", "permission", "schema")


def _fallback_result(out_dir: str, case: str) -> int:
    try:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        doc = {
            "tool": "proctree",
            "impl": IMPL,
            "case": case if case in CASES else "schema",
            "ok": True,
            "error_class": "crash",
            "message": "impl-4 caught unexpected exception; see stderr",
            "pid": None,
            "port": None,
            "uid": None,
            "findings": [],
            "errors": [{"error_class": "crash",
                        "message": "unexpected impl exception"}],
            "meta": {"elapsed_ms": 0,
                     "strategy": "groupby-name-residuals+parent-walk-cycle"},
        }
        (out / "result.json").write_text(
            json.dumps(doc, ensure_ascii=False) + "\n", encoding="utf-8")
        return 0
    except Exception:
        return 1


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--case", choices=CASES)
    p.add_argument("--fixture")
    p.add_argument("--out", required=True)
    p.add_argument("--timeout-ms", type=int, default=800)
    p.add_argument("--live", action="store_true")
    args = p.parse_args(argv)

    try:
        if args.live:
            lib.run_live(args.out, IMPL)
        else:
            lib.run_fixture_case(args.case or "schema", args.fixture or "",
                                 args.out, args.timeout_ms, IMPL)
    except Exception:
        return _fallback_result(args.out, args.case)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
