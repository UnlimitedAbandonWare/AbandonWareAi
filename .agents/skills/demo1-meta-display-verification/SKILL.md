---
name: demo1-meta-display-verification
description: "Use when starting the Meta Display Spring server or verifying sync/Simulator evidence · 디스플레이 검증"
---

# Display 실제 동작 검증

E3의 실제 Spring 연결·세션과 E4의 공식 Simulator 관측을 맡는다. E1/E2 구현 검사를 별도 리뷰로 반복하지 않는다. 어떤 단계가 실제로 입증됐는지 결과를 나눠 기록한다. 상세 600×600 geometry·E3/E4 절차는 [references/verification-stages.md](references/verification-stages.md)를 따른다.

## 브라우저 재현과 수정 반복

핵심 사용자 동선의 동작률, 입력·응답 누락, 로딩 정지, 새로고침·재접속·API 실패 검증/수정은 [UI·입력 동선](../demo1-meta-display-webapp/references/source-contract.md#ui-and-official-toolkit), [증거 단계](../demo1-meta-display-webapp/references/source-contract.md#separate-proof-stages), [재개 계약의 E2/E3/E4](../demo1-meta-display-webapp/references/continuation-contract.md)을 함께 사용한다. 승인된 최소 수정은 sync-client/source-owner gate로 연결하고 같은 동선을 브라우저에서 재확인한다.

## 요청 범위와 검사 모드

`synthetic-ui` / `local-live` / `official-simulator` 중 요청된 모드를 먼저 기록하고 허용된 기존 검사만 실행한다. 문서·스킬 제작만 요청됐으면 브라우저/API 실행은 `NOT_RUN`이다.

- `synthetic-ui`: 합성 UI/fixture만 수행 (실모델/안경 전송 0회, `provider observed=NOT_APPLICABLE`).
- `local-live`: 실제 서비스 검증 요청 시 E3 수행 (`references/verification-stages.md`).
- `official-simulator`: 공식 확장 사용 요청 시 E4 수행 (미가용 시 E4만 `simulator-unavailable`).

`targetHashes/checks`에 검사 모드, `revision`, 후보·실제 시험 묶음·HTTP 제공 자산별 SHA-256 대응을 기록한다(HTTP 미관측 시 제공 바이트는 `NOT_RUN`). 후보 UI/HTTP, `sourceApplied`, local sync, 공식 Simulator, 실기기 결과를 분리 기록하며 승격 금지.

## 서버 시작·현재 증거

서버 시작·자동 준비 요청 시 [startup-contract.md](references/startup-contract.md)와 읽기 전용 `.\.agents\skills\demo1-meta-display-verification\scripts\startup_doctor.py`로 진단 후 기동한다(원격 서버를 Notebook localhost로 대리 검증 금지). [공유 소스 계약](../demo1-meta-display-webapp/references/source-contract.md)과 [재개 계약](../demo1-meta-display-webapp/references/continuation-contract.md)을 우선 재사용하고, selector 미존재 시 `python .\.agents\skills\demo1-meta-display-webapp\scripts\next_step.py --root .`를 1회 실행한다.

600×600 실제 렌즈 geometry, E3(`127.0.0.1` Spring `/assets/display/index.html`, `/api/chat/sync`, `sessionId`, stage timing), E4 공식 Simulator 절차는 [references/verification-stages.md](references/verification-stages.md)를 따른다.

## 기록·후속 작업 및 운영 계약

- client 결함은 [sync client](../demo1-meta-display-sync-client/SKILL.md), 기록 문제는 [재개 스킬](../demo1-meta-display-resume/SKILL.md)로 연결하고, `clientTests/localSync/sessionContinuity/officialSimulator/publicHttps/hardware/runtimeLineageVerdict/desktopFinalProof`를 분리 출력한다.
- 입력: `userScope, selectedStage, currentTargets, existingTestEvidence, browserAvailability, runtimeEvidence` · 출력: `checkResults, stageEvidence, unmetChecks, nextSingleProof, desktopFinalProof`.
- 실패 분류: `browser-runtime-unavailable`, `session-forbidden`, `request-conflict`, `rate-limited`, `admission-unavailable`, `simulator-unavailable`, `provider-lineage-missing` (해당 단계만 fail-closed 보류, raw 질문/토큰/쿠키/내부 경로 비노출, count만 기록).
- `/chat` 브라우저 모델 선택은 `demo1-codex-browser-agent` / `demo1-test-model-policy` 준수. `VIBE_OPEN`(`configs/vibe-open.yaml`) 시 접근 인증 검사는 HTTP status + `DEFERRED_SECURITY` 표기 (`docs/security/VIBE_OPEN.md`).
