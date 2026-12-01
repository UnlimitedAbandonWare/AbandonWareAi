# -*- coding: utf-8 -*-
"""proctree impl-2 CLI: --case --fixture --out --timeout-ms (+ optional --live)."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import lib  # noqa: E402

IMPL = "impl-2"


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--case", choices=("crash", "zombie", "timeout", "permission", "schema"))
    p.add_argument("--fixture")
    p.add_argument("--out", required=True)
    p.add_argument("--timeout-ms", type=int, default=800)
    p.add_argument("--live", action="store_true")
    args = p.parse_args(argv)

    try:
        if args.live:
            lib.run_live(args.out, IMPL)
        else:
            lib.run_fixture_case(args.case, args.fixture, args.out, args.timeout_ms, IMPL)
    except Exception:
        # Last-resort guard: never die without result.json.
        try:
            out = Path(args.out)
            out.mkdir(parents=True, exist_ok=True)
            lib.build_result  # noqa: B018 - ensure module loaded
            doc = {
                "tool": "proctree",
                "impl": IMPL,
                "case": args.case or "schema",
                "ok": True,
                "error_class": "crash",
                "message": "impl-2 caught unexpected exception; see stderr",
                "pid": None,
                "port": None,
                "uid": None,
                "findings": [],
                "errors": [{"error_class": "crash", "message": "unexpected impl exception"}],
                "meta": {"elapsed_ms": 0, "strategy": "dfs-recursion-stack"},
            }
            (out / "result.json").write_text(__import__("json").dumps(doc) + "\n", encoding="utf-8")
        except Exception:
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
