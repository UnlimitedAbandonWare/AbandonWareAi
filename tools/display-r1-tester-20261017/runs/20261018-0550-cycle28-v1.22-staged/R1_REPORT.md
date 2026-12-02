# R1 display settings user-simulation report
run 2026-10-17T20:50:38.300Z | app.js sha256 ba7f6944e57f | sourceStable=true | network=0 | anomalies=9 {"HIGH":1,"LOW":6,"MED":2}

| sev | scenario | check | expected | actual | why | evidence |
|---|---|---|---|---|---|---|
| HIGH | S15-transcript-keep-cue-idle-hide | whileSpeaking.cueVisible@32s | "Cue: ask about battery life" | "" | cue must stay visible while the user keeps speaking (idle timer should restart on each utterance); receiver.js:152-153 expires it hintTtlMs after FIRST show regardless of speech | receiver.js:142-153 |
| LOW | S15-transcript-keep-cue-idle-hide | nextUtterance.sameCueId.reappears | "Cue: mention warranty" | "" | if the server re-sends the same card on a new utterance, retiredHintKeys suppresses it forever (receiver.js:147) - spec says the help overlay reappears on next utterance | receiver.js:141,147 |
| MED | S32-context-file-error-feedback | cp949.notConnectionMessage | false | true | a TXT encoding problem is local; telling the wearer to check the connection hides the fix (save the file as UTF-8) that errorMessages.context_limit already states | app.js:292 TextDecoder fatal TypeError -> :71-73 request_failed vs :65 context_limit |
| LOW | S32-context-file-error-feedback | cp949.utf8HintShown | true | false | the rejection text should name the UTF-8 requirement | app.js:65 context_limit |
| LOW | S32-context-file-error-feedback | cp949.inputCleared | true | false | a rejected pick leaves the file selected; re-picking the same (re-saved) file then fires no change event and nothing happens | app.js:296 value reset only on success |
| MED | S32-context-file-error-feedback | utf16.notConnectionMessage | false | true | a TXT encoding problem is local; telling the wearer to check the connection hides the fix (save the file as UTF-8) that errorMessages.context_limit already states | app.js:292 TextDecoder fatal TypeError -> :71-73 request_failed vs :65 context_limit |
| LOW | S32-context-file-error-feedback | utf16.utf8HintShown | true | false | the rejection text should name the UTF-8 requirement | app.js:65 context_limit |
| LOW | S32-context-file-error-feedback | utf16.inputCleared | true | false | a rejected pick leaves the file selected; re-picking the same (re-saved) file then fires no change event and nothing happens | app.js:296 value reset only on success |
| LOW | S32-context-file-error-feedback | oversize.inputCleared | true | false | a rejected pick leaves the file selected; re-picking the same (re-saved) file then fires no change event and nothing happens | app.js:296 value reset only on success |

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
[S15-transcript-keep-cue-idle-hide] ok idle25s.transcriptKept="utterance 32000"
[S15-transcript-keep-cue-idle-hide] ok idle85s.transcriptKept="utterance 32000"
[S15-transcript-keep-cue-idle-hide] ok idle.samePoll.transcriptKept="utterance 32000"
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
[S22-stt-apply-before-ready] pre-ready apply (disabled=true): status="" local=null serverWrites+0
[S22-stt-apply-before-ready] after ready: server="deepgram" cache="deepgram" ui="soniox" status="서버의 전사 설정을 불러왔습니다. 적용하지 않은 수정은 그대로 둡니다."
[S22-stt-apply-before-ready] ok preReady.savedClaimHonored=true
[S22-stt-apply-before-ready] ok afterReady.captureCache.matchesServer="deepgram"
[S22-stt-apply-before-ready] ok afterReady.statusConsistent=true
[S22-stt-apply-before-ready] ok afterReady.applyEnabled=false
[S23-segment-custom-empty] ok custom10.serverSegment=10
[S23-segment-custom-empty] custom emptied + apply: server segment=10 error="사용자 지정 구간은 5~60초 사이 정수로 입력하세요." stored=10
[S23-segment-custom-empty] ok customEmpty.serverSegment(unchanged)=10
[S23-segment-custom-empty] ok customEmpty.userTold=true
[S24-autovoice-number-invalid] ok hydrate.lines="3"
[S24-autovoice-number-invalid] phrase edited + hint lines emptied + av-save: lensCalls=0 presentation=[] server.hintLines=3 error="힌트 줄 수는 3~9줄, 힌트 글자는 200~500자 사이 정수로 입력하"
[S24-autovoice-number-invalid] ok emptyLines.noPost=0
[S24-autovoice-number-invalid] ok emptyLines.autoVoiceNotStopped=[]
[S24-autovoice-number-invalid] ok emptyLines.serverUnchanged=3
[S24-autovoice-number-invalid] ok emptyLines.userTold=true
[S24-autovoice-number-invalid] ok fractionChars.noPost=0
[S24-autovoice-number-invalid] ok fractionChars.autoVoiceNotStopped=[]
[S24-autovoice-number-invalid] ok valid.saved=[300,"hey nova please"]
[S25-numeric-input-strictness] ld-cap-lines="6.5" ld-apply: posts=0 error="전사 줄 수는 3~8줄로 입력해 주세요. (코드: invalid_lens"
[S25-numeric-input-strictness] ok ld-cap-lines=6.5.noPost=0
[S25-numeric-input-strictness] ok ld-cap-lines=6.5.serverUnchanged=["{\"transcriptFontPx\":26,\"hintFontPx\":26,\"transcriptMaxLines\":4,\"hintPageLines\":11,\"transcriptTtlMs\":20000,\"hintTtlMs\":20000,\"autoPageMs\":5000,\"triggerQuietMs\":2500,\"cueCooldownMs\":10000,\"forceAfterMs\":180000,\"hintTargetChars\":1000,\"historyEnabled\":true,\"topicResetEnabled\":true,\"historyWindowMs\":0,\"historyMaxChars\":0,\"historyMaxTokens\":0}",1]
[S25-numeric-input-strictness] ok ld-cap-lines=6.5.userToldRange=true
[S25-numeric-input-strictness] ok ld-cap-lines=6.5.draftKept="6.5"
[S25-numeric-input-strictness] ld-hint-lines="-5" ld-apply: posts=0 error="힌트 페이지 줄 수는 4~13줄로 입력해 주세요. (코드: invalid"
[S25-numeric-input-strictness] ok ld-hint-lines=-5.noPost=0
[S25-numeric-input-strictness] ok ld-hint-lines=-5.serverUnchanged=["{\"transcriptFontPx\":26,\"hintFontPx\":26,\"transcriptMaxLines\":4,\"hintPageLines\":11,\"transcriptTtlMs\":20000,\"hintTtlMs\":20000,\"autoPageMs\":5000,\"triggerQuietMs\":2500,\"cueCooldownMs\":10000,\"forceAfterMs\":180000,\"hintTargetChars\":1000,\"historyEnabled\":true,\"topicResetEnabled\":true,\"historyWindowMs\":0,\"historyMaxChars\":0,\"historyMaxTokens\":0}",1]
[S25-numeric-input-strictness] ok ld-hint-lines=-5.userToldRange=true
[S25-numeric-input-strictness] ok ld-hint-lines=-5.draftKept="-5"
[S25-numeric-input-strictness] ld-hint-chars="3e2" ld-apply: posts=0 error="힌트 목표 글자는 240~1100자로 입력해 주세요. (코드: inval"
[S25-numeric-input-strictness] ok ld-hint-chars=3e2.noPost=0
[S25-numeric-input-strictness] ok ld-hint-chars=3e2.serverUnchanged=["{\"transcriptFontPx\":26,\"hintFontPx\":26,\"transcriptMaxLines\":4,\"hintPageLines\":11,\"transcriptTtlMs\":20000,\"hintTtlMs\":20000,\"autoPageMs\":5000,\"triggerQuietMs\":2500,\"cueCooldownMs\":10000,\"forceAfterMs\":180000,\"hintTargetChars\":1000,\"historyEnabled\":true,\"topicResetEnabled\":true,\"historyWindowMs\":0,\"historyMaxChars\":0,\"historyMaxTokens\":0}",1]
[S25-numeric-input-strictness] ok ld-hint-chars=3e2.userToldRange=true
[S25-numeric-input-strictness] ok ld-hint-chars=3e2.draftKept="3e2"
[S25-numeric-input-strictness] ld-cap-font="26.0" ld-apply: posts=0 error="전사 글자 크기는 20~36px로 입력해 주세요. (코드: invalid"
[S25-numeric-input-strictness] ok ld-cap-font=26.0.noPost=0
[S25-numeric-input-strictness] ok ld-cap-font=26.0.serverUnchanged=["{\"transcriptFontPx\":26,\"hintFontPx\":26,\"transcriptMaxLines\":4,\"hintPageLines\":11,\"transcriptTtlMs\":20000,\"hintTtlMs\":20000,\"autoPageMs\":5000,\"triggerQuietMs\":2500,\"cueCooldownMs\":10000,\"forceAfterMs\":180000,\"hintTargetChars\":1000,\"historyEnabled\":true,\"topicResetEnabled\":true,\"historyWindowMs\":0,\"historyMaxChars\":0,\"historyMaxTokens\":0}",1]
[S25-numeric-input-strictness] ok ld-cap-font=26.0.userToldRange=true
[S25-numeric-input-strictness] ok ld-cap-font=26.0.draftKept="26.0"
[S25-numeric-input-strictness] hc-chars="500.5" hc-apply: posts=0 error="참조 범위는 0 또는 5~300초, 글자는 0 또는 200~8192, 토"
[S25-numeric-input-strictness] ok hc-chars=500.5.noPost=0
[S25-numeric-input-strictness] ok hc-chars=500.5.serverUnchanged=["{\"transcriptFontPx\":26,\"hintFontPx\":26,\"transcriptMaxLines\":4,\"hintPageLines\":11,\"transcriptTtlMs\":20000,\"hintTtlMs\":20000,\"autoPageMs\":5000,\"triggerQuietMs\":2500,\"cueCooldownMs\":10000,\"forceAfterMs\":180000,\"hintTargetChars\":1000,\"historyEnabled\":true,\"topicResetEnabled\":true,\"historyWindowMs\":0,\"historyMaxChars\":0,\"historyMaxTokens\":0}",1]
[S25-numeric-input-strictness] ok hc-chars=500.5.userToldRange=true
[S25-numeric-input-strictness] ok hc-chars=500.5.draftKept="500.5"
[S25-numeric-input-strictness] hc-tokens="" hc-apply: posts=0 error="참조 범위는 0 또는 5~300초, 글자는 0 또는 200~8192, 토"
[S25-numeric-input-strictness] ok hc-tokens=.noPost=0
[S25-numeric-input-strictness] ok hc-tokens=.serverUnchanged=["{\"transcriptFontPx\":26,\"hintFontPx\":26,\"transcriptMaxLines\":4,\"hintPageLines\":11,\"transcriptTtlMs\":20000,\"hintTtlMs\":20000,\"autoPageMs\":5000,\"triggerQuietMs\":2500,\"cueCooldownMs\":10000,\"forceAfterMs\":180000,\"hintTargetChars\":1000,\"historyEnabled\":true,\"topicResetEnabled\":true,\"historyWindowMs\":0,\"historyMaxChars\":0,\"historyMaxTokens\":0}",1]
[S25-numeric-input-strictness] ok hc-tokens=.userToldRange=true
[S25-numeric-input-strictness] ok hc-tokens=.draftKept=""
[S25-numeric-input-strictness] hc-window="4" hc-apply: posts=0 error="참조 범위는 0 또는 5~300초, 글자는 0 또는 200~8192, 토"
[S25-numeric-input-strictness] ok hc-window=4.noPost=0
[S25-numeric-input-strictness] ok hc-window=4.serverUnchanged=["{\"transcriptFontPx\":26,\"hintFontPx\":26,\"transcriptMaxLines\":4,\"hintPageLines\":11,\"transcriptTtlMs\":20000,\"hintTtlMs\":20000,\"autoPageMs\":5000,\"triggerQuietMs\":2500,\"cueCooldownMs\":10000,\"forceAfterMs\":180000,\"hintTargetChars\":1000,\"historyEnabled\":true,\"topicResetEnabled\":true,\"historyWindowMs\":0,\"historyMaxChars\":0,\"historyMaxTokens\":0}",1]
[S25-numeric-input-strictness] ok hc-window=4.userToldRange=true
[S25-numeric-input-strictness] ok hc-window=4.draftKept="4"
[S25-numeric-input-strictness] hc-chars="8193" hc-apply: posts=0 error="참조 범위는 0 또는 5~300초, 글자는 0 또는 200~8192, 토"
[S25-numeric-input-strictness] ok hc-chars=8193.noPost=0
[S25-numeric-input-strictness] ok hc-chars=8193.serverUnchanged=["{\"transcriptFontPx\":26,\"hintFontPx\":26,\"transcriptMaxLines\":4,\"hintPageLines\":11,\"transcriptTtlMs\":20000,\"hintTtlMs\":20000,\"autoPageMs\":5000,\"triggerQuietMs\":2500,\"cueCooldownMs\":10000,\"forceAfterMs\":180000,\"hintTargetChars\":1000,\"historyEnabled\":true,\"topicResetEnabled\":true,\"historyWindowMs\":0,\"historyMaxChars\":0,\"historyMaxTokens\":0}",1]
[S25-numeric-input-strictness] ok hc-chars=8193.userToldRange=true
[S25-numeric-input-strictness] ok hc-chars=8193.draftKept="8193"
[S25-numeric-input-strictness] hc-tokens="49" hc-apply: posts=0 error="참조 범위는 0 또는 5~300초, 글자는 0 또는 200~8192, 토"
[S25-numeric-input-strictness] ok hc-tokens=49.noPost=0
[S25-numeric-input-strictness] ok hc-tokens=49.serverUnchanged=["{\"transcriptFontPx\":26,\"hintFontPx\":26,\"transcriptMaxLines\":4,\"hintPageLines\":11,\"transcriptTtlMs\":20000,\"hintTtlMs\":20000,\"autoPageMs\":5000,\"triggerQuietMs\":2500,\"cueCooldownMs\":10000,\"forceAfterMs\":180000,\"hintTargetChars\":1000,\"historyEnabled\":true,\"topicResetEnabled\":true,\"historyWindowMs\":0,\"historyMaxChars\":0,\"historyMaxTokens\":0}",1]
[S25-numeric-input-strictness] ok hc-tokens=49.userToldRange=true
[S25-numeric-input-strictness] ok hc-tokens=49.draftKept="49"
[S25-numeric-input-strictness] ok localCache.untouched=undefined
[S25-numeric-input-strictness] ok validEdges.saved=[0,8192,50]
[S25-numeric-input-strictness] ok validEdges.noError=""
[S25-numeric-input-strictness] ok validLens.saved=[8,240]
[S25-numeric-input-strictness] ok hcReset.contextOnly=[true,0,"{\"transcriptFontPx\":26,\"hintFontPx\":26,\"transcriptMaxLines\":8,\"hintPageLines\":11,\"transcriptTtlMs\":20000,\"hintTtlMs\":20000,\"autoPageMs\":5000,\"triggerQuietMs\":2500,\"cueCooldownMs\":10000,\"forceAfterMs\":180000,\"hintTargetChars\":240,\"historyEnabled\":true,\"topicResetEnabled\":true,\"historyWindowMs\":0,\"historyMaxChars\":8192,\"historyMaxTokens\":50}"]
[S26-apply-in-flight] double ld-apply: posts=1 lines=8 error=""
[S26-apply-in-flight] ok doubleTap.onePost=1
[S26-apply-in-flight] ok doubleTap.saved=8
[S26-apply-in-flight] ok doubleTap.noError=""
[S26-apply-in-flight] hc-apply during ld-apply: hcDisabled=false historyMaxChars=0 draft=500 error="저장 중입니다. 끝난 뒤 다시 눌러 주세요."
[S26-apply-in-flight] ok otherApplyDuringSave.notSilentlyDropped=true
[S26-apply-in-flight] ok otherApplyDuringSave.draftKept="500"
[S27-busy-gate-stop] stop during ld-apply: stoppedDuring=true stoppedAfter=true lines=7 error=""
[S27-busy-gate-stop] ok stopDuringSave.captureStopped=true
[S27-busy-gate-stop] ok stopDuringSave.saveStillApplied=7
[S27-busy-gate-stop] ld-apply during pairing: error="연결 중입니다. 끝난 뒤 다시 눌러 주세요."
[S27-busy-gate-stop] ok applyDuringPair.noticeNotSaveSpecific=false
[S28-segment-cache-restore-shape] cached segment=3 relayTries=[] error="" confirmedAssistId="99999999-0000-4000-8000-000000000028" server.hints=true
[S28-segment-cache-restore-shape] ok seg3.noInvalidReplay=[]
[S28-segment-cache-restore-shape] ok seg3.noErrorOnOpen=""
[S28-segment-cache-restore-shape] ok seg3.sessionConfirmed=true
[S28-segment-cache-restore-shape] ok seg3.hintsStillRestored=true
[S28-segment-cache-restore-shape] cached segment=2.5 relayTries=[] error="" confirmedAssistId="99999999-0000-4000-8000-000000000028" server.hints=true
[S28-segment-cache-restore-shape] ok seg2.5.noInvalidReplay=[]
[S28-segment-cache-restore-shape] ok seg2.5.noErrorOnOpen=""
[S28-segment-cache-restore-shape] ok seg2.5.sessionConfirmed=true
[S28-segment-cache-restore-shape] ok seg2.5.hintsStillRestored=true
[S29-restore-chain-partial-failure] hints 429 on restore: hintTries=1 relayTries=[10] server.segment=10 error="요청 한도에 도달했습니다. 잠시 후 다시 시도하세요. (코드: displ" confirmedAssistId=null
[S29-restore-chain-partial-failure] ok hintsFail.segmentStillReplayed=10
[S29-restore-chain-partial-failure] ok hintsFail.errorShown=true
[S29-restore-chain-partial-failure] ok hintsFail.noRetryOn429=1
[S29-restore-chain-partial-failure] ok hintsFail.sessionNotConfirmed=false
[S30-hints-toggle-confirms-unreconciled] segment replay 429 x1; confirmedAfterRestore=false after hints tap=false server.hints=false cache.segment=10
[S30-hints-toggle-confirms-unreconciled] reload same session: server.segment=10 cache.segment=10 relayCallsOnReload=[10]
[S30-hints-toggle-confirms-unreconciled] ok reload.cachedSegmentKept=10
[S30-hints-toggle-confirms-unreconciled] ok reload.segmentReplayed=10
[S30-hints-toggle-confirms-unreconciled] ok noRetryOn429=1
[S31-copy-lens-failure-feedback] denied: error="주소를 복사하지 못했습니다. ‘Meta AI에 전사 화면 등록’ 버튼을 쓰거나 브라우저의 " note=""
[S31-copy-lens-failure-feedback] ok denied.notConnectionMessage=false
[S31-copy-lens-failure-feedback] ok denied.feedbackShown=true
[S31-copy-lens-failure-feedback] noApi: error="주소를 복사하지 못했습니다. ‘Meta AI에 전사 화면 등록’ 버튼을 쓰거나 브라우저의 " note=""
[S31-copy-lens-failure-feedback] ok noApi.notConnectionMessage=false
[S31-copy-lens-failure-feedback] ok noApi.feedbackShown=true
[S31-copy-lens-failure-feedback] ld-apply during pending copy: posts=1 lines=7 notice=""
[S31-copy-lens-failure-feedback] ok copyPending.noticeNotSaveSpecific=false
[S31-copy-lens-failure-feedback] ok copyPending.applyNotDropped=true
[S32-context-file-error-feedback] cp949: error="연결 상태를 확인하고 다시 시도해 주세요. (코드: request_failed)" status="" bg=0 inputValue="C:\\fakepath\\meeting-notes.txt"
[S32-context-file-error-feedback] ANOMALY MED cp949.notConnectionMessage: expected=false actual=true
[S32-context-file-error-feedback] ANOMALY LOW cp949.utf8HintShown: expected=true actual=false
[S32-context-file-error-feedback] ANOMALY LOW cp949.inputCleared: expected=true actual=false
[S32-context-file-error-feedback] utf16: error="연결 상태를 확인하고 다시 시도해 주세요. (코드: request_failed)" status="" bg=0 inputValue="C:\\fakepath\\meeting-notes.txt"
[S32-context-file-error-feedback] ANOMALY MED utf16.notConnectionMessage: expected=false actual=true
[S32-context-file-error-feedback] ANOMALY LOW utf16.utf8HintShown: expected=true actual=false
[S32-context-file-error-feedback] ANOMALY LOW utf16.inputCleared: expected=true actual=false
[S32-context-file-error-feedback] oversize: error="UTF-8 TXT 파일을 8,000자 이하로 선택해 주세요. (코드: context_lim" status="" bg=0 inputValue="C:\\fakepath\\meeting-notes.txt"
[S32-context-file-error-feedback] ANOMALY LOW oversize.inputCleared: expected=true actual=false
[S32-context-file-error-feedback] utf8ok: error="" status="배경 TXT 준비됨 · 13자 · 힌트 켜기를 선택하면 사용합니다." bg=1 inputValue=""
[S32-context-file-error-feedback] ok utf8ok.backgroundSent=true
```