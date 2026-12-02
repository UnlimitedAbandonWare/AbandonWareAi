# Session failure loop

Run from `C:\AbandonWare\demo-1\demo-1\src`:

```powershell
python -B scripts/selfimprove/run.py --help
python -B scripts/selfimprove/run.py all
python -B scripts/selfimprove/run.py collect --days 7 --max-seconds 45
python -B scripts/selfimprove/run.py verdict
python -B scripts/selfimprove/run.py end-hook
python -B -m unittest discover -s scripts -p test_selfimprove.py
```

The other phases are `classify`, `prescribe`, and `measure`. Commands print one
UTF-8 JSON line to stdout and a human summary to stderr. Exit 0 means analysis
completed, 1 means input/storage failure, and 2 means empty, incomplete, or
unreadable evidence. This status does not mean the product or every acceptance
criterion passed. `end-hook` budgets collection plus verdict at nine seconds;
an interrupted/incomplete scan remains WARN and resumes at complete JSONL lines.

`configs/selfimprove.yaml` uses the JSON subset of YAML so the tool needs only
Python 3.11 stdlib. LLM classification is opt-in and defaults to off. Automatic
source application remains unsupported and refuses execution when enabled.

With `llm_enabled: true`, unknown signatures observed at least twice may use
the existing apikit OpenAI provider. It reads only a process `OPENAI_API_KEY`,
uses existing model selection, and honors the paid-call kill switch. It sends
only allowlisted positional script paths, exit codes and signature hashes;
no error text, command arguments, source locators or conversation content.
Each HTTP attempt, including model discovery, reserves one durable budget slot
before sending; the configured lifetime ceiling cannot exceed 500. Generation
is limited to one call per classification invocation. Missing/dummy credentials,
budget exhaustion and provider failures produce WARN with a controlled reason.
401/403/429 and invalid output freeze later proposals without automatic retries.
Invalid output records only an allowlisted validation stage, such as
`candidate-type` or `response-status`; provider text remains transient.

Validated JSON candidates are stored as pending rules, and may apply only on
a later invocation with repeated matching observations. Applied rows retain
`base_type_id: UNCLASSIFIED` and `classification_origin: llm_candidate_rule`.
These labels do not establish root causes or acceptance PASS. The classification
projection includes the rule hash so measurement never compares changed labels
with an older baseline. Disabling LLM restores the rules-only projection.
`prescribe`/`measure` may apply existing rules without provider requests;
`collect`, `verdict` and the Stop hook never call this classifier's provider.
The CLI distinguishes generation `llm_calls` from total `outbound_calls`.

Responses JSON mode uses `text.format.type: json_object`, validates completed
output and candidate IDs locally, and never stores raw provider output.
The request states the same category-name pattern and length as the local
validator; an HTTP 200 still needs to pass that validator.
Contract checked 2026-10-11 against the
[official structured outputs guide](https://developers.openai.com/api/docs/guides/structured-outputs),
for this Python 3.11 helper and existing apikit Responses integration. Java 17,
Spring Boot 3.3.4 and LangChain4j 1.0.1 are unchanged.

Artifacts live under ignored `var/selfimprove/`: normalized events, incremental
cursor, exposure counts, CATALOG.md, prescription cards, verdict.json,
MEASURE.md, and advisory toggles. Collection reads only structured tool results
from the selected sessions directory. Message/reasoning content is excluded;
error text is a controlled signature, and arbitrary command arguments are
omitted. Source file/line references permit local follow-up without exporting
raw private logs. Signatures are failure observations, not proven root causes;
UNCLASSIFIED remains visible and queues a causal reproduction request.
Classification selects structured error fields and terminal exceptions before
matching signatures. Successful capture descriptions and explanatory metadata
cannot override an actual missing-file/CLI failure. Known terminal exception
classes take precedence over quoted category names in assertion/fixture text.
Controlled firstBlockingRule/reasonCode/reason identifiers take precedence
over explanatory output; an unknown reason stays UNCLASSIFIED.
Cursor schema 7 rebuilds
older projections once; a disappearing input file stays unreadable/WARN while
other evidence remains available. Concurrent commands use a nonblocking OS
artifact lock; a busy writer produces WARN without stealing any source lease.
Command projection preserves a positional script after known Python flags and
the first simple Python invocation in a PowerShell -Command. Later arguments,
quoted prose, -c code and parent traversal are omitted. Complex shell commands
remain unattributed rather than exporting guessed script paths.

Verdict consumes existing `run_verified_command.py` run.json receipts.
Bound receipts use its existing validator, including current hashes, completed
execution, log/JUnit binding and freshness. Unbound command receipts remain
NOT_RUN for acceptance proof, even if the process exited 0. A1–A5 text claims
alone never become PASS. DEFERRED is distinct from failed or missing evidence.
Claim conflicts and `tests-passed-wrapper-failed` are separately recorded.

Measurement fixes each baseline when a card is first created. It includes
successful sessions when collector exposure evidence exists and refuses to
compare different denominator versions. After three distinct later sessions,
an unchanged/worse signature rate or a newly observed failure disables only
the advisory card and writes a toggle backup plus REVERTED. This is association,
not causal proof; no source, Git state, live lease or product setting is reverted.
Collection and classification continue for disabled cards.
An explicit projection migration preserves the old baseline and disabled
states in local backups, then starts a separate baseline for the new
projection. Counts across the two projections cannot prove improvement.

Cards are candidate repairs. `PENDING_CAUSAL_REPRODUCTION` is not a completed
source fix. Before applying one, reproduce its original boundary, verify current
owner/lease/preimage, patch one cause, and run its real regression. Existing
work_journal, lease and checkpoint tools remain the change authority.

The existing `.codex/hooks.json` Stop hook now calls `end-hook --hook-stop` with
a ten-second host timeout. This adapter returns only the supported Codex JSON
fields and never requests automatic continuation. Transport exit 0 does not
promote analysis WARN/FAIL: the actual analysis status/exit is preserved in
`var/selfimprove/hook.json`, and WARN/FAIL produces a `systemMessage`. The direct
`end-hook` CLI retains exit 0/1/2. Native hook dispatch after this turn remains
separate from the observed command/fixture execution.

The source-grounded agent-ops wiki and shared AGENTS pointer now map this
package. The existing external push_board.py reads the local stored verdict
and shows per-ledger A1-A5 states plus a summary. OBSERVED is a snapshot read,
not live acceptance revalidation. Its query does not collect, write or promote
text claims. The legacy board ledger links to the current task evidence.
Existing target-scoped leases/checkpoints were used at both roots.
Top-five cards still require
their own current causal reproduction; this package does not claim five
unproven source repairs. Future three-session improvement is NOT_RUN until
those sessions occur.
