# Group C-2 — HybridRetriever / weighted RRF / diversity audit

## 결론 (3 lines)
1. 활성 `/chat` 초기 근거 경로는 BM25 lane 없이 `web/vector/kg`를 융합하므로 “BM25+Vector 균형”은 성립하지 않는다. 가중치 이름(`ce/bm25/sem`)과 실제 lane(`web/vector/kg`)도 어긋난다.
2. plain RRF와 `ChatRerankStep`의 보호 복원은 KEEP이지만, weighted RRF의 URL-only identity와 compression은 같은 URL 상반 passage/반례를 먼저 잃게 할 수 있다.
3. URL 메타데이터 생존은 비교적 강하나 generic `sourceId/locator`는 attachment 외 prompt first-class가 아니다. BM25 오케스트레이터와 중복 HybridRetriever는 CONSOLIDATE가 필요하다.

## 범위와 방법
- 분석 전용이다. 제품/스크립트 수정, Gradle, 서버 재시작, 유료 API 호출, `.env`/secret 접근, git write를 하지 않았다.
- 감사 대상: `main/java/com/example/lms/service/rag/HybridRetriever.java`, `WeightedReciprocalRankFuser.java`, `ChatRerankStep.java`.
- 종단 판정에 필요한 인접 증거만 추가로 읽었다: `DynamicRetrievalHandlerChain`, `UnifiedRagOrchestrator`, 중복 integrations `HybridRetriever`, `DynamicContextCompressor`, `RagEvidenceAttributionService`, `StandardPromptBuilder`.
- 기계 판독용 상세는 `var/adaptive-arch-20261206/workers/d10-hybrid-retriever-rrf-diversity/summary.json:1`에 있다.

## 1. 검증된 실행 경로와 BM25+Vector 균형

| 질문 | 판정 | 근거 |
|---|---|---|
| `/chat`가 어느 retriever를 쓰는가 | `ChatWorkflow`는 초기 evidence를 `ChatInitialEvidencePipeline`으로 만들고 hybrid lambda는 `hybridRetriever.retrieveAll(...)`을 호출한다. | `main/java/com/example/lms/service/ChatWorkflow.java:3092-3098`; `main/java/com/example/lms/service/ChatInitialEvidencePipeline.java:43-85` |
| active fusion lane은 무엇인가 | dynamic chain은 `webRes/vecRes/kgRes`만 positional sources로 만들고 `fuser.fuse`에 넣는다. BM25 lane은 없다. | `DynamicRetrievalHandlerChain.java:834-895`, `924-925` |
| lane 기여 관측은 있는가 | scorecard는 web/vector/kg/selfAsk 입력 수, fused 수, kg retained만 기록한다. BM25 축은 없다. | `DynamicRetrievalHandlerChain.java:1928-1947` |
| BM25 구현이 전혀 없는가 | 아니다. `UnifiedRagOrchestrator`는 `useBm25`, `stage.bm25`, pool 추가, web/vector/bm25/kg 가중치를 갖는다. 그러나 이것은 `/chat` 초기 evidence 경로와 분리돼 있다. | `UnifiedRagOrchestrator.java:2901-2925`, `3007-3044`; 대조 `ChatWorkflow.java:3092-3098` |
| 중복 HybridRetriever | integrations 쪽은 map 결과 기반 local BM25+MMR+optional Tavily RRF다. canonical Content/ContentRetriever 체계와 타입이 다르다. | `com/abandonware/ai/agent/integrations/HybridRetriever.java:19-25`, `50-76`, `161-200` |

**판정:** active `/chat`에서는 BM25+Vector contribution balance가 아니라 web/vector/kg rank contribution만 존재한다. 따라서 lane observability/contract는 **REFINE**, Unified/중복 retriever 구조는 **CONSOLIDATE**다.

## 2. RRF, weight key, diversity

| 메커니즘 | 분류 | 검증된 사실 |
|---|---|---|
| plain `ReciprocalRankFuser` | **KEEP** | rank만 더해 score scale을 섞지 않는다(`ReciprocalRankFuser.java:61-70`). key는 canonical source와 text hash를 함께 써 passage boundary를 유지한다(`93-107`). provenance receipt는 sourceIndex/rank/contribution과 firstAppearanceOrder를 남긴다(`136-210`; 테스트 `RrfScoreBreakdownTest.java:18-48`). |
| `WeightedReciprocalRankFuser` weight key | **DECOUPLE** | 기본 키는 `w_ce/w_bm25/w_sem`이다(`WeightedReciprocalRankFuser.java:45-51`). 그러나 active chain의 index 0/1/2는 web/vector/kg다(`DynamicRetrievalHandlerChain.java:894-895`). 설정이 있으면 `w_bm25`가 실제 vector lane에 적용될 수 있다. |
| weighted identity | **REFINE** | attachment는 `sourceId+revision+locator` 단위로 묶고 revision/location이 다르면 보존한다(`WeightedReciprocalRankFuser.java:360-376`; 테스트 `WeightedRrfAttachmentIdentityTest.java:17-39`). 반면 일반 URL은 본문 hash 없이 metadata URL key를 반환할 수 있어 같은 URL의 서로 다른 passage가 fusion 전에 붕괴할 수 있다(`378-400`). |
| DPP diversity | **REFINE** | chain 내부에서는 `diversityEnabled`, request flag, bean 존재 시 `DppDiversityReranker`를 실행한다(`DynamicRetrievalHandlerChain.java:926-943`). 그러나 `retrieveAll`은 여러 query branch 결과를 모아 다시 fusion할 뿐 최종 outer diversity pass가 없다(`HybridRetriever.java:1857-1944`, `2026-2048`, `2772-2782`). |
| softmax fusion | **RETIRE_CANDIDATE** | 선택 조건은 좁고(`HybridRetriever.java:2728-2751`) 관련성/authority/rank heuristic을 다시 계산해 softmax로 정렬한다(`2788-2870`). canonical RRF provenance 계약과 겹친다. |

## 3. URL/sourceId/locator metadata survival

| 단계 | 판정과 근거 |
|---|---|
| compression | `DynamicContextCompressor`는 원본 metadata를 읽고 URL이 없는 web 후보의 본문 URL을 `url/source`로 복구한다(`DynamicContextCompressor.java:866-880`). 재구성된 `Content`에 metadata map을 그대로 싣는다(`883-922`). locator+sourceId+revision+line 범위로 exact duplicate만 제거한다(`842-863`). |
| compression fallback | ChatWorkflow는 compression 결과가 citable web passage 전부를 잃거나, 2개 이상 distinct locator corroboration을 잃거나, graph passage를 모두 지우면 원본을 유지한다(`ChatWorkflow.java:3537-3559`). |
| promotion | `RagEvidenceAttributionService`는 WEB/VECTOR/LOCAL_DOC 후보를 만들고(`RagEvidenceAttributionService.java:343-345`) URL/filePath/line/attachment metadata를 읽는다(`754-781`). locator key는 attachment `sourceId@revision#locator`, web URL, file path다(`1495-1512`). |
| prompt rendering | `StandardPromptBuilder`는 marker/kind/title/source/filePath와 attachment label을 `CITABLE EVIDENCE METADATA`에 렌더링한다(`StandardPromptBuilder.java:602-608`). |

**판정:** URL survival은 **KEEP**에 가깝다. 그러나 generic `sourceId/locator`는 attachment provenance를 제외하면 `RagEvidenceMetadata`의 first-class 필드가 아니므로 prompt assembly까지의 일반 lineage 보존은 **REFINE**다.

## 4. protected counterexample survival

| 단계 | 판정과 근거 |
|---|---|
| reranker 단계 | `ChatRerankStep`은 updated/conflict 문서를 reranker 입력에서 빼고(`ChatRerankStep.java:231-237`) 우선 복원하며(`260-269`), comparison/identity 앵커도 keepN까지 복원한다(`276-299`). 테스트는 cap 밖 update/conflict 생존(`ChatRerankSameUrlSurvivalTest.java:26-43`)과 noise를 반환한 reranker에서도 identity 생존(`59-70`)을 고정한다. |
| fusion/compression 종단 | weighted fusion은 sameUrl 보호 비트를 모르고 URL-only identity로 묶을 수 있다(`WeightedReciprocalRankFuser.java:378-400`). compressor도 `sameUrlUpdated/sameUrlConflict`를 참조하지 않고 exact locator/text dedupe만 한다(`DynamicContextCompressor.java:842-863`). `mergeVersionAware`는 conflict/update를 보존하지만(`HybridRetrieverSameUrlVersionTest.java:45-61`) 모든 active stage의 공통 contract는 아니다. |

**판정:** reranker 보호 장치는 **KEEP**다. 종단 protected-counterexample contract은 **REFINE**다. fusion에서 먼저 사라진 반례는 reranker가 복원할 수 없다.

## 5. 6-way 분류 요약

- **KEEP**: plain RRF/provenance receipt, `ChatRerankStep` 보호 복원, compressor metadata carry/URL recovery.
- **REFINE**: active lane/BM25 관측, weighted RRF passage-version identity, outer diversity invariant, generic sourceId/locator schema, 종단 반례 보존.
- **CONSOLIDATE**: `UnifiedRagOrchestrator`의 BM25 lane vs active `HybridRetriever.retrieveAll`, 중복 integrations `HybridRetriever` retrieval kernel.
- **DECOUPLE**: positional `w_ce/w_bm25/w_sem`와 실제 web/vector/kg lane.
- **REPLACE**: `HybridRetriever.retrieve(Query)`의 legacy sequential implementation(`HybridRetriever.java:646-733`, `744-877`); interface는 유지하되 canonical retrieveAll lane 계약으로 위임하는 편이 낫다.
- **RETIRE_CANDIDATE**: deprecated `retrieveProgressive` overload(`1021-1027`)와 experimental softmax mode(`2788-2870`).

## 6. 설계 비교

| 축 | 현재 설계 | 목표 설계 |
|---|---|---|
| lane semantics | active chain은 positional web/vector/kg, fuser 설정은 ce/bm25/sem, 진짜 BM25는 별도 orchestrator에 있다. | typed lane descriptor가 lane id, budget, rank source, weight key, provenance를 함께 운반한다. |
| identity/diversity | plain RRF는 passage-aware지만 weighted RRF는 same-URL passage를 붕괴할 수 있고 outer diversity invariant가 없다. | source+locator+version+passage hash를 canonical identity로 하고 최종 diversity/protected quota를 측정한다. |
| metadata lineage | compressor는 raw metadata를 살리지만 promotion은 일반 evidence를 URL/filePath/line 중심으로만 노출한다. | citation authority와 별개로 typed provenance가 retrieval→fusion→compression→prompt까지 생존한다. |
| 반례 보존 | reranker rescue는 강하고 테스트됐지만 fusion/compression은 보호 비트를 모른다. | protected evidence receipt가 stage마다 따라다니고 drop/bypass reason을 남긴다. |

## 7. NOT_RUN

- Gradle compile/test: NOT_RUN — 브리프의 `NO Gradle` 제한.
- 서버 재시작 및 live `/chat` 품질 측정: NOT_RUN — 분석/증거 모드.
- 유료 API 호출: NOT_RUN — 브리프 범위 밖.
- git write/secret read: NOT_RUN — 금지.
- 동일 질의 live 품질 비교와 실제 weighted hyperparameter 값 확인: NOT_RUN — runtime/secret-free static audit 범위 밖.
- duplicate integrations HybridRetriever 전체 품질 감사: NOT_RUN — H2 중복 판정에 필요한 구조만 확인.

## Acceptance 증거
- `summary.json`은 machine-readable findings, file:line anchors, verificationQuestions, 6-way classification을 포함한다(`var/adaptive-arch-20261206/workers/d10-hybrid-retriever-rrf-diversity/summary.json:1`).
- 이 문서는 결론 3줄, 검증 evidence, 설계 비교, NOT_RUN을 포함한다(`docs/ops/adaptive-arch-20261206/workers/d10-hybrid-retriever-rrf-diversity.md:3-70`).
