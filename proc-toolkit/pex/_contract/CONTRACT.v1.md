# pex CONTRACT — Process Explorer for agents (read-only for all lanes; owner: Grok Bot)

Location: `C:\AbandonWare\demo-1\demo-1\src\proc-toolkit\pex\` (paths below are relative to `pex\`).
Idea: Sysinternals Process Explorer (tree, parent/child, handles/DLLs, per-PID ports, CPU/RAM)
+ ideas from psutil, gopsutil, procs, btop/bottom, System Informer — but headless, JSON-first,
and with process state snapshotted into git so agents can diff/blame "what was running when".
Reuses: `proc-toolkit/re-got` (error classes, probes, breakgate), `proc-toolkit/_shared` (fixtures style).

## Hard rules (every lane)
- Python 3.11 stdlib; `psutil` 7.2.2 is installed and MAY be imported (guard with try/except -> fallback).
  No pip install, no new deps, no network.
- Write ONLY inside your own folder. Everything else read-only. No git writes (only lane `gitstate` code
  runs git, and its tests use a temp repo created under its own folder/tmp).
- Never read/print .env*, *secret*, *token*, auth.json, keys. Never print raw env vars.
- Never kill/suspend/re-prioritize any process in tests. Only `guard` may contain kill code, and it
  is dry-run by default.
- 401/403/429/AccessDenied -> no retry; error_class `permission`.
- Error classes (same as re-got): `crash|zombie|timeout|permission|schema`. Malformed input -> `schema`, never a traceback.
- Each lane: `<folder>/README.md` (<=40 lines), `<folder>/tests/test_*.py` (unittest, stdlib, fixtures only,
  must pass with `python -B -m unittest discover -s <folder>/tests -t .` run from `pex\`),
  and `<folder>/RESULT.json` + `<folder>/RESULT.md` at the end.
- Import other lanes ONLY via the public functions below (they may not exist yet: code against the contract,
  and in tests use `_contract/fixtures`). Shared helpers you need -> copy into your own folder.
- Every module is runnable: `python -B <folder>/<mod>.py --help` and exits 0.

## Snapshot schema `pex.snapshot/1` (canonical JSON; see `_contract/fixtures/snap_a.json`)
{"schema":"pex.snapshot/1","taken_at":"2026-11-09T18:50:00+09:00","host":str,"source":"live|fixture",
 "procs":[{"pid":int,"ppid":int|null,"uid":"<pid>@<int(create_time)>","name":str,"exe":str|null,
   "cmdline":[str] (REDACTED),"cmd_hash":"<sha1 of '\x00'.join(redacted cmdline)>[:12]","key":"<lower(name)>|<cmd_hash>",
   "create_time":float|null,"user":str|null,"status":str|null,"cpu_pct":float|null,"rss_mb":float|null,
   "threads":int|null,"handles":int|null}],
 "conns":[{"pid":int|null,"proto":"tcp|udp","laddr":str,"lport":int,"raddr":str|null,"rport":int|null,"state":str}],
 "errors":[{"stage":str,"error_class":str,"detail":str}],
 "meta":{"elapsed_ms":int,"collector":"psutil|cim|fixture","count":int,"scope":"all|dev"}}
- Process identity is `uid` (pid + create_time) so PID reuse is detected. `key` groups restarts of the same program.
- `dev` scope = processes whose name (lowercase, no .exe) is in DEV_NAMES or descendants of them:
  DEV_NAMES = java, javaw, node, python, pythonw, py, devin, codex, codex-code-mode-host, gradle, gradlew, caddy,
  ollama, cmd, powershell, pwsh, bash, git, cline, code, cursor, go, cargo, uv, npm, npx, deno, bun, docker.

## Lanes and public API (folder = owning lane)
1. `collect/` collector.py: `collect(scope="dev"|"all", timeout_ms=5000, with_conns=True) -> snapshot dict` (live, read-only,
   psutil first, fallback PowerShell `Get-CimInstance Win32_Process` + `netstat -ano`); `load(path) -> snapshot` (validates);
   `validate(snap) -> list[str]` errors. CLI: `collector.py [--scope dev|all] [--fixture f] --out snap.json`.
2. `tree/` tree.py: `build_tree(snap) -> {"roots":[node],"orphans":[uid]}` node = {uid,pid,name,children:[node]};
   `render_text(tree, max_depth=None) -> str` (ascii, `pid name rss_mb` lines); `subtree(snap, pid) -> tree`;
   `ancestors(snap, pid) -> [proc]`. Orphan = ppid not alive in snap OR parent create_time > child create_time (PID reuse).
3. `ports/` ports.py: `ports(snap, listen_only=False) -> [ {pid,name,uid,proto,lport,laddr,state,raddr,rport} ]` sorted by lport;
   `who_owns(snap, port) -> {"port":int,"owners":[{pid,uid,name,cmdline,ancestors:[names]}],"state":...}` ;
   `conflicts(snap) -> [port with >1 distinct listening pid]`.
4. `loops/` loops.py: `detect(snaps:list, window_s=600, min_restarts=3) -> [{"key","name","restarts":int,"uids":[...],
   "first","last","period_s":float,"score":0..1,"error_class":"crash"}]` — same `key` appearing with >= min_restarts distinct
   uids inside window = restart loop; also `zombie` when a uid's status is zombie/defunct. `load_series(dir) -> [snap]`
   reads *.json sorted by taken_at (also reads NDJSON history lines).
5. `diff/` diff.py: `diff(a, b, cpu_delta=20.0, rss_delta_mb=200.0) -> {"started":[proc],"exited":[proc],"changed":[{uid,field,old,new}],
   "ports_opened":[...],"ports_closed":[...],"summary":"+N -M ~K ports +x -y"}` keyed by uid; `render_md(d) -> str`.
6. `gitstate/` gitstate.py: git-backed state store (see Git state below): `ensure_store(repo, store_dir=None, branch="proc-state")`,
   `normalize(snap) -> snap` (deterministic: sort procs by (name,pid), conns by (lport,pid), round cpu_pct to 5, rss_mb to 10,
   drop elapsed_ms), `commit_state(snap, repo, store_dir=None, message=None, diff_summary=None) -> {"commit":sha,"files":[...],"branch"}`,
   `log(store_dir, n=20) -> [{commit,date,subject}]`, `show(store_dir, rev) -> snapshot`. Uses `git` via subprocess with explicit
   `-C <store_dir>`; NEVER touches the caller's current branch/index; never push, never force, never rewrite history.
7. `redact/` redact.py: `redact_cmdline(argv:list[str]) -> list[str]` (mask values of --token/--api-key/--password/--secret/
   -p<pw>/key=value with secret-ish keys, `Bearer x`, `sk-...`, `ghp_...`, `xox[bp]-...`, AWS AKIA..., long base64/hex blobs>=32,
   URLs with user:pass@) -> "***"; `redact_text(s) -> str`; `cmd_hash(argv) -> str` (spec above).
8. `guard/` guard.py: ownership ledger + kill-own-only. `own_add(pid, note, ledger=None)` records {pid,uid,create_time,cmd_hash,
   by,at} into `guard/ledger.json` (path overridable / env PEX_LEDGER); `own_list()`; `can_kill(snap, pid) -> (bool, reason)`
   = True only if pid in ledger AND uid matches live (create_time) AND not a protected name (system, smss, csrss, wininit,
   winlogon, services, lsass, svchost, explorer, devin*, codex*, code, cursor) — protected names ALWAYS refuse. `kill(pid, execute=False, tree=False)` -> dict; default dry-run.
9. `modules/` modules.py: Process-Explorer-lite for ONE pid: `inspect(pid, timeout_ms=3000) -> {"pid","uid","exe","cwd","num_handles",
   "num_threads","open_files":[path] (<=200),"modules":[path] (<=300, from psutil memory_maps paths, dedup),"env_keys":[names only],
   "children":[pid],"conns":[...],"errors":[...]}`. Never return env VALUES. AccessDenied -> errors[] permission, partial result.
   Fixture path: `inspect_fixture(obj)`.
10. `cli/` pex.py: the agent-facing CLI (thin; delegates to the lanes via importlib by file path from `pex\`).
   Also `cli/SKILL.md` (agent skill: when/how to call pex) and `cli/README.md`.

## CLI (`python -B proc-toolkit\pex\cli\pex.py <verb> ...`; JSON to stdout by default, `--format text|md|json`)
- `snapshot [--scope dev|all] [--out f]`            -> snapshot JSON
- `tree [--pid N] [--name X] [--depth D] [--from f]` -> tree
- `ports [--listen] [--from f]` ; `who-owns <port> [--from f]`
- `diff <a.json|rev> <b.json|rev|live>`             -> diff (revs resolved through gitstate.show)
- `loops [--dir d | --state] [--window 600] [--min 3]`
- `inspect <pid>`                                   -> modules.inspect
- `commit-state [--scope dev] [--repo R] [--store S] [-m msg]` -> snapshot + diff vs last + git commit in state store
- `state-log [-n 20]` ; `state-show <rev>`
- `own add <pid> [--note x]` / `own list` ; `kill <pid> [--execute] [--tree]` (guarded, dry-run default)
- `doctor` -> psutil available? git available? store ok? permission level?
Exit codes: 0 ok; 2 finding (loops found, port conflict, who-owns no owner, kill refused); 3 timeout; 4 permission; 1 internal.

## Git state (why/how)
Vibe-coding agents start servers, watchers and CLIs and forget them. pex records the *dev-scope* process state as
deterministic text in a dedicated git branch so any agent can `git log`/`git diff` it:
- Branch `proc-state` (orphan, no shared history with code). Checked out ONLY in a separate worktree
  (default `<repo>\..\..\worktrees\pex-proc-state`, override `--store` / env `PEX_STATE_DIR`). The work branch and index are never touched.
- Layout per commit: `hosts/<host>/snapshot.json` (normalized), `hosts/<host>/tree.txt`, `hosts/<host>/ports.txt`,
  `hosts/<host>/history.ndjson` (append one line per commit: taken_at, count, summary, loops found).
- Commit subject: `pex(<host>): <summary>` e.g. `pex(DESKTOP-M5NOV6K): +3 -1 ~2 ports +1 -0`. Author `pex <pex@localhost>`.
- No push by default. Never force. Only fast-forward local commits on `proc-state`.

## Fixtures (`_contract/fixtures/`, read-only)
snap_a.json, snap_b.json (b = a + new node server on 8080, java restarted, one exited, port 18180 conflict),
series/s1..s5.json (python worker restarting 4x within 300s -> loop), malformed.json (schema), inspect_pid.json.
