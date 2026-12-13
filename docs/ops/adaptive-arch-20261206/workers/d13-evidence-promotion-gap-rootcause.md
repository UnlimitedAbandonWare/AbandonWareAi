# D13 — PROMOTION_EVIDENCE_GAP 근본 원인 진단

## 결론(3줄 이내)

1. 첫 단절은 최종 검증/공개가 아니라 승격 단계다: 상세 영수증은 적격 locator와 필터 통과 후보가 각각 1개인데도 `evidenceGatePassed=false`, `citationGateMinPassed=false`, `promotedCount=0`을 기록한다. [영수증:61-72](C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/agy-campaigns/agy-codex-chat-w2-20261206/live-rag-graphrag-18180-proof.json:61)
2. 직접 원인은 ①집합 단위 lexical coverage hard gate, ②locator provenance/explicitSource 모순, ③도메인·공식 출처 중복 필터, ④citation 최소값의 승격 내부 hard gate다.
3. 안전한 수정은 인용 안전 경계를 유지하면서 “후보별 citable 자격”과 “답변 공개용 corroboration 정책”을 분리하는 것이다.

## 검증된 런타임 사실

- W2 DEV 턴은 `retrievedCount=3`, `promptEvidenceCount=3`, `promptCitableCount=0`, `finalPublicCount=0`, `verdict=PROMOTION_EVIDENCE_GAP`, `firstBrokenStage=PROMOTION`이다. [live-w2-dev-receipt.json:74](C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/agy-campaigns/agy-codex-chat-w2-20261206/live-w2-dev-receipt.json:74), [:76-80](C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/agy-campaigns/agy-codex-chat-w2-20261206/live-w2-dev-receipt.json:76), [:85](C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/agy-campaigns/agy-codex-chat-w2-20261206/live-w2-dev-receipt.json:85)
- 상세 18180 영수증은 `candidateCount=1`, `citableLocatorCount=1`, `filteredCandidateCount=1`, `filteredDistinctLocatorCount=1`이므로 이 사례에서는 locator admission과 named/anchor 필터를 통과한 후보가 있었다. 그러나 `promotedCount=0`, `citationMin=2`, `evidenceGatePassed=false`, `citationGateMinPassed=false`, `citationGateSoftPassed=true`, `disabledReason=evidence_gate_blocked`다. [live-rag-graphrag-18180-proof.json:60-72](C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/agy-campaigns/agy-codex-chat-w2-20261206/live-rag-graphrag-18180-proof.json:60)
- UAW 공개 두 턴은 각각 `prompt.webCount=5`지만 `prompt.citableEvidenceCount=0`, `rag.evidence.promotion.promotedCount=0`, `finalAnswer.publicEvidenceCount=0`이다. [턴1:42-54](C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/uaw-followup-20261129-public-receipt.json:42), [턴2:142-154](C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/uaw-followup-20261129-public-receipt.json:142)
- 컨트롤러 판정식 자체는 `retrievedCount>0 && promptEvidenceCount>0 && promotedCitableCount==0 && finalCount==0`을 promotion gap으로 정의한다. [ChatApiController.java:7196-7198](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/api/ChatApiController.java:7196), [7241](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/api/ChatApiController.java:7241)

## 정확한 드롭 게이트

### 1. Locator admission과 provenance 모순

- 승격 후보는 `locatorKey(metadata)!=null`이어야 한다. locator는 attachment, source URL, filePath 순으로 인정된다. [RagEvidenceAttributionService.java:1220-1226](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:1220), [1495-1512](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:1495)
- 명시 metadata URL이 `sanitizePublicUrl`에서 거절되면 본문 URL fallback으로 대체하지 않는다. query는 소수의 id 계열 키만 허용하고 알 수 없는 query는 fail-closed다. [796-802](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:796), [1838-1895](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:1838), [1903-1926](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:1903)
- 그런데 본문 URL fallback으로 locator를 얻은 WEB 후보는 `explicitSource=false`로 생성되고, dynamic anchor 판정은 WEB + `!explicitSource`를 즉시 거절한다. pre-prompt의 `hasCitableWebPassage`는 같은 fallback locator를 citable로 보기 때문에 파이프라인 내부 판정이 어긋난다. [764-781](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:764), [1346-1348](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:1346), [ChatWorkflow.java:9861-9863](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:9861)

### 2. Dynamic anchor hard prefilter

- dynamic route에서는 evidence gate 이전에 `sharesCoverageAnchor` 또는 Korean identity exact match로 `relevant`를 hard-filter한다. 여기서 빠진 후보는 coverage 계산 자체에 들어가지 않는다. [RagEvidenceAttributionService.java:359-383](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:359)
- identity anchor가 있는데 매칭 결과가 비면 `evidencePassed=false`로 고정된다. [372-385](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:372), [422-425](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:422)

### 3. Lexical EvidenceGate — 상세 영수증의 첫 실패

- `EvidenceGate`의 domain overload는 domain을 실제로 사용하지 않고 일반 coverage로 위임한다. coverage는 채널 최대값만 쓰고 합산하지 않으며, 각 evidence 문자열 안에서 최소 2개 질문 토큰 hit가 있어야 점수로 인정한다. [EvidenceGate.java:83-84](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/guard/EvidenceGate.java:83), [118-122](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/guard/EvidenceGate.java:118), [149-150](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/guard/EvidenceGate.java:149), [414-454](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/guard/EvidenceGate.java:414)
- `RagEvidenceAttributionService`는 이 boolean 하나를 후보 전체에 적용하고, 최종 승격도 `filteredCandidates` 전체 또는 0이다. 후보별 부분 승격이 없다. [RagEvidenceAttributionService.java:434-445](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:434), [553-556](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:553)
- ChatWorkflow는 보통 원래 사용자 질문이 아니라 rewritten/final query 또는 publisherCoverageQuestion으로 승격한다. 원문 anchor와 rewritten anchor가 어긋나면 유효 passage가 lexical miss로 떨어질 수 있다. [ChatWorkflow.java:3724-3749](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:3724), [8147-8153](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:8147)

### 4. Citation 최소값 hard gate

- `citationGateSoftPassed`와 별도로 `sources.size() >= citationMin`을 다시 검사한다. 상세 영수증은 고유 locator 1개, `citationMin=2`라서 soft pass와 무관하게 `citationGateMinPassed=false`다. [RagEvidenceAttributionService.java:513-514](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:513), [영수증:67-71](C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/agy-campaigns/agy-codex-chat-w2-20261206/live-rag-graphrag-18180-proof.json:67)
- 현재 reason 선택은 evidence 실패를 citation 실패보다 먼저 기록해 두 실패가 동시에 있어도 `evidence_gate_blocked`만 남긴다. [RagEvidenceAttributionService.java:523-530](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:523)
- `CitationGate` 자체는 count=0이면 WARN/pass인데 0<count<min이면 logOnly=false에서 DEGRADE/false가 되는 inversion이 있다. `application-patch.properties`는 log-only=true를 선언하지만 활성 프로필/런타임 적용은 이번 분석에서 NOT_RUN이다. [CitationGate.java:43-57](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/guard/CitationGate.java:43), [74-77](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/guard/CitationGate.java:74), [application-patch.properties:11](C:/AbandonWare/demo-1/demo-1/src/main/resources/application-patch.properties:11), [application.yml:9](C:/AbandonWare/demo-1/demo-1/src/main/resources/application.yml:9)

### 5. 도메인·공식 출처 필터 중복

- pre-prompt는 strict official/allowed-domain heuristic으로 Content를 비우고, request/profile hard policy로 다시 거른다. [ChatWorkflow.java:12856-12878](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:12856), [12881-12944](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:12881)
- promotion 내부에도 Java/NASA/named-official 필터가 있고, post-promotion에서 metadata를 같은 heuristic으로 다시 거른다. [RagEvidenceAttributionService.java:1454-1488](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:1454), [ChatWorkflow.java:13030-13059](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:13030)
- named official 판정은 hardcoded OpenAI/Supabase 도메인과 문자열 heuristic에 의존한다. 유효한 대체 공식 locator를 배제하거나 source diversity를 줄여 citationMin 실패를 간접 유발할 수 있다. [ChatWorkflow.java:13707-13825](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:13707), [RagEvidenceAttributionService.java:1564-1573](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:1564)

### 6. Workflow 복구 한계

- promotion 호출부의 `catch (Throwable)`는 모든 결과를 `callerFailure`와 empty evidence로 치환한다. [ChatWorkflow.java:3776-3780](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:3776)
- `maybeSearchCitableAlias`는 evidence/citation gate 공백이 있어도 alias 또는 release-note provenance가 없으면 시작하지 않고, low-risk domain이 아니면 막힌다. 기존 후보의 zero-network 재승격이 첫 복구로 없다. [ChatWorkflow.java:10820-10830](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:10820), [10939-10973](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:10939)

## 설계 비교

| 현재 | 안전한 목표 설계 |
|---|---|
| locator를 가진 후보도 query anchor hard-drop 후 집합 coverage boolean 하나로 전체 승격/전체 0 | 후보별 `locatorState`, `anchorScore`, `coverageScore`, `firstRejectReason`, `promotionEligible`를 기록하고 적격 후보만 부분 승격 |
| 본문 URL fallback locator는 pre-prompt에서는 citable, promotion dynamic anchor에서는 explicitSource가 아니라서 거절 | retrieval/compression에서 검증된 URL을 structured metadata로 승격하고 `locatorProvenance=metadata/body/none`를 유지; 고위험·공식 요청에서만 stricter provenance 요구 |
| `citationMin` 미달이면 유효한 단일 source metadata도 0개 | promotion은 적격 evidence를 유지하고 `corroborationSatisfied=false`만 표시; strict/high-risk/명시 다중 출처 요청은 release 단계가 hold 또는 제한 답변을 결정 |
| official/domain 판정이 pre-prompt, promotion, post-promotion에 중복 | single `SourceRequirementPolicy`가 query scope/authority/domain verdict를 한 번 계산하고 모든 층이 verdict id를 소비 |
| alias 네트워크 복구가 있어도 기존 후보 재평가가 없음 | 첫 복구는 zero-network repromotion, 네트워크는 run-global single-pass token을 쓰는 마지막 수단 |

## 권장 분류

- KEEP: unsafe/non-public locator fail-closed 경계, PromptBuilder의 citable metadata/background 분리.
- REFINE: URL provenance와 rejection telemetry, dynamic anchor hard-drop, catch-all 예외 경계, alias recovery, terminal lineage의 exact zero/missing 구분.
- CONSOLIDATE: CitationGate 계약, official/domain 필터, Java/NASA/version/identity 특수 규칙.
- DECOUPLE: citation 최소값/corroboration 정책을 per-candidate citability에서 분리.
- REPLACE: collection-level lexical EvidenceGate를 promotion admission으로 쓰는 방식.
- RETIRE_CANDIDATE: 이번 정적 범위에서 완전 폐기를 증명된 메커니즘은 없음.

## NOT_RUN

- 라이브 턴의 raw query token과 후보별 lexical miss: 영수증에는 hash/count만 있고 raw candidate text와 per-candidate gate verdict가 없다. 분석 전용 모드라 live server/paid provider를 호출하지 않았다.
- Gradle compile/test: 브리프가 analysis/evidence mode에서 금지했고 제품 소스 변경이 없다.
- `application-patch.properties`의 실제 런타임 활성 여부: 기본 `application.yml` import에는 없고 환경/프로세스를 재시작해 확인하지 않았다.
- 18180/18190 신규 라이브 검증: 서버 재시작·유료 API 금지 조건 때문에 기존 영수증만 재사용했다.

기계 판독 요약은 `var/adaptive-arch-20261206/workers/d13-evidence-promotion-gap-rootcause/summary.json`에 있다.
