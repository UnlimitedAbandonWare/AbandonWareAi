# R1 display settings user-simulation report
run 2026-10-17T13:32:19.897Z | app.js sha256 56f6596e421d | sourceStable=true | network=0 | anomalies=9 {"HIGH":4,"LOW":3,"MED":2}

| sev | scenario | check | expected | actual | why | evidence |
|---|---|---|---|---|---|---|
| HIGH | S15-transcript-keep-cue-idle-hide | whileSpeaking.cueVisible@32s | "Cue: ask about battery life" | "" | cue must stay visible while the user keeps speaking (idle timer should restart on each utterance); receiver.js:152-153 expires it hintTtlMs after FIRST show regardless of speech | receiver.js:142-153 |
| HIGH | S15-transcript-keep-cue-idle-hide | idle25s.transcriptKept | "utterance 32000" | "" | transcript must stay visible/kept after idle; only cues auto-hide. receiver.js:158/167 clears it transcriptTtlMs after show (dot run 2fdfcd9b timerTrace at14000 empty caption) | receiver.js:158-168 |
| HIGH | S15-transcript-keep-cue-idle-hide | idle85s.transcriptKept | "utterance 32000" | "" | transcript still kept after long idle | receiver.js:158-168 |
| HIGH | S15-transcript-keep-cue-idle-hide | idle.samePoll.transcriptKept | "utterance 32000" | "" | identical poll during silence keeps transcript (currently suppressedCaptionKey hides it for good) | receiver.js:165 |
| LOW | S15-transcript-keep-cue-idle-hide | nextUtterance.sameCueId.reappears | "Cue: mention warranty" | "" | if the server re-sends the same card on a new utterance, retiredHintKeys suppresses it forever (receiver.js:147) - spec says the help overlay reappears on next utterance | receiver.js:141,147 |
| MED | S22-stt-apply-before-ready | preReady.savedClaimHonored | true | false | the settings screen said the STT choice was saved before the page was ready, but it never reached the owner server and ready hydration silently replaced it | app.js:103-104 vs :92/:198 |
| LOW | S22-stt-apply-before-ready | afterReady.statusConsistent | true | false | stt-status still says saved while the control shows a different engine | app.js:104 |
| MED | S23-segment-custom-empty | customEmpty.serverSegment(unchanged) | 10 | 0 | an empty custom segment is sent as 0 and silently switches capture to continuous | app.js:370 Number("")=0 vs DisplayRelay.java:47 |
| LOW | S23-segment-custom-empty | customEmpty.userTold | true | false | the wearer must be told the custom value is invalid | app.js:370 |

## steps
```
[S1-roundtrip] open settings, connected
[S1-roundtrip] saved all; server={"hints":true,"seg":7,"lens":{"transcriptFontPx":30,"hintFontPx":28,"transcriptMaxLines":6,"hintPageLines":9,"transcriptTtlMs":20000,"hintTtlMs":20000,"autoPageMs":5000,"triggerQuietMs":2500,"cueCooldownMs":10000,"forceAfterMs":180000,"hintTargetChars":800,"historyEnabled":false,"topicResetEnabled":true,"historyWindowMs":60000,"historyMaxChars":500,"historyMaxTokens":200,"sttPolicy":{"engine":"soniox","fallbackAllowed":true,"allowedFallbacks":["deepgram"]}}}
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
[S2-stale-local-override] ok reload.autoWritesToServer=[]
[S2-stale-local-override] ok reload.server.hintsEnabled=false
[S2-stale-local-override] ok reload.server.segment=0
[S3-reset] preset READ_EASY + context saved, then reset
[S3-reset] ok reopen.font="26"
[S3-reset] ok reopen.history=true
[S3-reset] ok reopen.localCache.lensDisplay=undefined
[S3-reset] ok reload.font="26"
[S3-reset] ok reload.history=true
[S3-reset] ok reload.localCache.lensDisplay=undefined
[S4-new-device-or-cleared-storage] saved stt=local, device=mic-42; now glasses webview / other browser with empty storage, same account
[S4-new-device-or-cleared-storage] ok otherDevice.stt-engine="local"
[S5-preset-roundtrip] ok reopen.ld-preset="DENSE"
[S5-preset-roundtrip] ok reopen.font="22"
[S5-preset-roundtrip] ok reload.ld-preset="DENSE"
[S5-preset-roundtrip] ok reload.font="22"
[S6-hints-vs-autovoice] ok local.hints=true
[S6-hints-vs-autovoice] ok doubleToggle.server==local=true
[S7-hint-font-reset-cache] hint font 34 applied; cache.hintFontPx=34
[S7-hint-font-reset-cache] hint font reset; server.hintFontPx=26
[S7-hint-font-reset-cache] ok ui.ld-hint-font(after reset)="26"
[S7-hint-font-reset-cache] ok localCache.lensDisplay.hintFontPx(after reset)=26
[S7-hint-font-reset-cache] ok reopen.ld-hint-font="26"
[S7-hint-font-reset-cache] ok reload.ld-hint-font="26"
[S8-segment-ui-server-truth] device A applied segment=10; server.segmentSeconds=10
[S8-segment-ui-server-truth] device B (empty storage) segment-status text="10초 단위 · 다음 수음부터 적용"
[S8-segment-ui-server-truth] ok otherDevice.segment-preset="10"
[S8-segment-ui-server-truth] ok otherDevice.autoWritesToServer=[]
[S9-restart-restore] saved hints=true segment=10; server restarts (new session id, defaults hints=false segment=0)
[S9-restart-restore] ok restart.server.hintsEnabled=true
[S9-restart-restore] ok restart.server.segment=10
[S10-same-session-adopt-cache] ok reopen.localCache={"hints":false,"segment":0}
[S11-lens-range-validation] font 40 applied; error="전사 글자 크기는 20~36px로 입력해 주세요. (코드: invalid_lens_settings)" server.font=26
[S11-lens-range-validation] ok server.transcriptFontPx(unchanged)=26
[S11-lens-range-validation] ok errorNamesTheRange=true
[S11-lens-range-validation] ok clientRangeCheckBeforeSend=0
[S11-lens-range-validation] ok localCache.lensDisplay(untouched)=undefined
[S12-concurrent-page-overwrite] page B applied font 30; server v2 font=30
[S12-concurrent-page-overwrite] ok pageA.ui.ld-cap-font(after push)="30"
[S12-concurrent-page-overwrite] page A changed only hint chars=800 and applied; server font=30 error=""
[S12-concurrent-page-overwrite] ok server.transcriptFontPx(after A apply)=30
[S12-concurrent-page-overwrite] ok server.hintTargetChars=800
[S13-offline-save-failure] offline hc-apply; error="연결 상태를 확인하고 다시 시도해 주세요. (코드: request_failed)"
[S13-offline-save-failure] ok server.historyWindowMs(unchanged)=0
[S13-offline-save-failure] ok localCache(unchanged)="{\"confirmedAssistId\":\"fixture-assist\"}"
[S13-offline-save-failure] ok ui.keepsDraft="60"
[S13-offline-save-failure] ok errorShown=true
[S13-offline-save-failure] ok ui.keepsDraftAfterReconnectPush="60"
[S13-offline-save-failure] ok retry.server.historyWindowMs=60000
[S13-offline-save-failure] ok reopen.ui.hc-window="60"
[S14-display-reset-stt-consistency] ok server.sttPolicy.engine(after stt-apply)="soniox"
[S14-display-reset-stt-consistency] page A pressed display reset; server sttPolicy={"engine":"soniox","fallbackAllowed":true,"allowedFallbacks":["deepgram"]} local={"engine":"soniox","fallbackAllowed":true,"allowedFallbacks":["deepgram"]}
[S14-display-reset-stt-consistency] ok serverEqualsLocal.sttPolicy(after ld-reset)="{\"engine\":\"soniox\",\"fallbackAllowed\":true,\"allowedFallbacks\":[\"deepgram\"]}"
[S14-display-reset-stt-consistency] ok otherDevice.stt-engine(after A reset)="soniox"
[S15-transcript-keep-cue-idle-hide] settings: transcriptTtlMs=20000 hintTtlMs=20000 (defaults, used as cue idle). Speaker talks every 4s for 32s, cue req-1 shown at t=0
[S15-transcript-keep-cue-idle-hide] ANOMALY HIGH whileSpeaking.cueVisible@32s: expected="Cue: ask about battery life" actual=""
[S15-transcript-keep-cue-idle-hide] ok whileSpeaking.transcript@32s="utterance 32000"
[S15-transcript-keep-cue-idle-hide] ok idle25s.cueHidden=""
[S15-transcript-keep-cue-idle-hide] ANOMALY HIGH idle25s.transcriptKept: expected="utterance 32000" actual=""
[S15-transcript-keep-cue-idle-hide] ANOMALY HIGH idle85s.transcriptKept: expected="utterance 32000" actual=""
[S15-transcript-keep-cue-idle-hide] ANOMALY HIGH idle.samePoll.transcriptKept: expected="utterance 32000" actual=""
[S15-transcript-keep-cue-idle-hide] ok nextUtterance.transcript="next utterance"
[S15-transcript-keep-cue-idle-hide] ok nextUtterance.cueReappears="Cue: mention warranty"
[S15-transcript-keep-cue-idle-hide] ANOMALY LOW nextUtterance.sameCueId.reappears: expected="Cue: mention warranty" actual=""
[S15-transcript-keep-cue-idle-hide] ok hide.noExtraRequests=true
[S16-stt-apply-rejected] ok server.sttPolicy.engine(after first apply)="soniox"
[S16-stt-apply-rejected] 409 on stt-apply; error="다른 기기에서 먼저 저장했습니다. 화면을 새로 고친 뒤 다시 적용해 주세요. (코드: lens_setting" local={"engine":"soniox","fallbackAllowed":true,"allowedFallbacks":["deepgram"]} server="deepgram"
[S16-stt-apply-rejected] ok conflict.localCache.sttPolicy(unchanged)="{\"engine\":\"soniox\",\"fallbackAllowed\":true,\"allowedFallbacks\":[\"deepgram\"]}"
[S16-stt-apply-rejected] ok conflict.errorShown=true
[S16-stt-apply-rejected] ok conflict.statusNotSaved=true
[S16-stt-apply-rejected] ok conflict.ui.keepsDraft="local"
[S16-stt-apply-rejected] offline stt-apply on device B; local={"engine":"deepgram","fallbackAllowed":false,"allowedFallbacks":[]} server="deepgram"
[S16-stt-apply-rejected] ok offline.localCache.sttPolicy(unchanged)="{\"engine\":\"deepgram\",\"fallbackAllowed\":false,\"allowedFallbacks\":[]}"
[S17-display-reset-keeps-autovoice] page A pressed display reset; server autoVoice={"modeEnabled":false,"hintsEnabled":true,"phrases":[{"language":"ko","text":"hey nova"}],"language":"ko","hintLines":5,"hintChars":200,"preset":"general"}
[S17-display-reset-keeps-autovoice] ok server.autoVoice.phrases(after ld-reset)=1
[S17-display-reset-keeps-autovoice] ok server.autoVoice.hintLines(after ld-reset)=5
[S18-lens-600x600-guard] ok viewport.width=600,height=600=true
[S18-lens-600x600-guard] ok viewport.noScale=true
[S18-lens-600x600-guard] ok htmlBody.600x600.overflowHidden=true
[S18-lens-600x600-guard] ok receiver.defaultStageHeight=582
[S19-stt-policy-cross-device] device B applied deepgram; server="deepgram" A.local="soniox"
[S19-stt-policy-cross-device] ok livePush.A.localCache.engine(after B apply)="deepgram"
[S19-stt-policy-cross-device] ok reopen.A.localCache.engine(after B apply)="deepgram"
[S19-stt-policy-cross-device] ok reopen.A.ui.stt-engine(after B apply)="deepgram"
[S20-autovoice-draft-kept] ok hydrate.phrases=["hey nova"]
[S20-autovoice-draft-kept] wearer edited phrase 1 and added phrase 2 (not saved yet); toggles hints off
[S20-autovoice-draft-kept] after av-hints save: server.hintsEnabled=false ui.phrases=["hey nova please","okay glasses"]
[S20-autovoice-draft-kept] ok hintsToggle.server.hintsEnabled=false
[S20-autovoice-draft-kept] ok hintsToggle.unsavedPhrasesKept=["hey nova please","okay glasses"]
[S20-autovoice-draft-kept] ok livePush.unsavedPhraseKept="draft A"
[S21-stt-draft-stale-capture] device A applied soniox, then picked local without applying (draft)
[S21-stt-draft-stale-capture] device B applied deepgram; server="deepgram" A.local="deepgram" A.ui="local"
[S21-stt-draft-stale-capture] ok draft.livePush.captureCache.engine="deepgram"
[S21-stt-draft-stale-capture] ok draft.livePush.ui.keepsDraft="local"
[S21-stt-draft-stale-capture] ok draft.livePush.statusNotice=true
[S21-stt-draft-stale-capture] device C stt-apply local -> 409 (stale version); C.local="deepgram"
[S21-stt-draft-stale-capture] ok afterRejectedApply.livePush.captureCache.engine="soniox"
[S22-stt-apply-before-ready] pre-ready apply (disabled=false): status="저장했습니다. 다음 수음 시작부터 적용되며 현재 수음과 재연결은 기존 선" local="soniox" serverWrites+0
[S22-stt-apply-before-ready] after ready: server="deepgram" cache="deepgram" ui="deepgram" status="저장했습니다. 다음 수음 시작부터 적용되며 현재 수음과 재연결은 기존 선"
[S22-stt-apply-before-ready] ANOMALY MED preReady.savedClaimHonored: expected=true actual=false
[S22-stt-apply-before-ready] ok afterReady.captureCache.matchesServer="deepgram"
[S22-stt-apply-before-ready] ANOMALY LOW afterReady.statusConsistent: expected=true actual=false
[S22-stt-apply-before-ready] ok afterReady.applyEnabled=false
[S23-segment-custom-empty] ok custom10.serverSegment=10
[S23-segment-custom-empty] custom emptied + apply: server segment=0 error="" stored=0
[S23-segment-custom-empty] ANOMALY MED customEmpty.serverSegment(unchanged): expected=10 actual=0
[S23-segment-custom-empty] ANOMALY LOW customEmpty.userTold: expected=true actual=false
```