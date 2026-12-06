# W2-D12 GraphRAG Relation Reasoning & Support/Refute Synergy Audit

생성 / generated: `2026-12-06 10:10:24 KST` (`2026-12-06T01:10:24Z`) · machine-readable companion: `var/codex-chat-poc/wave2/w2-d12-graphrag-relation-synergy/findings.json`.
Base requested by the brief: `codex/owned-runtime-browser-restart @ d325a1e2d00e7c45226ed7c455a543ad4feda6a7`. This is a **read-only static audit of the live working tree**. No product source, secret, git, external API, Gradle or runtime mutation was performed.

> 동시성 주의 / concurrency note: `ChatRelationEvidenceStep.java`, `ChatWorkflow.java`, `ChatApiController.java`는 감사 중인 `2026-12-06 10:05:31 KST`에 다른 작업자가 이미 갱신한 바이트였다. 아래 판정은 `findings.json`의 SHA-256 스냅샷 기준이다. 특히 `ChatRelationEvidenceStep.java`는 현재 `relation_graph=true`, `retrieval_source=relation_graph`를 이미 포함하지만 계약 불일치가 남아 있다.

## 1. 결론 / Conclusion

**KO.** 목표 “relation-expanded official evidence가 explicit graph provenance를 `rag.attribution.contributingLanes`와 최종 답변 검증까지 운반한다”는 현재 **충족되지 않음(NOT_SATISFIED)**이다. 공식 호스트 제한·병행 support/refute 검색·취소/예산 가드는 구현돼 있지만, provenance 계약이 끊긴다. 핵심 원인은 expansion 결과가 `retrieval_source=relation_graph`를 쓰는 반면 canonical detector는 `retrieval_source=kg` 또는 `graphPath`만 인정한다는 점이다. 따라서 production lane derivation은 relation 결과를 `GRAPH_RAG`로 확정하지 못하고 `provider=brave`의 일반 `LEGACY_WEB` 경로로 분류할 수 있다.

**EN.** The goal is **not satisfied** in the audited bytes. Official-host scoping, bounded concurrent support/refute retrieval and cancellation/budget guards are real, but provenance does not survive as an explicit machine contract. The expansion lane now emits `retrieval_source=relation_graph`; the canonical detector only accepts `retrieval_source=kg` or `graphPath`. As a result, relation-expanded web evidence is not deterministically visible as `GRAPH_RAG` in `rag.attribution.contributingLanes`, nor is it explicitly represented in final-answer verification.

## 2. 입력 고정 / Input pinning

| Input | SHA-256 / lines | Notes |
|---|---|---|
| `main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationEvidenceStep.java` | `c0a9b59f69c9166d638c1ad6f774939fe85a860dc41f7b715a52af0f0b969e11` / 272 | live bytes at `2026-12-06T10:05:31.202+09:00` |
| `main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationReasoning.java` | `f6c4d98287a1d33b8d799fa1316f6abdcab0c82abd33a44b99100ba715039d4e` / 376 | primary reasoning model |
| `main/java/com/example/lms/service/ChatWorkflow.java` | `f467ced7a573ba86396c8fd6b710b785e3ae96693c94d046caee8dea99150dc1` / 19419 | integration, lanes, verifier context |
| `main/java/com/example/lms/api/ChatApiController.java` | `8b4067d877253b716a59fe5fbedb831b6ce6f219936ce207ffcbaa11c03acc0e` / 8290 | terminal lineage receipt |
| `main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java` | `36645911bfca16952cdba993c4d8a614c50791a8826d2da13bdeed3fbffbb05e` / 1927 | promotion + canonical graph detector |
| `main/java/com/example/lms/service/FactVerifierService.java` | `b9190f410946bf648bbaa67be69ca2e9639b658bbb27e809ef260c5aedc42621` / 3247 | final verification semantics |

Wave 1 reuse: D06 already separated seeded KG retrieval from this paired relation lane and warned that `rag.lineage.graphRetrievedCount` measures net relation WEB additions while lane attribution must be checked separately (`docs/ops/codex-chat-engine-20261206/workers/d06-rag-graphrag-evidence-lineage.md:13`, `:40`, `:48`). The final campaign report likewise claims graph-drop detection but leaves provenance interpretation to lane receipts (`docs/ops/codex-chat-engine-20261206/FINAL_CAMPAIGN_REPORT.md:40`, `:130`).

## 3. 확인된 강점 / Verified strengths

1. **검색은 bounded concurrent pair다.** `expand`는 privacy/sensitive/rate-limit/input/budget/Brave 상태를 먼저 검사하고 support/refute를 동시에 제출하며, finally에서 deadline과 future를 취소하고 search millis를 기록한다 (`ChatRelationEvidenceStep.java:70-113`). pair admission은 두 개의 독립 direction을 한 envelope에서 함께 승인한다 (`SelfAskSearchBudget.java:91-106`).
2. **공식/public locator 게이트는 강하다.** 결과는 exact HTTPS host, no query/fragment/userinfo/port, sanitizer 통과, 40자 이상 본문 조건을 만족해야 하며 expansion 후 request-scope official filter를 다시 통과한다 (`ChatRelationEvidenceStep.java:201-218`, `:257-270`; `ChatWorkflow.java:3497-3505`, `:12817-12831`).
3. **public receipt schema는 GRAPH_RAG를 이미 허용한다.** `CONTRIBUTING_LANES`는 `GRAPH_RAG`를 포함하고 `rag.attribution.contributingLanes`는 허용 목록 기반으로 encode된다 (`AnswerExecutionTrace.java:91-92`, `:182`, `:926-929`). 따라서 문제는 스키마 부재가 아니라 production provenance 부재/불일치다.

## 4. End-to-end provenance trace / 종단 provenance 추적

| Stage | Evidence | 판정 / judgment |
|---|---|---|
| gap detection | `ChatRelationEvidenceStep.java:81-88`; `ChatRelationReasoning.java:353-357` | `WEB-WEB` `OPEN_LINK`, `TWO_HOP`, `POTENTIAL_CONFLICT`에서만 후속 검색이 시작된다. |
| pair execution | `ChatRelationEvidenceStep.java:97-104` | support/refute는 실행되지만 `merge(input, positive.documents(), negative.documents())` 시점에 direction이 사라진다. |
| content creation | `ChatRelationEvidenceStep.java:201-218` | 현재 bytes는 `relation_graph=true`, `retrieval_source=relation_graph`를 추가하지만 direction, seed edge, expansion ID, query-pair hash, `graphPath`는 없다. |
| promotion | `RagEvidenceAttributionService.java:739-755` | `webDocs`는 모두 `kind=WEB`/W marker 후보다. `KG` kind conversion은 vector input + recognized graph metadata에만 적용된다. |
| lane derivation | `ChatWorkflow.java:12100-12147` | `isGraphPassage(doc)`면 `GRAPH_RAG`가 되지만, 아니면 `provider=brave`는 `LEGACY_WEB` 경로로 분류된다. |
| graph detector | `RagEvidenceAttributionService.java:1373-1375`; `ChatWorkflow.java:11922-11923` | canonical detector는 `retrieval_source=kg` 또는 `graphPath`만 인정한다. `relation_graph`는 인정하지 않는다. |
| verifier context | `ChatWorkflow.java:3949-3957`, `:8186-8188`, `:8236-8243` | verifier는 WEB/VECTOR/LOCAL excerpt rows를 본다. relation provenance 컬럼이나 direction label은 없다. |
| terminal receipt | `ChatApiController.java:7177-7184`, `:7211-7219` | `graph_prepared`만으로 `graphLaneDelivered`가 true가 될 수 있고 `graphDeliveredCount`는 exact final markers가 아니라 proxy 계산이다. |

## 5. Findings / 발견

### W2D12-F1 — HIGH: graph provenance contract mismatch

`asContent`는 현재 `relation_graph=true`, `retrieval_source=relation_graph`를 쓴다 (`ChatRelationEvidenceStep.java:211-218`). 그러나 `RagEvidenceAttributionService.isGraphEvidence`는 `retrieval_source=kg` 또는 nonblank `graphPath`만 true로 본다 (`RagEvidenceAttributionService.java:1373-1375`). `ChatWorkflow.isGraphPassage`는 이 detector를 그대로 사용하며 (`ChatWorkflow.java:11922-11923`), true일 때만 `GRAPH_RAG` lane을 추가한다 (`ChatWorkflow.java:12108-12110`).

결과적으로 relation-only Brave evidence는 canonical detector를 통과하지 못하므로 일반 `LEGACY_WEB` 분류에 빠질 수 있다 (`ChatWorkflow.java:12132-12147`). 이는 `graphRetrievedCount > 0`인 턴에서도 `rag.attribution.contributingLanes`가 `GRAPH_RAG`를 포함하지 않는 대표 경로다.

**Required / 필요:** 하나의 canonical contract로 통일한다. `graphPath`/`retrieval_source=kg` + 별도 relation subtype을 쓰거나, `relation_graph`를 detector와 downstream auditor가 명시적으로 인정하게 한다. boolean `relation_graph`만으로 암묵적 처리를 하면 안 된다.

### W2D12-F2 — HIGH: support/refute direction and seed edge are dropped

`Direction` 레코드는 outcome과 documents만 가진다 (`ChatRelationEvidenceStep.java:49-51`). 실행 후 호출은 `merge(input, positive.documents(), negative.documents())`로 bare list만 넘긴다 (`:97-104`). `asContent` metadata에는 direction, triggering edge receipt, seed marker pair, expansion ID, host/topic hash 또는 query-pair hash가 없다 (`:211-218`). merge는 URL/text dedupe 후 원본 뒤에 추가할 뿐이다 (`:221-240`).

따라서 downstream은 어떤 문서가 support인지 refute인지, 어떤 `OPEN_LINK`/`TWO_HOP`/`POTENTIAL_CONFLICT` 때문에 검색됐는지 알 수 없다. “두 direction이 모두 기여했는가?”라는 synergy 질문을 evidence 단위로 감사할 수 없다.

**Required / 필요:** 각 admitted `Content`에 `direction=SUPPORT|REFUTE`, seed edge receipt, seed marker(s), expansion ID, redacted host/topic/query-pair hash를 넣고 compression/promotion diagnostics까지 유지한다.

### W2D12-F3 — HIGH: final verification receives ordinary-web context, not graph provenance, and can miss late additions

Verifier context는 promotion 이후 `promptWebDocs/promptVectorDocs/promptLocalDocs/citableEvidence`로 생성된다 (`ChatWorkflow.java:3949-3957`). WEB rows는 unambiguous citation binding이면 `[Wn] URL` header를 받지만 graph lane/direction은 표기되지 않는다 (`ChatWorkflow.java:8236-8243`). rows는 8개 또는 8000자에서 종료되고 (`:8283-8299`), relation 결과는 originals 뒤에 append된다 (`ChatRelationEvidenceStep.java:229-237`). 일반 verify 경로는 마지막에 context 문자열 중심으로 호출된다 (`ChatWorkflow.java:5751-5757`).

FactVerifier의 correction prompt는 “WEB/VECTOR/LOCAL labels are not source IDs”라고 명시하고, pairing/synergy 주장은 context 내 explicit synergy cue를 요구한다 (`FactVerifierService.java:239-248`). 따라서 relation passage가 cap 안에 들어가도 ordinary web text로만 검증될 뿐 provenance 자체는 검증되지 않고, cap 밖이면 최종 검증 입력에 아예 없을 수 있다.

**Required / 필요:** verifier budget 안에 relation-expanded citation을 우선 배치하거나 bounded support/refute subsection을 reserved 한다. row header에 redacted `GRAPH_RELATION`/direction/marker를 포함하고, verifier input에 실제 포함된 relation marker 목록을 trace해야 한다.

### W2D12-F4 — MEDIUM: terminal graph delivery count is a proxy, not exact evidence provenance

Terminal logic은 `graphRetrievedCount` fallback으로 relation node presence를 사용하고 (`ChatApiController.java:7162-7164`), `graphLaneDelivered`를 lanes의 GRAPH/KG 문자열 **또는** `relationReasoning.status=graph_prepared`로 판정한다 (`:7177-7181`). `graphDeliveredCount`는 `min(finalCount, max(1, graphRetrievedCount))`다 (`:7182`). 이는 exact final public markers와 graph provenance의 join이 아니다. receipt에는 이 count와 drop flag가 그대로 기록된다 (`:7211-7219`).

따라서 final answer가 relation-expanded 문서를 실제로 공개하지 않았어도 `graph_prepared`가 있으면 delivered로 보일 수 있고, count는 실제 relation-expanded 공개 marker 수가 아니다.

**Required / 필요:** `graphDeliveredCount`는 finalPublicEvidence marker ↔ promotion/candidate provenance join으로 계산한다. `graph_prepared`는 reasoning telemetry로만 취급하고 evidence delivery proof로 쓰지 않는다.

### W2D12-F5 — MEDIUM: relation graph model cannot express expansion provenance

`Origin`은 `USER_SCENARIO`, `PRIOR_USER_SCENARIO`, `WEB`, `VECTOR`, `LOCAL_DOC`뿐이다 (`ChatRelationReasoning.java:76`). Node는 citation metadata를 가지지만 graph-expansion 플래그는 없다 (`:97-101`). `promptData()`는 node id와 broad origin, date와 edge receipt만 출력한다 (`:334-345`). `publish`는 visible count와 최대 4개 connection receipt/hypothesis만 기록한다 (`:359-375`). `StandardPromptBuilder`의 citable metadata도 kind/title/source/filePath/attachment/lines/confidence를 렌더링하지만 retrieval lane/direction은 없다 (`StandardPromptBuilder.java:581-630`).

결과적으로 generation prompt와 public trace는 “원래 검색된 official WEB”와 “graph gap을 닫기 위해 추가된 official WEB”를 구분하지 못한다.

**Required / 필요:** public citation `kind=WEB`는 유지하되 별도 provenance dimension(`retrievalLane=GRAPH_RELATION`, direction, seedEdge, expansionId)을 internal metadata와 redacted trace rows에 추가한다. provenance가 factual authority를 의미한다고 모델에게 암시하면 안 된다.

### W2D12-F6 — MEDIUM: test chain does not close provenance → lane → verifier → receipt

현재 inspected tests는 query construction과 host rejection (`ChatRelationEvidenceStepTest.java:35-58`), concurrency/outcome receipt (`:72-112`), relation edge visibility filtering (`ChatRelationReasoningTest.java:64-87`)을 검증한다. 그러나 `contributingLanes` 테스트는 reflection helper 중심이며 (`ChatWorkflowContributingLanesAndStreamingTest.java:281-304`), controller test는 production lane derivation이 아니라 manually supplied lanes로 healthy/dropped cases를 본다 (`CodexExecutionEngineIntegrationTest.java:255-305`).

**Required / 필요:** focused chain test 1개를 추가한다: synthetic relation-expanded `Content` 생성 → promotion → `contributingLanes` → verifier context → terminal trace. exact marker, `GRAPH_RAG`, direction metadata, verifier inclusion, exact `graphDeliveredCount`를 assert해야 한다.

## 6. 구현 수락 계약 제안 / Proposed implementation acceptance contract

이 보고서는 read-only audit이므로 product source를 수정하지 않았다. 후속 구현은 최소 다음 조건을 만족해야 한다.

1. relation-expanded `Content`가 URL/host validation을 약화하지 않으면서 canonical graph-provenance detector에 인식된다.
2. final visible citation 중 하나라도 relation expansion provenance를 가지면 `rag.attribution.contributingLanes`에 `GRAPH_RAG`가 포함된다. `LEGACY_WEB`은 provider provenance로 함께 있을 수 있지만 graph lane를 대체하지 못한다.
3. verifier input은 bounded context 안에 relation-expanded marker와 direction을 명시하고, 어떤 marker가 실제로 verification에 들어갔는지 trace한다.
4. `graphDeliveredCount`는 proxy가 아니라 final public evidence marker와 relation-expanded provenance의 exact join count다.
5. public receipt는 redacted provenance labels/hashes만 노출하고 raw query, secret, raw private text는 노출하지 않는다.

## 7. Verification performed / 수행 검증

| Check | Result | Evidence |
|---|---|---|
| Product source writes | `0` | audit-only brief; writes limited to this report and companion JSON |
| External API / Brave calls | `0` | offline static audit |
| Secret reads | `0` | no `.env`, secret, token or credential file opened |
| Git writes | `0` | no add/commit/push/reset/checkout |
| Gradle / Java tests | `NOT_RUN` | no product source changed; brief asks audit artifacts only |
| Live 18180/browser verification | `NOT_RUN` | no runtime or deployment mutation in scope |
| Wave 1 reuse | `DONE` | `d06-rag-graphrag-evidence-lineage.md:13`, `:40`, `:48`; `FINAL_CAMPAIGN_REPORT.md:40`, `:130` |

최종 판정 / final verdict: **implementation goal NOT_SATISFIED; audit COMPLETE with six confirmed findings.**
