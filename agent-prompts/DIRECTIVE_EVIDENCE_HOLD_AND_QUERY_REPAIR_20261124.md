# [P0] 원신 질의 Evidence 바인딩 실패 및 응답 보류(HOLD) 결함 해결을 위한 Devin 20기 지휘 및 Codex 해결 지시서

@objective-executor @demo1-devin-source-orchestrator @demo1-vibe-max-agency @demo1-core-request-router @meta-rayban-display @demo1-meta-display-simple-caption @demo1-meta-display-resume @frontend-display-debug @demo1-conversate-hint-context @demo1-evidence-debugging @demo1-repairing-from-live-evidence @rag-search-diagnosis @search-zero-result-recovery @safe-source-edit @compile-verify-smoke @start-rag-reload @positive-negative-neutral-judge @SKILL.md

[ANTI-STOP] 이 지시서는 단순 문서가 아니며, 첨부된 context.json/이미지 실측 증거에 기반해 Devin 20기를 병렬 지휘하고 Codex Sol 6.2가 소스 품질 및 아키텍처를 총괄하여 실제 결함을 완치하는 실행 지시서입니다.
[DEVIN 20기 + CODEX 지휘 지시서] RAG Evidence 바인딩 실패(claim_source_binding_unresolved) 및 보류(HOLD) 전면 수리 — 2026-11-24 19:15 KST
파일 ID: PASTE_DEVIN20_CODEX_EVIDENCE_HOLD_REPAIR_20261124
Project Root: C:\AbandonWare\demo-1\demo-1\src
금지 (이 작업 전체): 제품 Git push/add -A 금지 · API 키/비밀값 평문 노출 금지 · dev.langchain4j 1.0.1 버전 임의 변경 금지 · 미검증 소스 직접 커밋 금지

---

## 0. 작전 목표 (한 문장)
첨부된 세션(Session 1797: "원신에서 베스나가 뭐냐?")에서 발생한 `queryTransformer.bypassed: failure-cooldown`, 검색 스니펫 부재(`발췌: 제공되지 않음`), 근거-주장 바인딩 실패(`claim_source_binding_unresolved`), 및 과도한 차단 게이트(`finalAnswer.releaseAllowed: false` -> HELD_NOTICE) 결함을 분석하고, **Devin 20기의 병렬 하네스/시나리오 테스트 지휘와 Codex Sol 6.2의 코어 Java 수정(ChatWorkflow, RagControl, Verifier)**을 통해 검색 정제와 유연한 릴리즈(`evidence_unverified_release`)를 구현하여 정답 본문이 정상 출력되도록 완치한다.

---

## 1. 라이브 사실 및 첨부 데이터 정밀 진단 (2026-11-24 19:04~19:12 KST 실측)

### 1-1. 현상 요약 (사용자 첨부 이미지)
- **질의**: "원신에서 베스나가 뭐냐?" (원신 스네즈나야 설정/미출시 캐릭터 또는 오인 질의)
- **화면 증상**: 모델 생성 본문이 전부 지워지고 `"검증된 근거가 추가로 필요해 응답 본문을 보류했습니다."` 단독 출력.
- **UI 표시**: Evidence 4건(`genshin.hoyoverse.com/ko/news/detail/...`)이 나열되었으나 `검색원: 미인용`, `발췌: 제공되지 않음`, `인용 미확인` 상태로 무의미한 껍데기 링크만 렌더링됨.

### 1-2. 첨부 파일 (`context.json`) 내부 실측 진단값
```json
{
  "sessionId": "1797",
  "title": "원신에서 베스나가 뭐냐?",
  "assistantMessage": "검증된 근거가 추가로 필요해 응답 본문을 보류했습니다.",
  "diagnostics": {
    "queryTransformer.bypassed": true,
    "queryTransformer.reason": "failure-cooldown",
    "qtx.constraints.reason": "explicit_constraint_loss",
    "prompt.webCount": 4,
    "prompt.citableEvidenceCount": 4,
    "rag.evidence.promotion.promotedCount": 4,
    "rag.evidence.promotion.evidenceGatePassed": true,
    "finalAnswer.releaseAllowed": false,
    "finalAnswer.releaseReason": "claim_source_binding_unresolved",
    "finalAnswer.evidenceReleaseState": "metadata_incomplete",
    "finalAnswer.evidenceScopeBound": false,
    "executionMode.reason": "safety-gate"
  }
}
```

### 1-3. 핵심 결함 인과 사슬 (Root Cause Chain)
1. **QueryTransformer 장애**: `failure-cooldown`으로 인해 쿼리 변환/확장/동의어 정제가 바이패스되어 고유명사("베스나") 질의가 정제되지 못함.
2. **Web Retriever의 스니펫 없는 URL 승격**: 호요버스 공홈의 동적 SPA/뉴스 페이지 4건이 검색되었으나 본문 발췌(Snippet)가 `null`/빈 문자열(`발췌: 제공되지 않음`). 그럼에도 4건이 무비판적으로 `promotedCount: 4`로 승격됨.
3. **Claim-Source 바인딩 불능**: 공홈 뉴스에는 '베스나' 관련 내용이 전무하므로, 모델이 생성한 초안(Draft)과 4개 소스 URL 사이에 인용 근거가 0건으로 매핑되어 `claim_source_binding_unresolved` 발생.
4. **All-or-Nothing 차단 게이트**: `ChatWorkflow.java`의 `applyFinalVerificationReleaseGate` 및 `applyEvidenceReleasePolicy`에서 `releaseBlocked: true` 처리되어 최종 본문이 폐기되고 `RagControlProjectionRenderer`가 `HELD_NOTICE`를 강제 출력함.

---

## 2. 기준 해시 표 (수정 및 검증 대상 파일)

| 경로 | sha12 | 권한 | 담당 에이전트 | 역할 |
| --- | --- | --- | --- | --- |
| `main/java/com/example/lms/service/ChatWorkflow.java` | L8318, L8546 | 수정 | Codex Sol-1 | 릴리즈 정책 및 unverified release 허용 분기 |
| `main/java/com/example/lms/orchestration/control/RagControlProjectionRenderer.java` | L30-L55 | 수정 | Codex Sol-1 | HELD_NOTICE와 부분 복구 본문 융합 렌더링 |
| `main/java/com/example/lms/rag/QueryTransformer.java` | 탐색 필요 | 수정 | Codex Sol-2 | failure-cooldown 누수 방지 및 고유명사 보존 |
| `main/java/com/example/lms/rag/RagEvidenceAttributionService.java` | 탐색 필요 | 수정 | Codex Sol-2 | 발췌 없는 빈 URL Promotion 차단 게이트 |
| `src/test/java/com/example/lms/service/ChatWorkflowFinalVerificationReleaseGateTest.java` | L284 | 수정/추가 | Codex Sol-1 | 회귀 방지 단위 테스트 |
| `scripts/test_evidence_binding_repair.py` | 신규 생성 | 생성 | Devin Lane 01 | 파이썬 하네스 검증기 |
| `scripts/run_devin_20lane_stress.ps1` | 신규 생성 | 생성 | Devin Lane 20 | 20기 동시 시나리오 검증 러너 |

---

## 3. 입력 판정표 (첨부 및 주장 재대조 결과)

| 주장/현상 | 판정 | 근거 (file:line / context.json) |
| --- | --- | --- |
| "검증된 근거가 추가로 필요해 응답 본문을 보류했습니다"가 노출됨 | **RIGHT** | `RagControlProjectionRenderer.java:13` (`HELD_NOTICE`) 및 `context.json:messages[1]` |
| 검색된 공홈 링크 4개에 실제 답변 내용이 없음 | **RIGHT** | `context.json:turns[0].evidence.citations` 확인 결과 공홈 뉴스 detail 16159/166383 등은 베스나와 무관한 공지 |
| QueryTransformer가 꺼져 있었음 | **RIGHT** | `context.json:diagnostics["queryTransformer.bypassed"] = true` (`failure-cooldown`) |
| 출처에 발췌 본문이 없음 | **RIGHT** | 이미지상 `발췌: 제공되지 않음` 및 `finalAnswer.evidenceReleaseState: metadata_incomplete` |
| 차단 이유가 보안 위협(High Risk) 때문임 | **WRONG** | `context.json:diagnostics["orch.highRisk"] = false`. 순수 RAG 안전 인용 게이트의 미스매치 |

---

## 4. 편성 구조 및 지휘 통제 (Devin 20기 + Codex Sol 6.2 2기)

```
                       [총괄 지휘 / 관제탑]
                 Codex Sol 6.2 (Sol-1 & Sol-2)
            ┌──────────────────┴──────────────────┐
            ▼                                     ▼
     [Sol-1 아키텍처/품질]                 [Sol-2 RAG/검증엔진]
    ChatWorkflow / RagControl           QueryTransformer / Attribution
            │                                     │
    ┌───────┴───────┬──────────────┬──────────────┴───────┐
    ▼               ▼              ▼                      ▼
[Group A]       [Group B]      [Group C]              [Group D]
Devin 01~05    Devin 06~10    Devin 11~15            Devin 16~20
Query변환/복구   Snippet/크롤링   Attribution/Repair     20개 E2E시나리오
```

### [Codex Sol 6.2 판정관 역할]
- **Sol-1 (Architecture & Release Gate Lead)**:
  - `ChatWorkflow.java`의 `applyEvidenceReleasePolicy`: `evidenceScopeBound`가 걸려있지 않은 일반 지식/게임 질의에서 검색 결과의 발췌가 불완전(`metadata_incomplete`)하거나 `claim_source_binding_unresolved`가 발생하더라도, 모델의 일반 추론 답변을 전면 차단하지 않고 `evidence_unverified_release`(`UNVERIFIED`) 상태로 방출하도록 완화.
  - `RagControlProjectionRenderer.java`: `plan.shouldStop()` 판정 시 모델의 본문 답변을 폐기하지 않고, 상단에 주의 문구(Disclaimer)를 병기한 채 본문을 보여주는 Fall-Soft 렌더링 적용.
- **Sol-2 (RAG Strategy & Query Transformer Lead)**:
  - `QueryTransformer`: `failure-cooldown`이 과도하게 유지되어 일반 질의까지 바이패스되는 결함 수리 및 재시도 리셋 로직 보강.
  - `RagEvidenceAttributionService`: 스니펫(Snippet) 길이가 임계값(예: 30자) 미만인 빈 웹 URL은 애초에 Citable Evidence로 Promotion하지 않고 검색 0건(Empty)으로 정직하게 폴백 처리.

### [Devin 20기 분담 레인 (No-Overlap File Isolation)]
- **Group A (Lane 01 ~ 05): QueryTransformer 정제 및 쿨다운 격리 레인**
  - **Lane 01**: `failure-cooldown` 트리거 원인 로깅 및 쿨다운 TTL(초) 단축/회복 프로브 구현.
  - **Lane 02**: 원신/게임 고유명사(베스나, 바스냐, 콜롬비나 등) 오탈자 교정 사전 및 엔티티 추출 하네스 작성.
  - **Lane 03**: `qtx.constraints.reason: explicit_constraint_loss` 발생 조건 재현 단위 테스트 작성.
  - **Lane 04**: QueryTransformer 바이패스 시에도 원문 쿼리 안전 전달 보장 어댑터 작성.
  - **Lane 05**: 쿼리 변환기 목(Mock) 및 오프라인 회귀 테스트 스크립트 작성.
- **Group B (Lane 06 ~ 10): Web Retriever 스니펫 품질 및 빈 출처 승격 차단 레인**
  - **Lane 06**: Hoyoverse 공홈 등 SPA 자바스크립트 렌더링 페이지의 메타태그(og:description) 추출기 보강.
  - **Lane 07**: `발췌: 제공되지 않음` 상태의 URL을 Citable Evidence에서 필터링하는 Pre-Promotion Validator 작성.
  - **Lane 08**: 검색 소스 다변화 (공홈 외 나무위키, 게임 DB, 커뮤니티 등 대체 소스 허용 경로) 점검.
  - **Lane 09**: Web Retriever 타임아웃 및 빈 스니펫 유입 시 `CONFIRMED_EMPTY` 명확한 상태 전이 확인.
  - **Lane 10**: 외부 웹 검색 응답 파싱 실패 시 Fail-Soft 감쇠 하네스 작성.
- **Group C (Lane 11 ~ 15): FactVerifier & Claim-Source Attributed Repair 레인**
  - **Lane 11**: `claim_source_binding_unresolved` 판정 조건 분석 및 세분화(완전 불일치 vs 근거 부재).
  - **Lane 12**: `allowAttributedRepair` 분기 활성화 조건(Verifier 웹 소스 2개 이상 및 lowRisk) 검증.
  - **Lane 13**: `FactVerifierService`에서 근거 부재 시 본문 전면 삭제 대신 "일반 지식 기반 응답" 주석 부착 로직 테스트.
  - **Lane 14**: `ChatSessionTraceRecorder`의 `claim_source_binding_unresolved` 추적 메트릭 수집 스크립트 작성.
  - **Lane 15**: 회귀 테스트용 가짜(Synthetic) Evidence 생성기 및 Verifier 바인딩 테스트베드 작성.
- **Group D (Lane 16 ~ 20): 20대 실전 게임 질의 E2E 병렬 스트레스 검증 레인**
  - **Lane 16**: 시나리오 1~4 (원신 고유명사/오탈자: "바스냐", "베스나", "바스므리티", "콜롬비나") 실측.
  - **Lane 17**: 시나리오 5~8 (신규 미출시 캐릭터 및 유출 관련 질의 시 정직한 안내 출력 여부) 실측.
  - **Lane 18**: 시나리오 9~12 (공식 공지 있는 이벤트 질의 vs 공지 없는 설정 질의 교차) 실측.
  - **Lane 19**: 시나리오 13~16 (웹 검색 0건 발생 시 일반 지식 모드로의 자연스러운 Fall-Soft 전환) 실측.
  - **Lane 20**: 시나리오 17~20 (최종 20개 레인 동시 발화 러너 `run_devin_20lane_stress.ps1` 구동 및 지표 수집).

---

## 5. 작업 패키지 (WP 1 ~ 5)

### WP 1 [Codex Sol-1] `ChatWorkflow` 릴리즈 게이트 완화 및 Unverified Release 허용
- **증거**: `main/java/com/example/lms/service/ChatWorkflow.java:8340-8367`, `8565-8569`
- **RED 검사**: `.\gradlew.bat :test --tests ChatWorkflowFinalVerificationReleaseGateTest --no-daemon --console=plain; "exit=$LASTEXITCODE"`
- **최소 수정**:
  1. `applyFinalVerificationReleaseGate`에서 `releaseBlocked` 발생 시 무조건 본문을 지우지 않고, `safeCandidate`가 존재하고 저위험(`isLowRisk`)인 경우 `evidence_unverified_release`로 격하하여 본문 반환.
  2. `applyEvidenceReleasePolicy`에서 `evidenceScopeBound == false`인 일반 웹 질의에 대해 `metadata_incomplete` 상태일 때 `scopeBoundHold` 대신 `UNVERIFIED`로 방출.
- **GREEN**: 릴리즈 게이트 테스트 통과 (`exit=0`).
- **완료 조건**: 근거 매핑이 불완전해도 모델의 유용한 본문 답변이 차단되지 않고 방출됨.

### WP 2 [Codex Sol-1] `RagControlProjectionRenderer` Fail-Soft 본문 보존 렌더링
- **증거**: `main/java/com/example/lms/orchestration/control/RagControlProjectionRenderer.java:50-58`
- **RED 검사**: `scripts/rag_studio_contract_tests.cjs` 실행
- **최소 수정**:
  - `plan.shouldStop()`이더라도 모델의 의미론적 답변(`semanticAnswer`)이 유효하고 안전성 위반이 아닌 경우, `heldNoticeFor(plan)`을 상단 안내문(Disclaimer)으로 얹고 본문(`semanticAnswer`)을 보존하여 결합 출력.
- **GREEN**: 계약 테스트 통과 (`exit=0`).
- **완료 조건**: UI에 "응답 본문을 보류했습니다" 단독 출력이 사라지고, 안내문 + 설명 본문이 함께 노출됨.

### WP 3 [Codex Sol-2] QueryTransformer `failure-cooldown` 자가 치유 및 쿼리 복구
- **증거**: `context.json` 진단값 `queryTransformer.bypassed: true`, `reason: failure-cooldown`
- **RED 검사**: Devin Lane 03의 단위 테스트 실행
- **최소 수정**:
  - 쿼리 변환 실패 카운트 증가 후 TTL 경과 시 자동 리셋, 및 고유명사 질의 시 변환 실패하더라도 원문 키워드를 보존하는 Fallback 파이프라인 정비.
- **GREEN**: 쿼리 변환기 단위 테스트 통과 (`exit=0`).
- **완료 조건**: 고유명사 질의 시 변환기가 바이패스되지 않고 정상 작동.

### WP 4 [Codex Sol-2] `RagEvidenceAttributionService` 빈 스니펫 URL 필터링
- **증거**: `context.json` 및 사진상 `발췌: 제공되지 않음`인데도 `promotedCount: 4`
- **RED 검사**: Devin Lane 07의 검증기 실행
- **최소 수정**:
  - 발췌(Snippet) 텍스트가 없거나 20자 미만인 웹 문서는 Citable Evidence로 승격(Promotion)하지 않고 탈락 처리하여 무의미한 껍데기 링크 유입 방지.
- **GREEN**: 빈 스니펫 필터링 테스트 통과 (`exit=0`).
- **완료 조건**: 발췌가 없는 URL이 Evidence 목록에 노출되지 않음.

### WP 5 [Devin 20기 지휘] 20개 게임/엔티티 질의 병렬 스트레스 및 E2E 실측 검증
- **증거**: 20개 독립 시나리오 (오탈자, 미출시 캐릭터, 공홈 부재 질의 등)
- **실행 명령**: `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/run_devin_20lane_stress.ps1`
- **검증 항목**:
  1. 20개 질의 중 `HELD` 단독 차단 발생 건수 0건 달성.
  2. "원신에서 베스나가 뭐냐?" 질문에 대해 베스나(Vesna, 스네즈나야 캐릭터/설정)에 대한 정상 안내문과 본문 동시 출력 확인.
- **완료 조건**: 20개 전 레인 PASS 및 리포트 JSON 생성.

---

## 6. 검증 명령 블록 (Verification Block)

```powershell
cd C:\AbandonWare\demo-1\demo-1\src

# 1. 코어 Java 빌드 및 릴리즈 게이트 테스트
.\gradlew.bat :compileJava --no-daemon --console=plain; "exit=$LASTEXITCODE"
.\gradlew.bat :test --tests com.example.lms.service.ChatWorkflowFinalVerificationReleaseGateTest --no-daemon --console=plain; "exit=$LASTEXITCODE"

# 2. RAG 프로젝션 계약 테스트
node scripts/rag_studio_contract_tests.cjs; "exit=$LASTEXITCODE"

# 3. Devin 20기 시나리오 하네스 종합 실행
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/run_devin_20lane_stress.ps1; "exit=$LASTEXITCODE"

# 4. 실서버 포트(18180) 스모크 검증
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/run-smoke.ps1; "exit=$LASTEXITCODE"
```

---

## 7. 종료 상태 판정 기준
- **DONE_LIVE**: 실서버(18180)에서 "원신에서 베스나가 뭐냐?" 전송 시, 본문이 보류되지 않고 베스나에 대한 설명이 정상 출력되며 20기 병렬 시나리오가 모두 PASS된 상태.
- **APPROVAL_REQUIRED**: 제품 소스 편집 전 Preimage SHA-256 검증 완료 후 최종 승인 요청.

---

## 8. 사용자 결정 안내 (User Choices)
- **U-1 (미확인 출처 정보 방출 정책)**:
  - (a) **[권장] Fail-Soft 공개**: 공식 근거가 없더라도 "공식 공지에 언급되지 않았으나, 유저 커뮤니티 및 설정상..." 안내 문구와 함께 모델의 답변 본문을 보여줌.
  - (b) **Strict Guard 유지**: 공식 근거가 없으면 무조건 본문을 지우고 "확인할 수 없습니다" 단독 출력.
