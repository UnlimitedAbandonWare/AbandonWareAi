# d01 — Codex Session Friction & Shell Failure Taxonomy

Status: DONE (analysis/report only; no hook or script implementation was inside this worker's write scope)
Run: `devin-sub/20261206-002720-devin-01-codex-session-friction-bcdeaf`
Machine-readable output: `var/synergy-amp-poc/d01-codex-session-friction/summary.json` (schema `awx.d01-codex-session-friction.v1`; rule index starts at `var/synergy-amp-poc/d01-codex-session-friction/summary.json:333`).

## Scope and input integrity

- Reused `var/session-evidence/codex_friction_baseline_20261206.json` without re-scanning the 595 rollout files. The artifact is a single-line UTF-16LE-with-BOM JSON document, so all baseline values are anchored at `var/session-evidence/codex_friction_baseline_20261206.json:1`.
- Artifact SHA-256 is `54cc5d713382b4486b6ba97e812f8ee7cece5790b7dd88616ab0af038acc87b1`; the embedded `analysisExecution.inputSha256` is `f1773c0600ffdef8a01cccaf8740e375f3a17f0ead7801bad588b56de7727ef4`. That embedded value is the input-set digest emitted by `AnalysisCache.report`, not this JSON file's own hash (`scripts/session_evidence_cache.py:176-180`).
- Coverage: rollout filename dates 2026-12-04 through 2026-12-07; newest-mtime selection; 24 selected/opened/parsed files out of 595 eligible; 1 MiB bounded tail per file; 18,859,860 bytes read; 8 tail-cut files; 0 unreadable files and 0 cache errors (`var/session-evidence/codex_friction_baseline_20261206.json:1`). This is a bounded sample, not whole-history coverage.

## Quantified shell baseline

Observed shell outcomes: 545 calls, 462 succeeded, 83 failed; success rate 0.8477 and failure rate 0.1523 (`var/session-evidence/codex_friction_baseline_20261206.json:1`). Family derivation is command-head based, with unknown or quoted shell shapes falling back to `other` (`scripts/codex_session_friction.py:118-124`, `scripts/codex_session_friction.py:193-205`).

| family | calls | failed | failure rate | share of 83 failures | wall s | failure classes |
|---|---:|---:|---:|---:|---:|---|
| other | 292 | 47 | 16.10% | 56.63% | 191.56 | other 37; permission-denied 3; timeout 2; shell-parse 2; encoding 2; verification-failed 1 |
| rg | 166 | 22 | 13.25% | 26.51% | 90.54 | other 17; permission-denied 2; timeout 2; usage-error 1 |
| powershell | 52 | 6 | 11.54% | 7.23% | 17.84 | other 2; permission-denied 2; timeout 1; encoding 1 |
| python | 25 | 5 | 20.00% | 6.02% | 393.20 | other 3; io-missing 2 |
| git | 10 | 3 | 30.00% | 3.61% | 31.38 | permission-denied 2; other 1 |

Aggregate failure-class taxonomy (sum exactly 83): other 60 (72.29%), permission-denied 9 (10.84%), timeout 5 (6.02%), encoding 3 (3.61%), io-missing 2 (2.41%), shell-parse 2 (2.41%), usage-error 1 (1.20%), verification-failed 1 (1.20%). The classifier recognizes usage, encoding, ParserError, permission, lease, rate-limit, timeout, missing-file, secret and verification signatures before falling through to `other` (`scripts/codex_session_friction.py:828-852`); therefore `other` is an unclassified-residue bucket, not a root cause.

## MCP and Spring measurements

- MCP: exactly 0 recorded, 0 completed, 0 failed MCP tool records; `mcpToolFamilies` is empty (`var/session-evidence/codex_friction_baseline_20261206.json:1`). The collector would count an `event_msg.item_completed` item of type `McpToolCall` when present (`scripts/codex_session_friction.py:1607-1629`, `scripts/codex_session_friction.py:1650-1682`), so this means no such completed record appeared in the selected bounded tails. It is not proof of global MCP non-use and gives no MCP failure-rate denominator.
- Spring: only `buildFreshnessProbe` appears, with 1 call and 0 failures. Gradle, portLease, deployCycle, restartReload and the other tracked spring stages all have 0 calls (`var/session-evidence/codex_friction_baseline_20261206.json:1`). Port/Spring failure reduction is therefore not estimable from this sample; those routes below are preventive first-use routes, not measured failure-reduction claims.

## Evidence-backed friction gaps

1. `shell:other` is structurally over-broad: unknown executables, missing commands, non-`-Command` shapes and quoted shell text become `other` (`scripts/codex_session_friction.py:193-205`). This explains why it carries 47/83 failures but does not identify which of them were search, reads, ports or Spring work.
2. `failureClass=other` dominates for a different reason: it is the final fallthrough after the limited signature list (`scripts/codex_session_friction.py:828-852`). The aggregate writer stores only per-family counters/classes, not per-command samples (`scripts/codex_session_friction.py:981-1009`, `scripts/codex_session_friction.py:1810-1825`), so exact overlap cannot be recovered from this summary alone.
3. The live PostToolUse wiring runs `agent_work_guard.py` and `tool_recovery.py` only for Bash-shaped tool events (`.codex/hooks.json:153-170`). `tool_recovery.py` has reactive hints for selected rg ACL/path/Gradle/rulecheck/encoding/PowerShell-parse/truncation signatures (`.codex/hooks/tool_recovery.py:21-68`, `.codex/hooks/tool_recovery.py:140-177`). It emits at most three lines/480 chars of `additionalContext`; it does not execute the replacement command (`.codex/hooks/tool_recovery.py:180-183`).
4. `agent_work_guard.py` recognizes local search/list/read tools (`scripts/agent_work_guard.py:706-708`) but its missing-tool recovery still falls back to primitive `Get-ChildItem`, `Select-String`, or `Get-Content` rather than the bounded wrappers (`scripts/agent_work_guard.py:744-796`, especially `scripts/agent_work_guard.py:790-795`).
5. The desired safe-search route already exists in tool-pick metadata (`scripts/dot_tool_pick.py:1199-1214`) and Spring command names already exist in `SPRING_COMMANDS` (`scripts/dot_tool_pick.py:89-105`), while batch multi-file reads are only a session-start token-diet hint (`scripts/codex_turn_start_cli.py:494-495`). The missing piece is deterministic first-use/post-failure routing, not missing target CLIs.

## Exact gap-to-auto-trigger mapping

Machine-readable regexes, extraction rules, suppression rules, priorities and evidence are in `summary.json` (`var/synergy-amp-poc/d01-codex-session-friction/summary.json:333-671`). Priority order is secret/auth stop -> Spring -> ports -> multi-file batch -> single-file slice -> repo search -> sieve-adjacent (`var/synergy-amp-poc/d01-codex-session-friction/summary.json:308-332`). “Auto-trigger” here means emit one exact next command in hook `additionalContext`; the hook itself must not execute it.

| rule | gap -> exact route | key anchors |
|---|---|---|
| R1 repo search (`summary.json:335-400`) | Raw `rg/grep/findstr/Select-String` -> `python -B scripts/codex_triage_cli.py search --pattern {pattern} --path {path} --max-lines 40`; preserve `-i/-F/-C/--glob`; suppress when already using triage/safe-search, public-web research, or secret-shaped paths. | rg failures are 22/83 (`var/session-evidence/codex_friction_baseline_20261206.json:1`); safe search has ACL/secret exclusions, output bounds, timeouts and zero-match exit-0 handling (`scripts/codex_safe_search.py:3-18`, `scripts/codex_safe_search.py:61-75`, `scripts/codex_safe_search.py:250-291`); triage delegates search/slice at `scripts/codex_triage_cli.py:190-193`. |
| R2 single-file slice (`summary.json:401-450`) | Raw `Get-Content/cat/type/sed` or `Select-Object -First/-Last/-Skip` -> `python -B scripts/codex_triage_cli.py slice --file {repoRelativeFile} --start {start} --end {end}`. | Slice validates repo-relative non-secret files and emits numbered bounded lines (`scripts/codex_safe_search.py:366-403`); triage usage contract is `scripts/codex_triage_cli.py:15-32`. |
| R3 multi-file state batch (`summary.json:451-499`) | Repeated `Test-Path/Get-FileHash/Get-Content` or multi-range reads -> one `python -B scripts/codex_batch_exec.py --slice {path}:{start}:{end} --exists {paths} --hashes {paths} --max-bytes 14000` call, omitting unused operation flags. | Batch replaces sequential read/exists/hash loops (`scripts/codex_batch_exec.py:3-9`), blocks secret-like/outside-root paths (`scripts/codex_batch_exec.py:44-69`), supports up to 24 slices/100 paths and allowlisted read-only tools (`scripts/codex_batch_exec.py:72-115`, `scripts/codex_batch_exec.py:152-188`, `scripts/codex_batch_exec.py:481-496`). |
| R4 ports/process (`summary.json:500-548`) | `netstat/Get-NetTCPConnection/Get-Process/Get-CimInstance/tasklist` or port-owner intent -> `python -B scripts/codex_triage_cli.py ports who-owns {port}` when a port is present; otherwise `ports`, `ports tree`, or `ports doctor`. Never kill/restart from this inspection route. | Triage port actions and watchdog delegation are `scripts/codex_triage_cli.py:220-232`; the underlying inspector is designed for one-shot port ownership, token-blowout protection and UTF-8/cp949 safety (`scripts/agent_proc_inspect.py:8-13`, `scripts/agent_proc_inspect.py:123-175`, `scripts/agent_proc_inspect.py:178-208`). |
| R5 Spring cycle (`summary.json:549-621`) | Spring/Gradle/JAR/freshness/port/reload intent or matching raw command -> decision table: `spring plan --paths {csv} --json`; `spring freshness --artifact-kind {jar\|classes} --json --warn-only`; `spring port-owner --port {port} --json`; `spring diagnose --log-file {logFile} --json`; `spring cycle-dry-run --paths {csv} --port {port} --json`. | Spring parser and exact branches are `scripts/codex_triage_cli.py:387-407` and `scripts/codex_triage_cli.py:410-451`; tool-pick metadata already names the same actions (`scripts/dot_tool_pick.py:89-105`). |
| R6 sieve-adjacent, optional (`summary.json:622-671`) | Long test/build commands with timeout/truncation -> `python -B scripts/codex_triage_cli.py sieve --max-lines 40 --timeout 180 -- {originalCommand}`. This is adjacent to the requested four surfaces and must not hide a real verification failure. | Sieve preserves child exit code, uses timeout 124, archives full logs and prints bounded error-first output (`scripts/vibe_test_sieve.py:3-16`, `scripts/vibe_test_sieve.py:219-275`). |

Non-routes/holds: git is not routed through either target CLI because neither is a git client (10 calls, 3 failures; `var/session-evidence/codex_friction_baseline_20261206.json:1`); zero MCP observations justify no MCP rule; `verification-failed` remains a true failure signal, not something to route into success (`var/synergy-amp-poc/d01-codex-session-friction/summary.json:672-711`).

## Expected effect limits

- Upper bound directly visible for raw rg: 22 failures, 26.51% of all shell failures. This is an upper bound because the 17 `rg/other` failures are not further decomposed (`var/synergy-amp-poc/d01-codex-session-friction/summary.json:712-732`).
- Encoding plus shell-parse are 5 failures (6.02%); UTF-8-safe Python wrappers plausibly reduce them but cannot be credited without a post-change sample.
- Python wall time is 393.2s, 54.27% of the measured family wall total, but wall time is not failure count and not every Python command is sieve-routable.
- Port/Spring failure reduction is not estimable because their measured failure denominators are zero.

## Verification performed in this run

- `python -B scripts/codex_triage_cli.py slice --file scripts/codex_triage_cli.py --start 1 --end 22 --max-lines 30` -> exit 0; printed the bounded numbered usage slice.
- `python -B scripts/codex_triage_cli.py search --pattern "def cmd_search_slice" --path scripts --glob "codex_triage_cli.py" --max-lines 5` -> exit 0; printed `scripts/codex_triage_cli.py:190` match.
- `python -B scripts/codex_batch_exec.py --slice scripts/codex_batch_exec.py:1:9 --exists scripts/codex_triage_cli.py --hashes var/session-evidence/codex_friction_baseline_20261206.json --max-bytes 4000 --compact` -> exit 0; one call printed slice, existence and hash prefix `54cc5d713382b448`.
- `python -B -c` JSON validation of `var/synergy-amp-poc/d01-codex-session-friction/summary.json` -> exit 0; schema loaded, 6 rules present, failure-class sum 83, family-failure sum 83, regex compilation errors `[]`, SHA-256 `44994b5efc0378472b1eef3076587dce0dbecd1950cb7acf6b75346a71f7ff61`.
