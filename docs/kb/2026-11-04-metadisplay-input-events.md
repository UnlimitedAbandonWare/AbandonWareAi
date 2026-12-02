---
title: Meta Ray-Ban Display 입력 이벤트 — Neural Band(EMG)·터치패드·음성이 웹앱에 도착하는 형태(keydown/포인터/composer/DAT)와 우리 receiver 매핑·공백 표 (2026-11-04)
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: Meta Display
triggers: [meta display input events, MRBD 입력 이벤트, Neural Band, EMG 제스처, pinch, 핀치, touchpad, 터치패드, captouch, keydown, ArrowUp, Enter, Escape, spatial navigation, touch-action, pointer events, composer, dictation, neural handwriting, DAT Inputs, Nav Select Back, gesture-pick, AwRemoteInput, lens/gesture, 600x600 입력]
sources:
  - url: https://wearables.developer.meta.com/docs/develop/webapps/build/input-and-navigation
    note: 공식 입력/내비게이션 — 터치패드·밴드 → keydown ArrowUp/Down/Left/Right·Enter, spatial nav 포커스 없으면 스크롤, Back은 네이티브 셸이 history 처리, composer(필기·받아쓰기·화면키보드)는 input/change로만 commit·문자당 key 이벤트 없음, drag opt-in은 초기 CSS의 body touch-action:none 1회만 (검색 인용 2026-11-04, T1)
  - url: https://wearables.developer.meta.com/docs/develop/webapps/build/
    note: 공식 Build 개요 — 입력 모델 표(Arrow/Enter keydown·pointer drag opt-in), 마우스·터치스크린·물리키보드 없음, 모든 상호작용 요소 focusable 의무 (검색 인용 2026-11-04, T1)
  - url: https://wearables.developer.meta.com/docs/develop/dat/inputs/
    note: 공식 DAT Inputs(beta, 네이티브 SDK) — Nav/Select/Back/Button(ACTION)/Capture(shortPress·hold·doublePress)/Drag 6종, release당 1이벤트(Drag만 연속), Back은 실기 미전달 명시 (검색 인용 2026-11-04, T1)
  - url: https://wearables.developer.meta.com/docs/reference/android/dat/1.0/com_meta_wearable_dat_inputs_types_inputsource
    note: 공식 InputSource — CAPTOUCH(템플), NEURAL_BAND, NEURAL_BAND_DRAG, CAPTURE_BUTTON, ACTION_BUTTON (검색 인용 2026-11-04, T1)
  - url: https://wearables.developer.meta.com/docs/develop/webapps/design/guides/navigation-and-focus/
    note: 공식 포커스 모델 — 화살표 입력 순서(후보 탐색→스크롤→러버밴드), Back 레이어 우선순위(팝업→메뉴→Pager→앱), Escape는 데스크톱 테스트 경로 (검색 인용 2026-11-04, T1)
  - url: https://wearables.developer.meta.com/docs/develop/webapps/test/
    note: 공식 테스트 — 데스크톱 Chrome --enable-spatial-navigation으로 방향키/Enter 실기 모사 (검색 인용 2026-11-04, T1)
  - url: https://www.meta.com/help/ai-glasses/764536076119235/
    note: 공식 도움말 — Neural Band 착용법·제스처 목록(깨우기·선택·뒤로·스크롤·줌·볼륨·Meta AI·스위처), 팔 옆/무릎 위에서 인식, 1시간 무동작 절전 (검색 인용+형제 KB 본문 페치 2026-11-04, T1)
  - url: https://developers.meta.com/wearables/web-apps/
    note: 공식 Web Apps 개요 — 텍스트 입력=밴드 필기·받아쓰기 composer·화면 키보드, 밴드는 선택 사항이나 제스처 내비·핀치-드래그·필기에 권장 (검색 인용 2026-11-04, T1)
  - url: https://github.com/facebookincubator/meta-wearables-webapp/blob/main/plugins/meta-wearables-webapp/skills/create-webapp/SKILL.md
    note: Meta 공식 incubator 스킬 — pinch=focused 요소의 Enter/click(위치 클릭 아님), back 제스처·Escape로 이전 화면, 텍스트 필드 탭은 composer가 소비 (검색 인용 2026-11-04, T2)
  - url: https://github.com/nightforge-studios/lensmyth/blob/master/DOCS.md
    note: 서드파티 실기 보고 — 하드웨어 back press는 시스템 예약(웹앱 메뉴 Resume/Restart)으로 페이지에 Escape 미도달, 앱이 자체 back 경로 제공 필요 (검색 인용 2026-11-04, T3)
  - url: https://raw.githubusercontent.com/levin-riegner/lr-rbm-demos/main/README.md
    note: 서드파티 실기 데모집 — 웹앱에 도착하는 입력은 정확히 D-pad+핀치뿐, 손목 회전·핀치홀드 스크롤·커스텀 제스처는 시스템 예약, 햅틱 없음 (검색 인용 2026-11-04, T3)
---

# Meta Ray-Ban Display(MRBD) 입력 이벤트 (한 장)

대상: `main/resources/static/assets/display/meta/` 렌즈 페이지에 안경에서 도착하는 입력과 우리 receiver의 매핑. G2와 섞지 않는다(이 문장이 G2의 유일한 등장). 자막·transcript 표시 규칙은 형제 `2026-11-04-metadisplay-input-subtitle.md`, 하드웨어·웹 제약은 `2026-11-04-metadisplay-spec-receiver.md`, 마이크·ASR 수음은 `2026-11-04-metadisplay-audio-asr.md` 참조 — 여기서는 **물리 입력 → 웹 이벤트 → repo 매핑 → 공백**만 다룬다.

## 1. 입력 소스 → 도착 이벤트 (OFFICIAL)

안경 OS가 물리 입력을 표준 웹 이벤트로 변환한다 — 앱은 물리 제스처가 아니라 도착한 이벤트만 본다.

| 물리 입력 | 웹앱 도착 이벤트 | 출처 |
|---|---|---|
| 터치패드 스와이프 / 밴드 엄지-검지 스와이프·암 이동 | `keydown` `ArrowUp/Down/Left/Right` | [1][2][7] |
| 밴드 검지-엄지 탭(pinch) / 터치패드 탭 | `keydown` `Enter` → focused 요소 활성화(위치 클릭 아님) | [1][2][9] |
| 밴드 중지-엄지 탭(back 제스처) | 네이티브 셸이 Back 소유 — history 있으면 `history.back()`, 없으면 네이티브 오버레이. 페이지에 Escape 도착 보장 없음(T3 실기: 시스템 예약으로 미도달 [10]) | [1][5][10] |
| 밴드 핀치-홀드 + 암 이동(drag, opt-in) | `pointerdown/pointermove/pointerup` + pointer capture — 페이지 로드 시 초기 CSS `body{touch-action:none}` 1회로만 활성 | [1][2] |
| 텍스트 필드 활성화 | 시스템 composer(밴드 필기·받아쓰기·화면키보드) — 결과를 `input`/`change`로 commit, 문자당 keydown/keypress/keyup 없음 | [1][8] |
| 밴드 중지-엄지 더블탭·손목 회전·볼륨·앱 스위처·"Hey Meta" | 시스템 예약 — 웹앱 이벤트 없음(미션크리티컬 경로에 두지 말 것) | [7][9][11] |

- 포커스 모델: 방향키 → spatial nav가 가장 가까운 focusable 후보로 이동 → 후보 없으면 소유 스크롤 컨테이너 스크롤 → 둘 다 불가면 러버밴드 피드백 [5]. 커스텀 리스너가 `preventDefault()` 없이 포커스를 옮기면 내장 탐색과 **이중 실행** [1].
- composer를 여는 필드: text/search/email/url/tel/number·textarea·contenteditable. password/date/checkbox/radio는 미해당. `inputmode`·`enterkeyhint` 무력 [1].
- 데스크톱 검증: Chrome `--enable-spatial-navigation` + 방향키/Enter로 실기와 동일 경로 모사 [6].

## 2. DAT Inputs (네이티브 전용, OFFICIAL) — 웹앱 경로 아님

모바일 SDK(beta, dev/beta 채널)만 받는 시맨틱 이벤트 — 이 리포의 렌즈 페이지 경로와 무관하나 입력 의미론 참고용: `Nav(direction)`·`Select`·`Back`(**실기 미전달 명시**)·`Button(ACTION)`·`Capture(shortPress/hold/doublePress)`·`Drag(action,x,y,dx,dy)`; Nav/Select/Capture는 release당 정확히 1이벤트, Drag만 연속. `InputSource` = `CAPTOUCH`(템플)·`NEURAL_BAND`·`NEURAL_BAND_DRAG`·`CAPTURE_BUTTON`·`ACTION_BUTTON` [3][4].

## 3. 이 리포 receiver 입력 매핑 (file:line, 2026-11-04 체크아웃)

| 도착 이벤트 | 처리 | 근거 |
|---|---|---|
| `keydown` 등록점 | `document.addEventListener('keydown',onGestureKey)` ×2(실기 마운트·프리뷰 경로) | `meta/receiver.js:653`, `:781` |
| `ArrowLeft/ArrowUp` | `moveHint(-1)` 이전 힌트 페이지 | `meta/receiver.js:650` |
| `ArrowRight/ArrowDown`·`Enter` | `moveHint(1)` 다음 힌트 페이지(gesture OFF) | `meta/receiver.js:651` |
| `Enter` (gesture ON) | `pickOpen()` — 핀치 선택창 `#gesture-pick` | `meta/receiver.js:648`, `:603-611`, `index.html:79-81,103` |
| 선택창 open 중 Arrow/Enter/Escape/Backspace/BrowserBack | `pickHandle` — 좌=이전, 우/하=다음, Enter=확정, Escape/Backspace/BrowserBack=닫기 | `meta/receiver.js:614-620` |
| 외부 소스 이벤트(HID·R1 링·템플) | `AwRemoteInput.onAction` → `SCROLL_UP/DOWN/SELECT/BACK` 정규화 후 동일 pick/luna/hint 경로 | `meta/receiver.js:623-638`, `display-remote-input.js:131-169` |
| 입력 필터 | `ignoreGestureEvent` — `document.hidden`·repeat·IME·input/textarea/dialog/menu 내부 타깃 무시 | `meta/receiver.js:342-347`, `:640`, `:774` |
| pick 확정 전송 | `gesture(pick)` → `POST /api/assist/display/lens/gesture {token,pick}` 4s abort → 서버 `novaFocus.gesture` | `meta/receiver.js:237-249`, `DisplayConversateController.java:353-368` |
| 소스별 액션 맵(SSOT) | SCROLL_UP:`ArrowUp/PageUp/AudioVolumeUp`, SCROLL_DOWN:`ArrowDown/PageDown/AudioVolumeDown`, SELECT:`Enter/Space`, BACK:`Escape/Backspace`; hand 제스처는 `neural_band_hand` role(기본 OFF, `?hand=1`) | `configs/input-devices.yaml:23-39`, `display-remote-input.js:47-50` |
| 입력 스크립트 배선 | `display-input-arbiter.js`→`display-remote-input.js`→`display-remote-r1.js` 순 defer 로드 | `meta/index.html:97` |

기타 수신 이벤트: `visibilitychange`(hidden→pause, visible→start) `:656`, `online` `:657`, `pagehide`/`pageshow`(bfcache 복원 시 reload) `:658-659`.

## 4. 매핑 공백 표 (OFFICIAL 기대 vs 이 리포)

| 공식 도착 이벤트 | 이 리포 상태 | 판정 |
|---|---|---|
| `Escape`/`Backspace` → BACK | 매핑·소비 경로 완비 — keymap `configs/input-devices.yaml:28`·미러 `display-input-arbiter.js:40`; `Escape`→pickClose `meta/receiver.js:616`, BACK→`Escape` 합성 `:628`, lens history 닫기 `lensHistoryAction :487`(body→list→close), luna 닫기 `:631`+`meta/luna-teleprompter.js:139`, 잔여 BACK `:637`(pickClose+cancelInput). **실기 Back은 네이티브 셸 소유**로 페이지 미도달 가능성(T1 명시+T3 실기 [1][10]) — dead path 여부는 키 도달 문제지 핸들러 부재가 아님 | repo측 사실, 도달은 실기 확인 필요 |
| pointer drag(`pointerdown/move/up`) | `touch-action:none` 없음(`meta/` grep 0건)·pointer 리스너 없음 → drag opt-in 안 함. 읽기 전용 페이저라 불필요 | 사실 |
| composer(`input`/`change`) | 렌즈 페이지에 `input`/`textarea`/`contenteditable` 없음(`meta/index.html` grep 0건) → composer 경로 없음. 텍스트/음성 입력은 폰 측(audio-asr KB) | 사실 |
| 문자당 key 이벤트 | 공식상 존재하지 않음(composer commit만) — 우리 코드도 의존 없음 | 사실 |
| `AudioVolumeUp/Down` 키 | `keydown`→`keyToAction`→SCROLL 체인 완비 — `configs/input-devices.yaml:25-26`·미러 `display-input-arbiter.js:37-38`(역맵 구축 `:218-221`, `type:'key'` 분기 `:246`)→`meta/receiver.js:644` ingest→`SCROLL_UP/DOWN`→`moveHint(:634-635)`(pick 좌우 이동 `:628`·luna 상하 `:631`). 밴드 볼륨 회전 제스처가 이 키를 발생시키는지만 미관측 | 체인 사실, 키 발생 추정 |
| WebMCP(Meta AI→페이지 도구) | **이 리포 미구현** — `assets/display`+`meta/` 전체에서 `webmcp`/`modelContext`·페이지 도구 등록 0건(2026-11-05 grep), 기기 설정도 기본 off(공식 — audio-asr KB [1]) → 켜져 있어도 등록된 페이지 도구가 없어 "Hey Meta" 음성 도착 불가 | 사실(미구현) |

## 5. 확인 필요

- 실기에서 중지-엄지 back 제스처가 렌즈 페이지에 `Escape`/`BrowserBack`을 보내는지 — 보내지 않으면 `#gesture-pick` 외 닫기 경로는 자동 페이지·서버 상태에 의존.
- `ignoreGestureEvent`가 필터하는 `[role=dialog/menu]` 안 타깃의 키(`receiver.js:347`)와 pickBox 흡수가 실기 포커스 모델과 충돌하는지 — spatial nav는 focusable 요소를 요구하나 우리 pick 버튼은 리스너 처리라 `preventDefault`로 이중 실행 방지됨(`:642`).
- 밴드 미착용(터치패드만) 시 스와이프→Arrow 매핑이 동일한지 — 공식은 "터치패드와 밴드"를 같은 경로로 기술 [1].

## Codex/DOT가 결정할 것

- Escape 미도달 가정 시 pick 닫기·history back을 서버 폴링 상태나 자동 페이지로 대체할지.
- `neural_band_hand` role을 실기 밴드 이벤트 브리지로 쓸지 — 현재는 HID 키 경로만 실동.

웹: 검색 6회 · 본문확인 0(검색 인용) · 출처 11(T1 8, T2 1, T3 2) · 모순 1건 기록(공식 "Back은 셸이 history 처리" vs T3 "페이지에 Escape 미도달·자체 back 필요" — 둘 다 페이지 도달 보장 없음으로 수렴)

repo 근거 보강 2026-11-05(devin-kb-input-gaps-261105h00, 소스 수정 0·읽기 전용 확인): §4 공백 3행에 file:line 추가 — BACK 소비 4경로(pick `receiver.js:616`·history `:487`·luna `:631`+`luna-teleprompter.js:139`·잔여 `:637`)·AudioVolume 체인(`input-devices.yaml:25-26`→`display-input-arbiter.js:37-38,218-221,246`→`receiver.js:644,634-635`)·WebMCP 관련 display assets grep 0건.
