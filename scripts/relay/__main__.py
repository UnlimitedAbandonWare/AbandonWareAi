"""relay CLI — python -B -m scripts.relay <ingest|triage|brief|status|close>.

Stdlib only. Config: configs/relay/agents.yaml (JSON-compatible).
State:    data/agent-relay/{inbox.jsonl,queue.jsonl,closes.jsonl,BOARD.md,briefs/}.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from scripts.relay import brief, close, core, ingest, status, triage
else:
    from . import brief, close, core, ingest, status, triage


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="scripts.relay", description=__doc__)
    p.add_argument("--root", default=str(core.ROOT))
    p.add_argument("--config", default=None, help="override agents.yaml path")
    sub = p.add_subparsers(dest="cmd", required=True)
    pi = sub.add_parser("ingest", help="scan adapter outputs -> inbox.jsonl")
    pi.add_argument("--agent", default=None, help="only this adapter")
    sub.add_parser("triage", help="inbox -> role/owner queue.jsonl")
    pb = sub.add_parser("brief", help="render + lint + handoff one item")
    pb.add_argument("id", help="queue id (relay-*) or source_item id")
    sub.add_parser("status", help="write BOARD.md with lease verdicts")
    pc = sub.add_parser("close", help="mark item done; PARTIAL x3 escalates")
    pc.add_argument("id")
    pc.add_argument("--evidence", required=True, help="evidence path")
    pc.add_argument("--result", default="DONE",
                    choices=["DONE", "PARTIAL", "HOLD", "BLOCKED"])
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    root = Path(args.root).resolve()
    cfg = core.load_config(root, args.config)
    if args.cmd == "ingest":
        return core.emit(ingest.cmd_ingest(root, cfg, args.agent))
    if args.cmd == "triage":
        return core.emit(triage.cmd_triage(root, cfg))
    if args.cmd == "brief":
        result, code = brief.cmd_brief(root, cfg, args.id)
        return core.emit(result, code)
    if args.cmd == "status":
        return core.emit(status.cmd_status(root, cfg))
    if args.cmd == "close":
        result, code = close.cmd_close(root, cfg, args.id, args.evidence, args.result)
        return core.emit(result, code)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
