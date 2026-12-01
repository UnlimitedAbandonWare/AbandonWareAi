# demo1-meta-display-simple-caption — runtime-policy-and-fold-patch

> SKILL.md 본문에서 이동된 상세(삭제 없음). skillopt-r3 2026-11-01.

## Runtime policy (FIELD_TESTED)

Canonical runtime details moved here from `AGENTS.md`. Numbers below are **factory defaults only** — current values live in `docs/volatile-knobs.md` → `application-meta-display.yml` / Java constants; stale copies here lose. Live Fold `#lens-display` prefs win; persist via `lensSettings` / `saveSetting('lensDisplay')`.

- **OFFICIAL (Meta-verified):** 600×600 additive display; black background is a transparent canvas. D-pad/Enter focus; interactive controls follow `.focusable`. Scrolling containers, Neural Band, on-glasses text composer, and opt-in drag exist — do **not** absolutize "no scroll" / "no text input".
- **Length policy (configurable; FIELD_TESTED defaults):** generation target `hint-target-chars` and shared hard cap `HINT_TEXT_MAX` — current defaults in `docs/volatile-knobs.md`, never this paragraph. The default hint-generation shape is `minLines`–`maxLines` computed from `hint-target-chars` (`ConversateCardPrompt`) — current values in `docs/volatile-knobs.md`, not a rendering cap. These numbers are **adjustable defaults, not immutable constants**: the user may raise/lower the generation target·cap via dev settings or `application-meta-display.yml` knobs when measured evidence (under-generation vs `finishReason=length`) supports it — never blanket-double tokens/calls/hint counts, and keep other cue routes' default behavior unchanged. On-lens display uses a **measured shared line budget** (transcript+hint, configurable): `#transcript` keeps newest complete units first beside a hint; `#hint` renders a configurable number of lines per page (`hintPageLines`). Transcript/hint font sizes (`transcriptFontPx`/`hintFontPx`) are dev-settings adjustable — adjust layout only by measured fit (`scrollHeight`/`clientHeight`), never by silently overriding a user-chosen size. Transcript size/color/weight must **not** switch when a hint appears or disappears: keep one configured style from first show, and avoid layout jumps on hint show/hide. Goal = a complete hint fast/reliably — not shortest possible.
- **Lens lifecycle:** a hint owns its TTL **from first show** (settings-driven default — `docs/volatile-knobs.md`). Fold 안경 표시 설정 exposes three **independent** integer-second fields (step 1, not presets; validated range in `docs/volatile-knobs.md`): transcript hold, hint hold, page interval. Saved values persist until the user changes them. Server `LensDisplayPrefs` (`transcriptTtlMs` sibling + existing `hintTtlMs` + `autoPageMs`) and client `receiver.js` `state.display` must use the **same applied values** — never a leftover `HINT_TTL_MS` constant or a hidden hardcoded floor. Identical re-polls, transcript updates and page turns never extend the hint; expired/superseded hints stay hidden (judge expiry by expiry time, not by timer callback firing alone). Changing settings must not restart an already-running hint clock or revive an expired hint. `/api/assist/display/lens/text` = `{conversation,hint,hintId,hintExpiresAt,conversationExpiresAt,display}` (`hintId` = `Card.requestId`; text is fallback identity only). `#hint` caps a configurable number of lines per page (`hintPageLines`); longer hints are paged client-side (auto-advance **on by default** — the glasses have no key input, so it is the only page-turn path — `autoPageMs` within the validated range, 0 = off). **Do not shrink/stretch the page interval so the last page still appears before expiry** — if hint TTL is 5 s and page interval is 10 s, page 2 may never show; that is intended. Manual next/prev must always work, `힌트 n/m` in `#status`. `#transcript` fills the remaining share of the configured shared line budget and drops oldest complete units first — never the latest sentence. A settings round trip (UI → server validation → `lens/text` / relay `display` → lens render) must apply without a rebuild/restart **after this code is live**; `localStorage` alone never proves on-glasses application. Out-of-range input is rejected at the input/`invalid_lens_settings` boundary — never silently clamped to another value. Show both the typed seconds and the applied seconds in the Fold menu. Bump `?v=` in `meta/index.html` when `receiver.js` changes.
- **Force-hint / rolling trigger (generation cycle — settings-driven, not frozen):** YAML factory defaults live in `docs/volatile-knobs.md` (`force-after-ms` / `force-min-delta-chars` / `trigger-quiet-ms` / `cooldown-ms` / `display-ttl-ms`); card hold `hintHoldUntil` follows the set hint TTL. The **time** knobs (quiet, cooldown, force-after, display/hint hold, page interval) follow persisted Fold 안경 표시 설정 — after save and after refresh/reconnect the running cycle must change. Do not keep a leftover YAML floor when the user saved a different value (including a saved force-hint interval). Char thresholds stay count gates, not seconds. Rolling path stays deterministic: final utterance with normalized transcript delta ≥ `trigger-min-delta-chars` fires `utterance_end`; accumulated delta plus quiet ≥ the **set** `trigger-quiet-ms` fires `transcript_delta`; both gated by the **set** `cooldown-ms` and `hintHoldUntil`. `sample-probability` was removed — do not reintroduce.
- **Tokens vs characters:** `max-output-tokens` is an API output budget, not characters. For Hangul hints at the configured target/cap (`docs/volatile-knobs.md`), review/raise per-model output budget so replies are not cut; change only with cut evidence (`finishReason=length`) or measured under-generation. A mid-layer Card/DTO/render truncating early is a **hidden cap** — fix that path.
- **Routing / JSON / logs:** adaptive routing from latency EWMA, success rate, timeout/validation failures, and cost — no hardcoded permanent #1 model. JSON: provider native structured output → strict validation → limited recovery → fallback; lenient parsers only for real format drift. Log on existing structured logs; no parallel log system. Do not mark a model stale from its name alone — only official deprecation/retirement, real probe failure, or credential issues.
- **Ops:** Fold6/web = mic/ASR/controls; lens = quiet text. Keep cueHint/Conversate + soft-evidence; no parallel hint stack. Live Java/YAML: compile then ForceRestart/DevWatch; never claim live success from a stale bootRun. Refresh `build/desktop-meta-display*/...` static copies via `processResources` when live loads from build.
- 문서 충돌 시: docs/agents-rules/DEMO1-DOC-TIER.md (MRBD 600x600 = T0, 다른 기기 값 적용 금지)


## Authorized source patch: Fold display + generation timing

When the user wants Fold 개발자 메뉴에서 전사 유지·힌트 유지·페이지 간격 **또는 힌트 생성 주기**(quiet / cooldown / force-after / display hold)를 직접 입력하게 하면, **this is an authorized application-source patch**, not a report, not E0 resume, not a new settings page. Layout/font/output volume stay as they are. `$demo1-meta-display-resume` `sourceMutationAllowed=false` does **not** apply. Skip triad / three-way preflight. Still use work-ledger + `source_edit_session` lease/preimage.


### Menu (reuse, do not duplicate)

Fold `main/resources/static/assets/display/index.html` → **연결·입력 설정** → **안경 표시 설정** (`#lens-display`). Reuse `ld-cap-ttl` / `ld-hint-ttl` / `ld-auto-page` + `app.js` `lensSettings` / `saveSetting('lensDisplay')`. Add sibling integer-second inputs for cue quiet / cooldown / force-after if missing. Do **not** reuse `#segment-preset` (ASR restart). Keep 자동 넘김 `0=끔`. Inputs: `type=number` `step=1`; hold/page use the validated range (`docs/volatile-knobs.md`); force-after range must still accept the YAML factory default — a saved value is never silently clamped. Show typed seconds and server-echoed applied seconds in `#ld-status`. Persist so refresh/reconnect restores the last saved cycle.


### Classify leftover time floors (connect, do not freeze)

| Code | What it limits | This patch |
|---|---|---|
| `LensDisplayPrefs` auto-page / TTL mins and `receiver.js` clamps | page-turn and hold floors | **connect** to saved prefs (`0` still disables auto-page) |
| `receiver.js` hidden 20 s caption cap | transcript hold | **connect** to `transcriptTtlMs` |
| `schedulePages` last-page shrink / 1.2 s floor | page interval | **remove shrink**; use the set interval as-is |
| `ConversateSessionService` YAML `triggerQuietMs` / `forceAfterMs` / `cue.cooldown-ms` | generation cycle | **connect** to persisted Fold prefs — live rolling/force must change after save |
| `hintHoldUntil` / `display-ttl-ms` | card hold while a hint is showing | **follow** the set hint hold, not a leftover 20 s |
| Char gates (`trigger-min-delta-chars` / `force-min-delta-chars`) | generation **counts**, not seconds | leave unless the user asked to tune those |

Entering `1` for a time field must yield 1 s, not a hidden 2 s. A saved 180 s force-hint must not be silently clamped down.


### Independent clocks

`transcriptTtlMs`, `hintTtlMs`, `autoPageMs`, and the cue time prefs are independent. Do not max/min them together. Hint lifetime starts at first show; re-receive / page turn / settings edit must not reset a running clock or revive an expired hint. Rolling-caption start (`ROLLING_EXPIRY`) stays as-is — only the hold **value** becomes the setting. Overflow still uses existing page split; do not shrink fonts or truncate hint text to avoid paging.


### Wire-through files (minimal)

`LensDisplayPrefs.java` (prefs + `describe`/`defaults`/`Patch`), `ConversateSessionService.java` (caption vs hint TTL split; quiet/cooldown/force read prefs), `assets/display/index.html` + `app.js`, `assets/display/meta/receiver.js`, tests. Bump `receiver.js?v=` in `meta/index.html`. First Java deploy: wear `Close-Meta-Display.bat` then `Start-Meta-Display.bat`. After that, changing the numbers must apply without rebuild/restart. Log setting apply / page turn / expiry / cue trigger with applied ms + timestamp only — no transcript, no secrets.


### Verify

1 s and max values, mid values such as 7/23/46, transcript vs hint vs page vs quiet/cooldown/force set independently, `1/2 → 2/2` follows page interval, TTL 5 s + page 10 s with **no** auto-correction, refresh/reconnect keeps last saved prefs **and** the generation cycle.
