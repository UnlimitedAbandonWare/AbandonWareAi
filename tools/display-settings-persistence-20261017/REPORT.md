# Display settings lifecycle: bounded evidence, no new product RED

Task: `display-settings-persistence-handoff-20261017-1150`  
Project Root: `C:\AbandonWare\demo-1\demo-1\src`  
Observation: 2026-10-17 12:02:46 KST. Product changes: **0**.

The new offline boundary audit did not reproduce prompt, teleprompter or ON/OFF loss after an acknowledged save and fresh connection/DOM. The independent camera-cancel candidate also yielded no new source gap. This does not establish live browser/database/device correctness. There is no product RED and no Devin patch dispatch.

## Evidence and limits

- Run `f5127862-f7ec-4e85-a759-cb1410fc650c`, exit **0**: **2 scenarios, 147 assertions, six fresh assist/DOM instances**. Plain Node assertions are in the JSON log; recorder JUnit totals are 0 because this script does not emit JUnit. Do not report 147 product tests.
- Script: `tools/display-settings-persistence-20261017/settings-save-audit.cjs`; SHA256 `ddad3edfd0db64caef85872f808d33ec98aad0319591d5e73a80b6e11046e954`.
- Log: `data/agent-handoff/codex-autonomy/display-settings-persistence-handoff-20261017-1150/transport-lifecycle-02/command.log`; run receipt in sibling `run.json`.
- Uses actual controls + `createClient` + selectors from actual HTML, with a new DOM and assistId for reopen and refresh. Existing test helper declarations are reused without loading/executing any existing test case. Actual fetch transport is replaced by an in-memory server using CAS and recursive PATCH for these well-formed vectors. This is **not** the actual Java validation/database or a real browser.
- Source hashes for all six loaded/contract inputs were identical before and after. Full identities are in `RESULT.json` and the log.
- OFF and ON each preserved a multiline CUSTOM prompt, structured teleprompter text and 11 flags at both reopen and refresh. Each scenario used exactly 3 connects + 3 polls + 3 settings reads + 1 settings write. No implicit writes on reopen/refresh; versions 7→8→8→8 and 8→9→9→9.
- These are observed correctness/request-count metrics for a synthetic boundary. Product before/after speed, accuracy improvement, CPU/memory, live DB behavior, actual browser and physical device: **NOT_RUN / null**. Main currently served bytes: **UNKNOWN**. Actual network/provider calls: **0**.

## Current source and existing coverage

Settings hypothesis (candidate 1): UI/client/reconnection handling could lose acknowledged stored values.

- `main/resources/static/assets/display/display-focus-controls.js:302`: paints server values while preserving dirty fields; `:371` reads; `:510` saves; `:563` sends current CAS; `:663` resets/reloads for ownership and transport changes.
- `main/resources/static/assets/display/display-conversate.js:347`: focus requests capture assist/epoch/generation and reject stale responses. `:375` disposes outstanding requests.
- `main/java/com/example/lms/assist/DisplayConversateController.java:142`: real HTTP JSON uses `configurePatch`; history `NovaFocusHistoryService.java:223` locks and checks CAS, `:248` recursively merges JSON objects, `:267` preserves allowlisted nulls, `:341` writes JSON/version.
- Settings are keyed by owner+channel (`NovaFocusHistoryService.java:60`, controller `:137`/`:797`). Different identity or a fresh generated test channel is not evidence of saved data loss.
- In particular, omitted `snapshot.lensMode` is preserved by the real PATCH contract. A replacement-only mock would produce a false regression. Prompt null preserves / empty string clears; Luna null preserves / empty list clears; explicit false stays OFF.
- Existing tests read, **not rerun**: `src/test/js/display-focus-client.test.cjs:167` saved values across fresh DOM, `:190` custom preset draft, `:205` structured Luna text; `NovaFocusHistoryTest.java:527` PATCH preservation and `:570` new-service/assist/epoch restore; `DisplayConversateHttpTest.java:827` raw JSON contract.

Camera cancellation (candidate 2, independent read-only review): no new gap found beyond existing fixes.

- `display-focus-controls.js:400` cancels jobs synchronously on close; `:476` rechecks stale job after claim/capture; `display-conversate.js:347` fences late upload response before observers.
- `NovaFocusState.java:197` closes pending/in-flight state, `:398` checks capture admission; `NovaFocusService.java:633` gates late provider output. Existing request/activation/version checks prevent an old response from superseding a new activation.
- Existing coverage read, **not rerun**: JS `:312` cancelled A versus B; `:999` real-client reconnect stale upload; `NovaFocusSnapshotStateTest.java:129` closed capture; `NovaFocusServiceTest.java:911` late provider completion.
- Cancellation cannot undo an upload already accepted by the server. The claim here is limited to preventing subsequent upload/retry/public-state publication after cancellation.

The 11:50–12:20 KST investigation cycle considered exactly these two cause candidates. No third candidate was opened.

## Harness failures disclosed

Fixture apply cycle 1 failed because the new target parent directory was absent; it wrote no fixture and was closed/rolled back. After directory creation the normal checkpoint apply worked.

Initial audit run `2fcf8eb5-0ae3-4843-8477-2d2174c44095`, exit 1, was a **harness failure**, not product RED: its incomplete mock rejected an existing nullable `transcriptCorrection.model` and mutated its fake row before acknowledgement. The fixture was restored, then corrected to model allowlisted null preservation and transactional assignment; save version acknowledgement is now asserted. No application source was modified. The corrected run above is the sole valid boundary result; no successful historical suite was repeated.

## Work packages and executable acceptance

WP1 completed: new fixture only; reproduce with `node tools/display-settings-persistence-20261017/settings-save-audit.cjs` **only after a relevant change or new discrepancy**. Expected: both scenarios PASS, six fresh assists, sourceStable=true, no unexpected route, exact request counts above. A nonzero setup/mock error alone is not product RED.

WP2 completed: current source/coverage map for the camera candidate; no patch justified.

WP3 pending Grok evidence review: identify the exact current UI route, same owner/channel scope, acknowledged save/version, observed lost fields, and an existing redacted receipt if the user-visible issue remains. Do not rerun old briefs or dispatch a speculative patch. A new concrete discrepancy must precede a normal product lease, an identical offline RED and a minimum Devin directive.

Devin target model SWE-2 Max and unlimited-until-Nov-1 are user intent, not proven model selection/entitlement. There is no Devin CLAIM/runId or execution claim for this task.

## Operating window and remaining blockers

Roles/first CLAIM were appended/read back at Grok channel line 1244. Latest authorization through **2026-10-20 11:53 KST**, hourly and post-patch evidence reporting, Codex fallback when the existing approved Devin executor is blocked, and three-part verification were appended/read back at line 1246. Prior channel bytes were preserved.

Attempted current-thread hourly heartbeat creation with UNTIL `2026-10-20T02:53:00Z` failed: **“Automations are only supported for local threads.”** No automation was created. This is an availability restriction, not an automatic approval rejection. Do not create a workaround cron/new task or extend the terminated Grok routine. Parent subsequently confirmed the existing hourly automation: 72 runs from 2026-10-17 12:53 KST through 2026-10-20 11:53 KST. This is a trusted parent report, not an independently queried automation receipt. No retry was made; scheduling is no longer an outstanding blocker.

Wiki refresh returned PASS (0 impacted pages, 0 writes/LLM calls); wiki lint returned PASS (21 pages, 0 issues). Delivery hash verification run `79ea233c-68dd-4c3a-af56-896d4ca35607`, exit0, contains **18 metadata checks**; the initial channel handoff mistakenly said 19 and is corrected append-only in the final notice. This is not a product test result.

No product patch, no product RED→GREEN or measured improvement, no actual browser/DB/device proof, and no Grok/Devin execution receipt are available. Source analysis and the new offline boundary are complete; the wider continued-improvement request remains partial.

Forbidden boundaries maintained: main18180 HTTP/change/restart/generation 0, model/API 0, secret/auth reads 0, no installation/permission expansion/bypass/foreign lease edits, guest OFF, LangChain4j1.0.1 unchanged, no Git mutation/full suite. Native ownership covers the new fixture/report/directive mirror only; release is recorded separately after handoff.
