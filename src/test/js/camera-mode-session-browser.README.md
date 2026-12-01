# Synthetic camera session browser gate

Run from Project Root:

```powershell
node src/test/js/camera-mode-session-browser.cjs --out output/playwright/camera-session-baseline
```

No install/download, server start, live endpoint, real owner/profile, actual camera,
microphone or provider is used. A fresh installed Chrome browser uses separate 412x915 phone
and 600x600 lens contexts; all requests are fulfilled or aborted. GPU is disabled;
Chromium sandbox is explicitly enabled and certificate settings are unchanged.
Every context is closed. Existing result folders are refused, preserving RED.
`--channel msedge` selects installed Edge instead; this never changes sandbox policy.

The fixture freezes current public static input bytes and records their SHA256.
Only composition roots `app.js`/`receiver.js` are replaced by test adapters; actual
camera, controls and projection modules run without altered assertions or code.
Thus this is a browser **component integration** gate, not a server/hardware E2E.

Scenario: explicit camera wake once, two camera follow-ups without repeating the
wake, fresh synthetic frames only for those three questions, no idle upload,
Nova -> voice -> camera release, then close. The adapter uses `focus.cameraMode`
as a boolean and emits `camera_wake` then `camera_followup` capture commands.
Backend wake/mode parsing must be independently verified against that contract.
Lens answers must omit fixture image URLs and diagnostic metadata. Answer/price
strings are synthetic expected responses, so this does not certify model quality
or price grounding. Metadata contains deliberate URL/marker canaries.

Artifacts: `INPUTS.json`, `RESULTS.json`, phone/lens PNGs. Only synthetic body text
is captured. No cookies/storage-state/HAR or actual token values are persisted.
All 24 assertions must run and pass, without skip-on-missing-answer branches.
Exit1 with named failed assertions is RED; exit2 or exception-only output is a
harness blocker and must not be called product RED. After product integration rerun the
same driver/oracle, compare frozen input hashes, and review the 600x600 screenshot.

2026-10-22 baseline evidence is separate: initial V1 captured 14PASS/6FAIL with
Playwright's default launch settings. Final tests strengthen that oracle to a
fixed 24 assertions and require sandbox=true. Both installed Chrome and Edge
then timed out creating the first page (`PHONE_PAGE_TIMEOUT`, zero assertions,
contexts/browser closed in V4/V5). That historical environment failure is resolved
by the reviewed normal process context below; sandbox was never turned off for it.

## Multiple camera aliases (latest user reproduction)

`--scenario aliases --out output/playwright/camera-aliases-<fresh-name>` uses the
actual phrase input and Add button three times, checks second/third entries,
and verifies three matching displayed rows. It clicks the real
save button, reloads, and checks all three values plus the legacy camera word.
This deliberately uses a synthetic settings transport, so persistence here is
only the UI/transport contract. It does **not** prove actual database persistence
or recognition. The result retains `missingAcceptance` for recognition of each
saved alias in the real backend and cannot report full PASS until that is tested
in an authorized isolated backend fixture. No mock alias matcher is substituted.
Actual user settings are never saved. R1 work is excluded. No user photograph has
been received; only generated canvas images are used.
The seven UI assertions export `UI-SAVED-CAMERA-ALIASES.json` for the existing
real NovaFocusSettings/NovaWakeMatcher fixture to consume; this driver never
substitutes a fake recognizer. Recognition remains a separate required gate.

## Normal sandboxed execution context diagnosis

The outer restricted executor caused the new Chromium process to exit during
first-page creation: internal child access-denied exit code and broker exit were
observed before any navigation. A formally reviewed normal-process run created
the same sandboxed private browser/page immediately. Browser sandbox stays true,
GPU stays disabled, no real user profile or public site is used. Request the
normal-process review for this exact test command rather than disabling sandbox.

The timing correction preserves all24 assertions and waits up to7s for the real
renderer to finish the expected answer. It replaces an invalid fixed80ms sample;
partial text is now insufficient to pass. Initial state is OFF (no camera wake),
matching real settings-entry conditions. Fixture metadata URL canaries must stay
out of answer DOM; document meaning is not discarded and inference/summary quality
still needs actual service/model evidence. Only explicit Nova ends camera mode.

Final evidence: `camera-browser-diagnose-s4-1402e927/REPORT.md`. The same final
oracle reproduced old modules16PASS/8FAIL and current modules24/24PASS, with
sandbox enabled and no operating traffic. The Add-button UI scenario has7/7
UI assertions PASS; its exit2 intentionally preserves the outstanding real
backend-recognition requirement. Generic recorder test-count0 is not the browser
assertion count; use `RESULTS.json`. The exported saved-alias JSON is the handoff
input for actual NovaFocusSettings/NovaWakeMatcher validation, not a fake matcher.
