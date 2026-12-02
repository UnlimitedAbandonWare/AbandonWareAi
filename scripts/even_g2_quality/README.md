# Even G2 quality harness

These tools prepare a reproducible before/after comparison on **isolated port 18190**.
Default commands prepare plans and briefs. They do not start a JVM or send a model request.
JEV is **NOT_RUN**: its ledger refuses live sends after the period ending 2026-10-07.
Judging uses the existing SOL dispatcher when explicitly requested later.

The S5 implementation was verified with synthetic credentials, a stub HTTP server,
and fake SOL completion files. Application startup, real generation, SOL judging,
18180 acceptance, and physical glasses quality require separate evidence.

## Offline preparation and checks

Run from the project root in PowerShell 5.1:

```powershell
python -B -m unittest discover -s scripts/even_g2_quality -p test_quality_tools.py -v
python -B -m py_compile scripts/even_g2_quality/run_harness.py scripts/even_g2_quality/judge.py
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/even_g2_quality/start_test_instance.ps1 -Action plan -Label before
python -B scripts/even_g2_quality/run_harness.py --label after --dry-run
```

D16 owns `scenarios.json`: `[{"id":"...","type":"...","turns":[{"user":"...","expect_keywords":["..."]}]}]`.
If it is absent, three built-in Korean scenarios provide six turns. Invalid input,
duplicate IDs, and scenario sets over 40 requests fail before any network access.
D18 owns `judge_rubric.md`; absence selects a clearly recorded built-in rubric.
S5 never edits either file or D17's `metrics.py`.

## Authorized isolated run

**Wait for Grok Bot's go before using `--live-authorized`, `-LiveAuthorized`, or `--dispatch`.**
S1 must first finish persistence and provide `out/S1-token.md` beginning with
`RESULT: PASS` or `RESULT: PARTIAL`. A partial report is a completion signal, not
proof of token restoration or trusted transport. Read its remaining limitations.
The launcher can poll this report with `-WaitS1Seconds 60` (maximum 300).

The source observed during S5 preparation pins `G2LocalOwnerConfiguration`'s
trusted backend port to 18180. S1 must make that configuration support the test
instance's server port before 18190 transport can pass. S5 preserves that guard.
The first 401/403/429 stops the run without retry; the transcript records the status.

Set `G2_TEST_TOKEN` through the existing private environment mechanism. It must be
a **synthetic test-only** token matching `awxe_` followed by 43 Base64URL characters.
Never paste a real owner credential into this harness, shell history, a brief, or a report.
The launcher passes no token on a command line and never loads `.env` or auth files.
Its JVM inherits the launching process's environment; provider configuration absent
there remains unavailable. This harness does not copy secrets out of the main JVM.

```powershell
# Each command starts its own instance and stops that exact process in finally.
python -B scripts/even_g2_quality/run_harness.py --label before --start-instance --live-authorized
python -B scripts/even_g2_quality/run_harness.py --label after --start-instance --live-authorized
```

The harness passes `-Label` and baseline `-Props` to `start_test_instance.ps1`.
`before` forces `awx.g2.agent.cli.enabled=false`, `awx.g2.agent.memory.enabled=false`,
and blank `awx.g2.agent.model`. `after` uses the compiled build's defaults.
Manual launch/status/stop are also supported:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/even_g2_quality/start_test_instance.ps1 -Action start -Label after -IsolatedMemory -WaitS1Seconds 60 -LiveAuthorized
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/even_g2_quality/start_test_instance.ps1 -Action status
python -B scripts/even_g2_quality/run_harness.py --label after --live-authorized
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/even_g2_quality/start_test_instance.ps1 -Action stop
```

`-Props` accepts a string array, or semicolon-separated agent properties when
invoked through `powershell -File`. Only `awx.g2.agent.model`, `.cli.*`, and `.memory.*`
are allowed. Baseline values override supplied ones; each property is emitted once. Port, DB, and credential overrides
cannot be supplied through this argument. `-Action prepare` seeds only the snapshot.

The launcher clones the running application's compiled classpath and profiles;
it does not compile or reload anything. Verify that the compiled build already
contains S1–S4 before starting. It binds application/management/netty to 18190–18192,
uses a unique in-memory H2 URL, disables local-LLM autostart and reload watching,
and never copies or opens `var/meta-display-db`. Existing listeners/receipts stop startup.
Health requires management `/actuator/health` status `UP` and an application listener.
Stop requires matching PID, executable, creation time, root, and unique run ID;
it never kills an arbitrary listener or deletes a DB directory.

The only seeded path is `var/g2-owner-test/credentials.json`, with persistence enabled.
Its exact Java schema is a singleton array containing `tokenHash`, `credentialId`,
numeric `expiresAt` (epoch milliseconds, year 9999), and `scope: "POST /api/chat/sync"`.
Hashing is SHA-256 of UTF-8, encoded as unpadded Base64URL. The token is not persisted.
Replacements retain `.bak-even3-0645`; linked paths are refused.

Loopback requests reproduce the fixed trusted HTTPS boundary: IPv4 `127.0.0.1`
peer, `Host` and `X-Forwarded-Host` equal to `abandonwareai.kro.kr`,
`X-Forwarded-Proto: https`, and exactly one `X-Forwarded-For` value (`203.0.113.10`).
No `Forwarded` or other forwarding headers are added. Redirects and environment
proxies are disabled so the Bearer credential cannot be forwarded elsewhere.

## Transcripts and interpretation

Artifacts go to `var/even3-quality/<label>-<UTC timestamp>/`:

- `transcripts.jsonl`: scenario, turn, user text, complete answer, HTTP status,
  latency, `X-Model-Used`, fallback observations, and allowlisted failover fields.
- `summary.json`: request count, stop reason, observed/unknown fallback counts,
  scenario source, surface, and the JEV NOT_RUN reason.

Requests contain exactly `messages: [{role: "user", content: ...}]` and `stream: false`.
No client conversation history is sent. The hard cap is 40 HTTP generation requests
per run, with at least two seconds between request starts. Backend failover may make
multiple model attempts inside one request; this HTTP cap is not a provider-attempt cap.
Runs also stop on any other HTTP failure or malformed response, preserving flushed turns.

All scenarios in one run share a credential; server memory is not reset between
scenarios. Use separate runs/scenario files if strict scenario isolation is needed.
Fallback is unknown when a matching log line was not observed. Log evidence uses
append windows around a request. The fixed shared `var/g2-agent/failover.ndjson`
may contain another JVM's events: records explicitly mark this correlation limitation.
Raw log lines, authorization headers, and credentials are excluded from transcripts.
Keep answer transcripts and judge briefs local; they intentionally contain scenario text.

## SOL judging and comparison

Prepare briefs and deterministic metrics first; this produces PARTIAL/NOT_RUN
scores and exits 1 until real judge evidence exists:

```powershell
python -B scripts/even_g2_quality/judge.py --transcripts <before-run>/transcripts.jsonl <after-run>/transcripts.jsonl
# Only after the separate authorization to judge:
python -B scripts/even_g2_quality/judge.py --transcripts <before-run>/transcripts.jsonl <after-run>/transcripts.jsonl --dispatch
```

One read-only brief covers each scenario's complete conversation. Dispatch is serial,
requests `gpt-6.1-sol`, `EFFORT: high`, and profile `cli`, then polls the returned run
directory for `exit_code.txt` plus `last_message.md` (bounded -Wait semantics).
The dispatcher and its own admission policies remain authoritative. Refusal, timeout,
nonzero exit, malformed scores, or model mismatch are never treated as success and
stop further submissions. Dispatch timeout preserves the unknown run; no retry occurs.
Read-only is a brief contract; dispatcher sandbox enforcement was not verified here.

Scores require integers 1–5 and one-line reasons for `naturalness`, `continuity`,
`factual_substance`, and `display_fit`. Both metadata and saved model arguments must
match SOL; model substitution is rejected. Factual scores are a judge's assessment
of supplied text, not fresh external fact verification.

The output contains briefs, `judgments.json`, `metrics.json`, `comparison.json`, and
`comparison.md`. Scores average equally across scored scenarios; unscored counts
remain visible. Deterministic metrics cover character length, lines, fallback flag,
and repeated word trigrams. Unknown fallback is excluded from its rate denominator.
D17 extensions are imported at execution time using the delivered contract
`score_turn(previous_answers, question, answer, meta)`. Previous answers are tracked
per scenario/label; metadata includes expected keywords and observed fallback.
The older `compute_metrics(answer_text)` contract is also supported. A missing or
incompatible extension is explicitly NOT_RUN while built-in metrics remain available.
