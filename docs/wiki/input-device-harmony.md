---
{
  "sources": [
    {"path": "configs/input-devices.yaml", "sha12": "6f89a7107aa0"},
    {"path": "main/resources/static/assets/display/display-input-arbiter.js", "sha12": "a4f3aee991d0"},
    {"path": "main/resources/static/assets/display/display-remote-input.js", "sha12": "303834801b34"},
    {"path": "main/resources/static/assets/display/display-remote-r1.js", "sha12": "ec0724639fa8"},
    {"path": "docs/wiki/even-r1-input-protocol.md", "sha12": "65d380d6748c"}
  ],
  "owner_session": "devin-input-device-harmony-6f341f11",
  "verified_at": "2026-10-13T03:51:14Z",
  "facts": {"dedupe_window_ms": 150, "hand_gesture_default_off": true, "r1_default_off": true}
}
---

# 입력 기기 조화 (Input Device Harmony)

여러 입력 기기가 한 앱에서 충돌 없이 동작하도록 하는 config 기반 중재 레이어.
SSOT: `configs/input-devices.yaml` · 구현: `display-input-arbiter.js` +
`display-remote-input.js` + `display-remote-r1.js` · 프로토콜 근거:
[even-r1-input-protocol.md](even-r1-input-protocol.md).

## 1. 기기별 역할

| 기기 | 역할 | 입력 경로 | 기본값 |
|---|---|---|---|
| Meta Ray-Ban Display | 화면 표시 + 카메라 촬영 (`view_and_capture`) | 조작 입력원 아님 (input: false) | — |
| Meta Neural Band (손 제스처) | 핀치·스와이프 입력 | Meta OS가 처리 → 웹에는 포인터 이벤트 또는 없음 (확인 필요) | **OFF** |
| Even G2 템플 터치 | 스크롤·선택·뒤로 | Even Hub `sysEvent` (`GLASSES_L`/`GLASSES_R`) | ON |
| Even R1 링 | 스크롤·선택·뒤로·길게누름 | Even Hub `sysEvent` (`RING`) 또는 직접 BLE | OFF (`?r1=1` 또는 설정에서 켬) |
| HID 리모컨/키보드 | 화살표·Enter·Esc | `keydown` | ON |

## 2. 손 제스처를 기본 OFF로 두는 이유

- **오입력**: 시선 손동작·옷매무새 등 비의도 제스처가 UI 조작으로 새어나갈 위험.
- **중복**: Neural Band가 브라우저 레벨 스크롤/클릭을 발생시키면 R1·G2와 같은
  동작을 두 번 실행 → 중재 레이어가 걸러도 의도가 불명확.
- **미확인 전달 경로**: 앱에 도달하는 형태(키/포인터/없음)가 공식 확인되지 않음.
  확인될 때까지 수신 경로를 열지 않는다.

켜는 법: URL `?hand=1` 또는 `localStorage['awx.inputDevices']`에
`{"roles":{"neural_band_hand":{"enabled":true}}}` 저장. R1은 `?r1=1`.

## 3. 충돌·중복 억제 규칙 (arbiter)

- **꺼진 기기 무시**: `roles.<device>.enabled=false`인 출처는 전부 `device-disabled`.
- **중복 억제**: 서로 다른 출처가 `timing_ms.dedupe_window`(150ms) 안에 같은
  동작을 보내면 첫 번째만 통과, 나머지 `dedupe`.
- **우선순위**: 창 안에 *다른* 동작이 겹치면 `priority` 배열이 앞선 기기가 이김
  (`even_r1 > hid_remote > even_g2_touch > neural_band_hand`).
- **알 수 없는 이벤트**: 매핑에 없는 키/제스처/hub 값은 `unknown-event`로 무시.
- **LONG_ACTION**: 항상 화면 표시(`#awx-long-action-indicator` 배너). 몰래 촬영 금지.
- **출처 표시**: 수락된 입력마다 `HID · SELECT` 같은 출처 칩이 페이지에 표시되고,
  `localStorage['awx.inputDiag']` 스냅샷이 `diagnostics.html` 진단 화면에 렌더됨.

## 4. 런타임 자동 교정 (W3)

시작 시 `validateAndFixConfig`가 config 사본만 고친다(원본 YAML 불변).
교정 1건 = `[AWX][input-fix]` 로그 1줄 + 진단 `corrections`에 기록.

| 모순 | 교정 |
|---|---|
| 같은 키가 두 동작에 매핑 | actions 선언 순서가 빠른 쪽만 유지 |
| 꺼진 기기가 priority에 있음 | 해당 기기를 priority에서 제거 |
| 알 수 없는 기기가 priority에 있음 | 제거 |
| R1 ON + Web Bluetooth 미지원 | 런타임 비활성 |
| 제스처가 사전에 없는 동작을 가리킴 | 해당 매핑 삭제 |
| `hand`/`invert_swipe`/타이밍 값 불량 | 안전 기본값(right/auto/150ms/600ms) |

`invert_swipe`: `auto` = `hand:left`이면 스와이프 상하 반전.

## 5. 문서 드리프트 감시

`scripts/input_device_doc_watch.py`(stdlib 전용)가 공식 문서 4종을 가져와
이벤트 값·UUID·SDK 버전 변화를 감지한다. 변화 시
`data/agent-queue/input-device-drift.md`에 diff + 제안 패치만 기록
(자동 적용 없음). exit 0=변화없음 / 3=변화 / 2=오류. 재시도 없음.

## 6. 실기기 시험 판정표

| 시험 | 절차 | PASS 기준 |
|---|---|---|
| 손 제스처 기본 OFF | 핀치·스와이프 | 화면 반응 없음, 진단 억제 카운트 증가 |
| 손 제스처 ON | `?hand=1` 후 핀치 | SELECT 동작, 출처 칩 `HAND` |
| R1+키보드 중복 | 링 스와이프 직후 ArrowUp | 한 번만 스크롤, `dedupe` 카운트 +1 |
| 꺼진 기기 | R1 OFF 상태에서 링 조작 | 무시, `device-disabled` |
| LONG_ACTION 표시 | 링 길게 누름 | 상단 배너 표시 + 진단 lastLongAction |
| 잘못된 config | 같은 키 두 동작 매핑 | `[AWX][input-fix] keymap-conflict` 1줄 + 첫 동작만 유지 |
| R1+BLE 없음 | `?r1=1`인데 Web Bluetooth 없음 | 런타임 비활성 + `r1-no-webbluetooth` 경고 |
| 문서 드리프트 | doc_watch 실행 | exit 0/3/2, 변화 시 drift.md 생성 |

근거: `configs/input-devices.yaml:23`(동작 사전), `configs/input-devices.yaml:41`(dedupe 창),
`main/resources/static/assets/display/display-input-arbiter.js:20`(HUB_EVENT_ACTION),
`main/resources/static/assets/display/display-remote-input.js:104`(출처 칩),
`main/resources/static/assets/display/display-remote-r1.js:35`(바이트 해석),
`docs/wiki/even-r1-input-protocol.md:27`(Even Hub 이벤트 값).
