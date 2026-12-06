# Campaign Brief — `uaw-connection-quality-20261206`

- **작성일**: 2026-12-06 KST
- **주 담당**: Antigravity Desktop (`Gemini 4 Carbon (High)`, `executionOwner="agy"`)
- **서브 딜러 / 연계 레인**: Codex Desktop (`SOL-01..04` / `D01..D12` 회상·연계 레인 보존)
- **Antigravity 우선 할당 (`A6`)**: `SOL-05..08` (`gpt-6.2-sol`) + `Devin D13..D20` (`swe-2-1-max` Free)
- **브랜치 / 로컬 HEAD**: `codex/owned-runtime-browser-restart` @ `877b779f93aa5cf890aa97a87127e5dc834c1c67` (지시서 원격 기준 SHA `d54d965fa524c8486c08d4caf3ab54332c53284b`)
- **운영 `/chat` 런타임 지문**: `http://127.0.0.1:18180/chat` · `https://abandonwareai.kro.kr/chat` · `buildId=d325a1e2-dirty-20261206-165051` (`PID 55012`)

## 1. 캠페인 목표 및 수락 기준
- RAG 핵심 속성(근거 출처 귀속·허위 인용 차단·범위/권한 격리)을 보존하면서 일상 대화·학습·코딩·복합 질문·최신 정보·내부 그래프 질문의 응답 품질 편차, 과도한 `[검증 미완료]` 안내, 맥락 이탈(무관 스니펫 강제 재작성)을 해소한다.
- 동일 요청 종단 추적(A2 1~7단계)으로 **최초 어긋난 연결 지점**을 특정하고 최소 패치(`RED -> GREEN`)를 수행한다.
- 후보 비교: `(A)` 현행 기준선, `(B)` 최초 단절 최소 수정, `(C)` 필요 시 경험 힌트 연결, `(D)` 단순 경로 반례. `B`로 충분하면 `C`를 불필요하게 덧붙이지 않는다.
- 블라인드 독립 수락(`SOL-08`, 구현 비참여): 10개 대표 사례 × 3회 반복 편차 및 과잉 회피율·환각률·보호 계약 위반 0건 판정.

## 2. 코드 대조로 선확인된 핵심 단절 후보 (실측 대조 대상)
1. **`safe_autorun.v1` 기본 플랜의 `VisionMode.STRICT` 강제 (`ChatWorkflow.java:949-956, 1851, 1992`)**:
   - 일반 `/chat` 방문자 요청에 자동 부여되는 `planId = "safe_autorun.v1"`이 `lower.contains("safe")` 조건에 걸려 모든 일반(`GENERAL`)/게임(`GAME`) 질의의 `visionMode`가 `VisionMode.STRICT`로 강제됨 -> `EvidenceAwareGuard.guardWithEvidence`가 무관한 경량 보험 검색 결과에 대해 `REWRITE`(`composeEvidenceOnlyAnswer`)를 유발하거나 과잉 차단함.
2. **`SearchMode.AUTO` 경량 보험 검색(`defaultLightAdmitted`)과 `forceLightSearchMode` 모순 (`ChatWorkflow.java:6070-6082` vs `11562-11576`)**:
   - `isUnresolvedConceptInsufficiency`는 `chat.search.defaultLightAdmitted`(`SearchMode.AUTO` 전용)를 복구 대상으로 정의했으나, 호출부(`L6071`)가 `&& forceLightSearchMode`(`SearchMode.FORCE_LIGHT`)를 요구해 `SearchMode.AUTO`에서 일반 배경 복구가 원천 불발되고 `applyInsufficientVerificationRelease`의 `[검증 미완료 · 확인 범위 안내]`로 전체 응답이 대체됨.
3. **비고위험 `QueryDomain.STUDY` 도메인 배제 및 `STRICT` 고정 (`ChatWorkflow.java:962, 1697, 1764, 5255, 5580, 6023`)**:
   - `"알고리즘"`, `"자료구조"`, `"시간 복잡도"`, `"빅오"`, `"풀이"` 등 학습·코딩 질문이 `QueryDomain.STUDY`(`isLowRisk()==false`, `decideVision==STRICT`)로 분류되어 `dynamicAutoText=false`, `generalBackgroundAllowed=false`, `verifiedSubsetReleaseAllowed=false`가 되면서 `L6023`의 `[검증 미완료]` 대체 분기만 단독 적용됨.
4. **자가완결 코딩 구현 질의의 불필요 검색 및 복합 질문(일반 설명 + 미확인 현재 값) 전체 보류**:
   - `"Java 17에서 두 문자열을 안전하게 비교하는 코드를 보여줘"` 등 버전 고정 표준 코드 예시 요청이 `default_public_auto_light_search`를 발화함.
   - `"일반 설명은 해주고, 오늘의 정확한 값도 알려줘"` 등 복합 질문에서 모델이 일반 설명 + 현재 값 미확인 안내를 정확히 구분해 작성해도 `FactVerifierService`의 `insufficient` 판정 후 `applyInsufficientVerificationRelease`가 일반 설명까지 통째로 `[검증 미완료]`로 덮어씀.

## 3. 고정 가드레일 (`COMMON_RULES`)
- 유료 외부 API 신규 호출 0, 비밀 파일(`.env*`, `.secrets`, `auth.json`) 열람·출력 0, 승인 없는 Git 커밋/푸시/리셋 0, `401/403/429` 자동 재시도 0, 외래 활성 리스 침범 0, `Java 17` + `dev.langchain4j:1.0.1` 고정.
