---
title: Meta Ray-Ban Display 입력·자막 지침 한 장 — Neural Band 제스처·터치패드·음성 이벤트, 실시간 자막/ASR 표시 규칙(줄 수·지연·만료), receiver 매핑 (2026-11-04)
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: Meta Display
triggers: [meta display input, MRBD 입력, Neural Band, 뉴럴 밴드, EMG 제스처, pinch, 핀치, MRBD 터치패드, Hey Meta, live captions, 실시간 자막, MRBD 자막, ASR, transcript, transcriptTtlMs, lens gesture, lens/gesture, 600x600 입력, caption lines, gesture-pick, DAT inputs]
sources:
  - url: https://wearables.developer.meta.com/docs/develop/webapps/build/
    note: 공식 Build 가이드 — 600×600 viewport·Arrow/Enter/Escape 입력 모델·focusable·드래그·미지원 API (본문 페치 2026-11-04, T1)
  - url: https://wearables.developer.meta.com/docs/develop/webapps/build/input-and-navigation
    note: 공식 입력/내비게이션 — 브라우저 관리 방향키·spatial navigation·포커스 후보 없으면 스크롤 (검색 인용 2026-11-04, T1)
  - url: https://wearables.developer.meta.com/docs/develop/dat/inputs/
    note: 공식 DAT Inputs(beta) — Nav/Select/Back/Button/Capture/Drag 6종 시맨틱 이벤트 표 (검색 인용 2026-11-04, T1)
  - url: https://www.meta.com/help/ai-glasses/764536076119235/
    note: 공식 도움말 — Neural Band 착용·전체 제스처 목록(깨우기·선택·뒤로·스크롤·줌·볼륨·Meta AI·스위처) (본문 페치 2026-11-04, T1)
  - url: https://www.meta.com/help/ai-glasses/981971383959484/
    note: 공식 도움말 — 터치패드 tap-hold 재배정·밴드 thumb double-tap·스와이프 반전 설정 경로 (검색 인용 2026-11-04, T1)
  - url: https://www.meta.com/help/ai-glasses/23879220601763496/
    note: 공식 도움말 — live captions 시작/중지 4경로·영어 전용·언어팩 다운로드 (검색 인용 2026-11-04, T1)
  - url: https://www.meta.com/ai-glasses/learn/live-translation-captions/
    note: 공식 스토어 페이지 — Display의 600×600 인렌즈 자막·live translation 안내 (검색 인용 2026-11-04, T1)
  - url: https://www.meta.com/blog/six-months-of-meta-ray-ban-display/
    note: 공식 블로그 — neural handwriting 전면 배포·통화 앱 자막 확장 예정 (검색 인용 2026-11-04, T1)
  - url: https://developers.meta.com/wearables/web-apps/
    note: 공식 Web Apps 개요 — 필기·받아쓰기 composer·화면 키보드, 핀치-드래그 opt-in (검색 인용 2026-11-04, T1)
---

# Meta Ray-Ban Display(MRBD) 입력·자막 지침 (한 장)

대상: `main/resources/static/assets/display/meta/` 렌즈 페이지와 MRBD용 신규 화면. G2는 완전히 다른 기기라 입력·자막 수치를 섞지 않는다 — G2 쪽은 `docs/kb/2026-11-04-g2-input-events.md` 참조(이 문장이 G2의 유일한 등장). 하드웨어 사양은 `2026-11-04-metadisplay-spec-receiver.md`, 렌더 규칙은 `2026-11-04-metadisplay-render-guidelines.md` 참조 — 여기서는 입력 이벤트와 자막 표시만 다룬다.

## 1. 입력 소스 3종 (공식)

| 소스 | 물리 입력 | 비고 |
|---|---|---|
| Meta Neural Band (EMG 손목밴드) | 근육 신호로 해석한 손 제스처 | 선택 사항이나 제스처 내비·핀치-드래그·필기에는 권장 [4][9] |
| 안경 터치패드 (템플) | 탭·탭홀드·스와이프·3손가락 탭 | 밴드 없이 기본 내비 [4][5] |
| 음성 | "Hey Meta" 웨이크워드 + 명령 | Meta AI·자막 시작/중지에 사용 [6] |

밴드는 버튼·EMG 센서·컴퓨팅 모듈·LED·표시선으로 구성, 글씨 쓰는 손 손목뼈 바로 아래 착용 — 팔을 내밀지 않고 옆구리/무릎에 둔 채 인식된다. 1시간 무동작 시 자동 절전 [4].

## 2. Neural Band 제스처 표 (공식 도움말 [4])

| 제스처 | 동작 |
|---|---|
| 중지로 엄지 두 번 톡톡 | 안경 깨우기 / 절전 |
| 검지로 엄지 톡 | 선택(Select) |
| 중지로 엄지 톡 | 뒤로(Back) — live captions 중지에도 사용 [6] |
| 검지로 엄지 밀기 / 검지-엄지 접촉 후 팔 이동 | 스크롤 |
| 검지-엄지 홀드 + 손목 회전 | 줌 인·아웃(캡처·갤러리·지도) / 볼륨 |
| 엄지로 검지 옆 두 번 톡톡 | Meta AI 시작·종료 |
| 중지로 엄지 누름 | 앱 스위처 열기/닫기 |

설정(Meta AI 앱 → Glasses → Device settings → Gestures): 터치패드 tap/hold 재배정·스와이프 반전, 밴드 thumb double-tap 재배정·스와이프 반전 [5]. 즉 제스처→동작 매핑은 사용자가 바꿀 수 있는 변수 — 앱은 물리 제스처가 아니라 도착한 이벤트만 믿는다.

## 3. Web App에 도착하는 이벤트 (공식)

- **브라우저 관리 내비**: 안경 OS가 터치패드·밴드 입력을 표준 `keydown`(`ArrowUp/Down/Left/Right`, `Enter`, `Escape`→뒤로)으로 전달. Chromium spatial navigation이 포커스를 옮기고, 해당 방향 포커스 후보가 없으면 스크롤한다 [1][2]. 커스텀 리스너가 preventDefault 없이 포커스를 옮기면 기본 탐색과 이중 실행된다 [2].
- **활성화·연속 드래그**: Enter 활성화는 상시. 핀치-드래그(슬라이더·드로잉·패닝)는 opt-in으로 표준 pointer events가 온다 [1][9].
- **텍스트 입력 3경로**: Neural Band 필기(handwriting), 안경 composer 받아쓰기(dictation), 화면 키보드 [9]. "텍스트 입력 불가"로 절대화 금지.
- **DAT Inputs** (모바일 SDK, beta — WebView가 아니라 네이티브 앱 경로): 시맨틱 이벤트 6종 `Nav(up/down/left/right)`·`Select`·`Back`(실기 미전달 명시)·`Button(ACTION)`·`Capture(shortPress/hold/doublePress)`·`Drag(action,x,y,dx,dy)`. Nav/Select/Capture는 release 시 정확히 1이벤트; Drag만 연속 샘플 [3].

## 4. 음성·실시간 자막 (공식)

- 웨이크워드 "Hey Meta" — "Hey Meta, start captions" / "Hey Meta, stop live captions" 등 자막 제어도 음성으로 가능 [6].
- **Live captions**: Display 전용 기능 — 대화 상대의 발화를 렌즈에 실시간 전사. **영어 전용**, 최초 사용 시 Meta AI 앱에서 언어팩 다운로드 필요. "나를 향한 발화" 대상(방 전체 transcription 아님) [6][7][8].
- 시작 3경로: 런처에서 아래로 스와이프 → Captions / Meta AI 앱 → Glasses → Captions → Start / 음성 명령 [6][7].
- 중지 4경로: 음성("stop live captions") · 밴드 중지-엄지 탭 · 안경 터치패드 3손가락 탭 · Meta AI 앱 Stop [6].
- 확장 예정: WhatsApp·Messenger·Instagram 음성통화 자막, neural handwriting 전면 배포 [8].
- **공식 자막의 렌즈 줄 수·지연·만료 수치는 공개 문서에 없음** — §6 우리 리포값을 공식 스펙으로 오인 금지 [6].

## 5. 이 리포 receiver의 입력 매핑 (file:line, 2026-11-04 체크아웃)

렌즈 페이지(`meta/index.html`)는 읽기 전용 폴러지만 keydown은 소비한다 — 공식 Arrow/Enter 모델이 그대로 도착한다고 가정한 매핑:

- `receiver.js:639-653` `onGestureKey` — gesture OFF 기본: `ArrowLeft/ArrowUp`→`moveHint(-1)` 이전 페이지, `ArrowRight/ArrowDown/Enter`→`moveHint(1)` 다음 페이지. `Escape/Backspace/BrowserBack`→선택창 닫기(`:616`). `document.hidden`·반복·IME 입력은 `ignoreGestureEvent`가 무시(`:342`, `:640`).
- **제스처 모드**: 서버 echo `focus.gesture.enabled===true`일 때만 활성(`:597`). Enter/SELECT→`pickOpen()`으로 핀치 선택창(`#gesture-pick`)을 열고, Arrow로 항목 순환(`:617-618`), Enter로 확정 → `gesture(pick)`이 `POST /api/assist/display/lens/gesture {token,pick}` 4s 타임아웃 전송(`:237-248`). 서버는 `novaFocus.gesture(owner,id,epoch,pick)`로 라우트(`DisplayConversateController.java:353-368`) — 선택창은 Nova Focus 닫기/선택 경로다.
- **외부 입력 중재**: `AwRemoteInput`(`:623-638`)이 HID 키·리모컨·링 이벤트를 `SCROLL_UP/DOWN/SELECT/BACK`으로 정규화 — SCROLL_UP→이전 페이지, SCROLL_DOWN→다음, SELECT→(gesture ON이면 pickOpen, 아니면 다음 페이지), BACK→닫기. 다른 기기와의 중복 입력은 arbiter가 억제(`:644-646`).
- **자동 페이지**: 안경에서 페이지 넘김 키가 없어도 `autoPageMs`(기본 5000, 0=off, 1000–100000, `receiver.js:11,22`)가 자동 순환 — 마지막 페이지 간격 단축 금지(규칙). 수동 prev/next는 항상 가능.
- 미사용: Neural Band 필기·핀치-드래그·composer는 이 렌즈에 경로 없음 — 텍스트 입력이 필요한 신규 앱 한정으로 [9] 적용.

## 6. 이 리포 자막(transcript/caption) 표시 규칙 (file:line)

- **생산 경로**: 수음은 안경이 아니라 폰(Fold) 측 conversate 경로 → 서버 `POST /api/assist/display/transcription`(controller:514-522, "Transcript readiness never depends on an LLM probe"). ASR 제공자 스트림은 `stream-seconds: 75`로 갱신(`application-meta-display.yml:26-27`); 클라이언트 오디오 갱신 한도 `asr.renewAfterMs` 기본 540000ms(controller:773).
- **계약**: `DisplayContentView.Transcript{utteranceId, revision, isFinal, text, expiresAt, rolling}` — `rolling`은 `ROLLING_EXPIRY` 마커(`:11-19`); `caption()`은 만료분을 null로 잘라낸다(`:18-19`). `/lens/text` 응답이 caption text+expiresAt+prefs echo를 싣는다(controller:348-350).
- **렌즈 전사 수명**: `applyConversation`이 `captionKey`로 중복 제거하고, 각각 다른 발화의 **첫 표시 시점**에 `transcriptTtlMs`를 앵커(`conversationExpiresAt=min(첫표시+ttl, 서버cap)`, `receiver.js:184-194`). 동일 캡션 재폴링은 hold를 연장하지 않고, 만료 도래 시 **지우지 않고 `transcript_hold_elapsed` 진단만** — 다음 다른 발화만이 교체한다(`:181-183`).
- **표시 예산**: `transcriptFontPx` 26(20–36), `transcriptMaxLines` 4(3–8), `transcriptTtlMs` 20000(1000–100000) — `DISPLAY_DEFAULTS`+`normDisplay` 클램프(`receiver.js:11,16-20`); 서버 `LensDisplayPrefs` 범위 밖은 400 거부. 픽셀 예산 `LENS_LINE_BUDGET=13`·`MIN_CAPTION_LINES=3`, `captionLineBudget`이 실측 높이로 자막 행을 배정(`:251-268`)하고 렌더 시 `capLines=min(설정,픽셀 여유)` + `fitCaption`으로 수용(`:503-522`). 스타일은 `#transcript` 26px `#a8adb3` 고정 소형(`index.html:41-63`) — hint 유무와 무관.
- **YAML 노브**: `conversate.transcript.rolling-enabled: true`, `visible-chars: 200`(렌즈 최신 꼬리), `context-chars: 2000`, `display-ttl-ms: 20000`(`application-meta-display.yml:28-32`). Fold `lensSettings` 저장값이 기본 echo를 이긴다(규칙 — 임의 클램프 금지).

## 7. 지연·한계·확인 필요

- 렌즈는 폴러: 재시도 1s→지수 백오프 최대 30s(`receiver.js:94,230-231`). 자막 체감 지연 = 수음+ASR+폴링 합산이며 실측값 없음(확인 필요).
- 공식 live captions과 우리 transcript는 별개 경로 — 공식은 OS 내장 영어 전용, 우리 것은 폰→서버→렌즈 커스텀 파이프라인. 공식 제스처(3손가락 탭 등)가 웹앱에 도착하는지는 미관측.
- DAT `Back` 이벤트는 실기 미전달이 공식 명시 [3] — 우리 BACK은 `Escape`·중재기 매핑에 의존(`receiver.js:616,637`).
- 제스처 선택창(`#gesture-pick`)은 `focus.gesture.enabled` 서버 게이트 — OFF면 Enter가 페이지 넘김으로 동작, 사용자 제스처 재배정 [5]과 무관하게 이벤트만 본다.

## Codex/DOT가 결정할 것

- 렌즈 전사를 '다음 발화까지 유지(현재)' vs 'TTL 만료 시 지움' 중 제품 동작으로 확정.
- Neural Band 필기·핀치-드래그를 렌즈/신규 앱에 노출할지 여부(현재 미사용).

웹: 검색 2회+fetch 2 · 본문확인 2(T1) · 출처 9 · repo file:line 인용 절 명기
