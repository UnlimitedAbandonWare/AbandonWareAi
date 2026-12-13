---
doc_id: kb-reciprocal-rank-fusion
title: 하이브리드 검색의 Reciprocal Rank Fusion
topic: retrieval/rag
doc_kind: technical
language: ko
created: 2026-12-12
last_verified: '2026-12-12'
version: 1
sources:
- url: https://cormack.uwaterloo.ca/cormacksigir09-rrf.pdf
  title: Reciprocal Rank Fusion outperforms Condorcet and individual Rank Learning Methods
  retrieved: 2026-12-12
  tier: T1
- url: https://docs.opensearch.org/latest/vector-search/ai-search/hybrid-search/rrf/
  title: 'OpenSearch Documentation: Reciprocal rank fusion'
  retrieved: 2026-12-12
  tier: T1
- url: https://docs.opensearch.org/latest/search-plugins/search-pipelines/score-ranker-processor/
  title: 'OpenSearch Documentation: Score ranker processor'
  retrieved: 2026-12-12
  tier: T1
- url: https://www.elastic.co/docs/reference/elasticsearch/rest-apis/retrievers/rrf-retriever
  title: 'Elasticsearch Reference: RRF retriever'
  retrieved: 2026-12-12
  tier: T1
repo_evidence: []
license_scope: public-docs-summary
sharing: public
verification_status: candidate
confidence: 0.0
related: []
relations: []
query_hints:
- RRF reciprocal rank fusion 공식
- BM25 벡터 검색 점수 정규화 없이 결합
- 하이브리드 검색 rank constant 60 의미
- 가중 reciprocal rank fusion weighted RRF
- RRF 실패 모드 중복 문서 약한 retriever
author: public-example
verified_by: ''
source_sha256: 5afa728df62d1e2130174c0c1661f4f530082c436933df28362fa062b424f8a8
---

## 문제와 배경
하이브리드 검색은 BM25나 키워드 질의와 벡터 유사도처럼 서로 다른 relevance indicator를 쓰는 결과 목록을 하나로 합쳐야 한다. OpenSearch 문서는 BM25 점수 12.4와 벡터 유사도 0.87처럼 측정 대상과 스케일이 다른 점수는 직접 비교할 수 없지만, 두 목록에서의 rank 1은 같은 의미라고 설명한다 [S2]. 원 논문은 학습 데이터가 필요 없는 비지도 결합 방법으로 RRF를 제시했고, 여러 TREC 실험과 LETOR 3 meta-learner에서 개별 시스템보다 나은 결과를 보고했다 [S1].

## 핵심 개념
RRF 점수는 문서 d에 대해 `score(d)=sum over q of 1/(k+rank_q(d))`이다. rank는 각 결과 목록에서 1부터 시작하고, 문서가 어떤 질의 결과에 없으면 그 질의는 점수에 아무것도 더하지 않는다 [S2]. 원 논문은 k=60을 파일럿 조사에서 고정했고 이후 검증에서 바꾸지 않았으며, k가 상위 순위 문서의 영향을 완화하고 낮은 순위 문서의 중요도가 급격히 사라지지 않게 한다고 설명한다 [S1]. OpenSearch는 rank constant가 크면 점수가 고르고 작으면 상위 결과 차이가 커진다고 정의하며 기본값은 60이다 [S3]. 가중 변형에서는 OpenSearch가 합이 1인 query-clause weights를 허용하고, Elasticsearch는 retriever별 nonnegative weight로 각 RRF 기여를 곱한다 [S3][S4].

## 원인과 해결 방법
점수 기반 결합의 근본 문제는 relevance score의 크기와 분포가 retriever마다 다르다는 점이다. RRF는 score magnitude를 버리고 문서 위치만 사용하므로 normalization 없이도 결합할 수 있고, 아주 큰 점수 차이와 작은 점수 차이를 같은 순위 차이로 취급한다 [S2]. 따라서 keyword relevance와 semantic relevance의 가중치를 아직 측정하지 못한 초기 하이브리드 검색에 적합한 출발점이다 [S2]. 구현에서는 각 retriever가 반환한 top documents만 fusion 입력이 되며, Elasticsearch의 rank_window_size를 늘리면 relevance는 좋아질 수 있지만 performance 비용도 커진다 [S4].

## 적용 조건과 제한
적용 대상은 두 개 이상의 ranked result set을 합치는 하이브리드 검색이다. 특히 점수 스케일을 직접 비교하기 어렵거나 outlier와 score variance가 큰 경우에 RRF가 유용하다고 OpenSearch는 안내한다 [S2]. Elasticsearch RRF retriever는 두 개 이상의 child retriever를 요구한다 [S4]. RRF는 입력 목록에 나타난 문서만 합산할 수 있으므로, 어떤 retriever도 반환하지 못한 문서를 회복하지는 못한다. 이는 공식에서 부재 문서의 기여가 0이라는 정의에서 따르는 추정이다 [S2]. OpenSearch 2.19는 RRF 프로세서를 도입했다. 가중치 문법은 현재 문서를 기준으로 하며 설치 버전별 지원 여부를 별도로 확인한다 [S3] [S2][S4].

## 실패 사례와 반례
추정: near-duplicate가 서로 다른 문서 ID나 chunk ID로 들어오면 RRF 공식은 중복성을 감점하지 않고 각 항목에 양수 기여를 독립적으로 주므로, 거의 같은 근거가 fused 상위권을 여러 칸 차지하고 다양한 문서를 밀어낼 수 있다 [S1][S2]. 추정: 기본 동등 가중치에서는 약한 retriever가 올린 문서도 양수 점수를 더하므로, 강한 retriever의 신뢰도 높은 1위가 약한 쪽의 noise와 결합된 consensus에 밀릴 수 있다. 가중치를 낮추면 영향을 줄일 수 있지만 품질 자체를 검증하지는 못한다 [S3][S4]. 실증 반례도 있다. 원 논문의 LETOR 3 비교에서 CombMNZ MAP 0.6107은 RRF 0.6051보다 약간 높았지만 차이는 유의하지 않았다고 보고했으므로, RRF를 모든 코퍼스에서 최적으로 단정하면 안 된다 [S1].

## 검증 결과
원 논문 공개 PDF에서 RRF 수식, k=60의 파일럿 고정, TREC와 LETOR 3 결과를 직접 대조했다 [S1]. OpenSearch 공식 문서에서 rank 기반 결합, 1부터 시작하는 rank, 부재 문서의 0 기여, rank constant와 weights를 확인했다 [S2][S3]. Elasticsearch 공식 문서에서 child retriever 수, rank_window_size와 per-retriever weight 문법을 확인했다 [S4]. TREC나 LETOR 실험을 로컬에서 재실행하지는 않았으므로 원 논문의 성능 수치는 재현 검증하지 못 함이다.
