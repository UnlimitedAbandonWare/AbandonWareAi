# device-twin — Fold6 + 안경 디바이스 트윈 E2E 하네스

실기기 없이 로컬 서버(`127.0.0.1:18180`)에서 폴드6 디스플레이 페이지와 Meta
Ray-Ban receiver를 헤드리스 Chromium 2컨텍스트로 동시에 돌려, 시나리오별
PASS / FAIL / BLOCKED + 근거 줄 + 안경 스크린샷을 낸다.

## 한 명령 실행

```powershell
Set-Location C:\AbandonWare\demo-1\demo-1\src
python -B tools\device-twin\run.py --scenarios all --json
# 부분 실행: --scenarios s02_nova_wake_turn,s10_gesture_picker
# 옵션: --base-url <url> --channel test-<16hex> --owner-key <uuid>
#       --gap-s <초>  (기본 20 — 서버 전역 60s 레이트 윈도 때문에 간격 필요)
#       --runs-root <dir>
```

산출물: `data/agent-handoff/devin-device-twin-e2e-20261011/runs/<timestamp>/<scenario>/`
`plan.json · result.json · spec.json · events.ndjson · verdict.json · shots/*.png`
+ `summary.json`. 외부 설치 없음 — 기존 Playwright(npx 캐시)와
`ms-playwright\chromium-1229` 재사용.

## 구조

| 파일 | 역할 |
|---|---|
| `run.py` | 시나리오 루프: 채널 발급 → plan 작성 → twin.cjs 실행 → 판정 호출 → summary |
| `twin.cjs` | Playwright 드라이버: fold/lens 컨텍스트, 스텝 DSL 실행, DOM·스크린샷·이벤트 수집 |
| `scenarios.json` | 시나리오 정의(스텝 + verdict 스펙) |
| `make-fixtures.ps1` | System.Speech ko-KR 음성 → 16kHz/16bit/mono wav 합성(꼬리 무음 200s+) |
| `scripts/device_twin_verdict.py` | 판정기: 해당 run의 sessionHash 이벤트만 걸러 순서·시간·금지이벤트·DOM 대조 |
| `scripts/test_device_twin_verdict.py` | 판정기 단위 테스트 |

## 기기 시뮬레이션 방식

- **격리 채널 + 고정 owner**: run마다 신선한 `test-<16hex>` 채널(외국 owner의
  stale producer와 충돌 불가) + run 전체에 고정 `ownerKey` UUID 쿠키 — 같은
  owner라 `canClaimProducer`가 유지되고 시나리오마다 재활성화가 허용된다.
  결과적으로 모든 시나리오가 **같은 세션(assistId)** 을 공유하므로, 시나리오
  분리는 `sessionHash`가 아니라 `runStartTs`(시나리오 드라이버 시작 시각)로
  한다 — 직전 시나리오의 진행 중 턴 꼬리 이벤트(`first_visible` 등)는 걸러지지
  않을 수 있으므로 각 시나리오의 첫 기대 이벤트는 `question_confirmed` 등
  꼬리로 남을 수 없는 단계를 쓴다.
- **fold**: `/assets/display/index.html?…&mode=phone-test`(standalone producer).
  Chromium `--use-fake-device-for-media-stream --use-file-for-fake-audio-capture=<wav>`
  → 가짜 마이크가 합성 음성을 재생(루프). `micOn`은 활성 윈도 안에서 즉시
  클릭(세션이 수음 사이 PAUSED↔RUNNING을 순환해 마이크 활성이 ~5s 윈도로
  열림), `#nova-fold` 포커스 모달이 자동으로 열려 버튼을 가리면
  `#nova-close`로 닫고 재시도(실제 사용자 경로와 동일 — 덮인 버튼에
  dispatchEvent는 하지 않음), `micCycle`(정지→재시작)로 wav 처음 재생 재시도.
- **lens**: `/assets/display/meta/index.html`(600×600). `Page.setWebLifecycleState`
  freeze + `page.clock.fastForward`로 10분 숨김 흉내 — thaw 후에는
  `visibilitychange`를 dispatch해 receiver의 poll loop을 재가동한다
  (`clock.resume()`이 가짜 시계에 잡힌 타이머를 버리므로; 실제 안경에서는
  화면이 켜질 때 같은 이벤트가 발생). Arrow/Enter 키 주입으로
  핀치 선택창·힌트 넘김 구동.
- **카메라**: CDP `Browser.setPermission` granted|denied 및 getUserMedia
  지연 주입(권한 창 대기 상황 재현).
- **판정 상관**: fold 페이지의 bootstrap 응답에서 `assistId`를 잡아
  `sessionHash="hash:"+sha256(assistId)[:12]` 계산 →
  `/api/diagnostics/debug/events` 스냅샷과 결과 디렉터리의 ndjson에서
  **그 해시만** 걸러 판정. 전역 로그 수치는 근거로 쓰지 않는다.

## 시나리오 (W1 재발 순)

| id | 내용 | 주요 판정 |
|---|---|---|
| s00_wake_probe | ASR 확정 전사 덤프(probe) | captionText 비어있지 않음 |
| s01_boot_pair | standalone+receiver 연결 | 마이크 버튼 활성·lens status |
| s02_nova_wake_turn | 노바 1턴 | confirmed→generation→attempt→terminal→first_visible→presentation_done + 안경 답변 |
| s03_refresh_recapture | 수음 중 새로고침→재수음 | 재시작 성공, capture_not_active≤2 |
| s04_lens_hidden_10m | 안경 10분 숨김 후 첫 발화 | focus 체인 + 안경 답변 |
| s05_manual_stop | 직접 중지 후 자동 재개 없음 | aria-pressed=false 유지 |
| s06_devin_camera_deny | 데빈+카메라 거부 | confirmed→terminal |
| s07_devin_camera_delay | 데빈+권한 20초 지연 | confirmed→terminal (대기=실패 처리 여부 관측) |
| s08_clean_exit | 클린 종료 | confirmed→terminal→lifecycle_closed |
| s09_luna_only | 루나 단독 | #luna-tp 표시 |
| s10_gesture_picker | 손짓 OFF 무반응→ON picker | #gesture-pick hidden→visible |

## 판정 의미와 한계

- `PASS`: 해당 run의 session-scoped 이벤트가 기대 순서·시간 안에 관측되고
  DOM 근거가 일치. `FAIL`: 기대 이벤트/DOM 미관측(제품 버그 후보).
  `BLOCKED`: 드라이버/픽스처/훅 부재로 실행 불가.
- **물리 광학 증명 없음**: `hardwareRenderedObserved`는 현재 서버가 항상
  `false`로 기록(`NovaFocusService.java:82`)하고 렌더 근거는
  `evidenceBoundary=dom_callback_only`뿐이다. 이 하네스의 안경 결과는
  “receiver DOM이 답변을 렌더했다”이지 “실기기 광학 표시”가 아니다.
- `focus_started`는 wake-word 개통에서는 발생하지 않는다(UI `focus/open`
  경로 전용 — 관측 공백 #2 참고).
- ASR은 서버 설정 엔진 그대로 사용(현재 soniox 스트림). 호출어 인식 실패는
  제품 결함이 아니라 TTS→ASR 전사 분산이다 — `micCycle` 재시도로 완화하되
  잔여 실패는 FAIL이 아니라 증거로 남긴다.

## 관측 공백과 로그 추가 제안 (FOR_CODEX)

1. **물리 표시 확인 채널 없음** — `NovaFocusService.java:82` 의
   `hardwareRenderedObserved=false` 상수. `focus/rendered` 엔드포인트가
   이미 있으니 receiver가 실제 렌더 후 ack를 보내면 DOM-검증 run에서도
   이 필드를 true로 올릴 수 있다 (현재는 미사용 추정 — `receiver.js`가
   호출하지 않음).
2. **wake 개통에 `focus_started` 미발생** — 음성 open은
   `NovaFocusState.open()`(`NovaFocusState.java:219`)만 타고
   `NovaFocusService`의 `focus_started` emit(`NovaFocusService.java:213`)을
   거치지 않음. wakeKind(NOVA/CAMERA/LUNA)와 함께 발행하면 활성화 상관이 정확해진다.
3. **호출어 미스가 무증거** — 전사가 와도 wake 불일치면 아무 이벤트 없음.
   `NovaFocusState.input()`(동 파일 input 분기)에 `wake_miss`+
   `utteranceHash`(SafeRedactor) 이벤트 제안.
4. **오디오 409/스트림 충돌이 세션 이벤트에 안 남음** — 브라우저 콘솔에는
   409가 보이지만 sessionHash 이벤트가 없어 `capture_not_active` 상관이
   간접적. audio chunk 경로에 sessionHash 부착 이벤트 제안
   (`DisplayConversateController` audio 핸들러).
5. **발화→활성화 상관 없음** — focus 이벤트에 전사 텍스트 해시가 없어
   어떤 발화가 깨웠는지 추적 불가. `requestId`/utterance 해시 부착 제안.

## 비용

- LLM: s02/s04/s06/s07/s08만 발화 질문 → 시나리오당 최대 1회, 합계 ≤5.
- ASR: soniox 스트림 수음 시간만큼 (각 run 수십 초).
- 나머지 시나리오는 로컬 DOM/이벤트만.

## 안전

- 대상은 `127.0.0.1:18180` 뿐. `var/live-test/active.json` 있으면 즉시 종료(exit 3).
- 전용 `test-*` 채널 + 전용 owner lane — 사용자 프로필/실사용 세션에 쓰지 않음.
- 서버 재시작·설정 변경 없음(설정 저장은 시나리오 채널의 테스트 프로필에만).
