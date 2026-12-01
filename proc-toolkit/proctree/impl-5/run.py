# -*- coding: utf-8 -*-
"""proctree impl-5 CLI: fixture-driven process-tree error normalizer."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib import analyze  # noqa: E402

VALID_CASES = ("crash", "zombie", "timeout", "permission", "schema")


def _write_result(out_dir, doc):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "result.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _live_fixture():
    import psutil

    procs = []
    for p in psutil.process_iter(["pid", "ppid", "name"]):
        try:
            info = p.info
            procs.append({
                "pid": info.get("pid"),
                "ppid": info.get("ppid") or 0,
                "name": info.get("name") or "?",
                "priority": None,
                "thread_count": p.num_threads() if p.is_running() else 0,
                "uid": None,
                "alive": p.is_running(),
            })
        except Exception:
            continue
    return {"case": "schema", "processes": procs, "connections": [], "hang_ms": 0,
            "access_denied_pids": [], "raw_errors": []}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", default="schema", choices=VALID_CASES)
    ap.add_argument("--fixture", default="")
    ap.add_argument("--out", required=True)
    ap.add_argument("--timeout-ms", type=int, default=800)
    ap.add_argument("--live", action="store_true")
    args = ap.parse_args(argv)

    t0 = time.perf_counter()
    try:
        if args.live:
            fixture = _live_fixture()
        else:
            fixture = json.loads(Path(args.fixture).read_text(encoding="utf-8-sig"))
        doc = analyze(fixture, args.case, args.timeout_ms, t0)
    except Exception as exc:  # impl must not die without result.json
        doc = {
            "tool": "proctree", "impl": "impl-5", "case": args.case, "ok": True,
            "error_class": "crash", "message": f"impl caught {type(exc).__name__}",
            "pid": None, "port": None, "uid": None, "findings": [],
            "errors": [{"error_class": "crash", "message": f"{type(exc).__name__}: {exc}"[:200],
                        "pid": None, "port": None, "uid": None}],
            "meta": {"elapsed_ms": int((time.perf_counter() - t0) * 1000), "strategy": "fail-safe"},
        }
    _write_result(args.out, doc)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
