# brief-send-gate — 지시서는 `fk send` 통과 후에만 보낸다

Applies to every PASTE_DEVIN/CODEX/GROK/AGY directive dispatch on this
checkout. Purpose: prevent the 2026-10-13 incident class (parallel edits on the
same file, downstream started before prerequisite DONE, same brief opened 3×).

## Rule

- A directive may be opened in an agent window ONLY after
  `fk send <지시서>` exits 0. The gate does: dedup (same sha already sent →
  refuse), overlap map (`MERGE_INTO`, `QUEUED_BEHIND`, active-lease conflict →
  refuse), prerequisite (`STATUS=DONE` evidence for every blocking peer →
  refuse), then clipboard copy + `data/agent-relay/SENT.jsonl` record.
- Exit 3 = do not send. Read the one-line reason, act on it (merge into the
  owner directive, or wait for the peer's `DONE`), then retry.
- `--again` bypasses only the dedup check; overlap/prerequisite gates still run.
- `fk map` (`scripts/brief_overlap_map.py`) is the read-only view of the same
  judgment — same extractor + same overlap predicate as `fk check`.
- Stalled sessions (ledger STATUS absent + journal quiet ≥3h + no live lease)
  show `STALE` on `relay status` — check before queueing retries. Threshold:
  `AWX_RELAY_STALE_HOURS` env.

Never hand-open a directive that returned 3 without resolving the reason; that
re-creates the collision this gate exists to prevent.
