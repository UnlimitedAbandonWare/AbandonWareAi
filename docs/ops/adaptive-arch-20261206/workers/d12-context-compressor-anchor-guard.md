# Group C-4: DynamicContextCompressor / ChatConversationContext audit

## 결론 (3줄)
1. **citable locator 자체는 유지되는 편**이지만, 후보 선택·host cap·probe 재선택이 인용 가능한 후보 집합을 줄여 strict citation 또는 corroboration 실패를 유발할 수 있다.
2. **entity/counterexample 문장 손실 위험은 정적 근거상 확인**된다: anchor-window/head-tail 절단과 REFUTE 보호가 없는 Spread/AnchorProbe 재선택이 promotion/verification 이전에 적용된다.
3. `ChatConversationContext.fit()`은 웹 locator를 직접 자르지 않지만 memory evidence/대화를 먼저 제거하고, unified evidence가 큰 경우 축소하지 못한 채 `focus_model_context_limit`으로 hard-fail할 수 있다.

## 검증 범위와 방법
- 정적 감사 전용. 제품/스크립트 수정 0, Gradle 0, 서버 재시작 0, live API 0, secret/git write 0.
- 입력 문서: `docs/ops/adaptive-arch-20261206/CAMPAIGN.md`, `var/adaptive-arch-20261206/baseline/history_and_session_baseline.json`, 공통 brief 규칙.
- 라우팅 명령: `python -B scripts/demo1_vibe_skill_router.py resolve "audit DynamicContextCompressor composeForPrompt and ChatConversationContext fitting evidence-only write worker report"` -> exit 0.
- 기계판독 요약: `var/adaptive-arch-20261206/workers/d12-context-compressor-anchor-guard/summary.json`.

## 핵심 근거

| 질문 | 판정 | 검증된 근거 |
|---|---|---|
| compression이 citable locator를 strip 하는가 | **대부분 아니오, 단 후보 집합 축소 위험** | `prepareForPrompt`/rebuild는 metadata를 복사하고 `_nova.origHash`, `_nova.compressed`를 남긴다(`DynamicContextCompressor.java:883-923`, `1962-1984`). source header는 보존 시도된다(`2100-2107`). ChatWorkflow는 모든 citable web passage 소실, distinct locator 2 미만 하락, graph passage 전멸이면 원본으로 fallback한다(`ChatWorkflow.java:3543-3558`). |
| 그럼에도 locator 관련 실패가 남는가 | **예** | strict citation 기본값은 3이다(`RagEvidenceAttributionService.java:1149-1170`). 반면 retrieval compression과 AnchorProbe는 host당 2개 cap을 각각 둔다(`DynamicContextCompressor.java:526-543`, `AnchorProbeHandler.java:30-34`, `534-566`). 같은 official host의 distinct 문서 3개가 필요하면 2개만 남을 수 있고, ChatWorkflow fallback은 2 미만일 때만 동작한다(`ChatWorkflow.java:3545-3553`). |
| entity 문장 손실 가능한가 | **예** | 일반 문서가 `maxChars`를 넘으면 anchor 주변 window/문장 또는 head+tail만 남긴다(`DynamicContextCompressor.java:2090-2156`). 가운데 문장과 인접 qualifier는 보장이 없다. verifier는 이 압축 텍스트로 entity validation, meta-check, coverage/claim verification을 수행한다(`FactVerifierService.java:695-775`, `859-947`, `1143-1210`). |
| counterexample 문장/후보 손실 가능한가 | **예** | baseline selector만 `relation_direction=REFUTE` 후보를 우선 포함한다(`DynamicContextCompressor.java:791-827`). Spread probe는 bucket seeding 후 similarity/authority/diversity 점수로 채우고 REFUTE 분기가 없다(`AnchorProbeHandler.java:241-307`, `569-596`). 동일 문서 안의 반례 문장은 trim 단계에서 사라질 수 있다. |
| verifier/promotion은 원본을 다시 보는가 | **아니오, 압축본 기준** | compression 후 `promptWebDocs`/`promptVectorDocs`가 promotion에 들어간다(`ChatWorkflow.java:3534-3559`, `3716-3774`). promotion은 현재 text로 coverage/citation gate를 적용한다(`RagEvidenceAttributionService.java:368-397`, `513-530`, `553-568`). verifier context도 같은 docs에서 만들고 다시 8 rows/8000 chars/row 1200 chars로 제한한다(`ChatWorkflow.java:8216-8335`, `8392-8400`). |

## 중요한 정적 counterexample

`AdaptiveArchitectureUpgradeRegressionTest`는 `maxDocs=2`, `maxContents=2`에서 REFUTE가 top-2에 남는 것을 요구한다(`src/test/java/com/example/lms/service/AdaptiveArchitectureUpgradeRegressionTest.java:402-434`). 그러나 `composeForPrompt`는 keepN=2로 baseline을 만들더라도 AnchorProbe에 위임하고(`DynamicContextCompressor.java:320-340`), Spread 기본값은 `spreadProbeFinalMinDocs=3`, `spreadProbeFinalMaxDocs=5`이다(`NovaOrchestrationProperties.java:147-154`). 입력 3개가 모두 남는 정적 경로가 가능하므로 probe가 composer budget을 재정의할 수 있다. 실행 검증은 하지 않았으므로 **dynamic reproduction NOT_RUN**.

## 6-way 분류 요약

| 분류 | 메커니즘 | 이유 |
|---|---|---|
| KEEP | compose fail-soft/original-return; metadata/locator carry; exact same-locator dedupe; ChatConversationContext constructor bounds | 원본 반환과 locator/provenance 보존, exact passage identity, server-owned byte cap은 유지 가치가 있다(`DynamicContextCompressor.java:286-313`, `842-864`, `ChatConversationContext.java:45-58`). |
| REFINE | trimEvidence, REFUTE slot, Anchor/Spread probe, dynamic gate, ChatWorkflow lineage fallback, promotion/verifier evidence binding, memory compression, ChatConversationContext.fit | 현재 메커니즘은 유효하나 entity/qualifier/REFUTE/strict-citation invariant과 receipts가 부족하다. |
| CONSOLIDATE | retrieval-time compression + prompt-time compose; duplicated host caps | `RagCompressionAspect`가 먼저 trim/stamp하고(`RagCompressionAspect.java:67-90`, `113-162`), `composeForPrompt`는 compressed 표시를 보면 재trim하지 않는다(`DynamicContextCompressor.java:895-904`). owner가 둘이라 복구 불가능한 손실이 먼저 발생할 수 있다. |
| DECOUPLE | verifier 원본-passage binding | compressed prompt view와 verifier evidence를 완전히 분리하지 않으면 generation/verification 일관성은 있지만 원문 회복이 불가능하다. 현재는 교체보다 분리 설계가 적합하다. |
| REPLACE | 없음(이번 범위) | 압축기 전체를 대체할 근거보다 ownership/invariant 보강 근거가 더 강하다. |
| RETIRE_CANDIDATE | 없음(이번 범위) | legacy 중복 압축은 통합 대상이지 즉시 retirement를 입증하지 못했다. |

## 설계 비교

| 항 | 현재 설계 | 목표 설계 |
|---|---|---|
| 압축 ownership | retrieval aspect가 먼저 자르고 prompt composer가 다시 선택한다. | prompt-evidence boundary 하나가 selection/excerpt packing을 소유하고 retrieval은 dedupe/랭킹만 한다. |
| locator 보호 | retained doc metadata와 일부 fallback은 있다. | active citation floor, relation direction, same-host distinct locator, per-locator passage cardinality까지 typed receipt로 검사한다. |
| counterexample/entity | REFUTE slot은 baseline에만 있고 문장 단위 qualifier 보장이 없다. | REFUTE/negation/version/entity span을 sentence-pack invariant로 두고 각 probe/dedupe 후에도 검증한다. |
| verification | compressed view를 그대로 verifier에 전달한다. | locator+origHash로 원본 passage를 verifier에 bind하고 compressed text는 prompt view로만 사용한다. |
| conversation fit | memory evidence부터 제거하고 evidence 자체는 줄이지 못하면 예외. | evidence budget owner가 unified evidence도 축소하고 eviction receipt/degraded mode를 남긴다. |

## NOT_RUN
- Gradle compile/test: **NOT_RUN** — analysis/evidence mode에서 금지.
- 서버 재시작, live `/chat`, browser probe: **NOT_RUN**.
- 실제 유료/무료 provider API 호출: **NOT_RUN**.
- `.env`/`.secrets`/`auth.json` 읽기: **NOT_RUN**.
- git write: **NOT_RUN**.
- 위 static counterexample의 실행 재현: **NOT_RUN**.

세부 machine-readable finding 15건은 `var/adaptive-arch-20261206/workers/d12-context-compressor-anchor-guard/summary.json`에 있다.
