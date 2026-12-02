#!/usr/bin/env python3
"""Mock latency benchmark for NovaFocus Fold early-sentence streaming.

Measures the provider -> Fold first-useful latency contract without paid API
calls or physical devices:

  * firstProviderDeltaMs  - ms from request start to first provider delta
  * firstUsefulPublishedMs- ms from request start to first useful sentence
  * terminalMs            - ms from request start to terminal completion
  * sequence dedupe       - cumulative/replayed snapshots append once

Input modes (mutually exclusive):
  --dry-run / --simulate   built-in deterministic synthetic stream (default)
  --events <file.json>     [{"tMs":int,"event":str,"seq":int?,"text":str?}...]
  --sse-file <path>        raw SSE capture ("event:"/"data:" lines; arrival
                           time from data.atMs or first column "ms|line")

Repeat the capture flag once per request from the same comparison group.
The receipt includes nearest-rank p50/p95 for valid samples and counts every
invalid sample. The existing per-request metrics describe the first capture.

Output: data/agent-handoff/devin/BENCHMARK_FOCUS_FOLD_LATENCY.json
(override with --out). Exit 0 on success, 2 on parse/contract failure.

Device/real-provider measurement is out of scope here: this tool only turns an
observed or simulated event stream into receipt metrics. NOT_RUN for Fold6 /
lens hardware is declared by the caller, not by this script.
"""

from __future__ import annotations

import argparse
import json
from math import ceil, isfinite
import sys
import time
from pathlib import Path

SCHEMA = "awx.benchmark-focus-fold-latency.v1"
DEFAULT_OUT = "data/agent-handoff/devin/BENCHMARK_FOCUS_FOLD_LATENCY.json"

# Event vocabulary: names match the display-focus-flow.js contract and the
# NovaFocus provider stream seam. Extra names are preserved, not fatal.
EV_PROVIDER_DELTA = "provider_delta"      # raw model delta (cumulative text)
EV_FIRST_USEFUL = "first_useful"          # first complete sentence boundary
EV_FIRST_VISIBLE = "first_visible"        # first painted unit on the surface
EV_PRESENTATION_DONE = "presentation_done"  # display queue drained
EV_TERMINAL = "terminal"                  # provider stream finished
TERMINAL_ALIASES = {EV_TERMINAL, "done", "complete"}
REQUIRED_TIMINGS = ("firstProviderDeltaMs", "firstUsefulPublishedMs", "terminalMs")


def load_events_file(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(data, dict):
        data = data.get("events", [])
    if not isinstance(data, list):
        raise ValueError("events file must be a JSON array or {events:[...]}")
    out = []
    for i, row in enumerate(data):
        if not isinstance(row, dict) or "tMs" not in row or "event" not in row:
            raise ValueError(f"event[{i}] missing tMs/event")
        out.append(dict(row))
    return out


def load_sse_file(path: Path) -> list[dict]:
    """Parse a raw SSE capture into the canonical event list.

    Read arrival time from a leading `ms|` prefix or JSON `atMs`/`tMs`.
    A missing time stays unknown for that event.
    """
    events: list[dict] = []
    pending_name = None
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if not line or line.startswith(":"):
            continue
        arrival = None
        if "|" in line and line.split("|", 1)[0].strip().isdigit():
            arrival_s, line = line.split("|", 1)
            arrival = int(arrival_s.strip())
        if line.startswith("event:"):
            pending_name = line[6:].strip()
            continue
        if line.startswith("data:"):
            payload = line[5:].strip()
            row = {"event": pending_name or "message"}
            pending_name = None
            try:
                body = json.loads(payload)
                if isinstance(body, dict):
                    row.update(body)
            except json.JSONDecodeError:
                row["text"] = payload
            if arrival is not None:
                row["tMs"] = arrival
            elif "tMs" not in row:
                row["tMs"] = row.get("atMs")
            events.append(row)
    return events


def synthetic_events() -> list[dict]:
    """Deterministic mock stream mirroring the Codex patch contract.

    Provider emits cumulative snapshots (each `text` is the full answer so
    far). One seq is replayed to prove dedupe. First useful sentence boundary
    lands before terminal. All times are ms since request start.
    """
    full = "노바 포커스 스트리밍 첫 문장입니다. 두 번째 문장이 이어집니다. 마지막 문장입니다."
    events = [
        {"tMs": 0, "event": "request_start"},
        {"tMs": 412, "event": EV_PROVIDER_DELTA, "seq": 1, "text": full[:18]},
        {"tMs": 486, "event": EV_PROVIDER_DELTA, "seq": 2, "text": full[:33]},
        {"tMs": 486, "event": EV_PROVIDER_DELTA, "seq": 2, "text": full[:33], "replayed": True},
        {"tMs": 560, "event": EV_FIRST_USEFUL, "seq": 2, "graphemes": 17},
        {"tMs": 575, "event": EV_FIRST_VISIBLE, "seq": 2},
        {"tMs": 698, "event": EV_PROVIDER_DELTA, "seq": 3, "text": full[:52]},
        {"tMs": 940, "event": EV_PROVIDER_DELTA, "seq": 4, "text": full},
        {"tMs": 940, "event": EV_TERMINAL, "seq": 4, "status": "completed"},
        {"tMs": 940 + len(full) * 80, "event": EV_PRESENTATION_DONE, "seq": 4},
    ]
    return events


def compute_metrics(events: list[dict]) -> dict:
    """Measure a single request, preserving unknown or out-of-order timing."""
    seen_delta_seqs: set = set()
    all_seqs: set = set()
    applied_text_len = 0
    dedupe_dropped = 0
    first_times = {}
    provider_deltas = 0
    for e in events:
        name = e.get("event")
        t = e.get("tMs")
        if (e.get("tMsEstimated") or type(t) not in (int, float)
                or t < 0 or (type(t) is float and not isfinite(t))):
            t = None
        seq = e.get("seq")
        if seq is not None:
            all_seqs.add(seq)
        if name == EV_PROVIDER_DELTA:
            provider_deltas += 1
            if seq is not None:
                if seq in seen_delta_seqs:
                    dedupe_dropped += 1  # replayed cumulative delta must not re-append
                    continue
                seen_delta_seqs.add(seq)
            applied_text_len += len(e.get("text") or "")
            first_times.setdefault(EV_PROVIDER_DELTA, t)
        elif name in (EV_FIRST_USEFUL, EV_FIRST_VISIBLE, EV_PRESENTATION_DONE):
            first_times.setdefault(name, t)
        elif name in TERMINAL_ALIASES:
            first_times.setdefault(EV_TERMINAL, t)
    ttft = first_times.get(EV_PROVIDER_DELTA)
    useful = first_times.get(EV_FIRST_USEFUL)
    terminal = first_times.get(EV_TERMINAL)
    monotonic = None not in (ttft, useful, terminal) and ttft <= useful <= terminal
    return {
        "firstProviderDeltaMs": ttft,
        "firstUsefulPublishedMs": useful,
        "firstVisibleMs": first_times.get(EV_FIRST_VISIBLE),
        "terminalMs": terminal,
        "presentationDoneMs": first_times.get(EV_PRESENTATION_DONE),
        "providerToUsefulMs": (useful - ttft) if ttft is not None and useful is not None else None,
        "usefulToTerminalMs": (terminal - useful) if useful is not None and terminal is not None else None,
        "providerDeltaCount": provider_deltas,
        "sequenceDedupe": {
            "distinctSeqs": len(all_seqs),
            "distinctDeltaSeqs": len(seen_delta_seqs),
            "replayedDeltasDropped": dedupe_dropped,
            "appliedDeltaChars": applied_text_len,
        },
        "ordering": {"usefulBeforeTerminal": monotonic},
    }


def _sample_summary(runs: list[dict]) -> dict:
    valid = [run for run in runs if run["ordering"]["usefulBeforeTerminal"]]
    summary = {"sampleCount": len(runs), "validCount": len(valid), "invalidCount": len(runs) - len(valid)}
    for key in REQUIRED_TIMINGS:
        values = sorted(run[key] for run in valid)
        summary[key] = {
            "p50": values[ceil(len(values) * 0.50) - 1] if values else None,
            "p95": values[ceil(len(values) * 0.95) - 1] if values else None,
        }
    return summary


def _file_identity(path: Path) -> tuple:
    info = path.stat()
    return (info.st_dev, info.st_ino) if info.st_ino else (path.resolve(),)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--dry-run", action="store_true", help="synthetic stream (default)")
    src.add_argument("--simulate", action="store_true", help="alias of --dry-run")
    src.add_argument("--events", type=Path, action="append", help="JSON event array, repeat once per request")
    src.add_argument("--sse-file", type=Path, action="append", help="raw SSE capture, repeat once per request")
    ap.add_argument("--out", type=Path, default=Path(DEFAULT_OUT))
    ap.add_argument("--runs", type=int, default=1, help="dry-run repetitions")
    args = ap.parse_args()

    paths = args.events or args.sse_file
    if paths:
        load_capture = load_events_file if args.events else load_sse_file
        mode = "events-file" if args.events else "sse-capture"
        try:
            identities = {_file_identity(path) for path in paths}
            if len(identities) != len(paths) or args.runs > 1:
                ap.error("each capture must be supplied once; --runs is for synthetic data")
            if args.out.exists() and _file_identity(args.out) in identities:
                ap.error("the output must be distinct from each capture")
            runs = []
            event_count = 0
            for path in paths:
                capture = load_capture(path)
                event_count += len(capture)
                runs.append(compute_metrics(capture))
        except (OSError, ValueError):
            ap.error("a capture file is unreadable or invalid")
    else:
        mode = "synthetic"
        capture = synthetic_events()
        event_count = len(capture)
        runs = [compute_metrics(capture) for _ in range(max(1, args.runs))]

    metrics = dict(runs[0])
    if not paths and len(runs) > 1:
        metrics["runCount"] = len(runs)
        metrics["runsIdentical"] = all(r == runs[0] for r in runs)

    summary = _sample_summary(runs)
    ok = summary["invalidCount"] == 0
    receipt = {
        "schemaVersion": SCHEMA,
        "generatedAtUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "mode": mode,
        "eventCount": event_count,
        "metrics": metrics,
        "sampleSummary": summary,
        "verdict": "PASS" if ok else "FAIL",
        "scope": {
            "paidApiCalls": 0,
            "productSourceDiff": 0,
            "deviceE2E": "NOT_RUN",
            "note": "mock/receipt metrics only; Fold6+ lens hardware measurement remains NOT_RUN",
        },
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"verdict": receipt["verdict"], "out": str(args.out),
                      "ttft": metrics["firstProviderDeltaMs"],
                      "firstUseful": metrics["firstUsefulPublishedMs"],
                      "terminal": metrics["terminalMs"]}, ensure_ascii=False))
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
