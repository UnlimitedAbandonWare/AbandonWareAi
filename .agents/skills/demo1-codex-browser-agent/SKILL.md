---
name: demo1-codex-browser-agent
description: "Codex가 /chat 브라우저 테스트·셀프체크·회귀 시 oauth API 모델로 자동 실행. 브라우저 테스트"
---

# demo1 Codex Browser Agent

브라우저로 /chat을 시험하는 모든 작업의 진입점. 최신 사용자·위임 범위에서 검사 모드를 먼저 정한다. 실제 모델 생성이 허용된 `local-live` 요청은 `scripts/codex_browser_agent.js`의 기존 묶음을 사용하며, **실제로 답한 모델(observed)이 고른 모델과 같을 때만 실제 생성 검사 PASS**다.

## 요청 범위와 검사 모드

- `synthetic-ui`: 요청된 합성 UI/fixture 검사만 사용한다. 전체 통합 실행기나 모델 목록 preflight를 호출하지 않으며 실제 모델/API 생성 0회·안경 전송 0회다. provider observed는 `NOT_APPLICABLE`로 기록한다. dry-run의 생성 0회도 현재 범위 밖 API 접근을 허가하지 않는다.
- `local-live`: 실제 서비스/모델 검증이 허용된 경우에만 아래 실행 순서와 테스트 모델 정책을 적용한다.
- `official-simulator`: 공식 확장 사용이 요청된 경우 기존 `demo1-meta-display-verification`의 E4 계약을 사용한다. custom viewport는 공식 Simulator 증거가 아니다.

스킬/문서 제작만 요청됐으면 브라우저·API 실행은 NOT_RUN이다. 모드 선택은 기존 E3/E4 증거 조건을 없애거나 요청 범위를 확장하지 않는다.

기존 `targetHashes/checks`의 근거에 명시된 `revision`과 후보·시험한 묶음·HTTP 제공 자산의 SHA-256을 자산별로 연결한다. 변경 파일과 필수 공통 의존 자산의 고정 목록 전체가 동일 revision·동일 바이트여야 한다. 빈 자산 목록·누락 revision/자산·중복 자산·한 자산 drift를 거부한다. HTTP를 실제 확인하지 않았으면 NOT_RUN이며 파일 해시로 관측을 대신하지 않는다. 기존 selector/schema가 추가 metadata까지 자동 검증한다고 주장하지 않는다.

후보/HTTP PASS, `sourceApplied`, local-live, official-simulator 결과는 각각 기록한다. 앞 단계 PASS로 뒤 단계를 승격하지 않는다. 기존 고정 파일 범위 밖 Planner 등은 명시적인 후속 scope revision·소유권 계약으로만 다루며 조용히 포함하거나 생략하지 않는다.

## 실제 모델 생성 시 정책

- AWX-TEST-MODEL-POLICY: 2026-12-30 23:59 KST까지 api_first — 테스트 모델은
  `chatgpt-oauth:*`(ChatGPT 플랜 크레딧). goal의 "local first"보다 이 정책이 우선.
- 로컬 Ollama는 `local_fallback` 목적(로컬 경로 자체를 시험)일 때만.
- 조용한 로컬 대체는 절대 PASS가 아니다: 매 전송 뒤 `check --selected --observed`,
  `SILENT_FALLBACK`/`LOCAL_BEFORE_CUTOFF`/`UNOBSERVED`/`MISMATCH`는 FAIL.

## local-live 실행 순서 (실제 서비스/모델 검사가 허용된 경우만)

```powershell
Set-Location C:\AbandonWare\demo-1\demo-1\src
node scripts/codex_browser_agent.js --dry-run          # 계획표 6묶음, 생성 0
node scripts/codex_browser_agent.js                   # 실제 1회 실행
node scripts/codex_browser_agent.js --only golden     # 묶음 하나만
node scripts/codex_browser_agent.js --max-calls 10    # 전체 생성 상한 축소
```

1. **preflight(생성 0)**: `GET /api/chat/models`에서 selectable `chatgpt-oauth:*`
   목록 → 묶음별 purpose resolve → `test_model_policy.py budget --run <run>`.
2. 묶음 실행(`configs/codex-browser-agent-suites.json` 순서):

   | suite | tool | purpose | 생성 |
   |---|---|---|---|
   | smoke | `chat_practice_browser.js --driver browser` | auto(plan 분류) | 2 |
   | golden | `chat_rag_golden_browser.js --purpose quality` | quality | ≤10 |
   | fault | `chat_ui_browser_fault_fixture.js`(합성 SSE) | 없음 | 0 |
   | fullapp | `phase2_full_app_browser_tests.js --model-purpose regression` | regression | ≤5 |
   | gesture | `chat_auth_model_matrix_browser.js --live`(있고 그 tests가 통과할 때만) | smoke | ≤6 |
   | trace | `trace_dock_browser_probe.js` | 없음 | 0 |

3. 판정: 묶음별 PASS/FAIL/BLOCKED/NOT_RUN + selected vs observed + ms +
   스크린샷 경로를 `<ledger>/evidence/browser-agent-<ts>.{md,json}`에 남긴다.
   답변 원문은 저장하지 않는다.

## 상한·안전 규칙

- API 생성 합계 ≤25/run (`budget --run <run>`으로 확인; 초과 예상 묶음은 NOT_RUN).
- 공개 URL 전송 0 — loopback(127.0.0.1)만 허용.
- 401/403/429 → 같은 모델 재시도 0, 다음 정책 순위로 1번만.
- API 후보가 전부 죽으면 BLOCKED_API → 이후 생성 묶음 전부 NOT_RUN.
  로컬 대체 실행 금지.
- 직접 /api/chat/sync를 쏘는 도구는 반드시 `X-Budget-Ms: 30000` 헤더를 넣는다
  (헤더 없는 요청의 기본 예산은 1500ms — OAuth 호출이 `before_headers_timeout`으로 죽음).
  브라우저 driver 경유 시 chat.js가 헤더를 자동으로 넣는다.

## 실패 분류 → 다음 행동

| 신호 | 의미 | 행동 |
|---|---|---|
| 401/403 | 토큰/권한 문제 | 고치지 말고 보고(키·플랜 영역) |
| 429 | 쿼터 | 동일 — 재시도 금지 |
| `before_headers_timeout`/`chatgpt_oauth_deadline_exhausted` | 요청 예산 1500ms 기본값에 걸림 | 발신 도구에 `X-Budget-Ms: 30000` 추가(executor측) |
| `chatgpt_oauth_stream_required` | upstream이 200인데 SSE가 아님 | 제품/엔드포인트 계약 문제 — 보고만 |
| `provider_not_configured_strict` | 라우팅 설정 누락 | 보고만(키 열람·추가 금지) |
| `MODEL_NOT_SELECTABLE`/`POLICY_RESOLVE_FAILED` | 카탈로그·정책 불일치 | resolve 출력과 카탈로그를 같이 보고 |

## 재사용 도구(새로 만들지 말 것)

`test_model_policy.py`(resolve/plan/check/record/budget), `browser_model_select.js`,
`chat_practice_browser.js`, `chat_rag_golden_browser.js`, `chat_ui_browser_fault_fixture.js`,
`trace_dock_browser_probe.js`, `smoke_agent_chatgpt_oauth.ps1`, `main_chat_target_probe.py`,
`fault_matrix_harness.py`, `phase2_full_app_browser_tests.js`.

관련 스킬: `demo1-test-model-policy`(정책 SSOT), `demo1-codex-oauth-route-assist`(OAuth 경로 분석),
`demo1-codex-auth-model-browser-matrix`(gesture 묶음의 원본 도구).
