# UnlimitedAbandon DOT 기술 학습 · 면접 · 포트폴리오 인계 팩

- **용도**: UnlimitedAbandon DOT(및 GPT Pro 학습·면접 대비)가 AbandonWareAi의 검증된 설계 판단, 소스 구현 메커니즘, 정량 기각 근거, 반례 방어 포인트를 왜곡·과장 없이 활용할 수 있도록 구조화한 정본 팩이다.
- **최우선 진실성 규칙**: 과거 기억(세션 노트, 이전 문서, 구 커밋 설명)과 **현재 소스의 실제 코드·SHA-256**이 충돌하면 **반드시 현재 추적 소스를 우선**한다.
- **자동 동기화 경계**: 이 문서를 GitHub에 커밋해도 DOT나 GPT Pro 내부 메모리가 자동 갱신되지는 않으므로, [DOT_AND_GPTPRO_SYNERGY_FEED.ko.md](DOT_AND_GPTPRO_SYNERGY_FEED.ko.md)와 함께 명시적으로 전달·참조해야 한다.

---

## 1. `/chat` 답변별 출처 계보 · 인용 연속성 · 실행 트레이스

1. **도입 이유**: RAG 답변이 "검색 결과 건수"만 보여주면 특정 문장이 어느 원본 문서·리비전에서 나왔는지 사후 감사나 환각 차단이 불가능하므로, 답변 단위로 인용 `[W1]`·그래프 근거·실행 트레이스를 고정해야 했다.
2. **실제 소스의 구현 메커니즘**:
   - `ChatWorkflow` → `ChatInitialEvidencePipeline.run` (`main/java/com/example/lms/service/ChatInitialEvidencePipeline.java#L121`)가 초기 검색·재랭킹·출처 계보를 기록한다.
   - `RagEvidenceAttributionService.promoteForPromptDetailed` (`main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java#L360`)가 프롬프트 승격·귀속을 수행하고, `PromptBuilder.build` (`PromptBuilder.java`)가 단일 경로로 프롬프트를 조립한다.
   - `ChatApiController.capturePublicAnswerTrace` (`main/java/com/example/lms/api/ChatApiController.java#L7240`) → `AnswerExecutionTrace.capture` (`main/java/com/example/lms/dto/AnswerExecutionTrace.java#L448`)가 공개 `/chat`의 답변별 트레이스와 세션 소유자 이력을 영속화한다.
3. **기존 문제와 개선 과정**: 동일 출처 마커(`[W1]`)가 세션 내 다른 메시지와 충돌하거나 비인용 문장이 섞이는 문제가 있었고, `strict` 하위 집합 보존 및 미귀속 결합 출력 보류 가드로 보완했다.
4. **채택하지 않은 대안과 이유**: 검색 후보 건수 합산이나 단순 텍스트 링크 치환은 실제 프롬프트 반영·최종 응답 승격 여부를 증명하지 못해 기각했다.
5. **실제 검증 결과와 알려진 한계**: 후보 그래프 UI/렌더러 `12/12 PASS`, 공개 Node `27/27`, BFF `22/22` 확인 이력이 있으나, GraphRAG 2-hop 실모델 E2E 수락은 합성/로컬 경계와 구분해야 하며 실제 운영 배포 없는 추론은 금지된다.
6. **기술 면접 설계 판단·압박 질문**: *"검색된 문서 수와 본문 인용 출처가 다를 때 왜 단순 후보 건수를 쓰지 않았나?"* → **후보 검색 → 프롬프트 승격(`promoteForPromptDetailed`) → 최종 응답 귀속(`AnswerExecutionTrace.capture`)** 3단계 분리 계보로 설명한다.
7. **포트폴리오 활용 포인트**: "답변별 실행 트레이스(`AnswerExecutionTrace`)와 3단계 출처 계보(`RagEvidenceAttributionService`)로 공개 `/chat` 환각·인용 유실 감사 가능성 확보" (`commits`: `1dc7f554`, `7491f893`).

---

## 2. Dense+Web+GraphRAG 기본값 유지 및 독립 Lucene BM25 + 균등 RRF 보류 판단

1. **도입 이유**: 식별자·정확 키워드 질의 보강을 위해 독립 Lucene BM25 후보를 기존 Dense+Web+Graph 체인에 균등 RRF(`k=60`)로 붙일지 검토했다.
2. **실제 소스의 구현 메커니즘**:
   - `RetrieverChainConfig` (`main/java/com/example/lms/config/RetrieverChainConfig.java#L52`)가 주 `/chat` Dense 검색과 조건부 웹/KG 경로를 구성한다.
   - `HybridRetriever` (`main/java/com/example/lms/service/rag/HybridRetriever.java#L2749`)는 여전히 `rrf` 기본 전략을 유지하고 있으며, `WeightedReciprocalRankFuser.fuse` (`main/java/com/example/lms/service/rag/fusion/WeightedReciprocalRankFuser.java#L123`)가 선택 가능한 융합 구현으로 존재한다.
   - 독립 BM25 실험 현황 정본은 [RAG_SPARSE_STATUS.md](../RAG_SPARSE_STATUS.md) (`docs/RAG_SPARSE_STATUS.md`, 대소문자 주의)와 [decision-rationale-registry.json](../../configs/decision-rationale-registry.json) (`CDR-01`)다.
3. **기존 문제와 개선 과정**: 과거 세션 기록이 분산돼 "왜 BM25를 바로 켜지 않았는가"를 매번 처음부터 재분석하는 병목이 있었고, `CDR-01` + `HK-202612-BM25-SPARSE-RRF-DEFER` + 추적 대소문자 정합화로 1회 조회(`~7ms`) 복원이 가능해졌다.
4. **채택하지 않은 대안과 이유**: 84개 저장 순위 질의 재현(`k=60`)에서 Dense 단독이 **`Recall@10 95.24% / MRR@10 0.8161`**을 기록한 반면, 독립 Lucene BM25 균등 RRF는 **`Recall@10 94.05% / MRR@10 0.6964`**(6승 29패 49무, Lucene 단독 구조 0건)로 하락하여 기본 결합을 보류했다. *(참고: RRF 자체를 코드에서 삭제한 것이 아니며, 독립 BM25 결합만 보류함.)*
5. **실제 검증 결과와 알려진 한계**: `docs/RAG_SPARSE_STATUS.md` 기준으로 라이브 비교 평가는 `NOT_RUN`이며, 최소 `+5pp` 게이트 대비 이론 상한도 `+4.76pp`에 불과했다. 재검증 조건은 **버전·접근 권한이 정렬된 인덱스 + 30개 이상 독립 트리거 질의셋** 구축 시다.
6. **기술 면접 설계 판단·압박 질문**: *"BM25+Dense 하이브리드가 교과서적 정석인데 왜 보류했나?"* → **정량 반증(84질의 MRR `-0.1197` 하락)과 천장 효과(`95.24%` 상한)를 근거로 불필요한 지연·순위 훼손을 막은 데이터 기반 의사결정**으로 설명한다.
7. **포트폴리오 활용 포인트**: "84질의 오프라인 재현(`MRR@10 0.8161 vs 0.6964`)으로 무분별한 BM25 RRF 도입을 보류하고 명시적 재검증 게이트(`>=30` 독립 질의)를 설계" (`CDR-01`).

---

## 3. Pinecone `cosine` vs `dotproduct` 계약 및 60섹션 일괄 업서트 전량 철회 교훈

1. **도입 이유**: 하이브리드 sparse+dense 확장 시 기존 Pinecone 인덱스에 바로 sparse 옵션을 붙이거나 개발 지식을 벡터 DB에 대량 적재하려는 시도가 있었다.
2. **실제 소스의 구현 메커니즘**:
   - `PineconeVectorStoreAdapter` (`main/java/com/example/lms/service/vector/PineconeVectorStoreAdapter.java#L43`)는 Dense `cosine` 인덱스를 전제로 검증한다.
   - 공유 Pinecone의 순수성 보호를 위해 개발 지식은 `dev_knowledge_catalog.py` + `docs/kb/historical-dev-knowledge-catalog.json` 정적 JSON 카탈로그로 완전히 분리했다.
3. **기존 문제와 개선 과정**: 공유 Pinecone에 60개 개발 지식 섹션을 일괄 업서트한 뒤 기존 RAG 질의 회귀가 발생해 전량 롤백하고 아예 파일 기반 외부 기억장으로 분리했다.
4. **채택하지 않은 대안과 이유**:
   - 기존 `cosine` 인덱스에 sparse 벡터를 붙이는 설정은 메트릭 계약 위반(`dotproduct` 필요)으로 기각했다.
   - 공유 Pinecone 일괄 업서트는 60문항 기준 평균 **Jaccard `1.0000 → 0.0833`** 폭락, 기존 1위 유지율 **`3/60` (`5%`)**, P95 지연 **`1,111.5ms → 1,319.1ms`** 악화가 관측되어 전량 철회(`Jaccard 1.0000`, `60/60` 복구)했다.
5. **실제 검증 결과와 알려진 한계**: `HK-202612-PINECONE-COSINE-SPARSE-GUARD` 및 `HK-202612-KB-60-BULK-UPSERT-RETRACTION`에 고정. (수치는 검색 안정성 비교 측정치이며 end-to-end 답변 품질 점수와 구분한다.)
6. **기술 면접 설계 판단·압박 질문**: *"개발 기억을 왜 제품용 Vector DB(Pinecone)에 넣지 않았나?"* → **도메인 오염(Jaccard `0.0833` 붕괴)과 메트릭 불일치(`cosine` vs `dotproduct`)를 실측으로 확인하고 Git 추적 정적 카탈로그로 관심사를 분리**했다고 답한다.
7. **포트폴리오 활용 포인트**: "공유 Pinecone 60섹션 적재 후 검색 안정성 `Jaccard 0.0833` 붕괴를 실측·전량 철회(`60/60` 복구)하고, Git 정적 카탈로그로 기억 저장소 분리".

---

## 4. 모듈형 웨어러블 어댑터 (`Even G2` 8초 예산 · `MRBD` 600×600 0-URL)

1. **도입 이유**: 공개 `/chat` 핵심 RAG 로직을 복제하지 않으면서 스마트글라스(Even Realities G2, Meta Ray-Ban Display)의 서로 다른 화면·시간 제약을 어댑터 계층에서 강제하기 위함이다.
2. **실제 소스의 구현 메커니즘**:
   - `DeviceSurfaceAdapter` (`main/java/com/example/lms/device/DeviceSurfaceAdapter.java#L10`)를 `EvenG2SurfaceAdapter` (`#L12`)와 `MetaRaybanDisplaySurfaceAdapter` (`#L13`)가 구현해 `ChatService` 코어를 재사용한다.
   - `G2FastAgent.DEFAULT_BUDGET` (`main/java/com/example/lms/g2/fast/G2FastAgent.java#L32`)은 fast path 코드 예산 `8초`를 적용한다.
   - `MetaRaybanDisplaySurfaceAdapter`는 `allowUrls=false`(0 URL)와 선호 줄수 `8`을 적용하며, MRBD 수신기(`main/resources/static/assets/display/meta/index.html#L13`)는 `600×600` 캔버스에 맞춘다.
3. **기존 문제와 개선 과정**: 기기 규격 문서와 실제 코드 간 줄예산/해상도 혼동(`576×288` G2 vs `600×600` MRBD)을 문서 티어와 카탈로그 가드(`HK-SURFACE-MRBD-600X600-ZERO-URL`, `HK-SURFACE-EVEN-G2-8SEC-ADAPTER`)로 차단했다.
4. **채택하지 않은 대안과 이유**: 기기별로 별도 RAG 파이프라인을 복제하면 `PromptBuilder`·출처 정책이 분기되어 유지보수 비용이 폭증하므로 단일 코어 + `DeviceSurfaceAdapter` 패턴을 유지했다.
5. **실제 검증 결과와 알려진 한계**: 코드상 `8초` 예산·`allowUrls=false`·`600×600` 계약을 소스에서 확인했으며, 실제 하드웨어 BLE 지연이나 조직 비용은 별도 기기·네트워크 수락 범위로 분리한다.
6. **기술 면접 설계 판단·압박 질문**: *"모바일·웹·웨어러블 출력 제약이 다른데 LLM 파이프라인을 어떻게 공유했나?"* → **코어 검색/프롬프트는 공유하고 `DeviceSurfaceAdapter`로 표면별 예산(시간·글자·줄수·URL 금지)만 선언적으로 분리**했다고 설명한다.
7. **포트폴리오 활용 포인트**: "단일 `ChatService`를 유지하면서 `DeviceSurfaceAdapter`로 Even G2(8s/`576×288`)·MRBD(`600×600`/0-URL) 이기종 웨어러블 제약 캡슐화".

---

## 5. 서브에이전트 부모 기한 상속 · 삼중 경계 · ChatGPT OAuth 격리 실행

1. **도입 이유**: 다중 에이전트 위임 시 자식 타임아웃이 부모 기한을 초과하거나 `CallerRunsPolicy`로 메인 스레드가 마비되고, OAuth 크레딧 레인과 API 키 과금이 섞이는 장애를 막아야 했다.
2. **실제 소스의 구현 메커니즘**:
   - `Adapter.run` (`scripts/awx_codex_review_adapter.py#L355`)은 워커 데드라인을 `min(start + child timeout, parent deadline - 5s)`로 제한하고, `preserve_parent_budget_across_compaction` (`scripts/fleet_context_policy.py#L167`)은 컴팩션 후 대체 작업에도 원 부모 기한을 상속한다.
   - `ChatGptOAuthRegistration` (`main/java/com/example/lms/llm/ChatGptOAuthRegistration.java#L26`)이 `chatgpt-oauth:` 접두사 레인을 소유하고 Responses API(`store:false, stream:true`)를 격리 실행한다.
   - 루프백/격리 검증 하네스에는 `test_model_policy_isolated_oauth.py#L48`(`IsolatedOauthGapTest`)와 `VectorFlushOutcome.durable()` 체크포인트 영수증 규칙이 포함된다.
3. **기존 문제와 개선 과정**: 무제한 큐·재귀적 폴백-폴백·승인 없는 401/403/429 재시도로 인한 한도 소진 문제를 삼중 경계(사전/실행중/수락 검증)와 비재시도 펜스로 봉쇄했다.
4. **채택하지 않은 대안과 이유**: 스테이지별 새 타이머 부여, `CallerRunsPolicy`, 실패 후 모델 자동 승격("작은 모델 실패 후 큰 모델 재호출")은 지연 폭증과 비용 왜곡 때문에 금지했다.
5. **실제 검증 결과와 알려진 한계**: 격리 테스트(`test_model_policy_isolated_oauth.py`는 OAuth 부재 시나리오 검증)와 실 OAuth 루프백 수락은 별도 증빙이며, 정책 설정만으로 OAuth 보유가 자동 증명되지는 않는다.
6. **기술 면접 설계 판단·압박 질문**: *"멀티에이전트 파이프라인에서 타임아웃 폭주와 이중 완료를 어떻게 막았나?"* → **부모 잔여 기한 상속(`parent deadline - 5s`), 유한 큐, `CallerRunsPolicy` 금지, 실제 종료 기반 슬롯 해제와 단일 수락 게이트**로 답한다.
7. **포트폴리오 활용 포인트**: "부모 잔여 기한 상속·삼중 실행 경계·OAuth/API 과금 레인 분리를 통한 다중 에이전트 복원력 보장".

---

## 6. GitHub 3계층·8대 신호 외부 보조 기억장 & 2단계 조건부 검색 (`~7ms` Fast Path)

1. **도입 이유**: 세션 종료·모델 교체 시 과거 기술 판단이 유실되거나(`0.68%` 저널-커밋 연결), 반대로 매 요청 `git log`를 조회하다 `38배`(`7,672ms`) 지연이 발생하는 딜레마를 해결해야 했다.
2. **실제 소스의 구현 메커니즘**:
   - **3계층**: Tier 1([GITHUB_MEMORY_HUB.ko.md](GITHUB_MEMORY_HUB.ko.md), `.ai-context/INDEX.md`) → Tier 2([historical-dev-knowledge-catalog.json](historical-dev-knowledge-catalog.json), [DOT_AND_GPTPRO_SYNERGY_FEED.ko.md](DOT_AND_GPTPRO_SYNERGY_FEED.ko.md), `CDR-01..09`) → Tier 3(고정 SHA 소스·집중 테스트·`ai-context` 스냅샷).
   - **2단계 조건부 검색**: `dev_knowledge_catalog.py conditional-recall`이 1차 카탈로그(`~7ms`, Windows/Linux 대소문자 불일치·SHA-256 실시간 대조 + 노이즈 컷오프)를 먼저 실행하고, 커밋 이력/해시 의도 또는 카탈로그 미적중·드리프트 시에만 2차 `git_experience_recall.py`로 에스컬레이션한다.
   - **Codex Desktop 결합**: `build_codex_context_pack.py`가 카탈로그 힌트를 우선 로드하고, `dot_tool_pick.py`·`orchestra_paste.py`가 인계 시점에 즉시 Hub/Feed를 연결한다.
3. **기존 문제와 개선 과정**: 기존 `git_experience_recall` Top-1 `0.25`(Stale 역전 2건)·`dot_memory_boost` Top-1 `0.0833`이 카탈로그 연합·한영 동의어·비활성 감쇠 후 Top-1 `1.0`/`0.9167`로 상승했고, `orch_know` Warm 응답은 Wave-0 `454.239ms →` Wave-1 `36.191ms →` Wave-2 `29.712ms`로 단축됐다 (`conditional-recall` fast path `8.231ms`).
4. **채택하지 않은 대안과 이유**: 매 질의 `git log` 기반 조회(단독 cold `1.43~1.70s` / warm `2.46~2.68s`, 홀드아웃 에스컬레이션 `4.08~4.37s`)와 공유 Pinecone 대량 적재(`Jaccard 0.0833`)를 모두 기각하고, **추적 정적 카탈로그 + 조건부 Git 폴백** 2단계 구조를 채택했다.
5. **실제 검증 결과와 알려진 한계**: 기존 12질의 벤치마크(`bench_github_memory_synergy.py`)와 별도로 설계한 8질의 Codex/에스컬레이션 평가 세트(`H01..H08`, fast path `8.370ms`, escalation 정확도 `100%`)를 함께 통과했으나, `H01..H08` 역시 작성된 고정 질의·타깃 세트이므로 향후 실제 Codex 세션 장기 로그 기반 교차 검증이 추가로 필요하다. 또한 GPT Pro·DOT에는 자동 동기화가 없으므로 Feed/Pack 문서를 명시 전달해야 한다.
6. **기술 면접 설계 판단·압박 질문**: *"왜 AI 에이전트 기억을 벡터 DB가 아니라 Git 기반 3계층 정적 카탈로그+조건부 검색으로 설계했나?"* → **비용 0원·버전 고정(SHA-256)·0ms대 지연(~7ms)·Linux/Windows 경로 일관성·다중 AI 클라이언트 이식성** 때문이다.
7. **포트폴리오 활용 포인트**: "다중 AI 개발 환경의 기억 단절과 `38배` Git 조회 병목을 GitHub 3계층·8신호 카탈로그 및 2단계 조건부 검색으로 해결 (Top-1 `0.0833→0.9167`~`1.0`, Warm `-92%`)".
