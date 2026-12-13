# 무인 지식 축적과 RAG 지속 개선 검증 보고서

2026-12-12 KST · R2 인수 작업 `rag-kb-autonomous-20261212-95ff51f4` · **최종 판정 BLOCKED**

**기존 검색 순위가 크게 바뀌어 시험 적재한 60개 섹션을 모두 철회했다.** 전용 38문항 중 28개는 새 문서를 상위 5개 안에서 찾았다. 그러나 회귀 60문항 중 52개는 상위 10개에서 기존 결과가 전부 사라졌다. 철회 뒤에는 60문항 모두 기존 순서로 돌아왔다. 승인본 10건과 검증 영수증은 별도 보관 중이다. 현재 운영 적재 대상으로 남은 문서는 0건이다. 자동 적재의 기본값은 꺼져 있고, 공개 홈페이지에서 답변 품질이 향상됐다는 증거는 없다.

- [R2 원문](../../agent-prompts/codex-rag-kb-autonomous-handoff-20261212/BRIEF_R2.txt) SHA12 `f3a3a16e68ac` 재대조 완료. 인계자 Antigravity Desktop `b19b44c6`. 22시 25분 중간 보고서 SHA12 `42a80b1bbb97`를 작업 전 원본으로 보존했다.
- 아래에서 **W**는 [실행 근거 디렉터리](../../var/rag-kb/r2-95ff51f4/), **E**는 [실측 결과](../../var/rag-kb/eval/), **K**는 [런타임 문서](../../data/rag-kb/)다. 원본은 `W/before/docs/reports/`, 공개 작성 규격은 [지식 운영 안내](../kb/rag-kb/README.ko.md)에 있다. 운영 근거와 질의 원문은 공개 후보에서 제외했다.

## 1. 수락 판정

R2 §8-1의 8개 중 **3개 통과**. 2번을 충족하지 못해 R2의 PARTIAL 조건에도 이르지 못했다. 아래 실적 중 운영 배포와 무관하게 확인 가능한 항목을 따로 표시했다.

| 번호 | 요구 사항 | 결과와 근거 |
|---|---|---|
| 1 | 독립 검증 후 10건 이상 승격 | **PASS**. 작성자와 다른 검증자, 미확인 주장 0개, 10건 승격 이력. 이후 전량 철회. `K/ledger.jsonl`, `W/snapshot/verification/` |
| 2 | 18180 새 빌드에서 격리·실패 없이 적재 | **BLOCKED**. 공동 재기동 수락 및 단일 portAuth가 없다. 현재 18180은 이전 빌드다. 별도 JVM의 실적재와 후보 JAR만 확인했다. |
| 3 | 전용 회수 개선과 기존 검색 보존 | **FAIL**. Recall@5 0.7368, 기존 결과 Jaccard 0.0833으로 기준 0.8 미달. `W/after-reanalysis.json` |
| 4 | 무변경 재실행 시 중복 없음 | **PASS**. 별도 JVM에서 60개 무변경, 쓰기 0, 네임스페이스 66개 유지. `W/noop.log`, `W/readback-noop.json` |
| 5 | 철회 후 검색에서 미노출 | **PASS**. 시험 ID 60개 삭제 후 재조회 0, 98문항에서 해당 KB 0. `W/withdraw-readback.json`, `E/withdrawn.json` |
| 6 | 18180 재시작 후 첫 주기 무변경 | **NOT_RUN**. 별도 JVM과 격리된 복원본으로만 확인했다. |
| 7 | 사용자 요청 시 양보 및 유휴 후 재개 | **NOT_RUN**. 섹션 간 중단·양보 단위 검사는 통과했다. 실제 요청과 2분 유휴를 연결한 스케줄러 관측이 없다. |
| 8 | 로컬·공개 채팅에서 새 지식을 인용한 답변 | **FAIL**. 로컬은 완료 전 종료, 공개는 근거 검증에서 보류됐다. 같은 요청에 귀속되는 KB ID와 공개 인용을 확인하지 못했다. |

WP3의 별도 세부 기준으로 실적재는 별도 프로세스에서 성공했다. **한 섹션 변경 후 1건만 다시 임베딩하는 실험은 운영에서 NOT_RUN**이다. Java 모의 저장소로 차분 갱신과 제목 변경 시 이전 ID 삭제를 확인했다. 철회 후 재승격은 격리 복원만 확인했다. 검색 회귀가 남아 있어 운영 재등록은 보류했다.

## 2. 기준 환경과 공동 배포

| 항목 | 확인 내용 |
|---|---|
| 활성 소스 | `build.gradle.kts` 913·916·922행의 `main/java`, `main/resources`, `src/test/java`. Java 17.0.13, 기존 Spring Boot와 LangChain4j 1.0.1 유지 |
| 로컬 | `codex/owned-runtime-browser-restart` HEAD `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76`. 인계 기록상 GitHub main `1dc7f554accc275affe8a57f676e832f5fb0a7eb`과 로컬 전용 456, main 전용 349. 원격 현재값 재조회·병합·커밋·푸시 없음 |
| 서비스 | [공개 채팅](https://abandonwareai.kro.kr/chat)과 [로컬 채팅](http://127.0.0.1:18180/chat). PID 76216, `boot-c31807ff610861f4cb59`, `run/g2-runtime/runs/main-20261208-185706-98e52d`. 18181 health UP 재확인 |
| 보존한 복구 기준 | `run/g2-runtime/main.json`의 기존 JAR SHA-256 `c31807ff610861f4cb5997258b907228ae218ad261a2e1a97588f298c22d0601`. 서비스 교체가 없어 JAR 롤백은 실행하지 않았다. |
| 후보 | 별도 출력 `W/candidate/kb-r2-candidate.jar` SHA-256 `5b2002feb0f85a1593e8a52abb97377a555ab6138c2bae106c4f6c28bc6aeb10`. 클래스 4개 일치와 기본 off 확인. 다른 작업 변경이 포함될 수 있는 로컬 빌드이며 배포·공개 대상에서 제외했다. |

답변 보류 캠페인 `agy-chat-abstain-20261212-662161ec` 작업 원장은 `in_progress`다. 원 신호 `86990e3101b7`에 [검증 결과 및 연결 요청](../../data/agent-handoff/orchestra/inbox/codex/379fe3c06616.json) `379fe3c06616`을 연결하고 로컬 공유 기록 `0626331e`를 남겼다. 오케스트라에서 원 신호와 후속 신호 모두 `new`다. 수신·승인·공동 배포 일정은 확인되지 않았다. 중앙 조정 기록에서 portAuth가 비었다고 해서 소유권을 취득한 것으로 해석하지 않았다. `W/joint-prepare-dry.log`는 중앙 검증 절차의 예행연습이다. ChatWorkflow, 다른 캠페인의 설정과 Caddy를 건드리지 않았다. 공동 담당자 한 명이 후보 선택부터 복구까지 맡아야 한다.

## 3. 문서와 출처

인계 시점에는 생성 중이던 작업이 있었다. 기존 15건을 같은 실행 ID로 회수했다. 문서 14건과 평가 자료 1건이 모두 DONE, accepted=true, acceptanceStatus=PASS였다. 이것은 결과물 인수 기록이다. 원본 14건의 해시는 `W/before.json`과 `W/fleet.json`에서 일치했다. 검증 후 본문이 바뀐 문서는 최종 후보 해시와 승인본 해시를 따로 기록했다.

| 처리 | 수량 | 확인한 내용 |
|---|---:|---|
| 형식 검사 | 14 | 최초 RRF 승격 예행연습은 독립 검증 영수증 누락으로 거절됐다. |
| 공개 기술 문서 | 10 | D01~08, D13~14. 10건 모두 최소 3개 주장과 URL별 근거를 확인했다. 총 51개 주장 확인 기록, 미지원 0개. 신뢰도 0.85는 검토 점수로, 정확도 추정치로 쓰지 않는다. |
| 내부 경험 문서 | 4 | D09~12. `internal_only_not_public`으로 분리했다. BM25 4/4, 그래프 4/4, 오염 방지 27/27, 큐레이션 3/10 파일 해시 일치. 큐레이션 7개 변경으로 과거 결론 재사용 보류. `W/kb-exp-*.evidence.json` |
| 승인 후 철회 | 10 | 원장에 promote 10, reject 4, retract 10. 현재 candidates 0, approved 0, rejected 4, retracted 10. 철회 원본은 `K/retracted/`, 백업은 `var/rag-kb/backups/` |

검증자는 원 작성 실행과 분리했다. D01~04는 Codex가 원문을 대조했고 D05~08·D13~14는 SOL-03이 검토했다. 개정 원고에서는 재정렬 점수의 범위, HyDE 가상 문서와 실제 출처의 구분, 청킹 위치 정보, RRF 적용 버전, Self-Ask에서 검색 도구의 선택성 등을 수정했다. 일부 교재 항목은 색인 발췌와 강의 자료를 병행했다. 원문 전체 열람이 필요한 추가 검토는 재승격 전에 실시한다. 기계적 영수증은 사실 검증을 대신할 수 없다.

근거 예시는 [Pinecone 레코드 삭제](https://docs.pinecone.io/guides/data/delete-data), [OpenAI 임베딩](https://platform.openai.com/docs/guides/embeddings), [LangChain4j 1.0.1 소스](https://github.com/langchain4j/langchain4j/tree/1.0.1), [Spring Boot 외부 설정](https://docs.spring.io/spring-boot/3.5/reference/features/external-config.html), [RRF 원 논문](https://cormack.uwaterloo.ca/cormacksigir09-rrf.pdf)이다. 삭제 가능 범위를 모든 서버리스 인덱스에 일괄 적용하지 않았다. 이번 철회는 적재 전 비어 있던 ID 목록만 사용했다.

### 에이전트 분담과 이용 조건

SOL-01은 배포 검토 결과를 회수하지 못해 부모가 런타임·공동 소유권·후보 빌드를 직접 확인했다. SOL-02는 활성 검색 경로와 공백 기록 위치를 분석했다. SOL-03은 기술 문서 6건을 독립 검토했다. SOL-04는 기준값과 회귀 60개 쌍을 독립 재계산해 배포 부적합으로 판정했다. SOL-05의 검토 범위는 아래 최종 검증 기록에 명시한다.

2026-12-12 확인한 [Cognition 약관 §2.3·§3.1](https://cognition.com/legal/platform-terms-of-service), [허용 사용 정책](https://cognition.com/legal/acceptable-use-policy)과 [Devin 모델·요금 안내](https://docs.devin.ai/desktop/models#pricing)를 적용했다. 출력물의 권리와 경쟁 제품·서비스 개발 제한은 각각 검토한다. 외부 공개 자료 요약과 독립 검증에 한정하고 경쟁 에이전트 개발·경쟁 모델 학습·비공개 질의 입력은 제외했다. 용도가 불명확하면 서면 허가 전까지 진행하지 않는다. 각 실행 기록상 SWE-2.1 Max Free였다. 추가 출격 0건이며 신규 계정 자격이나 별도 유료 호출을 가정하지 않았다. 이후 실행 시 표준 Desktop·CLI 모델과 실제 플랜을 다시 확인한다.

<details>
<summary>회수한 Devin 실행 ID 15개</summary>

- `20261212-215804-rag-kb-d01-pinecone-record-seman-e5e035`
- `20261212-215810-rag-kb-d02-openai-embedding-dims-db28a0`
- `20261212-215817-rag-kb-d03-langchain4j-rag-store-f9bf67`
- `20261212-215822-rag-kb-d04-spring-boot-config-pr-3e8984`
- `20261212-215828-rag-kb-d05-reciprocal-rank-fusio-df9ef1`
- `20261212-215834-rag-kb-d06-chunking-strategies-38c9a3`
- `20261212-215840-rag-kb-d07-bi-encoder-vs-cross-e-99a593`
- `20261212-215845-rag-kb-d08-ir-metrics-3efbdc`
- `20261212-215851-rag-kb-d09-exp-bm25-hybrid-repla-52edec`
- `20261212-215856-rag-kb-d10-exp-poison-guard-shad-3dc5b5`
- `20261212-215902-rag-kb-d11-exp-graphrag-optimiza-ec4490`
- `20261212-215907-rag-kb-d12-exp-curation-property-43f0ab`
- `20261212-215913-rag-kb-d13-self-ask-decompositio-e980e3`
- `20261212-215919-rag-kb-d14-hyde-query-rewriting-20456a`
- `20261212-215924-rag-kb-d18-held-out-eval-set-d60415`

</details>

## 4. 기존 검색 경로와 지식 공백

인계 당시 기존 큐레이션 스케줄러의 577주기에서 공백과 통합이 모두 0건이었다. 이 수치는 인계 기록이며 이번 실행에서 다시 센 값은 아니다. 활성 소스를 따라가면 다음 경로가 확인된다. 각 분기가 모든 요청에서 실행됐다는 뜻은 아니다.

| 단계 | 활성 소스와 판단 |
|---|---|
| 요청과 전략 | `ChatApiController.java` 4086·6824 → `ChatWorkflow.java` 3209 → `ChatInitialEvidencePipeline.java` 61·70·86 → `ChatWebRetrievalStep.java` 227. 476행에는 웹 전용 대체 경로가 있다. |
| Self-Ask와 웹 | `RetrieverChainConfig.java` 64·76~81에서 동적 선택 또는 Self-Ask·분석·적응형 웹·웹·그래프·벡터 순으로 구성한다. `SelfAskWebSearchRetriever.java` 1016·2764의 하위 질문과 웹 검색은 실제 실행 기록이 있을 때만 실적으로 센다. |
| Dense와 Pinecone | `VectorDbHandler.java` 44, `LangChainConfig.java` 409, `LangChainRAGService.java` 1154~1177, `PineconeVectorStoreAdapter.java` 146~164. 세션 권한과 글로벌 범위, 임베딩 지문을 거쳐 후보를 선별한다. |
| 융합과 그래프 | `HybridRetriever.java` 2782~2784의 softmax·Weighted RRF·RRF 선택과 2120행의 그래프 보강. `KnowledgeGraphHandler.java` 81·101·154의 범위 및 출처 검사를 유지했다. 신규 문서의 관계를 그래프에 자동 투영하지 않았다. |
| 재정렬과 답변 | `HybridRetriever.java` 2631의 교차 인코더 및 초기 파이프라인 재정렬. `ChatWorkflow.java` 4253 프롬프트 구성, 5076 근거 검사, 6640~6641·13252~13257 공개 결정. |
| 공백 | `SmartFallbackService`의 과거 호출은 주 채팅의 생산자가 아니다. `ChatApiController.java` 5684에서 쓰는 `ChatSessionTraceRecorder` 158~159에는 최종 코드가 있지만 검증된 공개 주제 ID는 없다. 응답 완료만으로 지식 부족을 추정하지 않는다. |

**WP4는 연결 요청 단계다.** `KnowledgeGapLogger.recordPublicGap`은 최종 사유 `evidence_required_empty` 또는 `evidence_release_metadata_incomplete`만 허용한다. 민감·복수·미등록 주제를 건너뛴다. 고정 공개 주제 12개에서 단 하나가 확인되면 `K/queue/`에 ID·방향·사유·UTC 일자·횟수만 원자적으로 저장한다. 횟수 상한은 주제별 1,024다. 기존 승인본, 후보, 거절본과 철회본은 새 조사와 구분한다. 기존 메모리 큐와 분리했다.

현재 주 채팅에서 이 메서드를 부르는 코드가 없으며 큐에는 0건이 있다. 이번 공개 요청의 `verification_rejected`는 허용한 두 사유에 해당하지 않는다. 원시 질의를 추출해 공백으로 다시 넣지 않았다. 영속 큐에서 자동으로 공개 연구를 배정하는 소비자, 독립 검증을 거쳐 무인으로 승격하는 과정 및 실제 재발 감소 평가는 아직 연결되지 않았다. 이번 10건은 인계된 후보에서 출발했다.

## 5. 구현과 실적재

- `KbDocumentParser`와 `KbDocumentIngestService`에서 작성자·독립 검증자, 공개 범위와 사용 조건, 승인본 해시와 출처 집합, 소제목 중복을 검사한다. 입력 디렉터리가 없을 때 전체 삭제를 중지한다. 같은 작업의 동시 실행을 막고, 대기 중인 삭제와 부분 배치를 기록하며 실제 기본 저장소의 영수증을 확인한다.
- `KbDocumentIngestScheduler`는 변경 유무와 유휴 조건을 검사한다. 섹션 사이에 중단·양보를 확인하고, 삭제 공급자의 제한 응답을 받으면 해당 삭제의 반복을 차단한다. 이미 외부로 제출한 호출의 즉각 취소는 보장하지 않는다. 상위 공급자에서 제한 코드가 사라지는 모든 경우를 실증하지 못했다.
- `kb_promote.py`는 검토한 후보와 승인본의 해시를 보존한다. 재승격 시 출처·검증일·신뢰도 변경도 확인한다. `kb_dense_eval.py`는 평가 조건·문항 순서·고유성·누락과 라벨 준수를 검사하고 1위 보존을 별도 측정한다. `application.properties`는 `agent.kb-doc-ingest.enabled`의 환경변수 기본값만 false로 변경했다.
- 기존 9개 테스트를 유지했다. 최초 추가 검사에서 첫 배치 반복, 삭제 대기 중 복원, 승인 폴더 누락, 소제목 중복 4건이 실패해 수정했다. 출처를 교체한 복원과 버전 백업 누락도 실패 재현 뒤 수정했다. `W/red.log`, `W/restore-red.log`에 검사 근거가 있다.

### Pinecone 작업 이력

기존 인덱스 `brilliant-aspen`의 `rag-openai-3-small-v1`, cosine, `text-embedding-3-small` 1,536차원을 사용했다. 실행 전 기존 네임스페이스 6개 중 해당 글로벌 검색 범위의 결과는 2개였다. 대상 ID 60개의 사전 부재와 기존 지문 일치를 확인했다. `W/R2Once.java`에서 Java 17과 기존 클래스, 별도 Spring 컨텍스트, 직접 연결한 Pinecone 기본 어댑터를 사용했다. 운영 전체의 연합 저장소·스케줄러·미러 동작은 이 검사로 확인할 수 없다.

| 시점 KST | 검사와 결과 | 근거 |
|---|---|---|
| 첫 시도 | 그래프 유래 지식의 `kb_confidence`로 분류돼 60개 전부 `store_source_rejected`, 반영 0. 91,193ms | `W/red-graph.json` |
| 22시 47분 46초 | 문서 전용 `kb_doc_confidence`로 구분하고 기존 지식 품질 하한도 적용했다. 그래프 범위 검사를 유지한 채 문서 10건·섹션 60개 반영, 실패 0·격리 0. 6,366ms. 60개 ID와 문서·출처·지문 재확인 | `W/apply2.log`, `W/readback1.json` |
| 22시 48분 47초 | 새 JVM에서 manifest 재사용, 60개 무변경, upsert 0, 50ms. 기존 6개와 새 60개로 총 66개 유지 | `W/noop.log`, `W/readback-noop.json` |
| 22시 52분 24초 | 회귀로 전량 철회. 검증한 ID 60개만 삭제, 삭제 실패 0, 2,955ms. 22시 52분 47초 대상 재조회 0. 기존 6개로 복구 | `W/pre-retract-manifest.json`, `W/withdraw.log`, `W/withdraw-readback.json` |

실적재 시 서비스·스케줄러·파서 SHA12는 각각 `43667c2b90aa`, `f5530cf3bbd6`, `5d4e375a3751`이었다. 철회 후 삭제 처리·영수증·검증자 검사를 보강한 최종 후보는 `06313caf26d0`, `f5530cf3bbd6`, `1dd8beca9f08`이다. 최종 코드로 10개 문서와 60개 섹션의 복원·무변경 검사를 다시 통과했다. 해당 버전을 운영 색인에 다시 쓰지 않았다.

## 6. 검색 정량 평가

동결 38문항은 30+8개, 회귀 60문항은 30+30개다. 문항 파일 SHA12는 순서대로 `0c6848bd01c9`, `3ea501282d73`, `8fea3a5edefa`, `2d8ec8d82f05`다. 작업 전후 동일했다. 평가기는 기존 버전 `f195490fdf4d`로 세 번 측정했다. 각 회차의 98건 검색 지연은 Pinecone 질의 시간이다. 임베딩·답변 생성·화면 완료 시간은 포함하지 않는다.

| 시점 | Recall@1 | @3 | @5 | @10 | MRR@10 | nDCG@10 | P50 ms | P95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 인계 기준 | 0 | 0 | 0 | 0 | 0 | 0 | 1,053.5 | 1,111.5 |
| 적재 후 | 0.7368 | 0.7368 | 0.7368 | 0.7895 | 0.7450 | 0.7550 | 1,264.1 | 1,319.1 |
| 철회 후 | 0 | 0 | 0 | 0 | 0 | 0 | 1,056.7 | 1,101.9 |

| 회귀 60문항 | 반환된 결과 수 | 새 KB | 기존 결과 Jaccard 평균 / 최솟값 | 기존 1위 유지 | 순서까지 동일 |
|---|---:|---:|---:|---:|---:|
| 기준 | 120 | 0 | 기준 | 60/60 | 60/60 |
| 적재 후 | 600 | 590 | 0.0833 / 0 | 3/60 | 0/60 |
| 철회 후 | 120 | 0 | 1.0000 / 1 | 60/60 | 60/60 |

- 단일 정답 문서를 기준으로 상위 5개에서 28/38, 10개에서 30/38을 회수했다. 공개 승격에서 제외한 내부 경험 8문항을 분모에 유지했다. 세 회차의 측정기 기준 상위 10개 중복은 0이었다. 같은 문서의 서로 다른 섹션이 순위를 차지하는 현상은 여전히 존재한다.
- 전용 평가셋의 기준값은 0이었다. 회귀군 600개 중 590개를 새 지식이 차지했고 기존 1위 보존은 5%였다. Jaccard는 순위 구성 변화의 지표다. 개별 답변의 정확성이 얼마나 변했는지는 별도 채점이 필요하다. P95는 207.6ms 증가했다. 단일 측정이라 인과관계를 단정할 수 없다.
- [기준](../../var/rag-kb/eval/baseline.json)·[적재 후](../../var/rag-kb/eval/after.json)·[철회 후](../../var/rag-kb/eval/withdrawn.json)의 질의 ID·순서·정답과 노출된 설정은 일치했다. 세 파일에 원래 질의 전체와 조건을 묶은 해시가 없고, 검색 시 임베딩 지문 필터를 비워 뒀다. 실제 채팅의 모든 필터가 일치하는 엄격한 A/B 수락은 보류한다. 이후 측정은 조건 해시가 없으면 통과시키지 않는다.
- **오프라인 가설**. 공개 기술 용어가 있는 질문만 적재 후 저장 순위를 쓰면 전용 25/38, 회귀 2/60개가 해당한다. Recall@1·3·5 0.6316, @10 0.6579, MRR 0.6353, nDCG 0.6404, Jaccard 0.9667이었다. `W/topic-reanalysis.json`에 기록했다. 같은 평가셋을 본 뒤에 만든 가설이고 새 검색 지연도 없다. 배포하거나 성공으로 집계하지 않았다.
- 다음 비교에서는 기존 후보 수를 먼저 보존하고 공개 문서용 후보를 별도로 가져와 문서별 중복을 제한한 뒤, 질문 적합도에 따라 기존 융합·재정렬로 넘긴다. 별도 미공개 질문에 대한 비교가 필요하다. 과거 `var/rag-fusion-1212-2651/REPORT.ko.md`는 다른 84문항의 오프라인 결과다. BM25 기본값 변경 근거로 합산하지 않았다.

## 7. 실제 채팅과 답변 품질

동결 평가셋에 없는 공개 기술 시나리오 세 가지를 준비했다. 임의의 사용자 세션을 재사용하지 않았다. 선택한 모델은 ChatGPT OAuth SOL 6.2다. 서버에서 실제 모델이 확인된 건은 공개 완료 요청 한 건이다.

| 관측 | 건수 | 결과와 근거 |
|---|---:|---|
| 적재 전 공개 | 3 | HTTP 200 3건, 브라우저 완료 0건. 서버 관측 `auxiliary_verification_terminated` 3건. `W/browser-before.json`, `W/server-before.json` |
| 적재 중 로컬 18180 | 1 | 검증 중 종료, 실제 모델·공개 여부 미확인. `W/server-local.json`, `W/local-incomplete.jpg` |
| 철회 직전 시작한 공개 요청 | 1 | 요청 해시 `e7ed8e218dc2`, 실제 모델 `gpt-6.2-sol`, 화면 완료 79,571ms. [서버 기록](../../var/rag-kb/r2-95ff51f4/server-public.json) · [화면 수치](../../var/rag-kb/r2-95ff51f4/ui-public.json) · [화면 캡처](../../var/rag-kb/r2-95ff51f4/public-hold.jpg) |

화면은 **탐색 12건 → 프롬프트 인용 가능 8건 → 최종 출처 0건**이었다. 고유 인용 위치 3건, 프롬프트 로컬 문서 0건, `PROMOTED_WITHHELD_AT_RELEASE`다. 서버에서는 처리 완료 후 공개 판정 `REJECT`, 사유 `verification_rejected`, 단계 `evidence_coverage`, 보완 출처 2건, `judgeUnavailable=true`로 기록됐다. 심사기 상태만으로 실패 원인을 확정할 수 없다. 22시 52분 43초 종료라서 철회 완료와 약 19초 겹쳤다. 웹·벡터 후보 중 어느 `kb-*`가 근거로 전달됐는지와 최종 주장 연결은 입증되지 않았다.

표본 5회 중 4회는 검사 완료 전 종료됐다. 관측 가능한 완료 1건 중 보류 1건, 최종 인용이 보인 요청 0건이다. 미완료를 보류로 세지 않았다. 근거 부족에 해당하는 원인별 비율, 사실 정확도, 인용 적합도는 비교 가능한 답변과 독립 채점이 부족해 **산정 불가**다. 서비스 전체의 보류율이나 안정성 개선으로 해석할 수 없다.

## 8. 검증, 자원 및 보존

| 실행 | 결과 | 근거 |
|---|---|---|
| Gradle 8.7 offline 집중 테스트 | 종료 0, Java 23/23, 실패·오류·생략 0, 20초 | `W/green-final.log`, `W/java-final.json`. 적재 14, 파서 3, 공개 공백 2, 기존 큐레이션 안전성 4 |
| 공동 배포 대상과 함께 실행한 Java 회귀 검사 | 종료 0, **430/430**, 실패·오류·생략 0, 32초 | `W/joint-focused.log`, `W/joint-java.json`. 앞의 23건 포함. 답변 공개 293, 최종 검증기 97, 모바일 복원·검색 설정 17 추가 |
| Python unittest discover | 종료 0, 7/7 | `W/pytest.log`. 원고 변조·자기 검증·복원·버전 백업·쌍 비교·중복 점수 포함 |
| 격리 백업 복원 | 승인본·영수증 10쌍 해시 일치, 최종 Java로 60개 고유 섹션과 manifest 일치, 추가 쓰기 0 | `W/backup-verify.json`, `W/recovery.json`, `W/check-corpus.log` |
| 격리 출력 bootJar | 종료 0, 15초. 기본 off 및 컴파일된 4개 클래스 대조 | `W/boot.log`, `W/jar-check.json` |
| 문서 일관성 | doc_tier_check, 변경 경로 wiki_refresh, wiki_lint 각 종료 0. 갱신 대상 0개 | `W/doc-checks.json` |
| 공개 후보 | 14개 파일의 변경 묶음을 로컬 원본에 대조해 재구성했다. 민감 패턴 검출 0. Git 쓰기 0 | [분리 패치](../../var/rag-kb/r2-95ff51f4/github-candidate.patch) SHA12 `8d79636e5ab5`, [파일별 해시](../../var/rag-kb/r2-95ff51f4/candidate-manifest.json) |

재현용 로컬 검사는 다음과 같다. 평가 재생은 저장된 결과만 읽는다.

```powershell
.\gradlew.bat test --offline --console=plain --tests "com.example.lms.service.knowledge.KbDocument*" --tests "com.example.lms.agent.KbPublicGapTest" --tests "com.example.lms.agent.KnowledgeCurationAndExplorationSafetyTest" --tests "com.example.lms.service.ChatWorkflowFinalVerificationReleaseGateTest" --tests "com.example.lms.service.FinalVerifierRuntimeContractTest" --tests "com.example.lms.api.ChatApiMobileRestoreAndSearchFlagTest"
python -B -m unittest discover -s scripts/rag_kb -v
python -B scripts/rag_kb/kb_dense_eval.py --label after --compare baseline --replay
python -B scripts/rag_kb/kb_dense_eval.py --label withdrawn --compare baseline --replay
python -B scripts/rag_kb/kb_dense_eval.py --label after --compare baseline --topic-replay
python -B scripts/doc_tier_check.py
python -B scripts/wiki_refresh.py --changed main/java/com/example/lms/service/knowledge/KbDocumentIngestService.java
python -B scripts/wiki_lint.py
```

평가 실측은 회차당 임베딩 2배치와 Pinecone 질의 98회였다. 인계 기준 측정을 제외한 이번 전후속 2회는 총 4배치·196질의다. 적재·재조회·채팅의 추가 호출은 별도다. 신규 유료 플랜은 사용하지 않았다. 실제 청구액과 CPU·GPU 사용량의 전후 분포는 측정하지 않았다. 기본 중단 파일은 `var/rag-kb/PAUSE`, 활성화 설정은 `KB_DOC_INGEST_ENABLED`이다. 현재 설정은 180초 주기, 주기당 300개 한도다. 유휴 조건·비용 제한·안전 중단을 운영에서 확인하기 전에는 기본 활성화하지 않는다.

공개 후보에는 Java 소스와 검증, Python 도구, 작성 양식·방법·대표 예시를 담았다. 내부 회귀 정답 경로를 후보에서만 `data/rag-kb/eval/regression-extra-v1.jsonl`로 분리했다. 평가 정답, 운영 원장, 환경 설정 파일, 런타임 저장소, 보고서와 JAR는 제외했다. 기존 로컬 구성과 별도로 배포 설정을 검토해야 한다. 로컬 기준 변경 묶음으로, 원격 main에 적용하거나 그 기준으로 빌드한 증거는 없다.

## 9. 운영 경험과 재개 순서

내부 작업 원장 `data/agent-handoff/codex-autonomy/rag-kb-autonomous-20261212-95ff51f4/journal.json`과 이 보고서에서 검색할 수 있도록 실패 조건과 재검증 기준을 기록했다. 자동 수집 대상과 분리한다.

1. **기존 순위 보존이 먼저다.** `store_source_rejected`는 일반 기술 문서와 그래프 전용 메타데이터의 충돌이었다. 승인 문서는 적재할 수 있게 됐지만 기존 후보가 두 개뿐인 풀에 60개를 일괄 추가하자 결과가 밀려났다. 같은 방식으로 재등록하지 않는다. 검색 담당자가 후보를 분리하고 전용·회귀·신규 미공개 질문의 동일 조건 실측으로 검증해야 한다.
2. **공백 신호를 최종 사유에 연결한다.** 답변 보류 담당자가 신호 `379fe3c06616`을 인수하고 한 요청에서 확정한 허용 사유를 한 번만 기록한다. 인용 오류는 근거 복구로, 신규 주제는 공개 출처 확인으로 분기한다. 작업 ID·주제·문서 버전으로 중복을 방지하고 기존 결과가 있으면 재사용한다. 공백 0건일 때 무호출을 검증한다.
3. **한 번의 공동 배포로 확인한다.** 타 작업자의 변경 확정, 회귀 해소와 단일 portAuth 확보 후 중앙 사이클에서 후보 JAR·이전 빌드·새 run을 고정한다. 실제 한 섹션 수정, 철회와 재승격, 재시작, 사용자 요청 양보·중단·재개를 같은 릴리스에서 확인한다. 복구 시에는 백업 쌍과 manifest를 대조하고 개별 ID를 재조회한다. 외장·오프사이트 백업은 미확인이다.
4. **답변 공개까지 검증한다.** 같은 요청의 KB 문서와 섹션, 검색 순위, 프롬프트 근거, 공개 결정, 화면 인용을 이어서 대조한다. 전후의 독립 정답 채점과 기존 서비스 안정성까지 통과해야 기본 적재 활성화를 검토할 수 있다. 출처가 없는 관계는 그래프에 넣지 않는다.
5. **GitHub 반영은 별도다.** 로컬 검증 자료만 보존한다. 사용자 승인 전 main 병합·푸시는 진행하지 않는다.

**검증 책임**. SOL-04가 저장 결과와 보류 기록을 독립 재계산했고, 부모가 R2 §8-1 전체 판정을 맡았다. SOL-05의 별도 최종 판정은 회수하지 못했다. 해당 역할의 수락을 통과로 집계하지 않았다.

**보류 범위**는 운영 재적재·공동 배포·자동 활성화와 타 소유 경로의 수정이다. 최초 차단 근거는 공동 소유권 미확정이며 검색 회귀와 공개 인용 부재도 독립적인 중단 사유다. 로컬 검증, 백업 복원, 운영 색인 회수와 제출 후보 분리는 완료했다. 저장소 전체를 중단하지 않았다.
