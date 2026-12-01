# G2 answer path — end-to-end 점검 노트 (2026-11-05)

scope: Even Realities G2 라이브 앱 `main/resources/static/assets/g2-hub/` (Vite 번들 `assets/index-CHKj52qI.js`, source=qr, version=0.2.1). 질문 수신 → 서버 답변 → 페이징 → 렌더까지. 모두 file:line / 읽기 전용 관측.

## 단계 표

| # | 단계 | 로그 키 (stage mark) | 위치 | 실패 시 |
|---|------|---------------------|------|--------|
| 0 | Even Hub 브리지 attach | (없음 — mark 이전) | `index-CHKj52qI.js` ~551800 `AZ.attachWithGuard(Xm(),...)` top-level await | 브리지 없으면 G2DevGuard no-bridge/simulator-only 가이드 카드; `bridge_ready`조차 안 찍힘 → stageLog 공백 |
| 1 | 브리지 준비 + telemetry configure | `bridge_ready` | same offset `eA.configure({endpoint:apiBase+"/api/display/g2/beacon",source:"qr",version:"0.2.1"})` → `mark("bridge_ready")` | 없으면 앱 미실행/구빌드 의심(단, mark는 localStorage+beacon 뿐 — 서버 수집 없음) |
| 2 | auth QR 카드 | `render_called`→`render_ok`/`render_fail` | `Mm(!0)`: GET `/api/display/g2/auth` (`km.resolveAuthSpec`) → QR `Rm.renderAuthCard` → `createStartUpPageContainer` (최초) | auth GET 실패 시 정적 폴백 라인(`live:!1`)으로 그래도 렌더 — 화면은 뜨나 QR 비라이브 |
| 3 | 탭(CLK) → fetch 결정 | (없음) | `pA.onEvenHubEvent` → `DA.CLICK_EVENT` → `CA.onTap(aA)` → `{next:"answer",fetch:!0}` | 이벤트 미도달 시 아무 mark 없음 — 하드웨어/이벤트 경계 |
| 4 | 질문 전송 | `request_sent` (new reqId) | `nm(true)`: `PA.setMessage(question)` → `eA.newReqId()` → `mark` → `PA.submit()` POST `/api/chat/sync` | 중복 메시지(`W===c`)·in-flight·빈 메시지면 submit이 조용히 resolve → mark만 있고 요청 없음 |
| 5 | 서버 답변 수신 | `server_answer_received` ok=(phase==="RESULT"), extra `{phase}` | `await PA.submit()` 직후 | phase≠RESULT → setError → "ERROR <code> - tap to retry" 페이지로 7단계 진행 |
| 6 | 페이징 | (전용 키 없음 — render 키에 합류) | `Jm.plan(rawAnswer,KA)` hangul=bitmap+한글 → 288×144×4 imageObject(`g2-han-*`, 120ms 간격 `Um`); 아니면 `CA.pageContent` 텍스트 576×288 `g2-main` | `Jm.plan` null이면 텍스트 경로; paginate 초과분은 페이지 분할(footer `p N/M`) |
| 7 | 렌더 | `render_called`→`render_ok`/`render_fail`(err≤120자) | `vA(fn)` 래퍼가 `rebuildPageContainer`/`createStartUpPageContainer`/`textContainerUpgrade` 감쌈 | `render_fail`의 `err` 필드에 SDK 예외 |
| 8 | 페이지 넘김/종료 | `render_called`/`render_ok` (같은 reqId) | tap → onTap → 다음 페이지 → bitmap=`nm(!1)` / text=`BZ()`(textContainerUpgrade); 마지막 페이지→auth 복귀 | 마지막 페이지에서 tap하면 auth 화면으로 리셋(데이터 손실 아님); DOUBLE_CLICK→`shutDownPageContainer(1)` 종료 |

## 서버 경계 (읽기 확인)

- `POST /api/chat/sync` = `ChatApiController.chatSync` — `main/java/com/example/lms/api/ChatApiController.java:98` (`@RequestMapping("/api/chat")`) + `:1472` (`@PostMapping("/sync")`); :1500 주석이 "/api/chat/sync is a live path (display-core.js)" 명시. 같은 /api/chat 생성 경로·admission 필터 공유: `ChatGenerationAdmissionFilter.java:35`, `PublicRequestBudgetGuard.java:95`.
- `GET /api/display/g2/auth` = `G2AuthQrController` — `main/java/com/example/lms/display/g2/G2AuthQrController.java:37,69`.
- `POST /api/display/g2/beacon` = **매핑 없음** (main/java grep 결과 auth 뿐; live GET → 404). sendBeacon/fetch 모두 `.catch{}`로 삼킴 → stage 이벤트의 유일한 내구 기록은 디바이스 localStorage `awx.g2.stageLog`(cap 40)+`awx.g2.lastStage`, 그리고 매 텍스트 컨테이너 footer에 붙는 `Zm()` = `[qr 0.2.1] <lastStage>` 태그.

## sync 클라이언트 계약 (번들 G2Core 모듈)

- 요청: `{message, sessionId, inputType:"text"}`, 헤더 `X-Budget-Ms: 20000` + `Idempotency-Key: <uuid>`, credentials same-origin.
- 하드 데드라인: budget 20s + margin 5s = 25s → error code `outcome-unknown`.
- 상태→코드: 400 invalid-input / 403 session-forbidden / 409 request-conflict / 413 input-too-large / 422 request-mismatch / 429 rate-limited(+Retry-After→retryAfterSeconds) / 503 admission-unavailable / 기타 request-failed / 네트워크 예외·타임아웃 outcome-unknown / JSON 파싱 실패 response-invalid.
- 성공 DTO: `content`(string, 필수) + `sessionId`(safe int) → `state.result={answer,sessionId,sources}`, `metrics.requestId` = 응답 헤더 `X-Request-Id`. evidence[].source URL은 https/http + 공인 호스트만 통과(private IP/localhost 차단).

## 단계별 확인 명령 (모두 읽기 전용)

| 대상 | 명령 |
|------|------|
| stage 이벤트 판독 | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\g2_stage_status.ps1 -LogPath <stage.jsonl|dir> -Last 3` — sid별 최신 stage + verdict A=server_answer_received B=render_ok C=source |
| 지연 포함 v2 | `scripts\g2_stage_status_v2.ps1 -LogPath ... -Since '<KST>'` — reqId별 answer_ms/render_ms/e2e_ms |
| stage JSONL 확보 | 서버 수집 없음 → 디바이스/시뮬레이터 `localStorage['awx.g2.stageLog']` 내보내기 필요 (실 JSONL은 현재 트리에 없음 → 없으면 `evidence_needed: stage 로그 경로` + NOT_RUN) |
| 라이브 번들 확인 | `Invoke-WebRequest http://127.0.0.1:18180/assets/g2-hub/index.html` → 200 + 번들 파일명 |
| beacon 매핑 확인 | `Invoke-WebRequest http://127.0.0.1:18180/api/display/g2/beacon` → 404 = 서버 수집 경로 부재 확인 |
| 렌즈상 최종 단계 | 안경 화면 하단 footer `[qr 0.2.1] <stage>` 태그 = 마지막 mark (실기기 → ASK_USER/실기 확인 항목) |

## 실패 지점 빠른 판정 (마지막으로 보이는 stage → 의심 경계)

- 아무 이벤트 없음 → 브리지 미attach/앱 미실행/구빌드 (G2DevGuard 가이드 카드 표시 여부).
- `bridge_ready`만 → auth 화면에서 탭 대기 중이거나 auth GET 실패(정적 카드) — 이벤트 경계.
- `request_sent`까지만 → 네트워크·CORS·admission·25s 데드라인 경계. mark extra의 `{phase}`가 ERROR면 코드 확인(rate-limited/admission-unavailable/session-forbidden/outcome-unknown).
- `server_answer_received` ok=true인데 `render_called` 없음 → `Jm.plan`~rebuild 진입 전 예외(드묾) 또는 텔레메트리 누락.
- `render_called` 후 `render_ok` 없음 → `render_fail`의 `err` = SDK 컨테이너 호출 실패.
- `render_ok`인데 안경에 안 보임 → mark는 앱-측 성공 신호일 뿐 실출력 증거 아님 → 실기 확인(ASK_USER).