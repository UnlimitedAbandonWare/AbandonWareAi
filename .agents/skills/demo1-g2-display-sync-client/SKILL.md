---
name: demo1-g2-display-sync-client
description: "Use when implementing or fixing the Even Realities G2 display sync client (lens hint/answer output) · G2 힌트 싱크"
status: draft (New Bot/Devin 2026-11-03), dot ratifies
---

# G2 Display sync 클라이언트 구현

status: draft (New Bot/Devin 2026-11-03), dot ratifies — 미러 원본 `demo1-meta-display-sync-client`; 형제 레인 `devin-g2-skills-261103g2` 초안을 fix576 geometry(576×288/eye)로 재컷해 설치.

질문/preset → 기존 sync 요청 → 처리 상태 → 답변·출처 카드 → G2 렌즈 출력을 현재 client 경계에서 구현한다. E1/E2 구현과 그 집중 검증을 이 역할 하나가 맡는다. 이미 승인된 구현 요청이면 같은 승인을 다시 요구하지 않는다.

## 시작과 범위

- G2 소스 계약(`demo1-g2-display-webapp/references/g2-source-contract.md` — 생성 계획)의 `Current source ownership`, `Sync request`, `Actual response`, `Sessions`, `UI` 항목을 필요한 만큼 읽는다. 파일 경로와 필드는 조사 기준선이므로 변경된 부분은 현재 소스로 재확인한다.
- 첫 후보는 `main/resources/static/assets/g2-display/`의 정적 client와 G2 전용 fixture다. Meta `assets/display/meta/`의 파일·`?v=` 스킴·`receiver.js` 계약을 복사·수정하지 않는다. 설정 키는 `g2.display.*` 접두어(Spring profile `g2-display` / `application-g2-display.yml`), 렌즈 채널은 `g2*`(`g2`, `g2-test-*`), localStorage는 `awx.g2.*`만 쓴다 — `awx.meta.*`·Meta 채널 키는 읽지도 쓰지도 않는다.
- G2 렌즈 출력 경로는 공식 `@evenrealities/even_hub_sdk` 브리지(`waitForEvenAppBridge()` → `CreateStartUpPageContainer`/`TextContainerProperty` → `textContainerUpgrade`)로 설계한다(추정 — `docs/superpowers/specs/2026-09-13-g2-conversate-output-design.md` §G2 화면과 SDK; apply 시 공식 문서로 재확인). HTTP-DOM receiver 방식의 Meta 전송 계약과 혼동하지 않는다.
- 이 스킬은 새 endpoint, DTO, BFF, prompt builder 또는 소스 승인 절차를 만들지 않는다. 다른 범위의 결함이 확인되면 그 증거와 대상만 분리하고 현재 구현 권한으로 가능한지 판단한다. 일반 문서/상태 조회 요청에서 소스를 수정하지 않는다.
- 직접 진입해도 현재 입력에 맞는 G2 selector 결과가 없으면 `python .\.agents\skills\demo1-g2-display-webapp\scripts\next_step.py --root .`(미생성 시 건너뛰고 기존 기록만 판정)를 한 번 실행한다.

## 실제 구현에서 지킬 결정

1. 서버의 `content/evidence`를 G2 카드로 투영한다. 질문이나 서버 prompt를 바꿔 짧은 답변을 유도하지 말고 원문 답변을 `G2TextLayout`/`G2DisplayContract`의 페이지 예산으로 나눈다 — canvas는 `DisplayProfile.G2_576x288_MONO16`의 **576×288 px PER EYE·mono green 4bpp/16 levels**이며 서버는 한쪽 눈 canvas만 예산한다(1152-wide 통합 버퍼 금지). 빈 출처는 그대로 표시한다. 내부 filePath·pipeline/learning 상태를 표시하지 않는다.
2. relative `/api/chat/sync`와 same-origin cookie를 사용하고 서버가 반환한 numeric sessionId를 재사용한다. HttpOnly ownerKey를 JS/URL/storage에 복제하지 않는다. 질문의 의미를 바꾸거나 별도 system prompt를 끼우지 않는다.
3. 한 번의 논리 전송에 `Idempotency-Key`와 body identity를 유지한다. 단일 진행 요청, 늦은 응답 무시, timeout 뒤 Enter 재전송 0회를 실제 client module로 검증한다. 409/422를 새 key로 우회하지 않는다.
4. IDLE/LOADING/RESULT/ERROR와 G2 입력 동작을 구분한다. 브리지 없는 일반 브라우저에서는 연결되지 않은 상태로 남기고 기기 연결 성공을 표시하지 않는다.
5. SDK 경계 규칙(공식 예제 계약): 한 번에 하나의 container만 갱신하고, 대기 중 여러 새 카드가 오면 가장 최신 유효 카드 하나로 합치며, 메모리 카드와 전송 중 카드의 세대가 다르면 오래된 완료 결과를 수용하지 않는다. 중지·만료·epoch 변경에서는 화면 지우기를 우선하고, 지우기 실패 시 마지막 카드가 지워졌다고 주장하지 않는다.
6. receiver/adapter 입력은 버전·카드 text·만료 시각·epoch을 검증한 뒤에만 화면과 latestVersion을 갱신한다(`G2DisplayContract`의 wire bound — caption/hint 최대치는 Meta의 2048/1180이 아니라 G2 계약 값). 잘못된 snapshot은 ACK하지 않고 정상 후속 snapshot을 막지 않아야 한다.
7. 400/403/409/413/422/429/503 및 비JSON 오류를 현재 계약으로 분류한다. 503은 실제 admission 의존성 문제일 수 있다. client를 통과시키려고 보안·Redis admission·기존 SSE를 제거하지 않는다.

## 에이전트 바이브 코딩

자율 구현에는 기존 경계를 재사용하는 작업 프롬프트 방식을 적용한다(G2 전용 프롬프트는 apply 시 `agent-prompts/`에 추가 — Meta용 `meta_display_vibe_coding.md`를 그대로 쓰지 않는다). 한 번에 하나의 재현 가능한 결함과 최소 대상만 맡긴다. 기존 코드가 이미 맞으면 테스트만 보강한다.

## 검증과 다음 역할

미구현 기능/실제 결함을 반증하는 fixture를 먼저 실행하고, 필요한 최소 client 변경 후 같은 fixture로 확인한다. fixture 성공은 provider나 공식 Even Simulator 성공이 아니다.

E1/E2가 입증되면 G2 재개 계약에 실제 실행 근거를 기록한다. 실제로 수행한 경우에만 E1/E2 PASS 기록을 작성한다. E3/E4가 다음이면 [G2 동작 검증](../demo1-g2-display-verification/SKILL.md)으로 이어간다. 추가 리뷰를 위해 같은 fixture를 반복하지 않는다.

## 운영 계약

- 입력: `userScope, selectedStage, declaredTargets, sourceEvidence, verificationBudget`.
- 출력: `changedFiles, causalBoundary, redGreenEvidence, unresolvedChecks, nextSingleProof, rollback, deviceFinalProof`.
- owner/mutation: 현재 소스 gate가 허용한 G2 client 대상만. public API/DB/credential/기존 SSE·Meta 표면·Meta 서버 수명은 이 스킬의 변경 표면이 아니다.
- 한도: 근거 조사 15분/20개, 진단 30초, 구현은 현재 GoalContract 한도, 보고 30행.
- 실패: contract-drift/duplicate-submit/stale-response와 source ownership·preimage·secret 문제를 구분한다. 후자는 해당 변경을 fail-closed로 중단하며 독립 작업은 계속한다.
- redaction: 실제 산출물의 기존 secret scanner 결과는 건수만 기록한다. 원문 질문/답변/cookie/token/internal path는 보고서·debug에 저장하지 않는다.
- rollback: guard가 기록한 preimage와 이번 신규 파일만 복구한다. 이 스킬 제거는 해당 폴더와 진입 역할 참조·selector의 task binding 항목만 복구하며 실제 소스/증거를 지우지 않는다.
- 중복 방지 근거: Meta sync-client와 같은 책임을 G2 전용 경로·SDK 계약으로 분리했다. Meta fixture·소스 계약을 G2 구현 근거로 재사용하지 않는다.
- 반증 사례: timeout 후 두 번째 inference 요청을 만들거나, Meta receiver를 G2로 개명만 하거나, `answer/sources`라는 없는 DTO 필드를 사용하거나, 브리지 없는 브라우저에서 연결 성공을 표시하면 이 스킬 적용은 실패다.
