# AbandonWareAi 홈페이지 핵심 기능 고도화 및 OpenAI·Jev·Self-Ask·장애 신호 통합 보고서

실유료 외부 호출 0, 비밀 열람 0, 종료 시 소유 lease 0, git commit/push 0
RESULT: PARTIAL - 로컬 단위·통합·모의 검증 87건(JUnit 40·Python 40·Node 7) 전수 PASS 및 로컬 18180 /chat HTTP 200 확인 완료(실유료 Jev 전송·Telegram HOLD 해제 후 실발송·라이브 18180 재기동 반영은 정책상 NOT_RUN)
EVIDENCE: .\gradlew.bat :test "-Pawx.splitBuildOutputs=true" "-Pawx.buildHostId=homepage-synergy-20261207" ... -> code=0, postimageManifestSha256=222707eeeefe7ec08adda85b8695801c576da7b5563006451fbce9e5ab961267(JevBudgetLedger.java 외 21건)

## 1. 기준 브랜치·커밋·환경 스냅샷
- 기준 브랜치: `codex/owned-runtime-browser-restart`
- 웹 조사 시점 기준 SHA: `5ea6032a717ea81eeaefd5269619f1589c741fed`
- 작업 착수 시점 HEAD SHA: `8d8b2c8f91f3e9b47c6be57139b2250cf0717b96`
- 작업 종료 시점 HEAD SHA(타 레인 병행 커밋 반영, 비충돌): `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76`
- 작업 저널 ID: `homepage-synergy-jev-selfask-8c86e6a7` (`closed / verified`)
- 소스 리스 상태: Wave 1(`5895b9cd4e4d4725a23d18a0c06bbe11`)·Wave 2(`fc2e904aa01f4643894eec2fe2c129e4`) 모두 정상 해제 완료 (`source-edit-locks=0`)

## 2. UAW·문서·실제 소스 불일치 및 7대 단절 지점 복구
1. **단순 인사·자체 완결 변환의 Jev 선호출 단절 (`OrchestrationGate` / `JevRetrievalGateHandler`)**: 기존에는 `JevRetrievalGateHandler.prefetch`가 본문 성격 게이트보다 먼저 실행되어 인사·번역에도 Jev 후보가 열릴 수 있었음 → `OrchestrationGate.isCasualOrSelfContainedQuery`로 검색·Jev 동시 차단(`A01`, 명시 `searchMode=ON` 및 최신·공식 질의는 보존 `A02`).
2. **Jev 확률 판단과 Self-Ask 0~3축 선택 미연결 (`JevChoiceAdvisor` / `JevRetrievalGateHandler` / `SelfAskPlanner`)**: `JevDecisionScope`가 요청당 첫 `EvaluationHandle`만 유지하므로 `WEB_NEED + COMPLEXITY + SELF_ASK_AXES`를 단일 배치 요청으로 통합하고, 라이브 `SelfAskPlanner.generateThreeLanes` 및 `planSelectiveAxes`가 `selfask.jev.selectedAxes`를 직접 소비하여 `BQ(긍정)·ER(부정)·RC(반례)` 0~3축을 선택 실행하도록 복구(`A03~A06`).
3. **고위험·모순 질의에서 부정·반례 축 누락 위험**: `contradiction/multiHop/ambiguous` 신호 시 `NONE/POSITIVE_ONLY/POSITIVE_NEGATIVE/COUNTER_FOCUS` 등 모든 비-3축 선택을 `FULL_TRIAD`로 강제 승격해 `ER`·`RC` 보존(`A04`).
4. **Spring 재기동·다중 JVM·미관측 비용에 취약한 Jev 예산 (`JevBudgetLedger`)**: 기존 `JevEvaluationRuntime.dailyCalls`는 프로세스 메모리 카운터뿐이었음 → `FileChannel.lock()` 기반 영속 USD 원장(`$22` 총상한 = `$18` 사용자 / `$2` 검증 / `$2` 운영 예비, `$0.042/1M` 입력 토큰 사전 예약, 미관측 비용 `UNKNOWN_HELD` 보류, `IOException` 시 `billing-blocked` fail-closed, 완료 전 `duplicate_inflight` 차단 및 15초 재연결 캐시) 구현(`A07`).
5. **제품 Jev와 개발자 도구(`Codex/Antigravity/Devin/SOL/MCP/selfask_triad`) 경계 부재**: Java `JevBudgetLedger.checkCallerIsolation` + 소유자별 분당 12회 버스트 차단, Python `jev_ledger.py` 원자적 `reserve_and_gate()` 및 개발자 도구 환경 표식 차단(`developer-tool-forbidden`), `jev_wire.py` 차단 추가(`A08`).
6. **OpenAI 과금 레인 미분리 (`OpenAiBenefitPolicy` / `OpenAiModelSelectionPolicy`)**: ChatGPT OAuth(`gpt-6.2-sol` 무료 데이터 공유 대상 영구 제외), 월간 Pro `$200` API 크레딧, 일일 무료 데이터 공유 토큰(`Build 250k/2.5M`, `Launch/Grow 1M/10M`, `00:00 UTC` 초기화, 양수 잔액 및 `PUBLIC_OR_SYNTHETIC` 범위 필수), 일반 유료 API, 외부 Gateway(Vercel/Jev) 과금 레인을 분리하고 `SelfAskPlanner` 텔레메트리 및 모델 선택 정책에 연결(`A09, A10`).
7. **누락된 `FailurePatternJsonlWriter.appendApiFailDotFeed` 및 메시지 해시 기반 중복 알림 (`FailureCategory` / `FailureAlertRelay` / `dot_api_fail_reporter.py`)**: 13종 표준 장애 분류기, 가변 진단 문구를 제외한 고정 `incidentId` 중복 제거, Telegram `429 / HOLD_FATAL` 감지 시 재시도 0회 즉시 보류, 로컬 DOT 적재(`STAGED_LOCAL_OUTBOX / UNCONFIRMED`)와 실제 수신 확인(`CONFIRMED`) 분리 및 Java-Python 교차 `seen` 동기화 구현(`A11~A14`).
- 문서 공백 확인: `docs/wiki/chat-request-flow.md`는 현재 저장소에 미존재하며 `UAW.txt` `[uaw:current-source-map]`이 실질 역할을 수행 중임.

## 3. SOL 6.2 5개 및 Devin 20개 실행 ID·판정 요약
### SOL 6.2 (`gpt-6.2-sol`)
- `SOL-01` (아키텍처·UAW 대조): `20261207-122444-exec-8p9xxmdf` (`DONE`, 6대 단절 지점 및 Trap 도출)
- `SOL-02` (긍정 탐색 `definer`): `20261207-122444-exec-_wvw46ub` (`SUPPORT`, `T1`)
- `SOL-03` (부정 탐색 `aliaser`): `20261207-122444-exec-j8wa5mry` (`SUPPORT`, `T2`, 플래너 연결·메시지 해시 중복 경고)
- `SOL-04` (반례 탐색 `challenger`): `20261207-122445-exec-43rkfwdq` (`OPPOSE`, `T1`, 동시 잔액 조회 경합 반례 입증 → 잠금 선예약으로 해결)
- `SOL-05` (독립 중립 판정 `sol-verifier`): `20261207-130123-exec-v7v0q3wp` → `20261207-130717-exec-resume-wsd0wan1` (`DONE`, Wave 1에서 지목한 `IOException` fail-open·라이브 플래너 연결·교차 중복 적재 5건을 Wave 2에서 전수 수정 후 JUnit/Python 재통과; Wave 2 재개 호출 `task-489`는 타 캠페인 SOL 슬롯 경합으로 `150s` 타임아웃 기록 후 재시도 중단)

### Devin (`swe-2-1-max`, `costTier=Free`, 유료 과금 `0`)
- 기존 당일 검증 인수(중복 출격 방지, 8개 `DONE/PASS`):
  - `D02`: `20261207-113102-d13-search-insufficiency-and-fin-021c01`
  - `D03`: `20261207-121253-public-web-research-c36d01`
  - `D06`: `20261207-083051-devin-15-inspect-scripts-selfask-0daa0a`
  - `D08`: `20261207-083821-devin-16-inspect-main-java-com-e-7a5ccc`
  - `D13`: `20261207-113056-d12-selective-rag-graphrag-and-s-82b5ad`
  - `D16`: `20261207-081321-devin-05-audit-scripts-awx-mcp-h-f764f6`
  - `D17`: `20261207-081317-devin-04-audit-bht-bot-automatio-09f9e1`
  - `D19`: `20261207-113138-d17-homepage-pc-and-mobile-ux-an-8438e4`
- 신규 무료 출격(12개 중 10개 `DONE/PASS`, 2개 슬롯 오버플로우 `NEEDS_CONFIRM` → 로컬 직접 검증 완결):
  - `D01`: `20261207-122307-d01-github-uaw-source-diff-6631c2` (`spot-cornflower`, `DONE/PASS`)
  - `D04`: `20261207-122312-d04-model-catalog-router-audit-36b390` (`invited-hide`, `DONE/PASS`)
  - `D05`: `20261207-122320-d05-openai-billing-boundary-d2ed76` (`bubbly-bathroom`, `DONE/PASS`)
  - `D07`: `20261207-122324-d07-simple-greeting-skip-guard-3ed507` (`titanium-potassium`, `DONE/PASS`)
  - `D09`: `20261207-122329-d09-jev-model-contract-versions-9fea43` (`worried-anteater`, `DONE/PASS`)
  - `D10`: `20261207-122335-d10-jev-probability-selfask-axes-8ca281` (`jeweled-libra`, `DONE/PASS`)
  - `D11`: `20261207-122340-d11-jev-22usd-durable-budget-c7fda3` (`marred-hunter`, `DONE/PASS`)
  - `D12`: `20261207-122345-d12-product-devtool-jev-isolatio-060390` (`NEEDS_CONFIRM`, Carbon+JUnit/Python 직접 검증)
  - `D14`: `20261207-122350-d14-cache-dedupe-reconnect-audit-d3d5ad` (`dramatic-experience`, `DONE/PASS`)
  - `D15`: `20261207-122357-d15-failurepattern-13type-taxono-51a4b5` (`NEEDS_CONFIRM`, Hydrogen `01a2d3b4`+JUnit 직접 검증)
  - `D18`: `20261207-122404-d18-dot-telegram-alert-dedupe-4dda58` (`foil-laser`, `DONE/PASS`)
  - `D20`: `20261207-122409-d20-regression-abc-matrix-3f1fc9` (`onyx-cesium`, `DONE/PASS`)

## 4. 옵션 A / B / C 동일 입력(6개 표준 질의군) 비교 실측 (단위 하네스 기준)
| 지표 | 옵션 A (무조건 3축 LLM Self-Ask) | 옵션 B (Java 안전 가드 + 규칙형 LLM Self-Ask) | 옵션 C (Java 가드 + Jev 확률 배치 + 충돌 보정 LLM Self-Ask) |
|---|---|---|---|
| 인사·번역 불필요 검색 차단 (2건 중) | 0 / 2 (0%) | 2 / 2 (100%) | 2 / 2 (100%) |
| 필수 외부검색 오차단(False Skip) | 0 / 4 (0%) | 0 / 4 (0%) | 0 / 4 (0%) |
| 모순·예외 반례(RC) 발견 보전 (2건 중) | 2 / 2 (100%) | 2 / 2 (100%) | 2 / 2 (100%, Jev 장애 시 결정론 폴백 포함) |
| Self-Ask LLM 재작성 호출 수 | 18회 | 9회 | 9회 |
| 하위 검색 팬아웃 호출 수 | 18회 | 9회 | 9회 |
| Jev 배치 평가 호출 수 | 0회 | 0회 | 4회 (단순 대화 2건은 0회 차단) |
| Jev 타임아웃/실패 복구율 | 해당 없음 | 100% | 100% (`FALLBACK_DETERMINISTIC`) |

## 5. 관측 로그 기반 API·MCP·플러그인 중요도 순위
- **P0 (핵심 답변·검색 가용성 직결)**:
  1. ChatGPT OAuth / OpenAI 응답 경로 (`gpt-6.2-sol`, `gpt-5.6-luna` 등 — 주 답변 생성)
  2. Naver Web Search API (관측 호출 293건 중 HTTP 200 291건, 주력 한국어 웹 근거)
  3. Brave Web Search API (관측 트레이스 20건 중 `query_alias_denied` 15건 — 별칭 정책 점검 대상)
- **P1 (확률 게이트·개발 오케스트레이션·알림)**:
  4. TypeSafe Jev (`ai-gateway.vercel.sh`, 원장 32건 HTTP 200, 누적 정산 `$0.000064344`, 미확정 캠페인 보류 29건)
  5. `awx-stdio` MCP / `devin_sub` / `agy_fleet` (관측 MCP 호출 249건; 단 `agy_fleet`는 호스트 설정과 플러그인 중복 등록으로 `agy_fleet_evidence_batch` 스키마 비대칭 존재)
  6. `grok-telegram-bridge` (`2026-12-03T20:34:20Z` `rate_limit_429`로 `HOLD_FATAL` 래치 유지 중, 이후 재시도 0회 정상 억제)
- **P2 (미설정·비활성 보조 경로)**:
  7. Exa Search API (`EXA_API_KEY` 미등록으로 실호출 0건, fail-soft 정상)
  8. `awx_mcp_http` (포트 `8765`, 클라이언트 등록 0건)

## 6. 수락 기준 A01–A16 최종 판정표
- `A01`~`A06`, `A09`~`A12`, `A15`: **PASS (단위·회귀·로컬 검증 완료)**
- `A07`, `A08`: **PASS (단위·동시성·재시작·I/O fail-closed 검증 완료) / 실유료 Jev 전송 NOT_RUN (무과금 보호 정책)**
- `A13`: **PASS (모의 429·파일 HOLD_FATAL 재시도 0회 검증 완료) / 실 Telegram 외부 발송 NOT_RUN (`grok-telegram-bridge` HOLD_FATAL 유지 존중)**
- `A14`: **PASS (로컬 `STAGED_LOCAL_OUTBOX/UNCONFIRMED` vs 명시 ACK `CONFIRMED` 분리 검증 완료) / 외부 ChatGPT DOT 실수신 ACK는 런타임 브리지 연동 대기(`NOT_RUN`)**
- `A16`: **PASS (합성 하네스 A/B/C 비교 및 `AnswerExecutionTrace` <= 8,192B·UI 렌더링 검증 완료; 타 에이전트 공유 워크트리 수정분 혼입 방지를 위해 `18180` 재기동 배포는 보류하고 기존 기동 서버 `HTTP 200` 확인)**
