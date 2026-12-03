#!/usr/bin/env python3
"""agent_obs_cli.py — Unified Agent Process & Command Observation CLI ('Common Eye').

Provides selective, cached, singleflight observation queries across Antigravity, Codex,
Devin, SOL, and managed demo-1 services without redundant full-process scans.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.orch.eye import query_eye, verify_post_restart  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

    parser = argparse.ArgumentParser(description="Unified Agent Common Observation CLI")
    sub = parser.add_subparsers(dest="view")

    for name in ("summary", "admission", "agent", "task", "port", "delta", "server-guard", "verify-restart"):
        p = sub.add_parser(name)
        p.add_argument("--id", default="", help="Agent, session, worker, or run ID filter")
        p.add_argument("--port", type=int, default=0, help="Target TCP port")
        p.add_argument("--since-seq", type=int, default=0, help="Baseline snapshotSeq for delta query")
        p.add_argument("--requester", default="agy-coordinator", help="Requester identity for server-guard")
        p.add_argument("--role", default="coordinator", choices=("worker", "coordinator"))
        p.add_argument("--ttl-ms", type=int, default=5000, help="Snapshot freshness TTL in ms")
        p.add_argument("--refresh", "--force-refresh", dest="refresh", action="store_true", help="Force live collection under singleflight lock")
        p.add_argument("--store-dir", default="", help="Optional snapshot store directory override")
        p.add_argument("--cap-bytes", type=int, default=3200, help="UTF-8 output budget")
        p.add_argument("--prior-pid", type=int, default=0, help="Prior PID for post-restart verification")
        p.add_argument("--prior-ticks", type=int, default=None, help="Prior FILETIME startTicks")
        p.add_argument("--expected-jar-sha256", default="", help="Expected build artifact SHA-256")
        p.add_argument("--compact", action="store_true", help="Single-line compact JSON")

    args = parser.parse_args(argv)
    view = args.view or "summary"
    if view == "verify-restart":
        out = verify_post_restart(
            args.port or 18180,
            prior_pid=args.prior_pid,
            prior_start_ticks=args.prior_ticks,
            repo_root=REPO_ROOT,
            expected_jar_sha256=args.expected_jar_sha256,
        )
    else:
        out = query_eye(
            view,
            target_id=getattr(args, "id", ""),
            port=getattr(args, "port", 0),
            since_seq=getattr(args, "since_seq", 0),
            requester=getattr(args, "requester", "agy-coordinator"),
            role=getattr(args, "role", "coordinator"),
            ttl_ms=getattr(args, "ttl_ms", 5000),
            force_refresh=bool(getattr(args, "refresh", False)),
            cap_bytes=getattr(args, "cap_bytes", 3200),
            repo_root=REPO_ROOT,
            store_dir=Path(args.store_dir) if getattr(args, "store_dir", "") else None,
        )

    if getattr(args, "compact", False):
        print(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
