# [P1] Greptile 2차 교차 코드리뷰 ($3,000 상당 3,000 크레딧) 연동 및 에이전트 소스 오염 방지 파이프라인 구축 지휘서

@objective-executor @demo1-devin-source-orchestrator @demo1-vibe-max-agency @demo1-core-request-router @meta-rayban-display @demo1-meta-display-simple-caption @demo1-meta-display-resume @frontend-display-debug @demo1-conversate-hint-context @demo1-evidence-debugging @demo1-repairing-from-live-evidence @rag-search-diagnosis @search-zero-result-recovery @safe-source-edit @compile-verify-smoke @start-rag-reload @positive-negative-neutral-judge @SKILL.md

---

## 1. 지휘 개요 및 작전 목표
- **작전명**: Greptile AI 코드 리뷰 6개월 무료(총 3,000 크레딧 / $3,000 상당) 연동을 통한 에이전트 소스 오염 방지 및 2차 교차 검수 파이프라인 전면 구축
- **적용 배경 및 실질 이문**:
  - 현재 demo-1 저장소는 Codex(SOL 6.2), Devin(swe-2-max), GrokBot 등 다수의 자율 에이전트가 패치와 PR을 활발히 생성하고 있음.
  - 로컬 1차 게이트는 SOL 6.2 룰체크(`RULECHECK-RULE-BLOCK.md`)로 수행하고 있으나, 에이전트 특유의 미묘한 환각, 중복 헬퍼/래퍼 양산, 아키텍처 규약 위반, 장기적 소스 오염을 원천 차단하기 위한 상용 AI 2차 교차 검수가 절실함.
  - Greptile의 스타트업 프로그램(20인 이하 / Pre-Series A 대상 월 500 크레딧 × 6개월 = 총 3,000 크레딧, $3,000 상당)을 활용하여 GitHub PR 단계에서 Base 코드 리뷰(월 500회, 일평균 ~16회)를 비용 $0으로 가동.
- **편성 구조**:
  - **총괄 검수 및 아키텍처 판정관**: Codex Sol 6.2 × 2기 (Sol-1: 아키텍처/소스품질 수호, Sol-2: 검증/CI/CD 게이트 총괄)
  - **병렬 구현 작업자**: Devin swe-2-max × 20기 (Lane 01 ~ Lane 20, 비겹침 파일 격리 구현)
- **핵심 참조 기준**:
  - `UAW.txt` 아키텍처 원칙: `[uaw:strategy-selection]` (관측->선택->실행->비교->반영), `[uaw:current-source-map]` 8. 작업 결과 인수.
  - 로컬 규약: `RULECHECK-RULE-BLOCK.md`, `DEMO1-CODEX-SUPERVISOR-ORCHESTRATOR.md`.

---

## 2. Sol 6.2 판정관 (2기) 역할 및 관제 레인

### [Sol-1] Architecture & Source Contamination Gate Lead
1. **의존성 핀 및 아키텍처 보존**:
   - `dev.langchain4j` 1.0.1 고정 핀 및 기존 Spring Boot 버전 절대 준수.
   - 불필요한 중복 래퍼/유틸 생성 금지, 최소 수정(Minimal Diff) 원칙 감독.
2. **Three-Way Preflight Gate 집행**:
   - POSITIVE_QUERY (정상 PR 시 Greptile 리뷰어 정상 트리거 및 코멘트 수신), NEGATIVE_QUERY (크레딧 고갈/API 키 누락 시 Fail-Soft 블로킹 해제 및 로컬 룰체크 단독 승계), NEUTRAL_QUERY (일반 텍스트/문서 수정 시 리뷰 스킵으로 크레딧 절약) 3가지 사전 검증 통과 여부 판정.
3. **소스 쓰기 최종 승인 및 Preimage 검증**:
   - Devin 20기가 생성하는 모든 신규 파일 및 수정본의 Preimage SHA-256 해시 검증 및 쓰기 권한 승인.

### [Sol-2] Verification & CI/CD Cross-Review Gate Lead
1. **크레딧 예산 가드레일 감독**:
   - 월 500 크레딧(일일 약 16~17회 Base 리뷰) 상한선 준수 확인. 무단 Deep 리뷰 트리거 및 불필요한 커밋 단위 남발 차단.
2. **2차 교차 검수(Dual Review) 결과 판정**:
   - 로컬 SOL 6.2 룰체크 1차 영수증과 GitHub 상의 Greptile PR 리뷰 판정(Pass / Changes Requested) 대조.
   - Greptile이 지적한 경고 사항을 자동 파싱하여 `BLOCKER` 또는 `FIX_REQUIRED`로 분류하고 에이전트 수정 명령 하달.
3. **UAW 및 운영 원장 갱신 승인**:
   - `UAW.txt` 내 `[uaw:greptile-dual-review]` 전략 추가 및 `checkpoint_doctor.py` 리비전 영수증 검증 후 최종 PASS 발행.

---

## 3. Devin 20기 병렬 작업 레인 및 소스 타점 (No-Overlap)

```
[Lane 01 ~ 05: GitHub CI/CD 및 PR 자동화 계층]
- Lane 01: .github/workflows/greptile-pr-review.yml (PR 오픈/동기화 시 Greptile 리뷰 트리거)
- Lane 02: .github/pull_request_template.md (에이전트 PR 템플릿: 영수증, 범위, Greptile 호출 지침)
- Lane 03: .github/workflows/greptile-status-check.yml (Greptile Checks API 대기 및 머지 블로커)
- Lane 04: .github/greptile-review-instructions.md (Greptile 전용 맞춤형 시스템 프롬프트/규약)
- Lane 05: .github/labeler.yml (에이전트별, 크레딧 제어별 PR 자동 라벨링 설정)

[Lane 06 ~ 10: 크레딧 예산 가드레일 및 로컬 툴링]
- Lane 06: scripts/greptile_budget_guard.py (월 500 / 일 16회 크레딧 예산 추적 및 가드레일)
- Lane 07: scripts/agent_git_vibe_commit.py 확장 (PR 생성 시 Greptile 플래그 및 예산 사전 확인 연동)
- Lane 08: scripts/checkpoint_doctor.py 확장 (Greptile 2차 리뷰 영수증 파싱 및 상태 등록)
- Lane 09: scripts/greptile_api_client.py (Greptile REST API v2 연동 클라이언트)
- Lane 10: tests/scripts/test_greptile_budget_guard.py (예산 가드레일 단위 테스트 및 모의 하네스)

[Lane 11 ~ 15: 백엔드 Webhook 수신 및 내부 진단 엔드포인트]
- Lane 11: main/resources/application-llm.yaml & application.properties (Greptile 프로퍼티 정의)
- Lane 12: main/java/com/example/lms/guard/GreptileProperties.java (설정 바인딩 클래스)
- Lane 13: main/java/com/example/lms/api/internal/GreptileWebhookController.java (웹훅 수신 컨트롤러)
- Lane 14: main/java/com/example/lms/service/review/GreptileReviewEventService.java (웹훅 이벤트 처리 서비스)
- Lane 15: main/java/com/example/lms/api/internal/GreptileProbeController.java (진단 및 상태 확인 컨트롤러)

[Lane 16 ~ 20: 룰체크 통합, UAW 문서화, 하네스 및 배포]
- Lane 16: docs/agents-rules/RULECHECK-RULE-BLOCK.md (Greptile 2차 원격 교차 검수 단계 신설)
- Lane 17: docs/agents-rules/DEMO1-GREPTILE-DUAL-REVIEW.md (Greptile 연동 및 크레딧 운영 정본 규약)
- Lane 18: UAW.txt ([uaw:greptile-dual-review] 전략 ID 추가 및 인수 지도 갱신)
- Lane 19: scripts/run-greptile-smoke.ps1 (로컬 하네스 및 웹훅 모의 스모크 테스트 러너)
- Lane 20: data/agent-handoff/ 및 memsync 원장 동기화 (GrokBot 공유 메모리 갱신)
```

---

## 4. 상세 구현 명세서 (타점별 구체 가이드)

### [Track A: GitHub CI/CD 및 PR 자동화]

#### Lane 01: Greptile PR Review Workflow
- **담당 파일**: `.github/workflows/greptile-pr-review.yml`
- **구현 내용**:
  - `pull_request: [opened, synchronize, reopened]` 이벤트 감지.
  - 봇 PR 여부 태깅 (`agent:devin`, `agent:codex`, `agent:grokbot`).
  - 변경 파일이 Markdown/문서 전용인 경우 `@greptileai review` 호출을 자동 생략하여 크레딧 절약.
  - Java/Kotlin/Python 소스 변경이 포함된 PR에 한해 Greptile 검수 요청 주석 작성.

#### Lane 02: PR Template with Verification Receipt
- **담당 파일**: `.github/pull_request_template.md`
- **구현 내용**:
  - 에이전트가 PR 생성 시 필수로 기재해야 하는 블록 정의:
    - 1차 검수: `RESULT: PASS`, 로컬 빌드 증거 (`sha256`, `exit_code: 0`).
    - 2차 검수 요청 플래그: `[x] Request Greptile Review (Base Review: 1 credit)`.
    - 변경 범위 및 Preimage 해시.

#### Lane 03: Greptile Status Check Merging Gate
- **담당 파일**: `.github/workflows/greptile-status-check.yml`
- **구현 내용**:
  - Greptile의 GitHub Check Run 완료 대기.
  - Greptile이 `Changes requested`를 남기거나 치명적 보안 결함을 보고한 경우 GitHub PR 자동 머지 차단(Block merge).

#### Lane 04: Greptile Custom Instructions
- **담당 파일**: `.github/greptile-review-instructions.md` (Greptile 대시보드 커스텀 프롬프트 연동용)
- **구현 내용**:
  - Greptile 리뷰어가 반드시 지켜야 할 우리 레포지토리의 철칙 명시:
    1. `dev.langchain4j` 1.0.1 고정 핀 변경 금지.
    2. 중복 유틸리티나 래퍼 클래스 생성 엄격 금지 (기존 `PromptBuilder`, `HybridRetriever` 재활용 필수).
    3. 비밀값, API 키 하드코딩 절대 금지 (환경변수 참조만 허용).
    4. 리액티브 파이프라인 내 블로킹 I/O 감지 시 경고.

#### Lane 05: PR Labeler
- **담당 파일**: `.github/labeler.yml`
- **구현 내용**:
  - PR 변경 파일 경로에 따라 라벨 자동 부여 (`backend:java`, `scripts`, `docs:agents`, `review:greptile-pending`).

---

### [Track B: 크레딧 예산 가드레일 및 로컬 툴링]

#### Lane 06: Greptile Budget Guard
- **담당 파일**: `scripts/greptile_budget_guard.py`
- **구현 내용**:
  - 월 500 크레딧 한도, 일일 16~17회 Base 리뷰 안전 한도 추적.
  - `data/agent-handoff/greptile_budget.json`에 당월 소모 크레딧 및 일별 사용량 기록.
  - 한도 초과 시 `--force` 플래그 없이는 Greptile 호출을 차단하고 `BUDGET_EXHAUSTED` 경고 반환.

#### Lane 07: agent_git_vibe_commit.py Extension
- **담당 파일**: `scripts/agent_git_vibe_commit.py`
- **구현 내용**:
  - 커밋 및 PR 생성 시 `scripts/greptile_budget_guard.py check` 자동 호출.
  - 잔여 크레딧이 있을 때에만 PR 본문에 Greptile 리뷰 멘션 포함.

#### Lane 08: checkpoint_doctor.py Receipt Integration
- **담당 파일**: `scripts/checkpoint_doctor.py`
- **구현 내용**:
  - 리비전 검증 영수증에 `greptile_review_status` 필드 추가 (`VERIFIED`, `SKIPPED_DOCS_ONLY`, `PENDING`, `EXHAUSTED`).

#### Lane 09: Greptile REST API v2 Client
- **담당 파일**: `scripts/greptile_api_client.py`
- **구현 내용**:
  - Python 기반 CLI/라이브러리: `https://api.greptile.com/v2` 연동.
  - `check-repo`: 레포지토리 인덱싱 상태 확인 (`GET /v2/repositories/{repositoryId}`).
  - `query`: 코드베이스 지식 그래프 질의 (`POST /v2/query`).
  - `Authorization: Bearer <GREPTILE_API_KEY>`, `X-GitHub-Token: <GITHUB_PAT>` 헤더 지원.

#### Lane 10: Budget Guard Test Suite
- **담당 파일**: `tests/scripts/test_greptile_budget_guard.py`
- **구현 내용**:
  - 크레딧 초과 상황, 리셋 시점(매월 1일), 비소스 PR 시 스킵 로직 검증 단위 테스트 작성 (pytest/unittest).

---

### [Track C: 백엔드 Webhook 수신 및 내부 진단 엔드포인트]

#### Lane 11: Configuration Properties Setup
- **담당 파일**: `main/resources/application-llm.yaml`, `main/resources/application.properties`
- **구현 내용**:
  ```yaml
  greptile:
    review:
      enabled: ${GREPTILE_REVIEW_ENABLED:true}
      webhook-secret: ${GREPTILE_WEBHOOK_SECRET:}
      monthly-credit-budget: ${GREPTILE_MONTHLY_CREDIT_BUDGET:500}
      base-review-cost: 1
      fail-soft-on-exhaustion: true
  ```

#### Lane 12: GreptileProperties Configuration Binding
- **담당 파일**: `main/java/com/example/lms/guard/GreptileProperties.java`
- **구현 내용**:
  - `@ConfigurationProperties(prefix = "greptile.review")` 바인딩 POJO 클래스 구현.

#### Lane 13: GreptileWebhookController
- **담당 파일**: `main/java/com/example/lms/api/internal/GreptileWebhookController.java`
- **구현 내용**:
  - 엔드포인트: `POST /api/internal/greptile/webhook`.
  - HMAC 서명 검증 (`X-Greptile-Signature` 또는 설정된 secret 대조).
  - Webhook 페이로드 수신 후 비동기로 이벤트 서비스에 위임.

#### Lane 14: GreptileReviewEventService
- **담당 파일**: `main/java/com/example/lms/service/review/GreptileReviewEventService.java`
- **구현 내용**:
  - 이벤트 종류(Review Completed, Comment Created) 파싱.
  - 심각도(Severity: CRITICAL, MAJOR, MINOR) 분류 및 내부 Audit Log / TraceStore 기록.

#### Lane 15: GreptileProbeController
- **담당 파일**: `main/java/com/example/lms/api/internal/GreptileProbeController.java`
- **구현 내용**:
  - 엔드포인트: `GET /api/internal/greptile/status`.
  - 현재 크레딧 상태, 웹훅 활성화 여부, 최근 리뷰 요약 JSON 응답.

---

### [Track D: 룰체크 통합, UAW 문서화, 하네스 및 배포]

#### Lane 16: RULECHECK-RULE-BLOCK.md Update
- **담당 파일**: `docs/agents-rules/RULECHECK-RULE-BLOCK.md`
- **구현 내용**:
  - 제2조(Pre-Finish Gate)에 '5. Greptile 원격 2차 검수 연계' 항목 명시:
    - 로컬 SOL 6.2 통과(PASS) 후, 원격 PR 단계에서 Greptile AI가 2차 교차 검수.
    - Greptile이 소스 오염/규약 위반 지적 시 `PARTIAL`로 강등 및 수정 의무화.

#### Lane 17: DEMO1-GREPTILE-DUAL-REVIEW.md Creation
- **담당 파일**: `docs/agents-rules/DEMO1-GREPTILE-DUAL-REVIEW.md`
- **구현 내용**:
  - 2차 교차 리뷰의 세부 운용 지침 정본 작성:
    - Base 리뷰 1회 = 1 크레딧 소모 원칙 (Deep 리뷰 금지).
    - 문서 전용 PR은 크레딧 절약을 위해 호출 제외.
    - 401/403/429 장애 발생 시 Fail-Soft(로컬 SOL 6.2 판정 단독 유효) 처리 규정.

#### Lane 18: UAW.txt Integration
- **담당 파일**: `UAW.txt`
- **구현 내용**:
  - `[uaw:greptile-dual-review]` 전략 ID 추가:
    - 목적: 다중 에이전트 소스 오염 방지를 위한 상용 AI 교차 검수.
    - 8. 작업 결과 인수 절에 `checkpoint_doctor.py` 및 Greptile 2차 영수증 대조 파이프라인 공식 등록.

#### Lane 19: Local Smoke Runner Script
- **담당 파일**: `scripts/run-greptile-smoke.ps1`
- **구현 내용**:
  - 모의 Webhook 페이로드 발송(`Invoke-RestMethod` to localhost:18180).
  - 예산 가드레일 CLI 실행 및 exit code 0 검증.

#### Lane 20: Handoff & Memory Sync
- **담당 파일**: `data/agent-handoff/DOT_OUTBOX.md`, `data/agent-handoff/MEMORY_FOR_DOT.md`
- **구현 내용**:
  - `python -B scripts/memsync.py note --agent dot --kind DECISION --text "Greptile 6-month free tier dual code review pipeline ready (3000 credits)"` 실행 및 GrokBot 채널 동기화.

---

## 5. 검증 및 수용 기준 (Acceptance Criteria)

1. **Pre-Flight 정합성 (Three-Way Preflight Gate)**:
   - POSITIVE_QUERY: Java 소스 PR 발생 시 Greptile 리뷰 요청 훅 정상 발동.
   - NEGATIVE_QUERY: 키 누락/크레딧 고갈 시 장애 없이 로컬 룰체크만으로 안전 복귀 (Fail-Soft).
   - NEUTRAL_QUERY: `.md` 등 비제품 문서 PR 시 Greptile 호출 자동 스킵 (크레딧 낭비 0).
2. **크레딧 보호**:
   - 일일 16회 / 월 500회 Base 리뷰 초과 시 자동 잠금 동작 실측 확인 (`scripts/greptile_budget_guard.py`).
3. **코드 품질 및 안전 규약**:
   - `dev.langchain4j` 1.0.1 및 Spring Boot 버전 무결성 유지.
   - 일체의 비밀키/토큰 노출 없음 (환경변수 이름 `GREPTILE_API_KEY`만 사용).
   - `gradlew.bat test` 및 `scripts/run-smoke.ps1` PASS 확인.
4. **최종 보고 형식**:
   - `RESULT: PASS - Greptile Dual Code Review Pipeline Established`
   - `EVIDENCE: powershell -File scripts/run-greptile-smoke.ps1 -> code=0, sha256=<hash>`
