#!/usr/bin/env python3
"""bounded_output_filter.py — bound a command/pipe output stream by lines and bytes.

Pipe mode:
    <cmd> | python -B scripts/bounded_output_filter.py [--max-lines N] [--max-bytes N]

Command mode (stdout+stderr merged, child's exit code propagated):
    python -B scripts/bounded_output_filter.py [--max-lines N] [--max-bytes N] -- <cmd...>

Wrapper examples:
    PowerShell: python -B scripts/bounded_output_filter.py -- powershell -NoProfile -Command "Get-Content big.log"
    bash:       python -B scripts/bounded_output_filter.py -- bash -lc "cat big.log"

If the stream stays within both ceilings it passes through unchanged. On
overflow the filter emits the first 100 lines, a truncation notice with the
exact byte/line counts omitted, and the last 100 lines (each side is capped
at max_lines//2 when --max-lines < 200). Emitted bytes never exceed
--max-bytes: sections are trimmed on line boundaries, keeping a truncated
first line only when nothing else fits.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from collections import deque
from typing import Iterable, List, Tuple

TAG = b"[bounded_output_filter]"
TRIM_MARK = b"...[line-trimmed]"
HEAD_MARK = TAG + b" ...[head section trimmed to fit --max-bytes]\n"
TAIL_MARK = TAG + b" ...[tail section trimmed to fit --max-bytes]\n"


def _take(lines: List[bytes], budget: int) -> List[bytes]:
    """Return as many leading lines as fit inside budget bytes."""
    out: List[bytes] = []
    used = 0
    for line in lines:
        n = len(line)
        if used + n <= budget:
            out.append(line)
            used += n
            continue
        if not out and budget > len(TRIM_MARK) + 1:
            keep = budget - len(TRIM_MARK) - 1
            out.append(line[:keep].rstrip(b"\r\n") + TRIM_MARK + b"\n")
        break
    return out


def filter_lines(lines: Iterable[bytes], max_lines: int = 300, max_bytes: int = 32768) -> bytes:
    """Bound a byte-line stream to max_lines / max_bytes.

    Streams inside both ceilings pass through verbatim. Otherwise the output
    is: first `edge` lines, a TRUNCATED notice carrying the exact omitted
    line/byte counts, then the last `edge` lines, with edge = min(100,
    max_lines // 2). Returned bytes never exceed max_bytes.
    """
    max_lines = max(2, int(max_lines))
    max_bytes = max(64, int(max_bytes))
    edge = min(100, max_lines // 2)

    head: List[bytes] = []
    mid: List[bytes] = []
    tail: deque = deque(maxlen=edge)
    total_lines = 0
    total_bytes = 0
    overflow = False
    for line in lines:
        total_lines += 1
        total_bytes += len(line)
        if not overflow and (total_lines > max_lines or total_bytes > max_bytes):
            overflow = True
        if total_lines <= edge:
            head.append(line)
        elif not overflow and total_lines <= max_lines:
            mid.append(line)
        tail.append(line)

    if not overflow:
        return b"".join(head) + b"".join(mid)

    head_emit = list(head)
    tail_list = list(tail)
    tail_start = total_lines - len(tail_list) + 1  # 1-based index of first tail line
    tail_emit = tail_list[max(0, len(head_emit) - tail_start + 1):]

    omitted_lines = total_lines - len(head_emit) - len(tail_emit)
    omitted_bytes = (total_bytes
                     - sum(len(line) for line in head_emit)
                     - sum(len(line) for line in tail_emit))
    notice = (TAG + b" TRUNCATED: total %d lines / %d bytes; showing first %d "
              b"and last %d lines; omitted %d lines / %d bytes\n"
              % (total_lines, total_bytes, len(head_emit), len(tail_emit),
                 omitted_lines, omitted_bytes))

    out = b"".join(head_emit) + notice + b"".join(tail_emit)
    if len(out) <= max_bytes:
        return out
    if len(notice) >= max_bytes:
        return notice[:max_bytes]

    budget = max_bytes - len(notice) - len(HEAD_MARK) - len(TAIL_MARK)
    if budget < 0:
        return (b"".join(head_emit) + notice)[:max_bytes]
    h = _take(head_emit, budget // 2)
    t = _take(tail_emit, budget - sum(len(line) for line in h))
    out = b"".join(h)
    if len(h) < len(head_emit):
        out += HEAD_MARK
    out += notice + b"".join(t)
    if len(t) < len(tail_emit):
        out += TAIL_MARK
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--max-lines", type=int, default=300,
                    help="line ceiling before truncation kicks in (default 300)")
    ap.add_argument("--max-bytes", type=int, default=32768,
                    help="byte ceiling for emitted output (default 32768)")
    ap.add_argument("cmd", nargs=argparse.REMAINDER,
                    help="command to run, given after '--'")
    ns = ap.parse_args(argv)
    cmd = ns.cmd[1:] if ns.cmd[:1] == ["--"] else ns.cmd

    if cmd:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT)
        out = filter_lines(proc.stdout, ns.max_lines, ns.max_bytes)
        sys.stdout.buffer.write(out)
        sys.stdout.buffer.flush()
        return proc.wait()

    out = filter_lines(sys.stdin.buffer, ns.max_lines, ns.max_bytes)
    sys.stdout.buffer.write(out)
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
