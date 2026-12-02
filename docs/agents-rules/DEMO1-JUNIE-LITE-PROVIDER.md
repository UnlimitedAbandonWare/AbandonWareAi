# DEMO1-JUNIE-LITE-PROVIDER (T2, 2026-12-02)

JetBrains Junie Lite CLI를 `demo-1`의 기존 다중 에이전트 오케스트레이션(`devin_sub` / `provider_fallback.py` + `devin_orch_router.py` + `central_exec_coordinator.py` + `configs/agent-roles.yaml`)에 **독립적인 무료 전용 공급자 어댑터**로 연동하는 운영 규칙과 수동 개발 복구 절차입니다.

---

## 1. 무료 등급 정책 및 과금 방어 (T1 정책 정합)

1. **티어 기반 바인딩 (`junie-lite`)**:
   - 공식 문서(2026-12-01 기준)상 Junie Lite는 현재 OpenAI GPT-6 Luna로 동작하지만, JetBrains가 사전 공지 없이 기반 모델을 교체할 수 있으므로 특정 모델명이 아니라 **`--model junie-lite`** 티어 ID를 명시합니다(`junie list-models` 기본값이 유료 `gpt-6.1-terra`이므로 `--model junie-lite` 생략 금지).
2. **무료 계정 인증 전용 & 유료/BYOK 차단**:
   - Junie Lite는 **JetBrains 계정 로그인**(로컬 DPAPI/SecureStorage)에만 포함되며, Junie API 키(`--auth`/`-a`/`JUNIE_API_KEY`)·BYOK(`--provider`, `JUNIE_*_API_KEY`)·레거시 Enterprise 프로필에서는 제공되지 않습니다.
   - `scripts/junie_free_policy.py`와 `junie_dispatch.ps1`, `memsync/launcher_context.py`는 모든 API 키/모델/설정 오버라이드 환경 변수(17개+)를 제거하고, 실행 전 `.junie/config.json`·`models.json`의 BYOK/`provider`/비-Lite 모델 키를 사전 차단하며(`--trust-project` 제거, `--model-default-locations false --agent-default-location false` 적용), 실행 후 `llmUsage` 텔레메트리 누락·양수 비용(`cost > 0`)·비-`junie-lite` 모델을 fail-closed로 거부합니다.
3. **기한 및 용량 제한 정책**:
   - 공식 문서상 Junie Lite 무료 제공 기간은 **2026-12-31**까지(`junie_lite_policy_recheck_kst: '2026-12-31T23:59:59+09:00'`)이며, 용량 한도 도달 시 하위/유료 모델로 자동 폴백하지 않고 즉시 중단합니다.
   - `401`/`403`/`429`/`CAPACITY_EXHAUSTED`/`AUTH_REQUIRED`는 재시도 금지(`retrySafe=False`)로 분류합니다.

---

## 2. 설치 및 Windows 비대화형 실행 규약

- **설치**: `powershell -NoProfile -ExecutionPolicy Bypass -Command "iex (irm 'https://junie.jetbrains.com/install.ps1')"`
- **실행 바이너리**: `%USERPROFILE%\.local\share\junie\versions\<current>\junie\junie.exe` (래퍼 `junie.bat` 경유)
- **Windows stdin 규약**: `junie.exe`에 `DEVNULL`/`NUL`을 표준 입력으로 넘기면 Java `FileInputStream.available0` 예외가 발생하므로, 반드시 빈 파이프 EOF(`input=""`) 또는 `--input-format text` 파이프를 사용합니다.
- **종료 코드 규약**: Junie CLI `--output-format json`은 인증/스텝 오류 시에도 종료 코드 `0`과 `{"errors":[...]}`를 출력할 수 있으므로, `scripts/junie_free_policy.py` 및 `memsync/launcher_context.py`가 JSON 본문의 `errors`와 `llmUsage`를 함께 검사합니다.

---

## 3. 오케스트레이터 연동 및 역할 배정

- **단일 실행 제어**: `scripts/junie_provider_adapter.py`는 `scripts/central_exec_coordinator.py`의 `claim-edit`/`release-edit` 락과 pre/post SHA-256 검증을 그대로 사용합니다(중복 큐 생성 금지).
- **자동 라우팅 (`scripts/devin_orch_router.py`)**:
  - `SOL 6.2 (gpt-6.2-sol ultra)`: 구조적 판단, 고난도 원인 분석, 최종 교차 검증
  - `Devin (swe-2-1-max)`: 복잡한 다중 파일 소스 수정 및 독립 개발 작업(기존 체계 유지)
  - `Junie Lite (junie-lite)`: `configs/agent-roles.yaml`의 `junie_lite_enabled: true`이고 정상 상태일 때만 단순·중간 수정, 단위 테스트, 버그/UI 수정, 읽기 감사 및 Devin 대기/한도 초과 보조에 선택 배정

---

## 4. 즉시 비활성화 및 기존 체계 복귀 (1-Step Rollback)

Junie 연동을 즉시 끄고 기존 Devin + SOL 6.2 체계로 복귀하려면 단일 명령을 실행합니다:

```powershell
python -B scripts/junie_provider_adapter.py toggle --disable
```

이 명령은 `configs/agent-roles.yaml`의 `junie_lite_enabled`를 `false`로 전환하며, 캐시 지연이나 우회 플래그(`--force-enabled` 제거됨) 없이 직접 어댑터(`junie_provider_adapter.py`), 벤치마크 하네스(`junie_benchmark_harness.py`), 직접 디스패처(`junie_dispatch.ps1`), 관리형 폴백(`provider_fallback.py`) 모두를 즉시 차단합니다. (`devin_sub.config.json`의 `fallbackJunieEnabled`/`fallbackJunieLimit`을 함께 0/false로 내리면 관리형 큐 표시도 완전히 정리됩니다.)

---

## 5. AI 에이전트 없는 수동 개발·운영 런북

모든 AI 에이전트(Devin/SOL/Junie)가 중단되어도 아래 기존 도구로 전체 개발·운영을 독립 수행할 수 있습니다(`python -B scripts/manual_ops_verify.py --json`으로 정기 점검).

| 작업 | 수동 실행 명령 |
|---|---|
| 서버 시작 / 중지 / 재기동 | `Start-RAG.bat` / `Close-RAG.bat` / `ForceRestart-RAG.bat` |
| 서버 상태·디버그·로그 분석 | `Status-RAG.bat` / `Debug-RAG.bat` / `Read-RAG-Debug.bat` |
| 집중 빌드 및 단위 테스트 | `.\gradlew.bat test --tests <ClassName> "-Pawx.splitBuildOutputs=true" "-Pawx.buildHostId=manual"` |
| 빠른 배포·`/chat` 스모크 검증 | `Verify-RAG.bat` / `Verify-Chat-Fast.bat` |
| Git 시크릿 점검 및 수동 정리 | `Git-Guard-Fast.bat` / `Git-Ship-Easy.bat` / `Safe-Cleanup.bat` |
