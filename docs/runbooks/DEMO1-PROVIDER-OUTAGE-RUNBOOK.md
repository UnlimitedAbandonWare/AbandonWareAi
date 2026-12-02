# DEMO1-PROVIDER-OUTAGE-RUNBOOK — 챗 프로바이더 장애/단종 대응

대상: `http://127.0.0.1:18180/chat` (공개 `https://abandonwareai.kro.kr/chat` 동일 백엔드).
범위: `/api/chat/sync` 게이트웨이 폴백(`FallbackAwareChatModel` + `chat_fallback`
정책)과 프로바이더 모델 단종. Display 실시간 경로는 별도 정책(NO_LOCAL_ON_DISPLAY).

## 0. 60초 진단

```powershell
powershell -NoProfile -File scripts\provider_health.ps1 -Probe
python -B scripts/model_deprecation_check.py scan
```

- `provider_health`: env/dotenv 키 **존재 여부**(값 출력 없음) + 엔드포인트
  TCP/HTTPS 도달성. `reachable=False`이면 네트워크/방화벽 먼저 본다.
- `model_deprecation_check`: `configs/deprecations.yaml`의 `retired`/`shutdown`
  id가 `main/`+`configs/`에 라이브로 남아 있으면 exit 1 + `HIT` 행.

## 1. 장애 클래스 → 동작 (P1 정책)

`FallbackAwareChatModel`은 예외를 `LlmFailureClass`로 분류 후 아래 표대로 동작.
전이는 `chat_fallback.order`(openai → gemini → groq → ollama_3090) 앞방향만 허용.

| 증상(분류) | httpStatus | 동작 | 로그 마커 |
|---|---|---|---|
| AUTH_MISSING (키 없음/401/403) | 401/403 | 같은 route 재시도 0회 → 다음 provider | `[AWX][fallback]` |
| RATE_LIMIT_COOLDOWN | 429 | 같은 route 1회 재시도(Retry-After, 상한 5s) → 실패 시 전이 | `[AWX][fallback]` |
| MODEL_MISSING (404) | 404 | ERROR 1회 + 즉시 전이. 재시도 없음 | `[AWX][fallback][MODEL_GONE]` |
| PROVIDER_ERROR/TIMEOUT_SOFT | 5xx/timeout | 같은 route 재시도 없이 전이 | `[AWX][fallback]` |
| GPU_DEVICE_LOST/VRAM_OOM/HEALTH_DOWN | n/a | local → 클라우드 전이 | `[AWX][fallback]` |
| EMBEDDING_DIM_MISMATCH/CONTEXT_TOO_SMALL/BAD_REQUEST | 4xx | 해당 route **차단**(fallback 금지, 호환 route만 선택) | `fallback_blocked_dim_mismatch` |
| CANCELLED_NEUTRAL/STREAM_ERROR/non-replayable | n/a | 재시도·전이 모두 금지(부작용 불확실) | 없음(즉시 전파) |

전이 로그 예: `[AWX][fallback] from=<route> to=<route> errorClass=<CLS>
httpStatus=<n> reason=<…>` — 시크릿·본문 미포함(키 이름/호스트/상태만).

## 2. 킬스위치 / 설정

- `AWX_CHAT_FALLBACK_ENABLED=0|false|off|no` → 폴백 전체 비활성(또는
  `awx.chat-fallback.enabled` 프로퍼티). 미설정 = 활성.
- `configs/api-routing.yaml` `chat_fallback.order`(classpath 사본
  `main/resources/configs/api-routing.yaml`이 실제 로드본 — **두 파일 동기 유지**).
- route 정의: `main/resources/application-llm.yaml` `llmrouter.models.*`
  + `application-meta-display.yml`(동일 키 후자 우선).

## 3. 자주 보는 장애 → 조치

1. **전이 없이 바로 실패**: 로그에 `fallbackAllowed=false` 계열. `UNKNOWN`
   분류면 원본 에러를 `TRACE_SNAPSHOT`/`API_FAILURE`에서 확인 후 분류 추가 검토.
2. **모든 클라우드 실패 후 local-lite 응답**: `X-Model-Used: ...:fallback:local-lite`.
   ChatWorkflow 상층 폴백(게이트웨이와 별개). 클라우드 회복 확인은 0번 도구.
3. **모델 404 의심**: `MODEL_GONE` 로그 검색 → `deprecations.yaml`에 id 추가 →
   `scan`으로 잔존 참조 확인 → route `name:`을 `replacement`로 교체.
4. **전체 프로바이더 unreachable**: `provider_health -Probe` 전부 False면
   로컬 네트워크/프록시. `ollama_3090`만 True면 클라우드만 다운 →
   local-first 임시 운용(`prefer_local_ollama_first` 정책 참고).

## 4. 두 번째 인스턴스 검증

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\start_second_instance.ps1 `
  -Action start -IsolatedMemory   # port 18190~18197 자동, in-memory H2
```

- 실(404) 증명은 `llmrouter.auto` 요청으로는 불가 — `PolicyBasedModelRouter`가
  미등록 provider를 base model로 재작성하고, route eligibility
  (`response-model-verification-required`)이 dead 모델 id를 **사전 차단**한다.
  정상 보호 동작이므로 404 검증은 단위 테스트(`FallbackAwareChatModelP1Test`)와
  사전 차단 로그로 커버한다.
- 채팅 전송 전 `python -B scripts/test_model_policy.py resolve` 로 정책 모델 선정,
  `strictModelSelection=false`로 `llmrouter.auto` 허용.

## 5. 근거(2026-10-13 실행)

- 두 번째 인스턴스 18190 부팅 OK + `/api/chat/sync` HTTP 200 ×3.
- `[llm-failover] route=gemini-pro fallbackCount=0 outcome=success`,
  `route=api3 outcome=success` — 컴파일된 폴백 경로 라이브 실행.
- `gemini-2.0-flash-lite`(폐기) route name 지정 시 gemini-pro가 eligibility
  사전 차단 → api3(groq)으로 전이 = provider 경계 전이 라이브 확인.
- 단위 테스트: `ChatFallbackPolicyTest` 7 + `FallbackAwareChatModelP1Test` 6 +
  기존 `FallbackAwareChatModelTest` 13 + `FallbackAwareReplaySafetyTest` 33 +
  `BoundedProviderChainTest` 8 = 67 PASS.
