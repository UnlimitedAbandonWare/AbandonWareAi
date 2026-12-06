# Codex Virtual User Conversation Testing & Fix Loop Playbook

> **기준 브랜치**: `codex/owned-runtime-browser-restart` · **로컬 HEAD**: `7930e4f34ae81e478d045b30532fc7bac572869e` · **운영 표면**: `https://abandonwareai.kro.kr/chat` / `http://127.0.0.1:18180/chat`

---

## 1. 한눈에 보는 순환 구조 (Codex Desktop · Codex CLI · Devin)

```text
env-check ─▶ run (10 페르소나 × Playwright 브라우저) ─▶ evaluate (10품질 + BUG-01..13)
   ▲                                                            │
   │                                                            ▼
regression-check ◀─ Codex 패치 + 배포 검증 ◀─ handoff (15필드 인계팩 + 리스 충돌 점검)
```

- **선행 도구 진입점**: `python -B scripts/virtual_chat_cli.py <subcommand>`
- **실제 브라우저 드라이버**: `scripts/virtual_chat_browser_driver.mjs` (기존 `scripts/browser_model_select.js` 및 `playwright`/`playwright-core` 재사용)
- **페르소나·시나리오 정본**: `configs/virtual-chat-personas.json` (10종) · `configs/virtual-chat-scenarios.json` (`SCN-01`~`SCN-10`, `BUG-01`~`BUG-13`)
- **스킬**: `virtual-chat-user`, `conversation-quality-review`, `rag-evidence-tracer`, `chat-session-recovery`, `codex-defect-handoff`, `conversation-regression` (+ 기존 `demo1-test-model-policy`, `demo1-vibe-browser-auth`, `demo1-browser-quality`, `demo1-chat-deploy-verify`)

---

## 2. Codex CLI / Desktop 즉시 실행 명령 (복붙 가능)

### 단계 1: 환경 점검 (0 LLM 호출, 읽기 전용)
```powershell
python -B scripts/virtual_chat_cli.py env-check --base http://127.0.0.1:18180
python -B scripts/virtual_chat_cli.py list-scenarios
```

### 단계 2: 1단계 격리 모의 환경 검증 (실제 Playwright + 실제 `chat.js`/`chat-trace-ui.js` 정적 에셋)
```powershell
python -B scripts/virtual_chat_cli.py run --mock --driver browser --auto-handoff
```
결함 주입 재현 확인(예: `BUG-05`, `BUG-09`, `BUG-13`):
```powershell
python -B scripts/virtual_chat_cli.py run --mock --mock-faults BUG-05,BUG-09 --driver browser --scenarios SCN-04-web-search-citation-reload,SCN-10-model-routing-session-isolation --auto-handoff
```

### 단계 3: 2~3단계 로컬 루프백 소규모 실제 모델 대화 테스트 (API-first 정책 준수)
```powershell
# 결정적 적응형 사용자(저비용) 또는 Codex CLI 적응형 사용자(--generator codex-cli)
python -B scripts/virtual_chat_cli.py run `
  --base http://127.0.0.1:18180 `
  --driver browser `
  --generator codex-cli `
  --profile-dir var/vibe-browser-profiles/virtual-chat-test `
  --scenarios SCN-01-casual-no-oversearch,SCN-04-web-search-citation-reload,SCN-09-cancel-and-resend `
  --auto-handoff
```
- 공개 URL(`https://abandonwareai.kro.kr/chat`) 점검 시에는 반드시 `--public`을 명시해야 하며, 자동으로 `[virtual-chat-test] ` 접두어와 런당 최대 3회 전송 상한이 적용됩니다.
- 모든 실행 결과는 `var/virtual-chat-runs/<runId>/`에 저장되며 `virtualRunId`, `codexSessionId`, `chatSessionId`를 분리 기록합니다.

### 단계 4: 중단 재개 · 실패 재현 · 15필드 Codex 인계
```powershell
# 중단된 테스트 이어하기 / 실패 시나리오만 재실행
python -B scripts/virtual_chat_cli.py resume --run-id <runId> --base http://127.0.0.1:18180
python -B scripts/virtual_chat_cli.py resume --run-id <runId> --only-failed --base http://127.0.0.1:18180

# 결함 인계팩 수동 생성 (+ Orchestra 신호 등록)
python -B scripts/virtual_chat_cli.py handoff --bundle var/virtual-chat-runs/<runId>/<scenarioId>.json --register-signal

# 동일 조건 재현 확인
python -B scripts/virtual_chat_cli.py repro --bundle var/virtual-chat-handoffs/handoff_<defectId>.json --base http://127.0.0.1:18180
```

### 단계 5: 기준선 보존 및 수정 후 회귀 검사
```powershell
# 기존 PASS 사례 저장
python -B scripts/virtual_chat_cli.py regression-save --summary var/virtual-chat-runs/<greenRunId>/summary.json --name baseline-latest

# Codex 패치 및 배포(python -B scripts/chat_patch_verify_cycle.py --target main) 후 회귀 확인
python -B scripts/virtual_chat_cli.py regression-check --summary var/virtual-chat-runs/<postFixRunId>/summary.json --baseline data/virtual-chat-baselines/baseline-latest.json
```

---

## 3. 안전 및 비용 가드레일
- **모델 정책 (`demo1-test-model-policy`)**: 2026-12-30까지 API-first(`chatgpt-oauth:*`), 조용한 로컬 모델 폴백(`SILENT_FALLBACK`/`LOCAL_BEFORE_CUTOFF`) 발견 시 즉시 `BUG-09` 실패 처리. `test_model_policy.py check`의 모델명 일치 외에 `observedProvider` 레인 일치도 함께 검증합니다.
- **401/403/429 무재시도**: 공급자 인증·한도 오류 시 `PROVIDER_LIMIT_NO_RETRY`로 즉시 체크포인트 정지.
- **작업자 보호**: Codex/Devin의 활성 리스(`agent_scope_lease.py who`) 및 미커밋 변경 보존; `handoff` 생성 시 `conflictRisk`에 겹침을 자동 표시.
- **비밀·개인정보 보호**: 토큰/키/쿠키/원문 PII 저장·출력 금지, 가상 페르소나 데이터만 사용.

---

## 4. SOL 6.2 × 5 설계 검증 요약 및 인계 기준 (`agy-3c22a59822cdbc1fbd4767d2`)

| 세션 | 스레드 / 감사 핵심 |
|---|---|
| `SOL-01` | 기존 도구 12종 재사용/확장 경계, `#chatForm`/`#modelBrowser`/`#executionModeSelect` 셀렉터, `POST /api/chat/stream` SSE 계약(`evidence`, `traceTurnId`, `answerPersistence`), `configs/browser-gesture-catalog.yaml`·`configs/chat-test-prompts-varied.json` 작업트리 부재 식별 |
| `SOL-02` | 합성 페르소나 10종 적응형 상태 기계(`SEED → SEND → WAIT → OBSERVE → CHOOSE → ACT`), 10차원 루브릭(비문자 일치·출처 범위 검증·`NOT_OBSERVED` 차단) |
| `SOL-03` | 웹 검색·GitHub 원문(`web.origin.fetchOutcome=FETCHED`)·하이브리드 RRF·`FactVerifierService` 공개 게이트·GraphRAG 홉·`AnswerExecutionTrace`(8,192B/12행) 및 인용(4,096B/16항목) 한도 경계 매핑 (공개 트레이스에 별도 BM25 레인이 없어 개별 기여 검증은 제어 픽스처 병행) |
| `SOL-04` | `A1–A4` 장기 문맥, `B1–B3` 정정 유지, `C1–C5` 모델 라우팅, `D1–D5` 취소/재전송 레이스, `E1–E3` 트레이스 포인터, `F1–F3` 세션 격리 중단점 및 기계 판독 분류표 |
| `SOL-05` | 15필드 `codex.defect-handoff.v1` 계약, `PRECHECK→RUNNING→RECONCILE→RECONNECT→HELD→RESTORING` 상태 전이, 5단계 승격 기준(`READY` / `IMPLEMENTED_ONLY` / `UNVERIFIED` / `HELD`) |

### 후속 Devin 20명 플릿 및 Codex 인수 실행
- **Devin 20역할 매니페스트**: `data/agent-handoff/devin-fleet/agy-3c22a59822cdbc1fbd4767d2.plan.json` / `.fleet-progress.json` (전원 `swe-2-1-max` 무료 프로모션, 제품 Java/프론트엔드 비수정 읽기/격리 검증 레인).
- **Codex 감독 재개**: `python -B scripts/devin_fleet_orchestrate.py advance --manifest data/agent-handoff/devin-fleet/agy-3c22a59822cdbc1fbd4767d2.fleet-progress.json` (실제 가용 슬롯·큐 백로그에 따라 순차 배분).
