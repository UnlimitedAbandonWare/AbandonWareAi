#!/usr/bin/env python3
"""Digest C:\\Users\\nninn\\grokbot-tools\\fleet\\tf\\fallback-ledger.jsonl.

Prints: entry count, per-reason / per-action counts, per-root fallback
chains (from -> to -> ...), and the 10 most recent entries.
Usage: python -B tf_ledger_digest.py [--ledger PATH]
Missing ledger file -> prints 'no ledger' and exits 0.
"""
import argparse
import json
import os
import sys
from collections import Counter, defaultdict

DEFAULT_LEDGER = r"C:\Users\nninn\grokbot-tools\fleet\tf\fallback-ledger.jsonl"


def _reconfigure_stdout():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def load_entries(path):
    entries, skipped = [], 0
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                skipped += 1
                continue
            if isinstance(obj, dict):
                entries.append(obj)
            else:
                skipped += 1
    return entries, skipped


def root_chains(entries):
    """Link from->to edges (in file order) into chains for one root."""
    edges = [(str(e.get("from", "?")), str(e.get("to", "?"))) for e in entries]
    tos = {t for _, t in edges}
    adj = defaultdict(list)
    for i, (f, _t) in enumerate(edges):
        adj[f].append(i)
    used = [False] * len(edges)
    chains = []
    for i, (f, _t) in enumerate(edges):
        if used[i] or f in tos:
            continue
        chain, cur = [f], f
        while True:
            nxt = next((j for j in adj.get(cur, ()) if not used[j]), None)
            if nxt is None:
                break
            used[nxt] = True
            cur = edges[nxt][1]
            chain.append(cur)
        chains.append(chain)
    for i, (f, t) in enumerate(edges):
        if not used[i]:
            chains.append([f, t])
            used[i] = True
    return chains


def main(argv=None):
    ap = argparse.ArgumentParser(description="Digest tf fallback-ledger.jsonl")
    ap.add_argument("--ledger", default=DEFAULT_LEDGER,
                    help="path to fallback-ledger.jsonl")
    args = ap.parse_args(argv)
    _reconfigure_stdout()
    if not os.path.isfile(args.ledger):
        print("no ledger")
        return 0

    entries, skipped = load_entries(args.ledger)
    print("ledger: %s" % args.ledger)
    print("entries: %d (skipped: %d)" % (len(entries), skipped))

    print("by reason:")
    for k, v in Counter(str(e.get("reason", "?")) for e in entries).most_common():
        print("  %s: %d" % (k, v))
    print("by action:")
    for k, v in Counter(str(e.get("action", "?")) for e in entries).most_common():
        print("  %s: %d" % (k, v))

    by_root = defaultdict(list)
    for e in entries:
        by_root[str(e.get("root", "?"))].append(e)
    print("chains by root:")
    for root in sorted(by_root):
        for chain in root_chains(by_root[root]):
            print("  %s: %s" % (root, " -> ".join(chain)))

    print("recent %d:" % min(10, len(entries)))
    for e in entries[-10:]:
        print("  %s | %s | %s -> %s | reason=%s | action=%s" % (
            e.get("at", "?"), e.get("runId", "?"),
            e.get("from", "?"), e.get("to", "?"),
            e.get("reason", "?"), e.get("action", "?")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
