# pex diff

Snapshot-vs-snapshot diff for `pex.snapshot/1` JSON, keyed by `uid`
(`pid@create_time`) so PID reuse shows as exited + started, never a "change".

## API

```python
diff(a, b, cpu_delta=20.0, rss_delta_mb=200.0, all_conns=False) -> {
  "started": [proc], "exited": [proc],
  "changed": [{uid,pid,name,field,old,new}],
  "ports_opened": [conn_row], "ports_closed": [conn_row],
  "summary": "+N -M ~K ports +x -y"}
render_md(d) -> str          # markdown report
validate(snap) -> [str]      # minimal schema check (used by CLI)
```

Changed fields per shared uid: `cpu_pct` beyond `cpu_delta`, `rss_mb` beyond
`rss_delta_mb`, `status` value, `threads`/`handles` moving more than +-50%.
One-sided null metric = change; both-null = none.
Ports keyed `(pid,proto,lport,raddr,rport,state)`; `LISTEN` only unless
`all_conns=True`.

## CLI

`python -B diff/diff.py A.json B.json [--md] [--all-conns] [--cpu-delta F] [--rss-delta-mb F]`

JSON to stdout (default) or markdown with `--md`.
Exit: 0 ok; 2 malformed input (schema); 1 unreadable file.

## Example (contract fixtures a->b)

java restarted 2100->2101, http.server gone, node 2200 rss 300->700,
8080 opened by 2400, 18180 closed by 2100 / re-opened by 2101 + 2500:
`+3 -2 ~1 ports +3 -2`

Tests (from `pex/`): `python -B -m unittest discover -s diff/tests -t .`
