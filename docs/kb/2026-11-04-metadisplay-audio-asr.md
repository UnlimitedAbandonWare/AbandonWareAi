---
title: Meta Ray-Ban Display 오디오·ASR 경로 — 안경 웹앱 마이크 불가(공식), 폰 getUserMedia→PCM 16kHz→서버 클라우드 ASR, 권한·지연 예산 (2026-11-04)
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: Meta Display
triggers: [meta display audio, MRBD 오디오, MRBD 마이크, microphone, getUserMedia, ASR, STT, speech, DAT Speech, MICROPHONE permission, HFP, A2DP, pcm-worklet, audio/chunk, audio/start, asr_capacity, microphone_permission_denied, paired_phone_required, open-ear speaker, 6-mic, Soniox, Deepgram, 수음, 전사 지연]
sources:
  - url: https://wearables.developer.meta.com/llms.txt?product=all
    note: 공식 문서 인덱스 — "Only DAT can capture microphone audio. Web Apps get spoken input only as text dictated into a text field or, on glasses with WebMCP turned on (off by default), as calls Meta AI makes to tools the page registers" (검색 인용 2026-11-04, T1)
  - url: https://wearables.developer.meta.com/docs/develop/dat/speech/
    note: 공식 DAT Speech — 안경 온디바이스 ASR, TranscriptionResult{text,isFinal,confidence}, MICROPHONE 권한, dev/beta 채널 전용 (검색 인용 2026-11-04, T1)
  - url: https://wearables.developer.meta.com/docs/develop/dat/microphones-and-speakers/
    note: 공식 DAT 오디오 — A2DP(출력 44.1/48kHz 스테레오) vs HFP(양방향 mono 16/8kHz) 상호배타, 마이크 빔포밍, 카메라 스트림 인밴드 오디오 (검색 인용 2026-11-04, T1)
  - url: https://wearables.developer.meta.com/docs/permissions-requests/
    note: 공식 권한 — 앱 등록 후 Meta AI 앱이 grant 플로우 실행, Allow once/always, 기기별 확인 (검색 인용 2026-11-04, T1)
  - url: https://wearables.developer.meta.com/docs/develop/dat/knownissues/
    note: 공식 알려진 이슈 — Speech 1분 경과 시 무음 중단(재시작 필요), iPhone 17/iOS 26 HFP 무음 (검색 인용 2026-11-04, T1)
  - url: https://www.meta.com/ai-glasses/retail-demo/BESTBUY_US_-_US/display/
    note: 공식 사양 — 6-mic system(2+2+1 nose pad+1 contact mic), 2 open-ear 스피커 76.1dB(C) (형제 KB 인용+검색 2026-11-04, T1)
  - url: https://www.ray-ban.com/usa/l/discover-meta-ray-ban-display
    note: 공식 제품 페이지 — "Custom 5-mic Array(2 left arm, 2 right arm, 1 near nose pad) and 1 contact mic on nose bridge", "Hey Meta" 음성 명령 (검색 인용 2026-11-04, T1)
  - url: https://docs.soniox.com/stt/rt/real-time-transcription
    note: 벤더 문서 — 실시간 WebSocket STT, is_final 토큰, endpoint detection, 60+언어(한국어 포함) (검색 인용 2026-11-04, T1 vendor)
  - url: https://benchmarks.coval.ai/models/stt-rt-v5
    note: 외부 벤치 — Soniox stt-rt-v5 TTFS 46ms(#2/27)·TTFT 1526ms, Deepgram nova-3 TTFS 86ms (2026-11-04 측정 인용, T3)
  - url: https://wearables.developer.meta.com/docs/develop/webapps/build/overview/
    note: 공식 Build 개요 — 권한·기능 미지원 시 feature-detect+usable fallback 지침 (형제 KB 인용 2026-11-04, T1)
---

# Meta Ray-Ban Display(MRBD) 오디오·ASR 입력 경로 (한 장)

대상: `main/resources/static/assets/display/meta/` 렌즈 페이지와 수음 생산자(폰/Fold `conversate/app.js`, `assets/display/display-voice.js`)·서버 ASR 파이프. G2(별도 기기)와 경로·수치를 섞지 않는다(T0 — 이 문장이 G2의 유일한 등장). 하드웨어·웹 제약은 `2026-11-04-metadisplay-spec-receiver.md`, 입력·자막 표시는 `2026-11-04-metadisplay-input-subtitle.md`, 네트워크·운영은 `2026-11-04-metadisplay-ops-troubleshooting.md` 참조 — 여기서는 **마이크·스피커·ASR 입력 경로·권한·지연**만 다룬다.

## 1. 안경 오디오 하드웨어 (OFFICIAL)

| 항목 | 값 | 출처 |
|---|---|---|
| 마이크 | **6-mic system** — 좌우 템플 각 2 + 노즈 패드 1 + **contact mic** 1 (Ray-Ban Meta Gen2 5-mic 대비 +1) | [6][7] |
| 스피커 | 2 custom-built **open-ear** 스피커, loudness/bass 76.1 dB(C) | [6][7] |
| 음성 명령 | "Hey Meta" 웨이크워드 — OS 내장 Meta AI 경로, 웹앱 이벤트와 무관 | [7] |

## 2. 안경 웹앱의 마이크 접근 — 경로 없음 (OFFICIAL, 핵심 제약)

- 공식 문서 인덱스가 명시: **"Only the Device Access Toolkit can use the glasses' camera or capture microphone audio."** Web Apps의 음성 입력은 (a) 텍스트 필드에 commit되는 **시스템 composer 받아쓰기**, (b) **WebMCP(기본 off)** 켜진 안경에서 Meta AI가 페이지 등록 도구를 호출하는 경로뿐 [1].
- 즉 **안경 브라우저에서 `getUserMedia`로 안경 마이크를 여는 웹 API는 존재하지 않는다** — 카메라·마이크·알림 미지원(형제 KB §미지원 API)과 같은 결론. `getUserMedia` 호출 자체가 실패한다고 가정하고 설계(미관측 — 호출 시 동작은 NOT_RUN).
- 공식 지침은 권한·기능 부재 시 feature-detect + usable fallback [10] — 이 리포는 "수음=폰" 폴백을 이미 택하고 있다(§4).

## 3. DAT 오디오·온디바이스 ASR (OFFICIAL, 네이티브 전용)

이 리포의 웹앱 경로와 **별개 스택** — 참고용으로만.

- **Speech capability**: 안경 온디바이스 ASR이 `TranscriptionResult{text,isFinal,confidence}`를 앱에 전달 — partial은 교체, `isFinal`만 append, `confidence=-1.0`은 점수 없음. 세션 STARTED + **MICROPHONE device permission**(Meta AI 앱 플로우) 필요, **dev/beta 채널 전용**(production 불가), locale은 첫 start 응답 후 안경이 보고(e.g. `en_US`) [2].
- **오디오 프로파일**: A2DP = 출력 전용 고품질(44.1/48kHz 스테레오, 음악/TTS) vs HFP = 양방향 mono 16kHz/8kHz(폰·안경이 협상). **상호배타** — HFP가 켜지면 출력이 mono voice로 강등. HFP 마이크는 빔포밍으로 착용자 발화만 분리(ambient는 의도적 억제). 카메라 스트림은 HFP 없이 인밴드 오디오를 실어 A2DP 유지 가능(dev/beta) [3].
- **권한 플로우**: Meta AI 앱에 앱 등록(1회) → MICROPHONE 권한 요청 → 사용자가 Allow once(임시)/Allow always(영구) 선택, 기기별 개별 확인 [4].
- **알려진 이슈**: Speech 시작 후 1분 경과 시 **무음으로 텍스트 보고 중단** — 재시작 코드 필요 [5]. iPhone 17 시리즈 iOS 26에서 HFP 통화 양방향 무음(iOS 27+로 해결) [5].

## 4. 폰 경유 오디오 — 이 리포가 쓰는 유일 수음 경로 (FIELD_TESTED)

안경 웹앱이 마이크를 못 여니 이 리포의 음성 입력은 **폰(Fold) 브라우저 마이크 → 서버 ASR → 렌즈 텍스트**다. 안경은 폴러일 뿐 수음 기기가 아니다.

### 4.1 수음(폰 브라우저, file:line)

- `static/conversate/app.js:211` 진입 게이트 — `window.isSecureContext` + `navigator.mediaDevices.getUserMedia` + `AudioWorkletNode` 3종 다 있어야 함(없으면 "인증된 HTTPS와 마이크 지원 브라우저가 필요합니다"); `:210` `bootstrap.asrAvailable` 선확인.
- `:218` `getUserMedia({audio:{channelCount:1,echoCancellation:true,noiseSuppression:true}})` — mono, EC·NS on.
- `:220` 표시 문자열이 포맷을 명시 — **PCM16LE 16000Hz mono**(장치 sampleRate는 worklet이 리샘플).
- `:221` `AudioContext` + `audioWorklet.addModule('/conversate/pcm-worklet.js')`; worklet(`conversate/pcm-worklet.js:2`)은 **"240ms chunks, mono 16kHz, no playback/recording/storage"**, `:4` 장치 rate→16k 선형보간 리샘플, 3840샘플=7680B 청크 방출.
- `:206` `pumpAudio` → `POST /api/assist/sessions/<id>/audio/chunk {epoch,sequence,pcm:btoa}`.
- `:228` `visibilitychange` hidden → `control('pause')` — 화면 숨김 = 수음 일시정지(화면 유지 필요는 `:224` 상태 문구도 명시).
- `:223` `/audio/start`를 최대 5회·200ms 간격 재시도 — `asr_capacity`만 재시도 대상.
- `:226` 오류 매핑 — `NotAllowedError`→`microphone_permission_denied`, `NotFoundError`→`microphone_device_missing`.

`assets/display/display-voice.js`(설정·컴패니언 폰 생산자 — 동일 패턴의 장수 버전):

- `:19` `supported()` = isSecureContext+getUserMedia+AudioContext+AudioWorkletNode; `:171` precheck(phone 연결·audioAvailable·role/linked) 실패 시 `capture_precheck_failed`.
- `:57-60` `permissions.query({name:'microphone'})` 감시 — 해제 시 `microphone_permission_revoked`로 stop; `:177` 권한 응답 **15s 타임아웃** → `microphone_permission_timeout`.
- `:62-85` 장치 소실·`track.onended` 시 **권한 재프롬프트 없이** `granted` 확인 후 `getUserMedia` 재획득(reacquire), 저장 장치 소실 시 `MIC_DEVICE_FALLBACK` 1회 기본 입력 전환(`:184`).
- `:148-157` 송신 페이싱 — PCM **32B/ms**, pace credit로 최대 **1.25× 실시간** 초과 송신 금지; `:48` 큐 trim 15s/480KB(미전송분만, 확정 불명 프레임 재전송 안 함).
- `:110` 5s 무프레임 → `audio_waiting`+WAITING(마지막 전사 유지); `:116` 재연결 백오프 1s→30s+지터; `:87` 갱신 주기 = STANDALONE이면 segmentSeconds 5–60s, 아니면 `audioRenewAfterMs` clamp 5000–540000ms.
- `:29` API 한도 분류(`asr_budget_*`/`quota_exceeded`/`rate_limited`/`auth_failed`/`audio_format_invalid`) → `pauseApi`: auth/quota는 terminal stop, rate_limited는 ≥60s 후 재연결.

### 4.2 서버 엔드포인트 (`DisplayConversateController.java`, file:line)

- `:648` `POST /api/assist/display/audio/start` — `continuation`이면 세그먼트 갱신(최소 간격 `:654-657`, 위반 409 `segment_not_ready`); `:660` epoch 불일치 409 `stale_epoch`; `:671` `asr.start(...)`.
- `:677` `POST /audio/chunk` · `:684` `POST /audio/chunk-batch`(≤8 프레임) — `:708-721` 프레임 검증: 각 ≤7680B·`len%640==0`(=16kHz s16 mono **20ms** 프레임)·연속 sequence·base64.
- `:724` `POST /audio/stop` — `finish=false`면 즉시 text_fallback 종료, `finish=true`면 `asr.finish`로 마지막 전사 drain.
- `:740` `audioGuard()` — `audio.enabled=false` → 404 `display_audio_disabled`, 브리지 부재 → 503 `asr_disabled`.
- `:595-599` `GET /assets/display/pcm-worklet.js` — `audioGuard` 뒤 `static/conversate/pcm-worklet.js`를 서빙(오디오 비활성이면 worklet도 404).
- `:742` `audioBinding` — `b.transcription` 바인딩은 phone owner만 허용 → 아니면 403 `paired_phone_required`; standalone은 `phone-test-enabled`(yml:135) 게이트.
- `:772-773` 응답 View에 `audioAvailable`(`audioEnabled&&asr!=null&&asr.available()`)과 `audioRenewAfterMs`(브리지 없으면 기본 540000) echo.
- `:796` `testStatus.asr` allowlist 진단 — provider/transport/model/firstPartialMs/finalAfterStopMs/fallbackReason/providerState 등; `:798` `bindingAcceptedAudioMs = audioBytes/32` 수음량 카운터.

### 4.3 ASR 브리지·프로바이더

- `ConversateAsrBridge.java:27` `capacity=Semaphore(1)` — **동시 캡처 1개**(클라이언트의 `asr_capacity` 재시도가 이 대기).
- `:50` 프로바이더 선택 — `conversate.asr.provider`가 `deepgram|soniox|auto`면 `cloud.openStream`, `local`이면 검증된 python/script/model child(`:52`); `:56` 1s 감시 루프, **5s 무입력 → `ASR_INPUT_LOST`** fail.
- `:57` `renewAfterMs()` = cloud 설정 또는 540000ms(9분).
- `:74` `configuredCloudModel` 표시 allowlist — `stt-rt-v4|stt-rt-v5|nova-3|whisper-large-v3-turbo|gemini-3.5-flash-lite`만 노출.
- `application-meta-display.yml:19-27` — `conversate.asr.cloud.utterance-provider=economy`(env), `routing=auto`(주석: soniox first·deepgram fallback, 명시 sttPolicy가 우선), `stream-seconds: 75`(provider 스트림만 갱신, 마이크 세션에는 타이머 없음).
- `:514-522` `POST /api/assist/display/transcription` — display 세션 시작+`hints_on/off` control 1회; `:524` PAUSED 사유가 `ASR_*`/`output_lost`면 자동 `resume`.

### 4.4 렌즈(안경) 쪽 — 오디오 코드 0건

`meta/` 전체를 grep하면 `getUserMedia|MediaRecorder|AudioContext|AudioWorklet|speechSynthesis|.play(` **0건**(2026-11-04 확인) — 렌즈는 `/lens/text` 텍스트 폴러일 뿐 수음·재생·TTS 전부 경로 밖. 안경 스피커로 우리 오디오를 내보내는 경로도 없다.

## 5. 권한 매트릭스

| 층 | 요구 | 실패 코드/동작 |
|---|---|---|
| 안경 웹앱 | 마이크 권한 자체가 플랫폼에 없음 [1] | API 미제공 |
| DAT 네이티브 | 등록 + MICROPHONE(Meta AI 앱), session STARTED [2][4] | `SpeechError`, 미등록 시 요청 실패 |
| 폰 브라우저 | HTTPS secure context + getUserMedia 허용 | `microphone_permission_denied`/`_timeout`(15s)/`_revoked` (app.js:226, display-voice.js:58,177) |
| 폰 장치 | 입력 장치 존재 | `microphone_device_missing`, saved 소실 시 1회 fallback(display-voice.js:184) |
| 서버 | producer·phone owner·epoch·용량 | `event_owner_required`·`paired_phone_required`·`stale_epoch`·`asr_capacity` (controller:510,742,660; app.js:223) |

## 6. 지연 예산 (FIELD_TESTED + 벤더)

| 단계 | 값 | 근거 |
|---|---|---|
| worklet 청크 | 240ms(7680B=3840샘플@16kHz) | pcm-worklet.js:2-4 |
| 프레임·배치 | 20ms/프레임(640B), batch ≤8 → **요청당 ≤160ms 오디오** | controller:714,719 |
| 송신 상한 | 최대 1.25× 실시간(pace credit) | display-voice.js:148-157 |
| 프로바이더 스트림 | `stream-seconds: 75`(주기적 갱신), 마이크 세션 무제한 | yml:26-27 |
| 클라 갱신 주기 | `audioRenewAfterMs` ≤540000ms(9분) | display-voice.js:87, controller:773 |
| ASR 부분 지연 | Soniox stt-rt-v5 TTFS 46ms·TTFT 1526ms, Deepgram nova-3 TTFS 86ms | [9](T3, 2026-11-04) |
| 실측 진단 | `testStatus.asr.firstPartialMs`/`finalAfterStopMs` | controller:796 |

엔드투엔드 자막 지연 = 폰 버퍼(최대 240ms)+네트워크+ASR partial 도달+`/lens/text` 폴링 간격 — **이 체크아웃 실측치 없음(NOT_RUN)**.

## 7. 확인 필요 / 주의

- DAT Speech·HFP 마이크는 네이티브 앱 전용 — "안경 마이크 → 우리 ASR"은 현 플랫폼에서 불가. 안경 마이크가 필요하면 DAT 네이티브 앱이 유일 경로(그리고 Speech는 beta) [1][2].
- 공식 composer 받아쓰기는 텍스트 필드 commit용 — 스트리밍 ASR이 아니다 [1].
- WebMCP(기본 off)가 켜지면 Meta AI→페이지 도구 호출로 음성 진입 경로 후보 — 미검증 [1].
- 공식 live captions(안경 OS 내장, 영어 전용)와 우리 transcript(폰→서버→렌즈)는 별개 경로 — input-subtitle §4 참조.
- `display-voice.js:192`의 `/assets/display/pcm-worklet.js`는 `controller:595`가 `static/conversate/pcm-worklet.js`를 서빙 — `audio.enabled=false`면 worklet 요청도 404다.
- 안경↔폰 BT·인터넷 경유 구간 지연은 ops KB §1-2 참조 — 오디오 자막의 체감 지연은 폰 BT 상태에도 좌우.

## 8. 문제해결 표 (증상 → 확인 → 조치)

| 증상/코드 | 확인 | 조치 |
|---|---|---|
| `microphone_permission_denied` | 폰 브라우저 사이트 마이크 권한 | 권한 허용 후 수음 재시작 |
| `microphone_permission_timeout` | 15s간 권한 프롬프트 무응답(프롬프트 묻힘·거절) | 브라우저 주소줄 권한 아이콘 확인 후 재시작 |
| `microphone_device_missing`/`_ended` | 입력 장치 분리·BT 마이크 끊김 | 장치 복구 후 재시작 — 자동 reacquire 1회 존재(display-voice.js:62) |
| `asr_capacity` | 다른 세션이 캡처 점유(Semaphore 1) | 선행 세션 stop 후 재시도(클라가 5회 자동 재시도) |
| `display_audio_disabled`(404)/`asr_disabled`(503) | `conversate.display.audio.enabled` / `conversate.asr.*` 설정·키 | 설정·키 복구 — 재시도가 아니라 설정 문제 |
| `ASR_INPUT_LOST` | 5s 무PCM → 브리지 fail | 폰 마이크 점유 앱·탭 suspend·화면 숨김 확인 |
| `stale_epoch`(409) | 세션 에포크 불일치 | 재연결 백오프 중이면 대기, 지속 시 수음 재시작 |
| `paired_phone_required`(403) | transcription 바인딩에 폰 아닌 owner로 오디오 호출 | 폰 측에서 `/audio/*` 호출만 허용(controller:742) |
| 텍스트만 나오고 전사 없음 | 공식 live captions(영어 전용)과 혼동 | 우리 전사는 폰 수음 세션이 살아 있어야 함 |

## 검증 상태

- 웹 검색 6회 — 공식 wearables.developer.meta.com 5페이지·meta.com/ray-ban.com 사양·Soniox 문서·Coval 벤치(2026-11-04 인용, 본문은 검색 인용 기준·직접 페치 0).
- repo file:line: `conversate/app.js`, `assets/display/display-voice.js`, `conversate/pcm-worklet.js`, `DisplayConversateController.java`, `ConversateAsrBridge.java`, `application-meta-display.yml` — 2026-11-04 체크아웃 실측.
- **NOT_RUN**: 실기 e2e 지연·DAT Speech 실기·안경 웹앱 getUserMedia 호출 동작·lens_visual_check(문서-only 변경이라 해당 없음).

## Codex/DOT가 결정할 것

- 안경 마이크 활용이 필요하면 DAT 네이티브 앱 경로(Speech beta·1분 무음 이슈 포함)를 별도 스택으로 검토할지 여부.
- 폰 수음 240ms 청크·배치 ≤8(≤160ms/요청)·1.25x 페이싱의 현 설정 유지 vs 지연 최적화 여부.

웹: W1_AUTH · 검색 6회 · 본문확인 0(검색 인용) · 출처 10(T1 9) · 모순 없음(ray-ban의 "5-mic + contact mic" = retail-demo의 "6-mic system"과 동일 구성)
