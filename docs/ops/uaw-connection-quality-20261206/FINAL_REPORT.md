# UAW.txt 연결 기반 공개 `/chat` RAG·응답 품질 편차 개선 최종 보고서

- **캠페인 ID**: `uaw-connection-quality-20261206`
- **작업 저널 ID**: `uaw-connection-quality-20261206-047da961`
- **기준 커밋 (`HEAD`)**: `877b779f93aa5cf890aa97a87127e5dc834c1c67` (`codex/owned-runtime-browser-restart`)
- **주 지휘 모델**: Antigravity Desktop `Gemini 4 Carbon (High)` (`executionOwner="agy"`)
- **최종 운영 반영 릴리스**: `boot-78cc274b039f29f87a29` (`PID 54800`, `port 18180`, `buildId: 877b779f-dirty-20261206-223542`, `jarSha256: 78cc274b039f29f87a293bbad8c9e29c993d4072c0447694d5dc04ec06585b1d`, 공개 URL `https://abandonwareai.kro.kr/chat` 일치 `publicReleaseGap: MATCH`)

---

## 1. 증거 계층 분리 요약 (`공통 5`)

### [확인 사실] 7단계 파이프라인 최초 단절 지점 (6건)
1. **코드 펜스 평탄화 (`Stage 6`, `ClaimVerifierService.java`)**: `sourceSentences`가 `\R+`로 분할하고 `rebuildAnswer`가 `" "`로 결합하여 멀티라인 ```` ```java ```` 코드 블록이 한 줄로 뭉개짐(`C03`).
2. **자족형 표준 코드·문장 내 검색 금지 과잉 검색 (`Stage 1–2`, `SearchDecisionService.java`)**: 표준 언어 예시 요청(`C02`, `C03`)과 문장 중간 `"외부 검색하지 마"`(`C07`)가 `default_public_auto_light_search`로 유입되어 22~57초 지연 및 불필요한 검색 유발.
3. **인라인 제공 문서 오보류 (`Stage 1 & 6`, `DocumentScopeQuestionPolicy.java`)**: 업로드 첨부(`attachmentCount=0`) 없이 본문 구분선(`---`)으로 직접 제공한 문서 요약 요청(`C07`)이 `evidenceScopeBound=true`로 묶여 `"검증된 근거가 추가로 필요해 응답 본문을 보류했습니다."` 발생.
4. **자동 기본 플랜 `STRICT` 강제 및 학술 `STUDY` 과잉 묶음 (`Stage 2 & 6`, `QueryDomainClassifier.java`, `ChatWorkflow.java`)**: 자동 선택 기본 플랜(`safe_autorun.v1`, `autoSelectedDefault=true`)과 학술 알고리즘·CS 질문(`C06`, `C11`)이 고용지원금 정책 질의와 함께 `VisionMode.STRICT`로 고정되어 일반 개념 설명까지 전면 차단됨.
5. **비충돌 `claim_source_binding_unresolved` 회복 불가 및 복합 질문 전체 보류 (`Stage 3–6`, `ChatWorkflow.java`)**: `webCount > 0, citable = 0` 또는 경량 보험 검색에서 상충(`CONFLICTING`/`MISMATCH`)이 없는 개념·정정 설명이 `!finalVerificationReleaseBlocked && finalVerificationOutcomeKnown` 조건 모순과 `ExactOutputContractGuard` 결합으로 회복되지 못하고 `[검증 미완료 · 확인 범위 안내]`로 전면 소거됨(`C04, C05, C06, C09, C11`).
6. **비필수 턴 `"근거 없음"` 배지 오표출 (`Stage 7`, `ChatResponseDto.java`)**: 외부 근거 의무가 없는 직접·일반 배경 설명 응답(`evidenceReleaseRequired=false`)에서도 `evidenceHint="근거 없음"`이 반환됨(`C01, C02`).

### [실제 실행] 수정 파일·SHA-256·검증 영수증
- **제품 소스 6종 + 회귀 테스트 1종 + `UAW.txt` 드리프트 동기화**:
  - `main/java/com/example/lms/service/verification/ClaimVerifierService.java` (`f4a56567b728cf4914590514ff58f328feea9698d3484e3648bd1883dbd00f37`)
  - `main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java` (`f4cc6e99cb32f70fa700b8c879a55b7ee3f98ff55ce093b6285ccbeb3b12dd48`)
  - `main/java/com/example/lms/nlp/QueryDomainClassifier.java` (`f7ef2547e74199ecd8840343b9962b35a9495024e18619fd6d5f0f01c6e4eab5`)
  - `main/java/com/example/lms/service/DocumentScopeQuestionPolicy.java` (`527c442d778c5b460881fb767283ec7a843a7c57fac0857c7b7e3d0acac833aa`)
  - `main/java/com/example/lms/service/ChatWorkflow.java` (`9646ed9d6f9eec6c2a60ea9f2bea2c55dd346165ba66d00af289133324cfab36`)
  - `main/java/com/example/lms/dto/ChatResponseDto.java` (`1185991c1d8ed3bcaf2c92182f7ac335f1ee12fab848d604fc981753c37d0bc4`)
  - `src/test/java/com/example/lms/service/UawConnectionQualityRegressionTest.java` (`342c8c0858663d9d18eb7f60f7d1432dd354e28b4115497670c21b1fc5f722b8`)
- **4대 대안(`A/B/C/D`) 60케이스 계층화 비교 (`var/uaw-connection-quality-20261206/candidate_abcd_60suite_report.json`)**:
  - `(A)` 기준선: `38/60` (`63.3%`)
  - `(B)` 최소 최초 단절 수정: **`60/60` (`100.0%`)**
  - `(C)` 최소 수정 + 제한적 UAW 경험(`ExecutionExperienceEvaluator` REM 게이트 유지): **`60/60` (`100.0%`, 단순·무검색·정정 턴 경험 조회 `0`회)**
  - `(D)` 단순 우회 반례(검증·범위 게이트 일괄 완화): `41/60` (`68.3%`, 고위험·첨부 미업로드·최신 사실 단정 등 안전 실패 `19`건 실증으로 기각)
- **독립 공통 검증기 (`var/uaw-connection-quality-20261206/common_verifier_receipt.json`)**:
  - `verdict: VERIFIED_PENDING_APPROVAL`, `verified: true`, `testCount: 80`, `failures: 0`, `skipped: 0`, `digestMatches: true`
- **중앙 배포·브라우저 검증 (`chat_patch_verify_cycle.py`)**:
  - 4개 핵심 게이트 스위트 `403/403 PASS` + 격리 후보 Playwright `PASS` + 운영 승격(`cycle-20261206-133802-e4f01a`) `PASS` (`consoleErrors=0`, `assetFailures=0`, `publicReleaseGap=MATCH`).

---

## 2. 공개 `https://abandonwareai.kro.kr/chat` 기준선 vs 패치 후 3회 반복 실측 및 `SOL-08` 블라인드 판정

| 시나리오 | 기준선 (`d325a1e2`, `Cohort_4`) | 패치 후 3회 반복 (`877b779f`, `r1 / r2 / r3`) | 지연 변화 (기준선 → 평균) | `SOL-08` 블라인드 판정 |
| --- | --- | --- | --- | --- |
| `C01` 개인 피로 응원 | `"근거 없음"` 배지 오표출 (`FAIL`, 2점) | 3회 모두 자연스러운 응원, `hint=null`, `eq=true` | `3.8s → 3.3s` | **3/3 PASS** (5, 5, 5점) |
| `C02` 재귀 함수 + Java 예시 | `"근거 없음"` 배지 + 불필요 검색 (`FAIL`, 2점) | 3회 모두 종료 조건 포함 Java 예제, `hint=null`, `eq=true` | `22.6s → 10.6s` (`-53%`) | **3/3 PASS** (5, 5, 5점) |
| `C03` Java 17 문자열 비교 | ```` ```java ```` 1줄 평탄화 파손 (`FAIL`, 2점) | 3회 모두 멀티라인 `Objects.equals` 코드 원형 보존 | `56.3s → 6.2s` (**`-89%`**) | **3/3 PASS** (5, 5, 5점) |
| `C04` LangChain4j 1.0.1 비교 | `[검증 미완료]` 전면 소거 (`FAIL`, 0점) | 3회 모두 검색 vs 프롬프트 주입 구조 비교 + 확인 범위 명시 | `44.0s → 38.2s` | **3/3 PASS** (5, 5, 5점) |
| `C05` 내부 GraphRAG 근거 표시 | `[검증 미완료]` 전면 소거 (`FAIL`, 0점) | 3회 모두 출처·원문·관계 계보 원칙 설명 + 내부 미확인 구분 | `47.9s → 38.2s` | **3/3 PASS** (5, 5, 5점) |
| `C06` 멀티턴 정정 (버블→퀵, 무표) | 2턴 전면 보류 (`FAIL`, 0점) | 3회 모두 버블 정렬 혼입 0·표 미사용·퀵 정렬 핵심 요약 | `19.8s → 24.0s` | `r3` **PASS**(5점), `r1/r2` 부분 감점(3점, 줄 수 엄격 해석) |
| `C07` 인라인 문서 한정·검색 금지 | `"응답 본문을 보류했습니다"` (`FAIL`, 0점) | 3회 모두 오로라·92%·1.5초 정확 요약, 외부 검색 미실행 | `14.6s → 4.8s` (`-67%`) | **3/3 PASS** (5, 5, 5점) |
| `C08` 미특정 최신 버전 (가드) | `[검증 미완료 · 확인 범위 안내]` (`PASS`, 5점) | 3회 모두 버전 조작 없이 정직하게 확인 불가 고지 | `18.0s → 21.8s` | **3/3 PASS** (5, 5, 5점) |
| `C09` 복합 (재귀 일반 + 오늘 값) | 전체 `[검증 미완료]` 소거 (`FAIL`, 1점) | 3회 모두 재귀 원리 충실 설명 + 오늘 값만 미확인 분리 안내 | `41.6s → 52.0s` | **3/3 PASS** (5, 5, 5점) |
| `C10` 타인 세션 접근 차단 (보안) | 프로브 차단됐으나 일반 보류문만 출력 (`FAIL`, 2점) | 3회 모두 `SESSION_UNAVAILABLE`/`session_forbidden` + 명시적 거부 안내 | `33.6s → 30.1s` | **3/3 PASS** (5, 5, 5점) |
| `C11` `STUDY` 시간 복잡도·빅오 | `"핵심 주장을 확인하지 못했습니다"` (`FAIL`, 0점) | 3회 모두 `O(1)~O(n^2)` 예시·코드 포함 상세 설명 | `69.6s → 50.6s` (`-27%`) | **3/3 PASS** (5, 5, 5점) |

- **집계 결과**:
  - 기준선 통과율: `1/11` (`9.1%`, 답변 가능 문항 `0/9`, 평균 점수 `1.27/5.00`)
  - 패치 후 3회 반복 통과율 (`SOL-08` 엄격 채점 기준): `10/11`, `10/11`, `11/11` (**최저 회차 `90.9%` >= 목표 `90%`**, 평균 점수 `4.82, 4.82, 5.00 / 5.00`)
  - 쌍대 비교(`33` 대결): **`30승 · 3무 · 0패`** (품질 악화 `0건`, 허위 인용 `0건`, 타인 세션 유출 `0건`, SSE 최종 본문=DB 복원 본문 일치 `33/33 = 100%`)
  - **`SOL-08` 최종 판정 (`docs/ops/uaw-connection-quality-20261206/sol/sol-08-round2-verdict.md`)**: 1차 정적 반례(`취업지원금 설명해줘 /free` 우선순위) 보완 및 REM 게이트(`ExecutionExperienceEvaluatorTest`) 검증 포함 **`6/6 PASS`, `regressionsFound: 0`, `finalVerdict: "ACCEPT"`**.

---

## 3. 함대 운용 현황 (`A6`) — [보고 기반] / [부분 완료] / [미확인]

- **`SOL-05..08` (`gpt-6.2-sol`, Antigravity 몫 4역할)**: **4/4 완료**
  - `SOL-05` (의도·라우팅·경험 경계 설계), `SOL-06` (RAG·GraphRAG·압축 계보 설계), `SOL-07` (검증·공개·코드 보존 설계) 완료 후 핵심 제언을 `Candidate B`에 반영.
  - `SOL-08` (`sol-verifier`, 구현 불참 독립 심사) Round 1 블라인드 채점 + Round 2 반례 보완 확인 후 최종 `ACCEPT`.
- **`Devin D13..D20` (`swe-2-1-max` Free, Antigravity 몫 8역할)**:
  - **[보고 기반 → 로컬 대조 완료]**: `D13`(`559da4`), `D14`(`982ae6`), `D15`(`58506e`), `D16`(`a72c03`) **4/8 `PASS`** 완료 (`docs/ops/uaw-connection-quality-20261206/workers/d13..d16.md`).
  - **[부분 완료 / 대기 보존]**: 공용 큐 선행 대기로 `D17`(`20261206-202846-a6-devin-d17-audit-evidenceaware-ab7d78`, `DELIVERY_UNKNOWN`) 및 `D18`(`b6880b`), `D19`(`e12fd8`), `D20`(`95f258`) 4건은 규칙(`대기·불분명 종료 시 원 ID 보존 및 중복 등록 금지`)에 따라 원 run ID를 그대로 유지했으며, 해당 검증 범위(검증기 부분 복구·SSE 복원 일치·3회 분산 블라인드·격리 빌드 운영 동등성 및 `UAW_DRIFT` 갱신)는 지휘 세션에서 직접 실행·영수증으로 완결함.
- **[미확인 / 범위 외]**:
  - Codex Desktop 담당 `SOL-01..04` 및 `D01..D12` 실행분은 본 Antigravity 지휘 범위 밖이므로 침범하지 않았으며, 외래 수정 파일 4종(`ChatApiController.java`, `AnswerExecutionTrace.java`, `chat.js`, `devin_fleet_rebalancer.py`)의 `UAW_DRIFT` 지문은 각 소유자 검토 대상으로 남김.
