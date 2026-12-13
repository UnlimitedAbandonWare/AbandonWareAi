# d08 · 검색 정확도·융합·GraphRAG·KB 적재 정량지표 복원

2026-12-13 KST · 범위는 `docs/reports/`, `docs/ops/`, `docs/portfolio/EVIDENCE_INDEX.ko.md`와 그 파일들이 지목하는 로컬 아티팩트다. 수치를 새로 만들지 않았다. 동일 표본·동일 조건의 원본 아티팩트 또는 보고서 행이 있는 값만 `[검증됨]`으로 표시하고, 전체 조합 또는 라이브 측정이 없는 항목은 `unknown`으로 남긴다.

## 0. 판정 요약

- `[검증됨]` 84문항 고정 검색 평가셋에서 Dense 저장 순위는 Recall@10 **0.9524**, MRR@10 **0.8161**, nDCG@10 **0.8500**이었다. Python BM25는 각각 **0.7262/0.5496/0.5928**이었다. 두 수치는 라이브 `/chat` 품질이 아니라 보관된 오프라인 순위와 문서 단위 정답표의 비교다.
- `[검증됨]` 동일 84문항의 Lucene+Dense RRF 탐색에서는 Lucene 가중치 0.05~1.0 모두 Dense 기준 MRR을 넘지 못했다. 동일 가중치 1.0은 Recall@10 **0.9405**, MRR@10 **0.6964**로 하락했다.
- `[검증됨]` 공유 Pinecone KB 60섹션 일괄 적재는 전용 38문항 Recall@5 **0.7368**을 만들었지만 회귀 60문항의 기존 결과 Jaccard를 **0.0833**까지 붕괴시켜 전량 철회됐다. 철회 후 Jaccard **1.0000**, 1위 유지 **60/60**으로 복구됐다.
- `[검증됨]` 2026-12-06 오프라인 JVM 4원 비교는 Baseline **2/12**에서 Combined **12/12**였다. 이것은 문맥 정제·경험 가이드 시나리오 통과율이지 BM25+vector+GraphRAG+reranker 검색 품질 아블레이션이 아니다.
- `unknown` 동일 질의·정답셋에서 **검색 단독 / 검색+GraphRAG / 검색+reranker / 전체 조합**을 나눈 precision·recall·인용률·지연 A/B는 발견하지 못했다. GraphRAG에는 소규모 fixture ON/OFF 증거만 있다.

## 1. 기준 커밋과 측정 데이터셋

| 실험 묶음 | 커밋/버전 | 데이터셋과 표본 | 고정 조건 |
|---|---|---|---|
| hard-negative 검색 평가 | 로컬 HEAD `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76` (`docs/ops/astra-architecture-20261208/REPORT.ko.md:15`) | 84문항, 300문서, 1,202청크, 한국어 52·영어 32, 12개 판정 문서에 각 7문항, 질의당 정답 1개 (`docs/ops/astra-architecture-20261208/REPORT.ko.md:34`) | 2026-10-11 고정. `golden.jsonl` SHA-256 `2d8ec8d82f05371ad31bcbd1420edd5dbe8e4bdc4a09ef319f6d25724e596e67`, `documents.jsonl` `db636ec94b31be3fb67cbe88ddddf68f67fc033afe0b90932cda7bfa1d014957`, `chunks_1000_12.jsonl` `cfbbccc24926ba0e04498b4395c391821b2511483770fc3aa2093f916b9c15a3` |
| 2026-12-12 융합 재계산 | 같은 HEAD `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76` (`var/rag-fusion-1212-2651/REPORT.ko.md:13`) | 위와 같은 84문항·300문서·1,202청크. 독립 홀드아웃 없음 (`var/rag-fusion-1212-2651/BM25.ko.md:35-41`) | Java 17, 단일 스레드, 질의별 워밍업 3회 후 7회, 실제 `WeightedReciprocalRankFuser`, k=60, 언어·메타데이터 보너스 없음, 문서 단위 상위 10 (`var/rag-fusion-1212-2651/BM25.ko.md:40`) |
| KB ingest 전후 | R2 작업 `rag-kb-autonomous-20261212-95ff51f4`, 로컬 HEAD `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76` (`docs/reports/AUTONOMOUS_KNOWLEDGE_ACCUMULATION_REPORT.ko.md:31-35`) | 전용 heldout 38문항=30+8, 회귀 60문항=30+30 (`docs/reports/AUTONOMOUS_KNOWLEDGE_ACCUMULATION_REPORT.ko.md:120`) | Pinecone `brilliant-aspen`, namespace `rag-openai-3-small-v1`, cosine, `text-embedding-3-small` 1,536차원, topK 10, 활성 SID 기본값 (`docs/reports/AUTONOMOUS_KNOWLEDGE_ACCUMULATION_REPORT.ko.md:107`) |
| 4원 Java 통제 비교 | 라이브 기준 HEAD `d325a1e2d00e7c45226ed7c455a543ad4feda6a7` (`docs/ops/exp-absorb-uaw-20261206/FINAL_REPORT.md:6`) | 고정 12개 시나리오, 그중 신규 미학습 `HO2-01..06` 6개 (`docs/ops/exp-absorb-uaw-20261206/FINAL_REPORT.md:37`) | 오프라인 JVM. frozen dataset `var/exp-absorb-uaw-20261206/eval/frozen_heldout_v2_cases.json`, SHA-256 `b0f058878d5e3f21614c732ccd632173cf88c733c70910af9e610d8065278a15` (`var/exp-absorb-uaw-20261206/eval/four_way_java_observed_comparison.json`) |
| GraphRAG fixture | 같은 HEAD `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76` (`var/astra-architecture-20261208/sol03/REPORT.ko.md:74`) | 합성 원본 5개, 고정 질의 6개, 양성 판정 관계 3개, 음성 대조 4개 (`var/astra-architecture-20261208/sol03/REPORT.ko.md:84-93`) | 메모리 fixture 저장소, 외부 검색 0건, 실제 Neo4j 아님. 활성화 플래그만 OFF/ON (`var/astra-architecture-20261208/sol03/REPORT.ko.md:84`) |

KB 회귀 입력은 `scripts/rag_kb/kb_dense_eval.py`가 `queries_ko.jsonl`과 hard-negative `golden.jsonl`에서 각각 최대 30건씩 읽어 60건으로 고정한다 (`scripts/rag_kb/kb_dense_eval.py:37-45`, `scripts/rag_kb/kb_dense_eval.py:177-187`). 이번 복원 실행에서 확인한 SHA-256은 `queries_ko.jsonl` 30행 `8fea3a5edefaecf4c974300eaf98414f879a011c355bc14aa754f11b85ed2387`, `golden.jsonl` 84행 `2d8ec8d82f05371ad31bcbd1420edd5dbe8e4bdc4a09ef319f6d25724e596e67`이다. heldout은 `heldout-v1.jsonl` 30행 `0c6848bd01c9fd2395c745ed86f3a65ec4ad917cb8240290399557128ada603f`, `heldout-exp-v1.jsonl` 8행 `3ea501282d734cff3dcf76968e36957f1298b0cf48c3cc0dea1fcb5378532330`다.

## 2. 검색 정확도·재현율: BM25, Dense/vector, hybrid

### 2.1 보관된 hard-negative 순위

| 경로 | Recall@10 | MRR@10 | nDCG@10 | 조건과 해석 |
|---|---:|---:|---:|---|
| Python BM25 | 0.72619 | 0.54964 | 0.59281 | 84문항, Python Okapi 문서 검색. 한국어 MRR 0.60288, 영어 0.46311 (`var/astra-architecture-20261208/sol02/REPORT.md:24-27`) |
| Dense 저장 순위 | 0.952 | 0.816 | 0.850 | Cohere 임베딩 캐시 기반 저장 순위. 신규 임베딩 호출 0 (`var/rag-fusion-1212-2651/BM25.ko.md:37-38`) |
| Python weighted min-max hybrid | 0.940 | 0.801 | 0.835 | dense 가중치 0.7의 Python 결합. 제품 Java 융합과 별도 (`docs/ops/astra-architecture-20261208/REPORT.ko.md:39`) |

표의 hybrid는 BM25+vector의 오프라인 결합이지 GraphRAG 또는 제품 reranker가 포함된 전체 경로가 아니다. 독립 홀드아웃이 없고 미판정 문서의 관련성은 unknown이다 (`var/astra-architecture-20261208/fusion/RESULTS.md:4`).

### 2.2 2026-12-08 제품 컴포넌트 짝비교

| 비교 | Recall@10 | MRR@10 | nDCG@10 | 표본/조건 | 판정 |
|---|---:|---:|---:|---|---|
| RRF → RRF+default NovaNext | 0.88095 → 0.88095 | 0.70103 → 0.70603 | 0.74462 → 0.74823 | 같은 84문항, 보관된 BM25·dense 상위 30, 동일 lane weight, 실제 Java RRF. NovaNext의 내장 DPP 포함 (`var/astra-architecture-20261208/fusion/RESULTS.md:14`) | MRR 3승·3패·78무. 조건부 조합 유지, 개별 요소 기여 unknown |
| BM25 → BM25+DPP rerank | 0.72619 → 0.72619 | 0.54964 → 0.54991 | 0.59281 → 0.59316 | 같은 BM25 상위 30. 평균 trigram 거리 0.84381→0.84712, 상위10 순서 변경 54/84 (`var/astra-architecture-20261208/fusion/RESULTS.md:8`) | 다양성 목적의 조건부 재랭킹만 유지 |
| BM25 → BM25+anchor filter | 0.72619 → 0.67857 | 0.54964 → 0.53393 | 0.59281 → 0.57015 | 실제 3-anchor cap과 0.65 drift. 후보 oracle 70/84→64/84 (`var/astra-architecture-20261208/fusion/RESULTS.md:16`) | 전역 강화 기각 |
| 고정 BM25 depth → 동적 depth | 0.72619 → 0.65476 | 0.54964 → 0.53770 | 해당 실험 보고 없음 | 같은 84문항. 제시 문서 1,007→356 (`docs/ops/astra-architecture-20261208/REPORT.ko.md:38`) | 비용 절감과 정답 손실 상충. 기본 강화 근거 부족 |

### 2.3 2026-12-12 Lucene/BM25 + Dense RRF 재계산

아래는 Dense 가중치 1에 대한 Lucene 가중치다. 운영 RRF 가중치가 아니라 같은 84문항에서 k=60 RRF의 민감도를 본 탐색이다 (`var/rag-fusion-1212-2651/BM25.ko.md:45`).

| 구성 | Recall@10 | MRR@10 | nDCG@10 | Dense 대비 승·패·무 |
|---|---:|---:|---:|---:|
| Dense 저장 순위 | 0.9524 | 0.8161 | 0.8500 | 0·0·84 |
| Lucene 본문 단독 | 0.6786 | 0.4792 | 0.5262 | 3·44·37 |
| RRF 0.05 | 0.9524 | 0.7774 | 0.8213 | 5·13·66 |
| RRF 0.10 | 0.9524 | 0.7408 | 0.7929 | 5·19·60 |
| RRF 0.25 | 0.9524 | 0.7239 | 0.7802 | 5·21·58 |
| RRF 0.50 | 0.9524 | 0.7219 | 0.7786 | 7·24·53 |
| RRF 1.00 | 0.9405 | 0.6964 | 0.7561 | 6·29·49 |
| 식별자 조건 RRF 0.1 | 0.9524 | 0.7757 | 0.8198 | 1·7·76 |
| 기존 후보 내 식별자 우선 | 0.9524 | 0.8315 | 0.8617 | 2·0·82 |
| 기존 경량 정렬기 단독 | 0.8810 | 0.5871 | 0.6579 | 6·38·40 |
| Nori 본문 Lucene | 0.7381 | 0.6184 | 0.6472 | 5·32·47 |
| Nori 본문 RRF 1 | 0.9405 | 0.7456 | 0.7926 | 7·21·56 |

핵심 반례는 Lucene만 정답을 추가한 질의가 **0건**이었다는 점이다. 두 검색기가 모두 정답을 확보한 질의 57건, Dense만 23건, Lucene만 0건, 양쪽 누락 4건이었다 (`var/rag-fusion-1212-2651/BM25.ko.md:67-70`). 동일 가중치 RRF의 MRR 변화는 −0.11971이고 질의 단위 쌍별 bootstrap 95% 구간은 [−0.18294, −0.06316]이다 (`var/rag-fusion-1212-2651/BM25.ko.md:74`). 식별자 우선 정렬은 MRR +0.01548이나 95% 구간 [0, +0.03690]의 탐색 결과라 채택되지 않았다 (`var/rag-fusion-1212-2651/BM25.ko.md:81`). 결론적으로 독립 BM25와 조건부 동적 가중치는 보류됐다 (`var/rag-fusion-1212-2651/BM25.ko.md:84-93`).

## 3. GraphRAG와 전체 조합의 검증 범위

- `[검증됨]` GraphRAG fixture ON/OFF에서 양성 관계 회수는 OFF **0/3**, ON **3/3**이었다. 단일 관계 1/1과 두 단계 관계용 원본 2/2를 회수했고, 근거 없음·구 리비전·다른 범위·삭제의 음성 대조 4/4는 양쪽 모두 비어 있었다 (`var/astra-architecture-20261208/sol03/REPORT.ko.md:86-93`).
- `[검증됨]` 같은 그래프 작업에서 체크포인트 직렬화 수정 전 컴파일된 LangGraph 실행은 0/5, 수정 후 5/5였고 최종 결과 합계는 40→40으로 같았다 (`var/astra-architecture-20261208/sol03/REPORT.ko.md:67-74`). 이것은 실행 안정성 증거이지 검색 정확도 향상 수치가 아니다.
- `[구조 확인]` 포트폴리오 고정 커밋 `1dc7f554accc275affe8a57f676e832f5fb0a7eb`에서는 융합 이후 그래프 경로와 `ChatRerankStep` 소스가 확인된다 (`docs/portfolio/EVIDENCE_INDEX.ko.md:13`, `docs/portfolio/EVIDENCE_INDEX.ko.md:19`).
- `unknown` 벡터+BM25+GraphRAG+reranker를 동시에 켠 전체 조합의 Recall/MRR/precision/인용률/지연 아블레이션은 `docs/reports`, `docs/ops`, `docs/portfolio`에서 확인되지 않았다. fixture 결과를 운영 검색 품질로 일반화하지 않는다.

## 4. KB ingest 전후 정량지표

측정은 라이브 Pinecone 질의이지만 임베딩·답변 생성·화면 완료 시간은 제외했다. 각 회차 98개 질의이며 평가기 버전은 `f195490fdf4d`다 (`docs/reports/AUTONOMOUS_KNOWLEDGE_ACCUMULATION_REPORT.ko.md:120`).

| 시점 | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR@10 | nDCG@10 | Pinecone P50 ms | P95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 적재 전 baseline | 0 | 0 | 0 | 0 | 0 | 0 | 1,053.5 | 1,111.5 |
| 60섹션 적재 후 | 0.7368 | 0.7368 | 0.7368 | 0.7895 | 0.7450 | 0.7550 | 1,264.1 | 1,319.1 |
| 전량 철회 후 | 0 | 0 | 0 | 0 | 0 | 0 | 1,056.7 | 1,101.9 |

| 회귀 60문항 | 반환 결과 수 | 새 KB | 기존 결과 Jaccard 평균/최소 | 기존 1위 유지 | 순서까지 동일 |
|---|---:|---:|---:|---:|---:|
| baseline | 120 | 0 | 기준 | 60/60 | 60/60 |
| 적재 후 | 600 | 590 | 0.0833 / 0 | 3/60 | 0/60 |
| 철회 후 | 120 | 0 | 1.0000 / 1 | 60/60 | 60/60 |

이 표의 baseline Recall 0은 새 KB가 아직 없었기 때문이며, 적재 후 전용 회수 개선과 기존 검색 붕괴를 동시에 보여준다. 회귀군 상위 10개 600슬롯 중 590개를 새 KB가 차지했고 기존 1위 보존은 5%였다. P95는 207.6ms 증가했지만 단일 측정이라 인과관계는 unknown이다 (`docs/reports/AUTONOMOUS_KNOWLEDGE_ACCUMULATION_REPORT.ko.md:134-136`). 사후 주제 선택 가설은 Recall@1/3/5 0.6316, Recall@10 0.6579, MRR 0.6353, nDCG 0.6404, Jaccard 0.9667이었지만 같은 평가셋을 본 뒤 만든 오프라인 가설이라 배포·성공 집계에서 제외됐다 (`docs/reports/AUTONOMOUS_KNOWLEDGE_ACCUMULATION_REPORT.ko.md:137`).

## 5. 4원 Java 비교의 정확한 의미

`2/12 → 12/12`는 검색 정확도가 아니라 2026-12-06 오프라인 JVM 시나리오 통과율이다. 동일 12개 시나리오, 신규 미학습 6개, 기준 HEAD `d325a1e2d00e7c45226ed7c455a543ad4feda6a7`다 (`docs/ops/exp-absorb-uaw-20261206/FINAL_REPORT.md:35-41`).

| 활성 조건 | 전체 통과 | 미학습 통과 | 문맥 오염 | 금지된 429 폴백 |
|---|---:|---:|---:|---:|
| Baseline | 2/12 | 2/6 | 6건 | 2회 |
| Context-Refinement-Only | 9/12 | 5/6 | 0건 | 0회 |
| Experience-Guided-Only | 2/12 | 1/6 | 6건 | 2회 |
| Combined | 12/12 | 6/6 | 0건 | 0회 |

Combined는 문맥 정제 단독 대비 전체 +3/12, 미학습 +1/6이다. 반대로 경험 가이드 단독은 미학습 −1/6과 문맥 오염 6건이 있었다. 이 결과는 정제된 경험과 문맥 오염 차단의 조합 근거로 재사용할 수 있지만, BM25/vector/GraphRAG/reranker의 품질 변화로 인용하면 안 된다.

## 6. RRF 가중치와 reranker 설정

운영 구성에는 두 개의 서로 다른 RRF 경로가 있다.

1. `rag.rrf.*`는 `UnifiedRagOrchestrator`가 읽는다. `application.yml` 기준 constant **60**, web **1.0**, vector **0.8**, bm25 **0.9**, kg **0.7**이다 (`main/resources/application.yml:658-664`). web 결과가 `web-rich-threshold` 3개 이상이면 web **0.7**, vector **0.15**, bm25 **0.15**로 바꾼다 (`main/resources/application.yml:665-668`; `main/java/com/example/lms/service/rag/orchestrator/UnifiedRagOrchestrator.java:3007-3044`). kg는 web-rich 분기에서 따로 낮추지 않는다.
2. `WeightedReciprocalRankFuser`는 별도로 `retrieval.fusion.rrf.k` 기본값 60과 `retrieval.fusion.rrf.weights` 키 목록을 읽는다. 명시 가중치가 없으면 `w_ce`, `w_bm25`, `w_sem`를 HyperparameterService에서 조회하고 최종 fallback은 1.0이다 (`main/java/com/example/lms/service/rag/fusion/WeightedReciprocalRankFuser.java:81-85`, `main/java/com/example/lms/service/rag/fusion/WeightedReciprocalRankFuser.java:294-350`).
3. `HybridRetriever`의 기본 모드는 `retrieval.fusion.mode:rrf`이며, weighted alias와 주입된 fuser가 함께 있을 때만 Weighted RRF를 선택한다. 그 외에는 plain RRF다 (`main/java/com/example/lms/service/rag/HybridRetriever.java:2741-2754`).
4. API rerank는 기본 활성화고 `rerank-v4.0-fast`, timeout 1,200ms다 (`main/resources/application.yml:684-693`). 반면 ONNX는 `ONNX_ENABLED:false`가 기본값이다 (`main/resources/application.yml:213-223`). 따라서 “reranker가 켜져 있다”와 “ONNX cross-encoder가 켜져 있다”를 혼동하면 안 된다.

## 7. 복원 결론과 남은 공백

- 채택 가능한 사실: Dense 저장 순위가 hard-negative 84문항에서 가장 강한 기준선이었고, BM25를 동일 가중치 RRF로 섞는 실험은 정답 유입 없이 MRR을 낮췄다. DPP는 recall 손실 없이 다양성만 소폭 개선했다. GraphRAG는 권한 통과 fixture에서 필요한 관계 원본을 회수했다.
- 철회된 사실: 공유 Pinecone KB 대량 적재는 전용 Recall@5 0.7368에도 불구하고 회귀 Jaccard 0.0833의 실패였다. 기존 순위 보존 검증 없이 재적재하면 안 된다.
- 라이브 unknown: 현재 `/chat`의 precision@k/recall@k, GraphRAG ON/OFF가 포함된 전체 조합 아블레이션, reranker API의 실제 품질 기여, 운영 P95/비용 변화는 여전히 없다. 다음 측정은 동일 질의·동일 인덱스 스냅샷·조건 해시·문서별 중복 제한·회귀 Jaccard 보존 기준을 함께 고정해야 한다.
