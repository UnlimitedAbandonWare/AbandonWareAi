# DEMO1-POST-DEVIN-HANDOFF — Devin 종료(2026-10-16) 후 운용 인수인계

대상 실행자: Codex(복귀 시), Grok CLI, Grok Bot, Antigravity(agy). 목표는 Devin
없이 `/chat` API 복원력 작업을 계속할 수 있게 하는 것 — 새 도구는 이번에 추가된
`configs/deprecations.yaml` + `scripts/model_deprecation_check.py` +
`scripts/provider_health.ps1`, 런북은 `DEMO1-PROVIDER-OUTAGE-RUNBOOK.md`.

## 0. 머신 컨텍스트 (한 번에)

- Project Root: `C:\AbandonWare\demo-1\demo-1\src` (항상 여기서 실행; 다른 cwd면
  `Set-Location -LiteralPath`로 복귀 후 시작)
- Java 17.0.13 / Python 3.11.15 / `gradlew.bat` / LangChain4j **1.0.1 고정**
- 라이브: 메인 18180(chat)·18181(mgmt)·18182(netty); 두 번째 인스턴스 18190–18197
  (`scripts\start_second_instance.ps1 -Action start -IsolatedMemory`)
- 부팅 레시피(메인 프로세스 관측본):
  `.\gradlew.bat bootRun --no-daemon -x test --project-cache-dir <role-cache>
  --args="--server.port=18180 --management.server.port=18181 --netty.port=18182
  --awx.runtime.role=dev --spring.profiles.active=local,meta-display"`
  - 라이브 클래스 디렉터리는 `build/desktop-meta-display/` —
    `AWX_SPLIT_BUILD_OUTPUTS=1` + `AWX_BUILD_HOST_ID=desktop-meta-display` 로
    컴파일해야 라이브 반영됨(dev-reload 규약).
  - DB는 `.env`/`.env.shared`의 `LMS_DB_URL`; 없는 셸에서 직접 부팅하면 JPA
    dialect 오류 → `start_second_instance.ps1` 사용이 표준.

## 1. 이번 작업이 바꾼 것 (2026-10-13)

- **P0**: `gpt-4`, `gpt-3.5-turbo`, `anthropic/claude-3.5-sonnet`,
  `gemini-2.0-flash-lite` 라이브 기본값 전량 교체 → `gpt-5.6-sol` /
  `gpt-5.6-terra` / `gemini-3.1-flash-lite` (11 파일, 0 라이브 잔존).
  `agent-api-spend-guard.yaml` denylist의 `gpt-4`는 의도 유지.
- **P1**: `configs/api-routing.yaml`·classpath 사본에 `chat_fallback` 블록
  (order: openai → gemini → groq → ollama_3090) + `ChatFallbackPolicy`(신규,
  순수 정책) + `FallbackAwareChatModel`/`LlmRouterAspect` 확장. 킬스위치
  `AWX_CHAT_FALLBACK_ENABLED`. 폴백 체인은 기존 seam 재사용 — 병행 프레임워크 없음.
- **P2**: 이 문서 + `DEMO1-PROVIDER-OUTAGE-RUNBOOK.md` + `deprecations.yaml` +
  `model_deprecation_check.py`(+test) + `provider_health.ps1`.
- 증거·preimage·저널:
  `data/agent-handoff/codex-autonomy/devin-api-resilience-before-devin-end-68e5ed49/`
  (cycle-01 prepared=lease-drift 원인, cycle-02/03 sealed·verified, journal.json).

## 2. 일일 점검 순서 (에이전트 공통)

1. `python -B scripts/model_deprecation_check.py scan` — exit 0이어야 함.
   `WARN`은 deprecated-but-serving 참조(정상), `HIT`이 나오면 즉시 교체 대상.
2. `powershell -NoProfile -File scripts\provider_health.ps1 -Probe` —
   `reachable`/`keyPresent` 확인. 값 출력 없음.
3. 변경 작업 시: work-ledger 순서 그대로 — `work_journal.py` goal →
   `codex_work_checkpoint.py begin/seal/finish` → lease(
   `agent_scope_lease.py`). 시크릿 패턴 파일은 수동 preimage +
   `note --kind preserve`.
4. `/chat` 송신은 `test_model_policy.py resolve` 정책 모델만, 공개 URL은
   마지막 1회, `[devin-test]` 접두사 필수.

## 3. 역할 분담 기본값

- **Codex**: 소스 수정 + 컴파일/테스트 + 라이브 검증(브라우저/API). Devin 없이
  이 문서의 절차만으로 동일 작업 가능.
- **Grok CLI / Grok Bot**: 보고서 초안, 로그 수집, 런북 실행(0~2번 도구),
  지시서 relay(`scripts/relay` 런북 별도).
- **Antigravity(agy)**: 문서·런북·테스트 작성 보조, 대용량 로그 요약.
- 세션 시작 시 `.agents/skills/` 관련 스킬만 개별 로드; lease 충돌은
  `lease_conflict_autoflow` plan → live lease면 대기, 절대 강제 해제 금지.

## 4. 단종 재발 시 (모델 죽음 패턴)

1. `[MODEL_GONE]`/`404` 또는 deprecation 공지 확인 → `deprecations.yaml`에
   `status/eol/replacement` 한 줄 추가(공식 문서 URL 필요, 추정 금지).
2. `model_deprecation_check.py scan`으로 라이브 참조 위치 수집.
3. 기본값 교체 = 값만 스왑(YAML/Java 문자열), `.bak-resil-<date>` 백업 먼저.
4. 검증: `compileJava` → 관련 focused 테스트 → 두 번째 인스턴스 스모크 →
   `scan` 재실행 exit 0.
5. 교체 후보는 항상 **repo에 이미 존재하는 id**(manifest/`application-*.yml`에
   있는 것) — 새 벤더 모델명을 추측해서 넣지 않는다.

## 5. 알려진 한계 / 잔여 위험

- 라이브 404 재현 불가: route eligibility의 `response-model-verification-required`
  가 dead model id를 사전 차단한다(의도된 보호). `MODEL_GONE` 경로는 단위
  테스트로만 입증.
- Gemini 전송이 이 호스트에서 간헐 실패(2026-10-08부터 누적, `API_FAILURE`
  count 지속) — 네트워크/프록시 계열, 코드 문제 아님.
- `PolicyBasedModelRouter`는 미등록 provider 접두사를 조용히 base model로
  재작성한다 — provider 지정 테스트는 catalog id로 해야 한다.
- main(18180)의 실환경 `chat_fallback` 관측은 아직 없음 — 다음 릴리스에
  `AWX_CHAT_FALLBACK_ENABLED` 명시 설정 여부를 dot에 확인.
