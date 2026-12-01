---
title: G2 마이크/ASR 권한 — g2-microphone·phone-microphone 선언, audioControl/audioEvent PCM 16kHz s16le mono, 우리 서버 /api/chat/transcribe 연결 설계 메모 (2026-11-04)
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: G2
triggers: [g2 microphone, g2-microphone permission, phone-microphone, audioControl, AudioInputSource Glasses Phone, audioEvent audioPcm, PCM 16kHz s16le mono, even hub mic permission, voice question g2, ASR STT transcribe, speakerRole, direction, g2 voice asr]
sources:
  - url: https://hub.evenrealities.com/docs/build/device-apis
    note: 공식 Device APIs §Audio — audioControl(true, AudioInputSource.Glasses|Phone)/audioControl(false), Glasses=4-mic 기본(시작페이지 생성 선행), audioEvent{audioPcm PCM 16kHz s16le mono, source}, 권한 g2-microphone↔Glasses / phone-microphone↔Phone (본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/ship/packaging
    note: 공식 Packaging §Permissions — permissions 객체 배열 {name, desc 1–300자, whitelist는 network만}, 유효 이름 network/location/g2-microphone/phone-microphone/album/camera (본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/ship/app-submission
    note: 공식 App Submission §Manifest — 선언 권한=실제 사용 대조(미사용 flag·미선언 사용 리젝), g2-microphone→audioControl(true,Glasses)·phone-microphone→audioControl(true,Phone) 매핑 명시 (본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/test/simulator
    note: 공식 Simulator — audioEvent는 실기와 동일 payload: 16kHz·s16le·mono, 이벤트당 100ms(3200B/1600 samples); --list-audio-input-devices/--aid 로 입력 장치 선택 (본문 확인 2026-11-04, T1)
  - url: https://www.npmjs.com/package/@evenrealities/even_hub_sdk
    note: npm SDK README §MIC Source — audioEvent.direction(signed int16|null)·speakerRole(Self|Other|Unknown) 필드, Phone/구 host는 direction=null·speakerRole=Unknown (본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/build/networking
    note: 공식 Networking — 아웃바운드 이중 게이트(app.json whitelist + WebView CORS), whitelist는 origin 단위 (본문 확인 2026-11-04, T1)
---

# G2 마이크/ASR 권한 (2026-11-04 스냅샷)

범위: Even Hub 앱 `kr.abandonware.g2hub` v0.2.0 "G2 demo-1 App"(live
`https://abandonwareai.kro.kr/assets/g2-hub/index.html`, 후보 소스
`candidate-artifacts/g2-app-261103g2h/`)에서 음성 질문을 가능하게 하는 마이크 권한·오디오
API·서버 ASR 연결 설계. 매니페스트 일반 스키마는 `2026-11-04-g2-appjson-manifest-versions.md`,
이벤트 라우팅은 `2026-11-04-g2-input-events.md`, 업로드/심사는 `2026-11-04-g2-evenhub-upload.md`
참조 — 여기서는 마이크/ASR 관련만 다룬다.

## TL;DR (Codex용, 한국어)

1. G2 마이크를 쓰려면 app.json `permissions`에 `{"name":"g2-microphone","desc":"..."}` 객체를 추가해야 한다 — 현재 우리 app.json은 `network`만 선언(`candidate-artifacts/g2-app-261103g2h/app.json:9-24`) → **현 상태로는 음성 질문 불가**.
2. 캡처 시작은 `await bridge.audioControl(true, AudioInputSource.Glasses)`; `Glasses`는 4-mic 배열·기본값이며 `createStartUpPageContainer` 선행 필수. 폰 마이크 폴백은 `.Phone`(권한 `phone-microphone`, 시작페이지 요구 없음).
3. 오디오는 `onEvenHubEvent`의 `event.audioEvent.audioPcm`으로 도착 — **PCM 16kHz·s16le·mono**, 이벤트당 ~100ms(3200B). `speakerRole`(Self/Other/Unknown)·`direction`(Glasses만) 필드로 자기 발화 필터링 가능(0.0.14+).
4. 우리 서버는 이미 `/api/chat/transcribe`에 **동일 포맷(16kHz Int16 mono raw PCM, octet-stream POST)**을 받는 경로가 있음(`main/resources/static/js/chat.js:7990,8085-8088`) — 변환 없이 붙일 수 있다. display seam은 `/api/assist/display/audio/*`(게이트 기본 off).
5. 리뷰어는 선언↔사용을 대조: `g2-microphone` 선언했으면 코드에 `audioControl(true,…Glasses)`가 있어야 하고, 반대로 미선언 사용은 리젝. 네트워크 whitelist는 이미 우리 도메인 포함이라 추가 불필요(CORS는 별개 게이트).

## 1. 현재 우리 앱 상태 (repo 사실)

- `candidate-artifacts/g2-app-261103g2h/app.json:9-24` — `permissions`가 **`network` 1개뿐**
  (whitelist 9개 origin 포함). `g2-microphone`/`phone-microphone` 미선언 → 패키지된 앱이
  `audioControl(true)`를 호출해도 host가 권한 거부(사용자 동의 프롬프트 자체가 안 뜸).
- `candidate-artifacts/g2-app-261103g2h/src/main.ts.merged-v7:27` — staged merge본이 이미
  `import './g2/g2-voice-once.js'`를 가짐(모듈 자체는 `src/g2/`에 미설치 — voiceonce 후보,
  `candidate-artifacts/g2-top10-261103g2q/voiceonce/PATCH.md:46-51`). 즉 **음성 질문 경로는
  설계·후보 코드 단계이고 라이브 앱에는 미반영**.
- `main/resources/static/assets/g2-display/g2-input-map.js:30,33,40` — 입력 설계 맵이 이미
  `temple-hold(9)->g2-mic-asr-ptt; release(10)->stop; fallback=phone-composer`,
  `voice_asr: 'audioControl(true)+g2-microphone 16kHz/16bit/mono; phone-mic fallback'`,
  `on_device_text_entry->asr-or-phone-only`로 G2-mic ASR을 계획(status: proposal).
- `scripts/g2/evenhub_preflight.ps1:130,183-184` — preflight가 이미 `g2-microphone`→
  `audioControl(...Glasses)` / `phone-microphone`→`audioControl(...Phone)` 사용-검증 regex 보유.
  권한 추가 시 이 스크립트가 선언↔사용을 자동 대조한다.
- live 번들 `main/resources/static/assets/g2-hub/assets/index-sFCu3iSu.js`는 g2h 빌드 산출물 —
  현재 audioControl 호출 경로 없음(src에도 없음; grep 0건, minified 번들은 심볼만 확인 불가 수준).

## 2. 권한 선언 방법 (공식)

- `app.json` `permissions`는 **객체 배열**: 각 원소 `{"name": <이름>, "desc": <1~300자>}`.
  `whitelist` 키는 `network` 전용. 문자열 배열·키-값 맵은 pack 검증 실패 [packaging].
- 마이크 관련 유효 이름 2개 — **`g2-microphone`**(G2 안경 4-mic 배열)와
  **`phone-microphone`**(페어링 폰 마이크). 둘은 별개 권한 — 필요한 쪽만 선언 [device-apis, packaging].
- **선언↔사용 1:1 대조 규칙**(app-submission): `g2-microphone` 선언은 코드에
  `audioControl(true, AudioInputSource.Glasses)` 호출이, `phone-microphone`은
  `audioControl(true, AudioInputSource.Phone)` 호출이 있어야 함. 미사용 선언 flag,
  미선언 사용은 리젝.
- 동의 UX: host가 사용자에게 권한 프롬프트를 띄우고, 캡처는 `audioControl(true)` 유지 +
  사용자 허용 중에만 발생(FAQ). **QR dev 플로우에서는 일부 권한 프롬프트가 생략**됨
  (`2026-11-04-g2-webview-origin-rules.md:10` — "Some permission prompts are skipped
  during dev") → 실기 확인은 packaged 앱 기준으로 해야 정확.
- network whitelist와는 무관 — 오디오 권한에 whitelist 키 없음. 서버 연결용 origin은 이미
  network whitelist에 있음(`app.json:13-22`).

## 3. 오디오 형식·스트림 API (공식)

| 항목 | 값 | 근거 |
|---|---|---|
| 시작 | `await bridge.audioControl(true, AudioInputSource.Glasses)` → `Promise<boolean>` | device-apis §Audio; 생략 시 기본 Glasses |
| 정지 | `await bridge.audioControl(false)` | 동일 |
| 소스 | `AudioInputSource.Glasses`(G2 4-mic, **createStartUpPageContainer 선행 필수**) / `.Phone`(폰 mic, 선행 요구 없음) | device-apis §AudioInputSource 표 |
| 수신 | `bridge.onEvenHubEvent(cb)` → `event.audioEvent` | 단일 이벤트 진입점(`2026-11-04-g2-input-events.md:68,95`) |
| 포맷 | `audioEvent.audioPcm: Uint8Array` — **PCM 16kHz·signed 16-bit LE·mono** | device-apis; 두 소스 공통 |
| 청크 | 이벤트당 **100ms = 3200B / 1600 samples** (시뮬레이터는 실기와 동일 payload) | simulator §Audio |
| 부가 필드 | `audioEvent.source`(Glasses\|Phone), `direction`(signed int16, **Glasses만**, 단위/범위는 SDK 미변환 raw), `speakerRole`(Self\|Other\|Unknown — App 오디오 알고리즘 분류, 펌웨어 identity 아님) | npm README §MIC Source; 0.0.14+ (`g2-evenhub-sdk-delta-20261103.md:56`) |
| 도입 버전 | mic 소스 API = SDK **0.0.11+**; `direction`/`speakerRole` = **0.0.14+** | `g2-evenhub-sdk-delta-20261103.md:56`; `g2-sdk-version-contract-2026-11-03.md:43` |

주의: 우리 app.json은 `min_sdk_version: "0.0.10"`(`app.json:7`) — mic API는 0.0.11부터라
**실사용 시 SDK floor를 0.0.11+(speakerRole까지 쓰려면 0.0.14+)로 올려야 한다**
(vendored SDK 버전 계약은 `g2-sdk-version-contract-2026-11-03.md` 참조).

## 4. 우리 서버 ASR 연결 — 설계 메모 (미구현, 추정 표기)

우리 서버에는 이미 브라우저 mic → ASR 경로가 있다. G2 `audioEvent` PCM은 **포맷이 정확히
일치**하므로 변환 계층 없이 재사용 후보.

- **기존 엔드포인트 재사용 후보**: `/api/chat/transcribe` — POST `application/octet-stream`,
  body = raw PCM 16kHz Int16 mono(`main/resources/static/js/chat.js:7990,8085-8088`).
  최소 640B 미만은 전송 안 함(`chat.js:8062`), 상한 `MIC_PCM_MAX_BYTES = 320000`(≈10초,
  `chat.js:258,8027`). 실패 시 `reason === "asr_disabled"` 또는 404면 mic UI 숨김
  (`chat.js:8090-8096`). G2 앱에서도 같은 신호로 음성 버튼을 비활성화하는 게 일관적.
- **대안 seam**: `/api/assist/display/audio/*` — display 전용 PCM 수신 lane이나
  `audioGuard()`가 `conversate.display.audio.enabled`(기본 `false`)와 `asr==null`을 이중
  차단하고, `paired_phone_required`+`requireProducer(clientId)` 바인딩 요구
  (`docs/agents-rules/DEMO1-VOICE-TRANSCRIPTION-SEAM.md:7-11`). G2를 display lane 생산자로
  붙이려면 이 바인딩이 전제 — 첫 단계는 `/api/chat/transcribe` 재사용이 더 단순(추정).
- **전사 백엔드**: `ConversateAsrBridge` 단일 수렴 — `conversate.asr.provider` =
  `local` whisper | `deepgram` | `soniox` | `auto`(동 문서:12-15). 클라이언트는 provider를
  신경 쓰지 않고 PCM만 보내면 됨.
- **세션 흐름(추정 설계)**: temple long-press(9)로 `audioControl(true)`+버퍼 시작 →
  release(10)에서 `audioControl(false)` → 누적 PCM을 1회 POST → 응답 text를 기존
  질문 경로(focus/chat sync)로 투입. 이 PTT 모델은 이미 `g2-input-map.js:30`에 있음.
  100ms 이벤트를 그대로 POST하지 말고 **발화 단위로 모아서** 보낸다(640B=0.02s라 최소치는
  즉시 충족, 실질 하한은 의미 있는 발화 길이).
- **네트워크 게이트 2개**(networking 문서): ①app.json network whitelist(이미
  `https://abandonwareai.kro.kr`·`127.0.0.1:18180` 등 포함, `app.json:13-22`) ②WebView CORS.
  라이브 앱은 `abandonwareai.kro.kr`에서 서빙되므로 `/api/chat/transcribe`와 same-origin —
  CORS 문제 없음(추정). **QR dev 오리진(`http://<lan-ip>:5173`)에서 직접 API를 치면 CORS 대상**
  — vite proxy 또는 서버 CORS 허용 목록 필요 여부 확인 필요.
- **폰-mic 폴백**: `AudioInputSource.Phone`은 Even 앱 WebView가 사는 폰의 mic — G2 mic
  거부/무응답 시 대체 경로(`phone-microphone` 권한 별도 선언 필요). voiceonce 후보는
  "WebView에 getUserMedia가 없으면 typed/STT 텍스트로 진행, `voice_start_failed` 보고,
  가짜 캡처 금지" 계약(`voiceonce/PATCH.md:83-87`) — 동일 원칙을 G2-mic 실패에도 적용.
- **speakerRole 활용(추정)**: `speakerRole === Self` 프레임만 전사에 쓰면 상대방 발화
  오인식을 줄일 수 있을 듯 — 단 App 알고리즘 분류이며 정확도 미검증, direction 단위도
  미확정이므로 v1 필터로 쓰지 말고 로깅 후 판단.
- **정리 규칙**: 종료/이탈 시 `audioControl(false)` + `unsubscribe()` — 기존 exit 정리
  패턴(`main.ts:238-239` 앵커, `2026-11-04-g2-input-events.md:105-107`)과 같은 자리에서 처리.
  `audioControl(true)`를 켜둔 채 방치하면 host가 mic를 계속 점유 — 배터리·프라이버시·
  리뷰 이슈. PTT 외 상시 캡처 설계는 하지 않는다.

## 5. 확인 필요 (이번에 못 확인한 것)

- 실기에서의 권한 프롬프트 UI·타이밍 — packaged 앱 기준 NOT_RUN. dev 모드 생략 프롬프트
  목록의 정확한 범위도 확인 필요.
- `direction` 필드의 단위·범위(공식 README도 "raw signed int16, SDK 미변환"까지만).
- `audioEvent`의 wire/protobuf 상세 필드 — d.ts 공개 표면은 `audioPcm` 중심
  (`2026-11-04-g2-evenhub-sdk-api-lifecycle.md:195` 미해소 항목과 동일).
- Even Hub WebView의 `getUserMedia` 가용성 — voiceonce 설계가 fallback을 전제로 둔 것과
  동일 의문(실기 확인 필요). `audioControl(Phone)`을 쓰면 WebView mic 불필요하므로
  우선순위는 낮음.
- `/api/chat/transcribe`가 G2 WebView 세션/인증 컨텍스트를 그대로 받는지 — 우리 앱의
  auth QR 흐름(`2026-11-04-g2-webview-origin-rules.md`, auth-endpoint)과의 결합 확인 필요.
- 시뮬레이터 audio 입력은 `--aid` 장치 선택으로 실 PCM을 흘려줄 수 있음 — 헤드리스
  ASR e2e 검증 가능성은 있으나 미실행.

## 관련 KB (중복 방지 — 상세는 링크)

- `2026-11-04-g2-appjson-manifest-versions.md` — permissions 스키마·pack 검증 에러·g2g→g2h 형태
- `2026-11-04-g2-input-events.md` — onEvenHubEvent 라우팅·구독 해제·OsEventTypeList
- `2026-11-04-g2-evenhub-sdk-api-lifecycle.md` — API 표·결과 코드·호출 순서 위반 매트릭스
- `2026-11-04-g2-evenhub-upload.md` — 심사 리젝 표·선언=사용 규칙
- `2026-11-04-g2-webview-origin-rules.md` — dev QR 플로우·권한 프롬프트 생략
- `g2-evenhub-sdk-delta-20261103.md` — SDK 버전별 기능(0.0.11 mic 소스, 0.0.14 speakerRole/direction)
- `candidate-artifacts/g2-top10-261103g2q/voiceonce/PATCH.md` — 음성 질문 1:1 가드 후보(폰-mic 경로)
