---
{
  "sources": [
    {"path": "configs/input-devices.yaml", "sha12": "6f89a7107aa0"},
    {"path": "main/resources/static/assets/display/display-remote-r1.js", "sha12": "ec0724639fa8"}
  ],
  "owner_session": "devin-input-device-harmony-6f341f11",
  "verified_at": "2026-10-13T03:51:14Z",
  "facts": {"hub_click_event": 0, "hub_long_press": 9, "hub_long_release": 10}
}
---

# Even R1 링 입력 프로토콜 정리 (참고 문서, Grok Bot 2026-10-13)

목적: `PASTE_DEVIN_display-remote-input-r1_20261013` W3(R1 Web Bluetooth 어댑터)의 근거 문서. 확인된 사실과 추정을 나눠 적었다.
→ 구현 착륙(2026-10-13): `display-remote-r1.js`(경로 A·B 어댑터), `display-input-arbiter.js`(중재), `display-remote-input.js`(공통 계층). 상위 규칙은 [input-device-harmony.md](input-device-harmony.md).
근거: `configs/input-devices.yaml:29`(r1_gestures), `main/resources/static/assets/display/display-remote-r1.js:35`(바이트 해석기).

## 1. 두 가지 연결 경로
| 경로 | 누가 링 신호를 받나 | 우리 웹 앱에서 쓰는 법 | 상태 |
|---|---|---|---|
| A. 공식 Even Hub | Even 앱(폰)이 BLE로 받아 Even Hub WebView의 `EvenAppBridge`로 전달 | `@evenrealities/even_hub_sdk` → `bridge.onEvenHubEvent(cb)` | 공식·안정. 단 Even 앱 안 WebView(.ehpk 플러그인)에서만 동작, G2 페어링 전제 |
| B. 직접 BLE | 폰 Chrome이 Web Bluetooth로 링에 직접 GATT 연결 | `navigator.bluetooth` + 아래 UUID/바이트 해석 | 비공식(역분석). 링이 Even 앱에 묶여 있으면 실패할 수 있음 → 전용 R1 사용 |

## 2. 공식 이벤트 모델 (경로 A)
출처: hub.evenrealities.com/docs/build/device-apis, even_hub_sdk 0.0.15 README, Glossary
- R1 제스처 = G2 템플 터치패드와 같은 세트: 누름, 두 번 누름, 위로 스와이프, 아래로 스와이프, 길게 누름/뗌.
- 이벤트 값: `CLICK_EVENT=0`, `SCROLL_TOP_EVENT=1`(위로), `SCROLL_BOTTOM_EVENT=2`(아래로), `DOUBLE_CLICK_EVENT=3`, `LONG_PRESS_EVENT=9`, `LONG_PRESS_RELEASE_EVENT=10`(SDK 0.0.14+, Even App 2.2.9+).
- 일반 제스처는 `event.textEvent`/`event.listEvent`, 길게 누름 쌍은 항상 `event.sysEvent`.
- 출처 구분: SDK 0.0.15+에서 `sysEvent.eventSource` = `RING` | `GLASSES_R` | `GLASSES_L` → 링과 좌/우 템플을 다른 핸들러로 보낼 수 있음.
- 최소 Even App 2.2.10.

## 3. 직접 BLE 프로토콜 (경로 B)
출처: MentraOS `mobile/modules/bluetooth-sdk/android/.../controllers/R1.kt`(dev 브랜치), evenRealities-openCFW 역분석 문서
- 광고 이름: `EVEN R1_XXXXXX`(뒤 6자리 = 링 ID) 또는 `BCL60`. 제조사 데이터 마지막 6바이트 = 링 공개 MAC.
- 서비스 `BAE80001-4F05-4503-8E65-3AF1F7329D1F`
  - 쓰기1 `BAE80010-…`, 알림1 `BAE80011-…`
  - 쓰기2 `BAE80012-…`, 알림2 `BAE80013-…` (같은 접미 `-4F05-4503-8E65-3AF1F7329D1F`)
- 표준 배터리 `0x180F` / `0x2A19`. DFU는 `FE59`, SMP `DA2E7828-…` → **절대 쓰지 않음**.
- 연결 순서(MentraOS 기준): 알림 특성 2개 이상 구독(CCCD) → 300ms 뒤 두 쓰기 특성에 `0xFC` (응답 없는 쓰기) → 200ms 뒤 `0x11` → 준비 완료.
- 알림 해석:
  - 제스처 `[0xFF, type, param]`: type `0x03`=길게 누름, `0x04`+param `0x01`=한 번 탭 / `0x02`=두 번 탭, `0x05`+param `<0x80`=위로 스와이프 / `≥0x80`=아래로.
  - 길이 2, 첫 바이트 ≤100 = 배터리 %.
  - 길이 1: `0x01`=ready, `0x00`=menu.
  - 길이 >3이면 내부에 `0xFF` 표식이 있는지 찾아 3바이트로 다시 해석.
- 사용하지 않을 것: `advStart`(cmd 0,0,9 + 안경 MAC — 링을 안경에 붙이는 명령), 건강 데이터, 손 전환(`switchRingHand`은 G2 쪽 명령), DFU.

## 4. 우리 동작 매핑 (display-remote-input.js 공통 사전)
| R1 (직접 BLE) | Even Hub 이벤트 | 동작 |
|---|---|---|
| swipe_up | SCROLL_TOP_EVENT(1) | SCROLL_UP |
| swipe_down | SCROLL_BOTTOM_EVENT(2) | SCROLL_DOWN |
| single_tap | CLICK_EVENT(0) | SELECT |
| double_tap | DOUBLE_CLICK_EVENT(3) | BACK |
| hold | LONG_PRESS_EVENT(9)→RELEASE(10) | LONG_ACTION(촬영/음성, 화면 표시 필수) |
- 왼손/오른손: 링 바이트에는 손 정보가 없음(확인된 범위). 스와이프 방향이 손에 따라 반대로 느껴지면 웹 앱 설정 `remote.r1.invertSwipe`로 뒤집는다. Even Hub 경로에선 `eventSource`로 링/좌/우 템플 구분.

## 5. 위험·미확인 (실기기에서 판정)
1. Android Chrome Web Bluetooth가 R1 128-bit 서비스에 접근 허용되는지(블록리스트 아님 추정, 미확인).
2. 링이 Even 앱과 본딩 상태면 다른 중앙장치 연결을 거부할 수 있음 → 전용 R1 또는 Even 앱에서 해제 후 시험.
3. 초기화 바이트(`0xFC`,`0x11`)의 의미는 역분석 추정. 안 보내면 제스처 알림이 안 올 수 있음.
4. 펌웨어 업데이트로 프로토콜이 바뀔 수 있음 → 해석기는 모르는 바이트를 무시하고 진단 화면에 원시 hex 표시.

## 6. 시험 판정표
| 증상 | 원인 후보 | 다음 수 |
|---|---|---|
| 장치 선택창에 안 보임 | 이름 필터, 링이 다른 폰에 연결 중 | namePrefix `EVEN R1`/`BCL60`, Even 앱 연결 끊기 |
| 연결되나 알림 없음 | CCCD 미구독, 초기화 바이트 미전송 | 알림1·2 구독 확인, 0xFC→0x11 |
| 연결 즉시 끊김 | 본딩 요구/거부 | 전용 R1, 폰 블루투스 설정에서 기존 페어링 삭제 |
| 방향 반대 | 착용 손 | invertSwipe |
