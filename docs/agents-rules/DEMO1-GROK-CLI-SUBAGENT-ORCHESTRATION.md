# DEMO1-GROK-CLI-SUBAGENT-ORCHESTRATION (T2, 2026-12-02)

Grok CLI 1.0.92를 `demo-1`의 차세대 다중 에이전트 오케스트레이션(`Devin` + `SOL 6.2` + `Grok CLI` + `Junie Lite`)에 공통 인터페이스 기반의 **조건부 하위 에이전트**로 통합하는 운영 규칙과 즉시 롤백 절차입니다.

---

## 1. 아키텍처 및 공통 인터페이스

- **공통 CLI 인터페이스 (`scripts/cli_subagent_interface.py`)**:
  - `SubagentTaskSpec`, `SubagentRunReceipt`, `ProviderHealthSnapshot`, `ErrorClass`, `SubagentProviderAdapter`, `ProviderRegistry`.
  - 특정 벤더 CLI에 종속되지 않으며, 향후 새 CLI 에이전트가 추가되어도 `SubagentProviderAdapter` 구현체 등록만으로 라우팅·검증 체계에 연결됩니다.
- **Grok CLI 실행 어댑터 및 정책 (`scripts/grok_cli_policy.py`, `scripts/grok_provider_adapter.py`, `scripts/grok_subagent_receipt.py`)**:
  - 허용 모델: `grok-4.7` (기본), `grok-4.7-build-fast`, `grok-4.6`, `grok-4.5`.
  - **Groq API 완전 차단**: `GROQ_API_KEY`, `api.groq.com`, `groq` 모델명은 정책·어댑터·런처(`grok_dispatch.ps1`, `memsync/launcher_context.py`) 전 계층에서 차단됩니다.
  - **무단 유료 API 과금 방지**: `grok_subagent_allow_xai_api_key: false` 기본값에서 `XAI_API_KEY`, `GROK_CODE_XAI_API_KEY`를 자식 환경에서 제거하고 기존 `grok.com` OAuth 로그인(`cached_token`)만 사용합니다.
  - **Windows 비대화형 격리**: `--no-auto-update --no-memory --no-subagents`와 `GROK_CODEX_SESSIONS_ENABLED=false` 등 격리 환경변수를 적용하며, 읽기 전용 작업은 `--permission-mode plan --disable-web-search --tools Read,Grep,Glob --deny Write` + 실행 전후 작업트리 diff 검증(`readOnlyVerified`)으로 강제합니다. 제한된 수정 작업(`edit`)은 `central_exec_coordinator.py`의 `claim-edit`/`release-edit` 락 및 preimage/postimage SHA-256 해시 검증을 필수로 수행합니다.

---

## 2. 조건부 라우팅 및 12월 9일 이후 탄력적 전환

- **조건부 선택 (`scripts/subagent_router.py`, `scripts/devin_orch_router.py`)**:
  1. **복잡한 설계·원인 분석·교차 검증**: `SOL 6.2` (`gpt-6.2-sol`) 우선 배정.
  2. **Devin 정상 가용**: `swe-2-1-max` 적극 활용.
  3. **Devin 호출 제한(429)·슬롯 부족·무료 혜택 종료 확인**: `Grok CLI` (`grok-4.7`) 또는 `SOL 6.2` / `Junie Lite`로 조건부 인계.
  4. **Grok CLI 인증·사용량·실행 문제**: 가용한 다음 에이전트(`SOL` / `Devin` / `Junie`)로 인계(`401/403/429` 재시도 금지).
- **12월 9일 이후 탄력 판단 (`swe21_policy.py`, `scripts/devin_free_model_policy.py`)**:
  - 날짜(`2026-12-09T17:00:00+09:00`)만 보고 Devin을 무조건 비활성화하지 않고 라이브 카탈로그(`devin models list --format json`)에서 `cost_tier == "Free"`가 실제로 확인되면 정상 사용(`FREE_LIVE_REVERIFIED_POST_WINDOW`)하며, 비무료이거나 조회 실패 시에만 유료 폴백을 차단(`paidFallbackBlocked: true`)하고 Grok CLI / SOL로 전환합니다.

---

## 3. 오류 분류, 이중 지휘권 충돌 방지 및 압축 인계

- **오류 구분 (`scripts/subagent_fallback_state.py`)**:
  - `AUTH_ERROR`(401/403), `RATE_LIMIT`(429/사용량 한도), `LOCAL_WAIT_TIMEOUT`(로컬 대기 만료), `REMOTE_STATE_UNKNOWN`(원격 상태 불명)을 엄격히 분리합니다.
  - 이전 실행의 종료가 확인되지 않은 상태(`RUNNING` / `PENDING` / `REMOTE_STATE_UNKNOWN`)에서는 동일 작업의 중복 출격을 차단하고 `reconcile_first`를 강제합니다.
- **이중 지휘권/파일 소유권 보호 (`scripts/commander_ownership_guard.py`, `scripts/agy_subagent_bridge.py`, `scripts/codex_grok_subagent.py`)**:
  - Antigravity(`commander=antigravity`)와 Codex Desktop(`commander=codex`) 양쪽 모두 `commander_ownership_guard.py` + `central_exec_coordinator.py`를 통해 동일 `workIdentity` 중복 실행과 파일 경로 중첩 수정을 차단합니다.
  - Antigravity 계정 보호(2026-12-01) 원칙에 따라 외부 도구는 Antigravity를 하위 실행기로 호출하지 않습니다.

---

## 4. 1-Step 비활성화 (롤백)

Grok CLI 하위 에이전트 연동을 즉시 끄고 기존 체계로 복귀하려면 다음 명령을 실행합니다:

```powershell
python -B scripts/grok_provider_adapter.py toggle --disable
```

외부 `grokbot-tools` 수정본(`grok_dispatch.ps1`, `provider_fallback.py`, `devin_sub.config.json`, `swe21_policy.py`, `devin_dispatch.ps1`, `memsync/launcher_context.py`)은 모두 `*.bak-grok-subagent-20261202` 백업으로 즉시 복원할 수 있습니다.
