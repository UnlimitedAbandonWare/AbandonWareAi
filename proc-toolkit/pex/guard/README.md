# pex guard — ownership ledger + kill-own-only (lane 8)

Agent-safe `Kill Process`: only PIDs an agent registered in the ledger can be
signalled, and only while the live process still matches the recorded
`uid` (`pid@create_time`), so PID reuse is refused (`uid-mismatch`).

## Public API (`guard/guard.py`)
- `own_add(pid, note="", ledger=None)` -> entry `{pid,uid,create_time,name,
  cmd_hash,by,at,note}` (`by` = `PEX_AGENT_ID` env or `"unknown"`); verifies the
  pid is alive via psutil first; `{"ok":False,"reason"}` on refusal.
- `own_list(ledger=None)` -> `[entry]` from the ledger JSON.
- `can_kill(snap, pid, ledger=None, agent_id=None)` -> `(bool, reason)`;
  `snap=None` resolves live via psutil. Refusals: `self-or-ancestor`,
  `protected`, `not-alive`, `unverifiable`, `not-owned`, `owner-mismatch`,
  `uid-mismatch`, `bad-pid`.
- `kill(pid, execute=False, tree=False, snap=None, ledger=None, agent_id=None)`
  -> `{targets, refused, killed, failed,...}`; **dry-run by default** (no
  signals). `execute=True`: psutil terminate -> wait 5s -> kill, identity
  re-validated right before each signal, deepest descendants first.
  `tree=True`: every descendant must independently pass `can_kill`; unowned
  descendants are listed `refused` and never signalled.

## Safety
- Protected names always refuse: system, smss, csrss, wininit, winlogon,
  services, lsass, svchost, explorer, code, cursor + `devin*`/`codex*` prefixes
  (case-insensitive, `.exe` normalized).
- Self and ancestors of the current process always refuse.
- `owner-mismatch` fires only when both sides set an agent id.
- Ledger writes hold a `<ledger>.lock` (O_EXCL) mutex and commit via
  `os.replace` atomic rename. Every decision is appended to
  `guard/audit.ndjson` as NDJSON.

## Paths
- Ledger: `PEX_LEDGER` env or `<guard>/ledger.json` (param wins).
- Audit: `PEX_AUDIT` env or `<guard>/audit.ndjson`.

## CLI
```
python -B guard/guard.py own-add PID [--note s]
python -B guard/guard.py own-list
python -B guard/guard.py can-kill PID      # live check; exit 2 when refused
python -B guard/guard.py kill PID [--execute] [--tree]
```
Exit codes: 0 ok, 2 refused. Output is JSON (`ensure_ascii`, cp949-safe).
