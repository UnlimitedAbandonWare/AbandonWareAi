# pex ports — per-PID TCP/UDP endpoints (Process Explorer TCP/IP tab)

Stdlib-only lane; reads a `pex.snapshot/1` dict (fixtures or `collect.collect()`).

## Public API (`ports/ports.py`)
- `ports(snap, listen_only=False)` -> `[{pid,name,uid,proto,lport,laddr,state,raddr,rport}]`
  sorted by lport then pid. `listen_only=True` keeps only `LISTEN` rows.
- `who_owns(snap, port)` -> `{"port","owners":[{pid,uid,name,cmdline,ancestors}],"state"}`.
  Matches conns with `lport==port` (any state); owners deduped by pid, sorted by pid.
- `conflicts(snap)` -> `[lport]` held in LISTEN by >1 distinct pid (any laddr).

## Rules
- conn `pid` null/0 -> owner name `System/unknown`; pid absent from procs -> `unknown`.
- `ancestors` = ppid-chain names, excluding the snapshot root (proc whose ppid is absent).
- null pid counts as owner 0 in conflicts; same pid on two laddrs is not a conflict.
- Malformed snapshot -> empty result / schema error, never a traceback.

## CLI
```
python -B ports/ports.py --from snap.json [--listen]
python -B ports/ports.py --from snap.json --who-owns 18180   # exit 2 if no owner
python -B ports/ports.py --from snap.json --conflicts        # exit 2 if non-empty
```
`--from` omitted -> live `collect.collect(scope="dev")` when the collect lane exists.
Exit codes: 0 ok, 2 finding/no owner/schema errors, 1 internal/unreadable input.

## Tests
`python -B -m unittest discover -s ports/tests -t .` from `pex\` (fixture-only, 21 tests).
