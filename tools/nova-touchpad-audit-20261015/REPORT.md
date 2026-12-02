# Nova touchpad 독립 조사 — 2026-10-15
현재 제품에서 합성 재현 3건을 확인했습니다. 제품 소스는 수정하지 않았습니다.
실기기·실제 서버·/chat 응답 속도 검증은 NOT_RUN입니다.

## 실행 계약
- 계약 ID: NOVA-TOUCHPAD-AUDIT-20261015
- 소유: tools/nova-touchpad-audit-20261015/ 전용 fixture/보고서.
- 제품 writer: 조정 세션 01a13d46-bdb4-71e4-9e49-92e2f04f000b.
- 모델/유료 API 0, 18180 시작·재시작 0, 인증/PROTO_OPEN/Caddy/비밀값/Git 변경 0.
- 중첩 세션 생성 0. 원본 AGENTS.md 직접 읽기는 접근 거부라 사용자 제공 전문을 적용했습니다.
- entry preflight bus는 resource-operation-rejected를 반환했습니다. 읽기·오프라인 synthetic은 독립 진행했습니다.
- AUTO_DECIDED: 새 제품 입력 체계나 하드웨어 SDK를 만들지 않고 현재 라우팅 결함과 기존 fixture만 조사.

## 입력 → 라우팅 → 화면 지도
| 입력/경로 | 현재 소스에서 확인한 계약 | 하드웨어 판정 |
|---|---|---|
| Ray-Ban 역할 | display-input-arbiter.js:29 — view_and_capture, input:false | Ray-Ban 고유 touchpad/swipe bridge를 확인하지 못함 |
| 브라우저 keydown | meta/receiver.js:418-431 — Enter/방향키/Escape/Backspace, repeat/IME/편집필드/모달 차단(:281-287) | 브라우저에 이 키가 들어왔을 때의 지원; 실기기 매핑 NOT_RUN |
| 일반 웹/워치 UI | app.js:415-429 — SELECT는 activeElement.click, SCROLL은 focusable 이동, BACK은 Focus 닫기 또는 stop | DOM/HID 모사 입력 |
| 렌즈 선택 | receiver.js:396-406 — idle nova/devin(+설정된 luna), active close; 선택 후 /lens/gesture(:201-210) | DOM 버튼 또는 키보드 합성 가능 |
| 서버 수신 | DisplayConversateController.java:352-367 — 현재 lens grant/binding → novaFocus.gesture | 하드웨어 이벤트 수신기가 아닌 HTTP endpoint |
| nova/devin/close | NovaFocusService.java:273-301 → NovaFocusState.java:180-185 최신 pick/seq, TTL 20000ms(:41) | Fold 소비 전에는 큐에 기록된 선택 |
| Fold 소비 | display-focus-controls.js:698-702 → runGesture(:409-415) → focus/open 또는 close | nova=open, devin=open kind CAMERA, close=close |
| 카메라 | controls.js:449-500 claim→captureOnce→snapshot/result; :688-696 source/permission/claim gate | 웹 mediaDevices 캡처 경로. 안경 카메라 실측 NOT_RUN |
| Luna | NovaFocusService.java:281-297 직접 lunaOpen/script 선택; state.open:170은 Luna를 끄고, close:203도 종료 | 렌즈 페이지/Luna 목록은 meta/luna-teleprompter.js:127-145 키 처리 |
| Even R1/G2 | display-remote-r1.js:41-54 Hub adapter, :67-107 BLE connect/notification; arbiter:23,42-49 매핑 | Even 전용 코드. Ray-Ban 연동 근거 아님; active display 파일에서 실제 connect/attach 호출 없음 |
| HAND | arbiter.js:30,46-49 — 기본 OFF. ingest HAND gesture API만 존재 | Neural band의 네이티브 이벤트 listener/bridge를 확인하지 못함 |

위 경로는 main/resources/static/assets/display/ 이하와 main/java/com/example/lms/assist/ 기준입니다.
렌즈 실사용 HTML은 meta/index.html:85-89이며 arbiter와 remote-input을 receiver보다 먼저 로드합니다.
활성 sourceSets는 build.gradle.kts:830-846의 main/java, main/resources, src/test/java로 확인했습니다.

## 재현과 개선 후보
| ID | 확인한 원인 / 합성 관측 | 최소 회귀 Acceptance |
|---|---|---|
| P1 우선 | receiver.js:412 active Focus에서 onAction 반환 → :423-425 SELECT accepted로 :426 close picker 우회. 기존 테스트 fixture는 입력 중재기를 로드하지 않음. 기존 fixture Enter×2=POST1, 실제 HTML script fixture=picker 미표시/POST0 | 실제 HTML script fixture에서 Focus active Enter→close 선택창, 두 번째 Enter→close POST 정확히 1. Focus OFF/힌트/Luna/중복 click 회귀 유지 |
| P2 | controls.js:410 gestureJob 있으면 반환하지만 :702는 새 seq를 먼저 gestureHandled로 소비. open promise 지연 중 seq2 close 도착→open 응답 후 동일 seq2 재수신해도 close 0회 | pending open 중 close를 유실 없이 처리. 새 선택 우선순위/취소 계약을 명시하고 중복 seq 1회 유지 |
| P3 | controls.js:684 loadSettings 비동기 시작. 첫 poll의 pick은 :702에서 소비되지만 체크박스가 ON으로 채워지기 전 :410에서 반환 | 첫 설정 read 지연 중 수신한 enabled pick이 readback 후 같은 seq로 1회 실행. OFF 때는 0회, 다른 epoch로 넘기지 않음 |

P2/P3는 기존 cameraControlsFixture 함수를 테스트 등록 없이 추출하여 재사용합니다.
P1은 기존 lensPage의 DOM mock에 입력 진단 chip의 표준 DOM/log 메서드를 보완하고 실제 HTML script 순서를 읽습니다.
제품 함수 본문은 바꾸지 않습니다. fetch/camera는 모두 fixture의 synthetic입니다.
표의 개선은 제안이며 제품 수정 권한을 부여하지 않습니다.

## 재현 명령
루트에서:
```powershell
node tools/nova-touchpad-audit-20261015/audit.cjs --only P1 --assert-fixed
node tools/nova-touchpad-audit-20261015/audit.cjs --assert-fixed
```
--assert-fixed는 원하는 제품 동작을 검사하며 현재 결함이면 exit 1입니다.
옵션 없이 실행하면 관측 수집 exit 0일 수 있으나 productStatus RED를 유지합니다.
sourceStable/sourceHashes는 실행 전후 읽은 정확한 소스 식별자입니다. 바뀌면 exit 2입니다.
P1 writer가 수정하면 --only P1 --assert-fixed로 독립 GREEN을 판단할 수 있습니다.
전체 검사는 P2/P3가 남아 있으면 계속 RED입니다.

## 재사용 테스트와 한계
기존 4개 파일(display-input-arbiter / gesture-trigger / gesture-boundaries / luna-teleprompter)을 지정 실행했습니다.
124 test 중 PASS68 / FAIL56 / SKIP0. 제품 suite PASS로 해석하면 안 됩니다.
주요 기존 harness 실패: gesture-boundaries fold()가 focus-client test 등록까지 동적 실행하여 __dirname 미정의 하위검사 실패가 반복됨(:53-57).
별도 실패: luna-teleprompter.test.cjs의 meta/index script query 정규식은 luna-*를 기대하지만 현재 input-arbiter-*입니다.
새 audit는 필요한 fixture 함수만 추출하여 이 테스트 등록 문제를 피합니다.
기존 OFF 중 stale response 폐기/재연결 유지, Enter+click 중복 차단 검사는 범위 내에서 통과한 관측이며 실기기 성공으로 승격하지 않습니다.
신규 fixture의 C1은 OFF 후 picker 닫힘/POST0, C2는 같은 seq의 action 1회를 확인합니다.

## 전달 / 다음 한 건
P1 최초 지도와 합성 관측은 조정 세션에 전송했습니다.
source_thread_id 대상 직접 전송은 thread not found였으므로 부모 알림은 플랫폼 최종 결과 경로에 맡깁니다.
NEXT: 조정 세션이 P1을 최소 수정한 뒤 실제 script fixture --only P1 --assert-fixed GREEN을 확인.
말로: 안경 터치패드 연결이 있다고 가정하지 말고, 실제 로드된 입력 중재기가 Focus 닫기 Enter를 삼키는 P1부터 고쳐 주세요.
한 줄: 실기기 연동은 미확인이고, 실제 script 구성의 닫기 차단과 Fold 선택 유실 2건을 오프라인 재현했습니다.

