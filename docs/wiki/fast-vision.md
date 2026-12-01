---
{
  "sources": [
    {
      "path": "main/java/com/example/lms/llm/ModelSelectionException.java",
      "sha12": "559dddaded42"
    },
    {
      "path": "main/java/com/example/lms/assist/FastVisionService.java",
      "sha12": "946c6f692050"
    },
    {
      "path": "main/java/com/example/lms/assist/NovaFocusAnswerService.java",
      "sha12": "a5f591fc71c1"
    },
    {
      "path": "main/resources/static/assets/display/display-focus-controls.js",
      "sha12": "6156592f248c"
    },
    {
      "path": "main/resources/configs/vision-fast.yaml",
      "sha12": "af710d38532e"
    },
    {
      "path": "main/resources/application.yml",
      "sha12": "ebb4dd086a22"
    },
    {
      "path": "main/java/com/example/lms/assist/ConversateApiCueService.java",
      "sha12": "4f406ea37d7a"
    },
    {
      "path": "main/java/com/example/lms/assist/ConversateAnswerPipeline.java",
      "sha12": "61bff59b82cf"
    },
    {
      "path": "main/java/com/example/lms/assist/NovaFocusService.java",
      "sha12": "d35238cd3a9b"
    },
    {
      "path": "main/java/com/example/lms/assist/NovaFocusLensMode.java",
      "sha12": "caba33e3a07f"
    },
    {
      "path": "main/resources/static/assets/display/app.js",
      "sha12": "19c8324ac90d"
    }
  ],
  "verified_at": "2026-10-18T06:04:00+00:00",
  "owner_session": "codex-talkcue-s1b-wiring-f0263171",
  "evidence": "data/agent-handoff/devin-fast-vision-direct-265b5194/EVIDENCE.md",
  "reconciliation_20261015": {
    "task": "display-integration-docs-20261015-0610",
    "scope": "Only listed changed sources/claims; prior receipts retain original scope",
    "paths": [
      "main/java/com/example/lms/assist/FastVisionService.java",
      "main/resources/static/assets/display/display-focus-controls.js"
    ],
    "runtime": "NOT_RUN",
    "device": "NOT_RUN",
    "speedup": null
  },
  "camera_final_gates_20261015": {
    "task": "camera-final-gates-20261015-2040",
    "scope": "Only terminal reconnect-stale upload retry and listed source/test identities",
    "paths": [
      "main/resources/static/assets/display/display-focus-controls.js"
    ],
    "tests": "2 new + 3 related, synthetic",
    "server": "NOT_APPLIED",
    "device": "NOT_RUN"
  },
  "continuity_settings_n4_20261024": {
    "scope": "settings flag bindings only; no capture/runtime/vision policy change",
    "source": "display-focus-controls.js continuity wait/context flags",
    "artifact": "data/agent-handoff/codex-autonomy/n4-settings-20261024/REPORT.md",
    "runtime": "NOT_RUN"
  }
}
---







# Fast Vision (사진 분석 직접 경로)







DEVIN 지시서 20261013 — Ray-Ban Display / Even G2 사진 분석 지연 단축.



사진을 클라이언트에서 축소한 뒤 모델·툴·에이전트 체인을 거치지 않고



API가 경량 비전 모델을 직접 1회 호출해 첫 줄 요약을 먼저 렌즈에 보낸다.







## 경로







```



display-focus-controls.js  captureOnce({maxLongEdge:768, quality:0.7, maxBytes:150*1024})



  (main/resources/static/assets/display/display-focus-controls.js:482)



  -> POST /api/assist/display/focus/snapshot/result



  -> NovaFocusService.generate -> answerWithRetry -> NovaFocusAnswer



  -> NovaFocusAnswerService.answerResult          (vision.mode=fast, imagePresent)



     main/java/com/example/lms/assist/NovaFocusAnswerService.java:91



  -> FastVisionService.answerImage                (신규 — 툴 체인 우회)



     main/java/com/example/lms/assist/FastVisionService.java:97



       OpenAiStreamingChatModel (OpenAI-compatible, LangChain4j 1.0.1)



       primary: gemini-3.5-flash-lite  / fallback: gemini-3.8-flash



       main/resources/configs/vision-fast.yaml:9



```







`vision.mode=tool`이면 기존 `ChatWorkflow` 모델/툴 경로 그대로.







## 첫 줄 우선 스트리밍







- `foldPartial` 누적-prefix 계약을 지켜 완결된 비-마커 줄만 발행한다.



- 첫 번째 fold = 핵심 요약 첫 줄 → 본문 설명이 이어서 누적 발행.



- 마커가 없으면 서버가 `SNAPSHOT_USABLE: 1 | fast` 판정을 보강해 verdict 재시도를 막는다.



- 부분 공개 후 실패는 fallback으로 덮지 않는다(fold 유지, 실패 전파).



- 전환/취소(`current=false`) 이후 도착한 late delta는 fold에 반영되지 않는다 — `Out.delta` 진입부 current 가드(main/java/com/example/lms/assist/FastVisionService.java:166, WP2 devin-wp2-fast-ownership-a67681b0).



- 음성 안내와 무관하게 `View.answerText`에 즉시 발행(W6 — 음성 대기 없음).







## 재시도 정책







- timeout·`backend_unavailable`·`model_unavailable`·`stream_failed` → fallback 1회.



- `provider_unauthorized`·`quota_exceeded`·`rate_limited` 등 → 재시도 없이 보고.



- fallback 소진 실패는 `focus_fast_<code>`로 재분류해 외부 answerWithRetry의 이중 재시도를 막는다.



- 키 부재 → `provider_unauthorized` fail-soft(outbound 0).







## 검색 ON/OFF (W5)







- 마스터 `search.enabled`(configs/vision-fast.yaml, 기본 true).



- 사용자별 `NovaFocusSettings.webSearchEnabled`(설정 UI `nf-web-search`, 이미 지속).



- OFF면: `NovaFocusAnswerService`(SearchDecisionService 호출 차단),



  `ConversateApiCueService`(RAG 웹 확장·미지-답변 웹 보충 차단),



  `ConversateAnswerPipeline`(publicDisplay 웹 결정 차단) — 검색 호출 0, 패시브 검색 신호 없음.



- fast 경로는 구조상 검색/검색 공지를 수행하지 않는다.







## 설정 변수 (configs/vision-fast.yaml ↔ classpath configs/vision-fast.yaml)







| 키 | 기본 | 용도 |



|---|---|---|



| `vision.mode` | `fast` | `fast`=직접 경로 / `tool`=기존 체인 |



| `vision.fast.maxEdge` | 768 | 클라이언트 축소 긴 변 px |



| `vision.fast.quality` | 0.7 | JPEG 품질 |



| `vision.fast.targetBytes` | 153600 | 150KiB 목표 |



| `vision.fast.primary` | `${LLM_VISION_FAST_MODEL:gemini-3.5-flash-lite}` | 기본 모델 |



| `vision.fast.fallback` | `${LLM_VISION_FAST_FALLBACK:gemini-3.8-flash}` | 폴백 모델 |



| `vision.fast.timeout-ms` | 4000 | 호출 한계 |



| `vision.fast.max-tokens` | 512 | 출력 상한 |



| `vision.fast.base-url` | Gemini OpenAI-compat 엔드포인트 | API 주소 |



| `vision.fast.credential-env` | `GEMINI_API_KEY` | 자격 env 이름(값 아님) |



| `vision.fast.prompt` | 첫 줄=15자 내외 핵심… | 전용 프롬프트 |



| `search.enabled` | true | 마스터 검색 스위치 |







## 로그







`[AWX][vision-fast] model=<observed> bytes=<payload> firstCharMs=<n> totalMs=<n> fallback=<bool>`



— 비밀값 없이 모델·바이트·지연만 기록한다.







## 측정 (lane 18196, usable.jpg 6632B / banana.jpg 8319B, Gemini API)







| 경로 | first-char 샘플(ms) | p50 | p95 |



|---|---|---|---|



| tool (기준선, `gemini-3.5-flash-lite` + 툴 체인) | 8185 / 7399 / 7802 | ≈7.8s | ≈8.2s |



| fast (직접 경로, 하니스) | 2053 / 2319 / 2037 / 2621 / 1752 / 2039 | ≈2.05s | ≈2.62s |



| fast (서버 로그 firstCharMs) | 2233 / 2094 / 1794 / 1799 / 1091 / 1384 | ≈1.80s | ≈2.23s |



| tool 모드 + SEARCH_ENABLED=false | terminal latencyMs=9537, search.allowed=false, webRequested=false, groundingStatus=off | ≈9.5s | — |







- 단축률: p50 7802→2046ms ≈ **74% 감소(3.8x)**.



- 검색 OFF 턴에서 검색 호출 0건(로그 SearchDecisionService·web 계열 호출 라인 0).



- LC4j 1.0.1 주의: OpenAI 스트리밍은 `ChatRequest.parameters()`를 `OpenAiChatRequestParameters`로 캐스팅 — 직접 호출 시 명시 필요.







## 알려진 한계







- 다중 이미지 턴(`answerResultImages`)은 기존 어댑터 경로 유지 — fast는 1장.



- 사용자 설정 UI의 마스터 `search.enabled` 노출 토글은 별도 과제(사용자별 토글은 이미 존재).



- 렌즈 표시 설정 패널 추가 항목은 `input-device-harmony` 리스 소유 파일(index.html/app.js)과 겹쳐 이번 범위 제외.







2026-10-15 attempt 종료 경계: once의 accepting 상태와 직렬화된 callback은 complete/error 이후 발행을 닫고, finally는 timeout·direct throw 종료도 닫는다(`main/java/com/example/lms/assist/FastVisionService.java:164`, `main/java/com/example/lms/assist/FastVisionService.java:174`, `main/java/com/example/lms/assist/FastVisionService.java:207`). 전역 current만으로 막지 못하던 이전 primary의 late fold가 backup에 섞이는 회귀는 focused24 tests/4 failures RED976287c4-05a9-4c33-9f38-0105b2d7bca6 exit1에서 동일 명령 GREENd45a281c-94bf-410c-910e-661112feeba9 exit0/24PASS로 전환됐다. 초기 test-only checkpoint 기록 공백과 이전 helper 경로 정정은 [R5 보고서](../../tools/nova-fast-vision-audit-20261015/REPORT.md)에 남는다. 이번 조정은 그 결과·현재 소스를 읽은 것이며 Java 검사를 재실행하지 않았다. 위 2026-10-13 라이브 ms는 당시 역사 자료다. 이번 patch 실제 지연·디바이스는 NOT_RUN, main18180 미반영이다. 입력 controls의 pending close/설정 대기 변경은17/17+Node64/64 합성 증거 범위이며 fast provider 측정으로 바꾸지 않는다.







2026-10-15 bounded adapter 계약: FastVision의 단일 사진 조기 반환과 once terminal guard는 그대로다. R4는 그 이후 기존 adapter 요청의 명시적 answerLengthChars!=null일 때 polish(false)를 설정하여 일반 minWords 확장 호출을 억제했다(`main/java/com/example/lms/assist/NovaFocusAnswerService.java:120`). 단순히 답이 짧다는 조건이 아니다. 실제 workflow+fakeModel에서 bounded 호출2→1·expander1→0, legacy unset 호출2·expander1 보존을 focused44/44 GREEN01da98e3-6978-40a8-9ba5-02062bbde365 exit0으로 확인했다. R4는 FastVision 소스를 수정하지 않았고 실제 ms·served·기기는 NOT_RUN이다. [R4 소스·검증 근거](../../tools/nova-answer-route-audit-20261015/REPORT.md).







2026-10-15 16:40 회차의 adapter 진단: unknown-web retry가 ChatWorkflow의 per-call clear를 거친 뒤에도 원래 trigger/mode/webRetry/reason을 남기도록 기존 if를 try/finally로 감쌌다(`main/java/com/example/lms/assist/NovaFocusAnswerService.java:209`). webRetry는 정책상 허용 의미이며 실제 호출횟수로 바꾸지 않았고, outcome·모델선택·예외전파도 유지했다. 실제 clear를 모사한 성공/빈답/실패 REDc9df197d-7ff5-4e10-8b62-f73b505495b5 exit1/3FAIL→동일testbytes GREENd474fcd9-9ea6-4786-94a1-1a26774f1d18 exit0/3PASS, OFF/owner controls629c0884-19d7-456d-a1ce-a63aaabf8b03 exit0/2PASS. FastVision 소스와 기존 bounded padding 조건은 이 회차에서 수정하지 않았다. 카메라 철회 경합은 [Focus 경계](meta-display-nova-focus.md)에 기록한다. 새 실모델호출·지연측정·runtime/device검증은없다. [WP1근거](../../data/agent-handoff/codex-autonomy/display-unknown-trace-20261015-0748/REPORT.md).











2026-10-15 camera final-gates consumer boundary: the existing image-upload retry predicate excludes terminal `focus_session_stale` after reconnect (`main/resources/static/assets/display/display-focus-controls.js:498`). Same synthetic two-method command changed from RED25149e92-b40c-4513-8d9d-79653590edd0 exit1/1PASS1FAIL to GREEN725b2234-2f4a-4173-be63-1128a5dad96b exit0/2PASS; network/503 retain one same-image retry,403 has none. Three related cancellation methods passed in b7c74bc0-c884-4d71-8b5e-97e6e8affa93 exit0. FastVisionService, provider routing and the existing once-attempt terminal guard were not changed. This new consumer result is source-only; server application, provider timing and physical display remain NOT_RUN. [Evidence](../../data/agent-handoff/codex-autonomy/camera-final-gates-20261015-2040/green-final/run.json).







2026-10-18 Talk Cue S2 source-map refresh: `ConversateApiCueService` gained only the recap-generation adapter, reusing the existing API routing with an explicit single-attempt cap and strict recap validation. FastVision behavior and provider runtime were not changed or rerun; those claims remain NOT_RUN.











2026-10-20 judge30: requestedSelectionMode records AUTO/FIXED model-selection metadata; the six-argument ModelOutcome constructor remains compatible. Only hashes for judge30-owned sources above were refreshed; other dated evidence retains its prior scope. See [judge30 source application](judge30-nova-focus-source-apply.md) for the exact source/test boundary.











2026-10-21 scoped camera-profile update: main/resources/static/assets/display/display-focus-controls.js:588 cancels the owned pending claim/capture only after a successfully saved phone/watch profile change. Encoding bounds at :499 and same-image retry at :514-516 are unchanged. Focused profile regression RED 2 PASS/5 FAIL -> GREEN 7 PASS; full client69 PASS. This source hash update verifies that narrow cancellation contract; prior backend/provider and runtime receipts retain their earlier scope. Postpatch native browser, Fold6 and live vision are NOT_RUN here. [Evidence](../../data/agent-handoff/codex-autonomy/focus-camera-profile-20261021-34879e3f/REPORT.md).











2026-10-22 Gemini missing-evidence presentation (task 7ccf1d2f): standalone internal `evidence_needed` envelopes become explicit Korean uncertainty in the shared phone/lens projection (`main/java/com/example/lms/assist/NovaFocusAnswerService.java:419`). Ordinary prose and literal inline/fenced code are preserved. The unchanged ungrounded publication guard retains null grounding and never claims a successful search. This source hash identifies the current file; this addendum rechecks only the three-line presentation change and does not recertify the earlier dated claims. Exact production projection methods with real JUnit assertions changed from 3 PASS/3 FAIL to 6 PASS/0 FAIL; full adapter/provider/device/deployed verification remains NOT_RUN. [Bound RED/GREEN evidence](../../data/agent-handoff/codex-autonomy/gemini-evidence-needed-display-20261022-7ccf1d2f/green-final/result.json).







2026-10-22 10:18 KST preservation correction (task ce556179): the earlier b1 marker candidate was rejected for consuming prose and following safety/answer paragraphs. Recognition is now limited to bounded standalone diagnostic lines (`main/java/com/example/lms/assist/NovaFocusAnswerService.java:419`), with no DOTALL or free prose-prefix match. Ordinary explanations, multiline safety/substantive text, and following sentences on the same line remain intact. Original six tests are byte-identical; original6 plus preservation5 pass 11/11, and the unchanged independent reviewer oracle passes 4/4. This source identity supersedes the earlier b1 candidate; provider search and deployed behavior remain unverified. [Current preservation evidence](../../data/agent-handoff/codex-autonomy/gemini-marker-preservation-20261022-ce556179/green/result.json).



2026-10-22 camera phrase settings (role2): existing `cameraWakeWord`/`cameraAliases` storage is reused. The explicit Add button accumulates more than one phrase (`main/resources/static/assets/display/display-focus-controls.js:463`); shared validation rejects blank entries, duplicates, bounds and command collisions (`main/resources/static/assets/display/display-focus-controls.js:21`), and save uses that same validator (`main/resources/static/assets/display/display-focus-controls.js:585`). Real Edge DOM with a synthetic memory backend verified add three, save, reload, edit and clear. The exact three saved aliases were passed to the Java matcher, alongside isolated H2 persistence checks. This is source/synthetic evidence; deployment and hardware are NOT_RUN. Evidence: `data/agent-handoff/codex-autonomy/camera-phrases-settings-role2-20261022/REPORT.md`. Earlier source hashes and historical claims retain their prior scope; this task does not refresh unrelated camera-control evidence.





2026-10-22 camera answer intent (camera-answer-intent-20261022-f0a01f36): the existing snapshot instruction now prioritizes the current question and visible evidence, separates a URL complaint from a genuine definition request, and summarizes only actually supplied/verified URL document content (`main/java/com/example/lms/assist/NovaFocusService.java:847`). Default answers are brief; explicit detail requests may expand; price/product/model certainty requires visible or verified evidence (`main/java/com/example/lms/assist/NovaFocusService.java:849`). SCENE/OBJECT/ASK and the common fast prompt follow that policy while TEXT/TRANSLATE instructions stay intact (`main/java/com/example/lms/assist/NovaFocusLensMode.java:6`, `main/resources/configs/vision-fast.yaml:15`). The same frozen 8 new tests plus unchanged 24 FastVision/5 LensMode tests go RED33/4 to GREEN37/0 using complete current classes with fake model calls and synthetic images. No provider/model/routing settings changed. Camera lifecycle, alias UI, actual model recognition/repair semantics, hardware and live deployment are NOT_RUN by this role. [Scoped evidence](../../data/agent-handoff/codex-autonomy/camera-answer-intent-20261022-f0a01f36/REPORT.md).





2026-10-22 camera integrated preservation (camera-integration-preservation-20261022-4d2cff79): shared instructions now precede the unchanged current lens question and original question (`main/java/com/example/lms/assist/FastVisionService.java:244`). The photo contract permits explicit detail/lens format and question-relevant OCR/price; price parsing collects monetary claims instead of unrelated technical numbers, and reference blocks preserve following ordinary/safety bullets (`main/java/com/example/lms/assist/NovaFocusAnswerService.java:454`, `main/java/com/example/lms/assist/NovaFocusAnswerService.java:474`, `main/java/com/example/lms/assist/NovaFocusAnswerService.java:555`). Identical original37 + unchanged S3policy19 + additive7 go RED57/6 to source GREEN63/0 using current classes with fake provider calls. No assertion, provider/model/config/camera lifecycle changes. Independent review, real-model/image semantics, physical glasses and deployment remain NOT_RUN. [Current scoped evidence](../../data/agent-handoff/codex-autonomy/camera-integration-preservation-20261022-4d2cff79/REPORT.md).





2026-10-22 photo price provenance/safety (camera-price-provenance-20261022-3982d768): reported photo amounts retain currency/conditions but carry misreading/no-independent-verification notice; FastVision logs photoPriceVerification=not_performed (`main/java/com/example/lms/assist/NovaFocusAnswerService.java:454`, `main/java/com/example/lms/assist/NovaFocusAnswerService.java:464`, `main/java/com/example/lms/assist/FastVisionService.java:152`). Unsupported price spans are replaced without removing same-line core/safety advice (`main/java/com/example/lms/assist/NovaFocusAnswerService.java:517`). Original63+provenance8+safety3 PASS74; the unchanged independent R6MeaningProbe goes2/1 to3/0. Current-source mock14 remains13/14 and fake-OCR truth counterexample remains FAIL: qualification is not independent pixel validation. Real model/device/latest-frame/deployment are NOT_RUN. [Scoped evidence](../../data/agent-handoff/codex-autonomy/camera-price-provenance-20261022-3982d768/REPORT.md).



2026-10-22 sequential-turn settings (role2, UI scope only): `utteranceQuietMs` remains integer milliseconds with legacy DTO range500..5000 and default1200 unchanged. New UI choices are3/4/5 seconds and the existing stored value is preserved as an explicit legacy option (`main/resources/static/assets/display/display-focus-controls.js:324`); an edited value outside3000..5000 is rejected before request (`main/resources/static/assets/display/display-focus-controls.js:583`). Photo inclusion for ordinary Focus and global camera permission retain their existing keys. Automatic camera photo analysis and sequential silence wait are not alternatives.4000ms is used only in synthetic profiles. Runtime final/photo/output gating belongs to role1 and is not claimed verified by this settings patch. Evidence: `data/agent-handoff/codex-autonomy/sequential-turn-settings-role2-20261022/REPORT.md`; prior source hashes retain their historical scope.



2026-10-23 photo meaning preservation (photo-meaning-preservation-r6-20261023-077f1564): single-line fences and descriptive link labels retain their answer/safety text; formatting is unwrapped before diagnostic filtering (`main/java/com/example/lms/assist/NovaFocusAnswerService.java:493`). Shared snapshot control grammar reserves usable/unusable verdicts and machine key/value or bare-token lines while allowing ordinary prose about a printed token (`main/java/com/example/lms/assist/NovaFocusAnswerService.java:491`, `main/java/com/example/lms/assist/FastVisionService.java:51`, `main/java/com/example/lms/assist/NovaFocusService.java:878`). Genuine reference-only labels, URL suppression and price uncertainty remain. No settings, capture timing or provider changes. Fixed independent oracle 4PASS/4FAIL to8PASS/0FAIL; original74 plus additive24 focused checks98PASS. Bold diagnostic labels also checked in final and partial output. Synthetic source proof only; actual model, runtime deployment and device NOT_RUN. Scope does not refresh unrelated historical claims or old State4/geometry1 failures. Evidence: `data/agent-handoff/codex-autonomy/photo-meaning-preservation-r6-20261023-077f1564/REPORT.md`.



2026-10-23 mixed photo diagnostic follow-up (photo-mixed-diagnostic-r6-20261023-b7081036): after photo wrapper normalization, bounded diagnostic assignments are removed while surrounding core/safety sentences remain (`main/java/com/example/lms/assist/NovaFocusAnswerService.java:504`, `main/java/com/example/lms/assist/NovaFocusAnswerService.java:507`). Final and partial photo output share this path. Structured/quoted values use balanced boundaries; plain diagnostic values use token or sentence boundaries; an unfinished structured tail is deferred. The unchanged independent mixed oracle goes11PASS/5FAIL to16PASS/0FAIL; previous oracle8PASS and focused115PASS (previous98 plus additive17). Supplementary camera body/retry checks10PASS. This is deterministic synthetic source evidence only; actual model/device and deployment are NOT_RUN, and independent review is pending. No new proof of OCR authenticity or arbitrary diagnostic grammar is claimed. Earlier claims retain their original scope. Evidence: `data/agent-handoff/codex-autonomy/photo-mixed-diagnostic-r6-20261023-b7081036/REPORT.md`.



2026-10-23 camera dialog context candidate (camera-dialog-context-r1-20261023): the fast single-photo branch now forwards only the active slot's last two completed question/answer pairs, each field capped at the existing 350-byte bound, before the unchanged current lens/question (`main/java/com/example/lms/assist/NovaFocusAnswerService.java:94`, `main/java/com/example/lms/assist/NovaFocusAnswerService.java:454`). It does not add durable history, transcripts, old images or a second call. The shared photo instruction prioritizes question conclusion, relevant evidence and concrete action; corrections/complaints/acknowledgements reference prior dialog, with observation versus inference and a minimal clarification when needed (`main/java/com/example/lms/assist/NovaFocusAnswerService.java:470`). Photo-only analysis, OCR/translation, price uncertainty and diagnostic suppression remain. Exact frozen contract RED118/9 to actual-source GREEN127/0, existing independent oracles8/8+16/16. Fake-provider contract evidence only; actual semantic quality, live selected model, device/browser and deployment NOT_RUN. Defaults/routing/max-tokens512/timeouts and capture cadence are unchanged. Independent review pending; earlier dated evidence is not recertified beyond the unchanged oracles. Evidence: `data/agent-handoff/codex-autonomy/camera-dialog-context-r1-20261023/REPORT.md`.



2026-10-23 photo failure/retry split (photo-failure-retry-apply-r3-20261023-9f271d48): a later backup vision preflight no longer replaces the earlier timeout (main/java/com/example/lms/assist/NovaFocusAnswerService.java:903). The internal selectionExhausted signal preserves the safe public code and blocks outer replay only for that exhausted route (main/java/com/example/lms/llm/ModelSelectionException.java:29, :33; SHA559dddaded429; main/java/com/example/lms/assist/NovaFocusService.java:828). Existing unmarked transient retry and later allowed backups remain. Actual-product focused mocks106PASS; original characterization45P2F and baseline-identical worker sleep failure remain. Official Gradle is blocked before build/native lock and formal escalation was denied; runtime/model quality is NOT_RUN. Evidence: ../../data/agent-handoff/codex-autonomy/photo-failure-retry-apply-r3-20261023-9f271d48/REPORT.md.



2026-10-23 closed Plan/Mode diagnostic fix (plan-mode-boundary-apply-r6-20261023-4ec8c3b2): the existing bounded photo diagnostic scanner also accepts unquoted [Plan: JSON-object] and [Mode: JSON-object] blocks only when their JSON object and closing bracket are valid (`main/java/com/example/lms/assist/NovaFocusAnswerService.java:532`). JSON string contents, ordinary plan/mode words, normal JSON objects/arrays/code examples and non-JSON labels remain visible. Frozen server28 goes18PASS/10FAIL to28PASS; frozen publicText/Fold/Lens84 goes54PASS/30FAIL to84PASS. Existing client159/server115 and original22/16/8/16 pass unchanged. Incomplete diagnostic prefixes are outside this fix. This is source/isolated verification only; independent review, official build, deployment, live provider and hardware remain pending or NOT_RUN. Earlier dated claims retain their own scope. Evidence: `data/agent-handoff/codex-autonomy/plan-mode-boundary-apply-r6-20261023-4ec8c3b2/REPORT.md`.



2026-10-24 reviewer-applied adjacent complete diagnostic boundary: the literal [Plan:/[Mode: entry accepts a preceding word while bare diagnostic-key boundaries are unchanged. Only valid complete JSON-object blocks are removed; power-disconnect and wet-hands safety instructions, ordinary bracket text and JSON string examples remain (main/java/com/example/lms/assist/NovaFocusAnswerService.java:533). Same adjacent Plan oracle server2/client6 FAIL becomes PASS; frozen server28/client84, client159 and timeout4 PASS. Additional bracket/JSON/adjacent-Mode controls server10/client30 PASS. Source-only virtual lens before/after17 PASS; official build, live provider and hardware NOT_RUN. Prior claims retain their original scope. Evidence: data/agent-handoff/codex-autonomy/plan-mode-adjacent-fix-r3-20261023-73ea91c4/REPORT.md.





2026-10-24 N4 settings-only bindings add independent wait/context flags through the existing fields map (`main/resources/static/assets/display/display-focus-controls.js:101`). Capture and vision logic is unchanged by N4. Existing dated claims retain their scope. Source/H2/UI evidence is recorded in the N4 scoped report; live18180 and physical-device behavior are NOT_RUN.



2026-10-24 N5 runtime settings: followupContextEnabled false omits prior Q/A at request admission (main/java/com/example/lms/assist/NovaFocusService.java:640). A toggle clears the pair queue and advances its epoch (main/java/com/example/lms/assist/NovaFocusService.java:224); an earlier in-flight completion cannot refill it after OFF/ON (main/java/com/example/lms/assist/NovaFocusService.java:733). The separate recentContext transcript option and existing photo selection remain unchanged. Same fixed18 plus unchanged92 tests: RED100P10F to candidate110P0F and applied110P0F, java exit0. javac exit0 still reports an AccessDenied cleanup diagnostic; this is not a clean official build claim. Official Gradle, live18180, browser and physical Fold/R1 verification are NOT_RUN in N5. Earlier dated receipts and unrelated source hashes keep their original scope. Evidence: data/agent-handoff/codex-autonomy/n5-voice-runtime-20261024/REPORT.md.





2026-10-24 N3 manual text-only Focus entry: an explicit Nova-open click may prepare the existing same-session standalone producer only for PAUSED/OUTPUT_PAUSED with canClaimProducer=true and activeEventOwner=none (main/resources/static/assets/display/display-focus-controls.js:448). It reuses client.reconnect activate then existing focus/open, with no audio/media start (main/resources/static/assets/display/display-focus-controls.js:461). Foreign/unknown producers stay blocked; owner/producer/epoch API guards and voice Start are unchanged. Duplicate clicks share one job; close/hide/pagehide/dispose or transport-scope replacement cancels late open. Same17 fixtures RED1P16F -> GREEN17P; related current Node134P, zero fail/skip. This update rechecks only manual-entry semantics and this controls hash; earlier dated camera/provider/memory claims retain their original evidence scope. Source-only: N2 deployment, N7 actual browser/600x600 visual gate and real Gemini/Luna answers remain NOT_RUN. Evidence: data/agent-handoff/codex-autonomy/manual-focus-no-mic-n3-20261024/REPORT.md.



2026-10-24 N3/N9 manual-entry resume correction: the initial134-test controls/client fixture omitted app reload-resume behavior. The exact N9 probe reproduced a saved resume intent acquiring simulated microphone/audio-start. Manual open now invokes the app-provided callback before producer preparation (main/resources/static/assets/display/display-focus-controls.js:458); main/resources/static/assets/display/app.js:343 supplies the existing clearResumeIntent function from main/resources/static/assets/display/app.js:14, preserving its resumeAttempt cancellation of a pending permission reply. Voice capture and permissions are unchanged. The same full composition5 cases changed3P2F to5P; current prior134 plus5=139P; original voice113 cases pass before/after with only legacy fixture standard DOM methods completed (raw unchanged fixture is99P14F on both versions). Original assertions/test bytes are retained. The new integration test connects the real app mount callback; the earlier N9 helper mounted controls independently of app composition. This source-only correction remains HOLD for deployment until N9 reaccepts; N2 owns deploy, N7 owns browser/visual/live models. Prior dated device/runtime/provider claims retain their scope. Evidence: data/agent-handoff/codex-autonomy/manual-focus-resume-fence-n3-20261024/REPORT.md.


2026-10-26 WP5 R3 source-only integration: address-attached URL/address/link labels are removed before address stripping at both displayText and lensText boundaries (`main/java/com/example/lms/assist/NovaFocusAnswerService.java:681`, `main/java/com/example/lms/assist/NovaFocusAnswerService.java:767`). Exactly two added lines preserve label-only text, grounded original content and evidence. The installed-source verifier freshly compiled the active source: direct8/idempotence8, composition3, actual answerResult-to-state/public-JSON3, original/evidence3 and selected existing JUnit6 passed; separate source27/adapter26 passed. Outputs/classes stayed in owned Temp, with zero network attempts. Existing golden16 is bound to the old preimage and is NOT_RUN after this patch; golden/freeze bytes remain unchanged. Live18180, MRBD600x600 visual, browser/device and provider/model execution remain NOT_RUN. Only this source hash and this paragraph are reverified; earlier page-wide dates, unrelated hashes and historical anchors keep their original evidence scope. [Source integration evidence](../../data/agent-handoff/codex-autonomy/wp5-r3-source-integrate-sol61-20261026-61f0b8/REPORT.md).


## C15 scoped source integration — 2026-10-27

This app.js change concerns C12 R2 lens-link restoration across session/lifecycle changes. FastVision, selected-model policy and provider configuration were outside its patch. Canonical app/client38 and rapid5 synthetic checks pass. Prior vision/provider/runtime receipts retain their original scope; this note adds no new vision or live service verdict.

- Current scoped source: [main/resources/static/assets/display/app.js:135](../../main/resources/static/assets/display/app.js); SHA256 `5baec395a04379b868e22e481780abcfd108721c758712b9c84ced4b50f65dbe`. Frontmatter: preserved pre-existing stale metadata.

Only this addendum and explicitly matched owned preimage hashes are refreshed. Earlier page-wide verification dates, unrelated stale metadata and original failure records are retained. [Integration/recovery evidence](../../data/agent-handoff/codex-autonomy/c15-repairs-20261026/C15/final/REPORT.md).
