# R1 display settings user-simulation report
run 2026-10-17T06:18:01.085Z | app.js sha256 b2f9be52944b | sourceStable=true | network=0 | anomalies=6 {"HIGH":3,"MED":2,"LOW":1}

| sev | scenario | check | expected | actual | why | evidence |
|---|---|---|---|---|---|---|
| HIGH | S2-stale-local-override | reload.autoWritesToServer | [] | [{"op":"hints","value":true},{"op":"relay","segment":10}] | reopening the settings screen silently re-posts stale localStorage hints/segment over the newer server value (app.js:177-181); server echo should be authoritative like lens prefs (:182-183) | app.js:180-181 |
| HIGH | S2-stale-local-override | reload.server.hintsEnabled | false | true | newer server value must not be reverted by a page reload | app.js:180 |
| HIGH | S2-stale-local-override | reload.server.segment | 0 | 10 | newer server value must not be reverted by a page reload | app.js:181 |
| MED | S4-new-device-or-cleared-storage | otherDevice.stt-engine | "local" | "" | STT policy is localStorage-only (app.js:84) - never sent to server, so it is lost on another device/webview or after storage clear | app.js:77-86 |
| LOW | S7-hint-font-reset-cache | localCache.lensDisplay.hintFontPx(after reset) | 26 | 34 | ld-hint-font-reset (app.js:398) does not saveSetting -> local lensDisplay cache keeps the stale pre-reset hint font while server says 26 | app.js:398 vs :397 |
| MED | S8-segment-ui-server-truth | otherDevice.segment-preset | "10" | "" | segment select is hydrated only from local cache (app.js:311), never from server relay.segmentSeconds, so device B shows a different value than the status line (:159); pressing Apply there silently overwrites the server value | app.js:311 vs :159 |

## steps
```
[S1-roundtrip] open settings, connected
[S1-roundtrip] saved all; server={"hints":true,"seg":7,"lens":{"transcriptFontPx":30,"hintFontPx":28,"transcriptMaxLines":6,"hintPageLines":9,"transcriptTtlMs":20000,"hintTtlMs":20000,"autoPageMs":5000,"triggerQuietMs":2500,"cueCooldownMs":10000,"forceAfterMs":180000,"hintTargetChars":800,"historyEnabled":false,"topicResetEnabled":true,"historyWindowMs":60000,"historyMaxChars":500,"historyMaxTokens":200}}
[S1-roundtrip] ok reopen.stt="soniox"
[S1-roundtrip] ok reopen.fallback=true
[S1-roundtrip] ok reopen.backup="deepgram"
[S1-roundtrip] ok reopen.segPreset="custom"
[S1-roundtrip] ok reopen.segCustom="7"
[S1-roundtrip] ok reopen.device="mic-42"
[S1-roundtrip] ok reopen.font="30"
[S1-roundtrip] ok reopen.hint="28"
[S1-roundtrip] ok reopen.lines="6"
[S1-roundtrip] ok reopen.hintLines="9"
[S1-roundtrip] ok reopen.history=false
[S1-roundtrip] ok reopen.window="60"
[S1-roundtrip] ok reopen.chars="500"
[S1-roundtrip] ok reopen.tokens="200"
[S1-roundtrip] ok reload.stt="soniox"
[S1-roundtrip] ok reload.fallback=true
[S1-roundtrip] ok reload.backup="deepgram"
[S1-roundtrip] ok reload.segPreset="custom"
[S1-roundtrip] ok reload.segCustom="7"
[S1-roundtrip] ok reload.device="mic-42"
[S1-roundtrip] ok reload.font="30"
[S1-roundtrip] ok reload.hint="28"
[S1-roundtrip] ok reload.lines="6"
[S1-roundtrip] ok reload.hintLines="9"
[S1-roundtrip] ok reload.history=false
[S1-roundtrip] ok reload.window="60"
[S1-roundtrip] ok reload.chars="500"
[S1-roundtrip] ok reload.tokens="200"
[S1-roundtrip] ok localCache.lensDisplay.transcriptFontPx(after ld-apply)=30
[S2-stale-local-override] device A saved hints=true segment=10 (local+server)
[S2-stale-local-override] external change on server: hints=false segment=0 (other device or reset)
[S2-stale-local-override] ANOMALY HIGH reload.autoWritesToServer: expected=[] actual=[{"op":"hints","value":true},{"op":"relay","segment":10}]
[S2-stale-local-override] ANOMALY HIGH reload.server.hintsEnabled: expected=false actual=true
[S2-stale-local-override] ANOMALY HIGH reload.server.segment: expected=0 actual=10
[S3-reset] preset READ_EASY + context saved, then reset
[S3-reset] ok reopen.font="26"
[S3-reset] ok reopen.history=true
[S3-reset] ok reopen.localCache.lensDisplay=undefined
[S3-reset] ok reload.font="26"
[S3-reset] ok reload.history=true
[S3-reset] ok reload.localCache.lensDisplay=undefined
[S4-new-device-or-cleared-storage] saved stt=local, device=mic-42; now glasses webview / other browser with empty storage, same account
[S4-new-device-or-cleared-storage] ANOMALY MED otherDevice.stt-engine: expected="local" actual=""
[S5-preset-roundtrip] ok reopen.ld-preset="DENSE"
[S5-preset-roundtrip] ok reopen.font="22"
[S5-preset-roundtrip] ok reload.ld-preset="DENSE"
[S5-preset-roundtrip] ok reload.font="22"
[S6-hints-vs-autovoice] ok local.hints=true
[S6-hints-vs-autovoice] ok doubleToggle.server==local=true
[S7-hint-font-reset-cache] hint font 34 applied; cache.hintFontPx=34
[S7-hint-font-reset-cache] hint font reset; server.hintFontPx=26
[S7-hint-font-reset-cache] ok ui.ld-hint-font(after reset)="26"
[S7-hint-font-reset-cache] ANOMALY LOW localCache.lensDisplay.hintFontPx(after reset): expected=26 actual=34
[S7-hint-font-reset-cache] ok reopen.ld-hint-font="26"
[S7-hint-font-reset-cache] ok reload.ld-hint-font="26"
[S8-segment-ui-server-truth] device A applied segment=10; server.segmentSeconds=10
[S8-segment-ui-server-truth] device B (empty storage) segment-status text="10초 단위 · 다음 수음부터 적용"
[S8-segment-ui-server-truth] ANOMALY MED otherDevice.segment-preset: expected="10" actual=""
[S8-segment-ui-server-truth] ok otherDevice.autoWritesToServer=[]
```