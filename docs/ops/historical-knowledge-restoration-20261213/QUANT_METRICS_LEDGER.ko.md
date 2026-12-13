# AbandonWareAi 정량지표·원본 근거 복원 원장 (`2026-05..12`)

> **검증 원칙 (§3)**: 완료 보고의 주장만으로 채택하지 않고 실제 커밋·산출물·테스트·저장소 스냅샷과 대조했다. 표본/조건이 현행 라이브와 다른 수치는 **`[과거 참고 전용]`**, 동일 기준선·고정 파일/오프라인 통제 비교로 재검증 가능한 수치는 **`[현재 비교 가능]`**으로 엄격히 분리했다. 확인되지 않은 수치는 임의로 생성하지 않았다.

---

## 1. 검색 정확도 및 재현율

| 구분 | 지표·수치 | 측정 조건 · 표본 · 데이터셋 | 원본 근거 (SHA / 경로) | 현재 유효성 |
|---|---|---|---|---|
| `[과거 참고 전용]` | 초기 경험 트레일러 회상 수락률 **10/12 → 12/12** | 구조화 `Pattern:`·`Failed-Approach:` 적용 12건 오프라인 회상 (`precision@k`/`recall@k` 정답셋 미기록) | `a42736ba`, `2fc0a09c`, `f8d89568` · [`exp-absorb-uaw FINAL_REPORT.md:14`](../exp-absorb-uaw-20261206/FINAL_REPORT.md#L14) | 참고 전용 (아래 38× 지연으로 방식 배제) |
| `[현재 비교 가능]` | 공유 Pinecone 60섹션 대량 적재 전용군 **Recall@1/3/5 `0.7368`**, **@10 `0.7895`**, **MRR@10 `0.7450`**, **nDCG@10 `0.7550`** vs **회귀 60문항 Jaccard `0.0833`**, 기존 1위 유지 **`3/60` (`5%`)**, 순서 동일 **`0/60`** | 2026-12-12 `rag-kb-autonomous-20261212-95ff51f4`; 인덱스 `brilliant-aspen` (`text-embedding-3-small` 1536d); 동결 38문항(30+8) + 회귀 60문항(30+30); 새 KB가 상위10 `590/600` 점유해 **전량 철회** (`Jaccard 1.0000`, `60/60` 복구 확인) | [`AUTONOMOUS_KNOWLEDGE_ACCUMULATION_REPORT.ko.md:122-135`](../../reports/AUTONOMOUS_KNOWLEDGE_ACCUMULATION_REPORT.ko.md#L122-L135) | **실패 교훈 채택** (`FAILURE_LESSON_PRESERVE`) |

- **라이브 미측정**: 현재 `/chat` 실 운영 트래픽의 동일 질의·정답셋 기준 live `precision@k` / `recall@k`.

---

## 2. RAG 답변 품질 및 근거 인용 정확도

| 구분 | 지표·수치 | 측정 조건 · 표본 · 데이터셋 | 원본 근거 | 현재 유효성 |
|---|---|---|---|---|
| `[과거 참고 전용]` | 이전 인용 E2E **D `4/7`**, 별도 실제 요청 **E `1/8`** | 서로 다른 실패 경계 기록 (`astra-interview-citations-20261208/REPORT.ko.md` 인덱스 인용) | [`EVIDENCE_INDEX.ko.md`](../../portfolio/EVIDENCE_INDEX.ko.md#L16) | 참고 전용 |
| `[과거 참고 전용]` | 고정 그래프 JS `1dc7f554` 교차검사 **`6 PASS / 2 FAIL`** | 공개 고정 그래프 JS `1dc7f554`를 SOL-03 후보 검사에 연결한 개별 픽스처 결과 | [`EVIDENCE_INDEX.ko.md`](../../portfolio/EVIDENCE_INDEX.ko.md#L41) · [`sol-04-quant-metrics.md:19`](sol/sol-04-quant-metrics.md#L19) | 고정 스냅샷 경계 검증 |
| `[과거 참고 전용]` | 작업트리 후보 그래프 UX+답변 렌더러 **`12/12 PASS`** | 별개 작업트리 후보 픽스처 집합 (`1dc7f554` 6 PASS/2 FAIL과 테스트 집합이 달라 직접 증감 차 산출 불가) | [`EVIDENCE_INDEX.ko.md`](../../portfolio/EVIDENCE_INDEX.ko.md#L41) · [`sol-04-quant-metrics.md:19`](sol/sol-04-quant-metrics.md#L19) | 보완 활용 (`ADAPT_FOR_CURRENT`) |
| `[과거 참고 전용]` | `b80aca05` 최종 응답 복구 인용 연속성 회귀 테스트 **210줄** 추가 (`ChatWorkflow` + `EvidenceAnswerComposer`) | 2026-07-27 사이드 브랜치 `codex/chat-citation-continuity-owned-v2` (현행 `HEAD`에 해당 테스트 파일 부재) | `git show b80aca05` | 테스트 이식 검토 대상 |
| `[과거 참고 전용]` | 60섹션 적재 직전 공개 실채팅 **5회 중 완료 1건(`79,571ms`)**: 탐색 `12`→프롬프트 인용 `8`→최종 출처 `0` (`REJECT: evidence_coverage`) | 모델 `gpt-6.2-sol`, 요청 해시 `e7ed8e218dc2`, 철회 완료와 19초 중첩 (`4건` 사전 종료) | [`AUTONOMOUS_KNOWLEDGE_ACCUMULATION_REPORT.ko.md:144-152`](../../reports/AUTONOMOUS_KNOWLEDGE_ACCUMULATION_REPORT.ko.md#L144-L152) | 참고 전용 |

- **라이브 미측정**: 실제 `/chat` 라이브 답변의 주장별 인용 지지율 및 사실성(실 모델 전송 `0건`).

---

## 3. 응답 지연시간 및 검색 처리시간

| 구분 | 지표·수치 | 측정 조건 · 표본 · 데이터셋 | 원본 근거 | 현재 유효성 |
|---|---|---|---|---|
| `[과거 참고 전용]` | **`CEX-COLD-RECALL-001`**: **`201 ms → 7,672 ms` (`~38.2배` 악화)** | 초기 Git 경험 회상에서 비캐시 콜드 요청마다 `git` 서브프로세스 스캔 실행 (`a42736ba`) | [`exp-absorb-uaw FINAL_REPORT.md:14,42`](../exp-absorb-uaw-20261206/FINAL_REPORT.md#L14) | **영구 배제 교훈** |
| `[현재 비교 가능]` | **신규 정적 카탈로그 조회**: post-import 콜드 **`17.85 ms`** (프리인덱싱 전 `87.01ms`→개선), 웜 Java 질의 **`2.23 ms`**, 웜 반복 **`1.45 ms`** (Git subprocess **`0회`**); E2E 6건 실측 콜드 **`8.25 ms`**, 웜 **`1.14~4.01 ms`** | 동일 `HEAD 7491f893`, `docs/kb/historical-dev-knowledge-catalog.json` (`38건`, `82,327 B`, `sha256[:12]=5650077dc3b9`, `e2e_recall_bench.json`) 실측 | [`scripts/dev_knowledge_catalog.py`](../../../scripts/dev_knowledge_catalog.py) · `test_dev_knowledge_catalog.py` | **즉시 재사용 (`IMMEDIATE_REUSE`)** |
| `[현재 비교 가능]` | **Orchestra 저장소 2,020건 full-scan p95**: SQLite WAL **`10.317 ms`** vs 원자적 JSON **`350.130 ms`** | 단일 호스트 합성 2,020건 (`550d71f0`); 복구·이식성 우선으로 **JSON 의도적 유지** | [`ORCHESTRA_STORAGE_DECISION.md`](../../kb/ORCHESTRA_STORAGE_DECISION.md) | **설계 근거 보존 (`IMMEDIATE_REUSE`)** |
| `[과거 참고 전용]` | 오케스트레이션 보드 75쌍·32클레임 **p95 `24.580 ms → 4.578 ms`** (정규화 `73,728 → 2,304`, 단위는 인덱스에 미기재) | `0/1`클레임에서는 개선 없음; 정책 `1385d20f` | [`EVIDENCE_INDEX.ko.md`](../../portfolio/EVIDENCE_INDEX.ko.md#L26) | 참고 전용 |
| `[현재 비교 가능]` | Pinecone 98문항 질의 전용 **P50 `1,053.5→1,264.1→1,056.7 ms`**, **P95 `1,111.5→1,319.1→1,101.9 ms`** | 임베딩·LLM 생성 제외 순수 Pinecone 질의 시간 (`207.6ms` P95 증가 후 철회 복구) | [`AUTONOMOUS_KNOWLEDGE_ACCUMULATION_REPORT.ko.md:120-126`](../../reports/AUTONOMOUS_KNOWLEDGE_ACCUMULATION_REPORT.ko.md#L120-L126) | 기준선 복구 확인 |

---

## 4. 토큰 사용량 및 에이전트 작업 효율

| 구분 | 지표·수치 | 측정 조건 · 표본 · 데이터셋 | 원본 근거 |
|---|---|---|---|
| `[현재 비교 가능]` | **Codex 90일 원격측정**: 대상 `685`개 rollout 중 표본 `60`개, `commands=1,750`, `failed=195` (`success=0.8886`), `repeatRuns=6`, `repeatExtraCalls=8`, `encodingErrors=29`, `compactions=1`, `waitCalls=25`, `sessionTokens=447,596,760` (`54`개 토큰 세션), `inputTokens=322,300,980`, `outputTokens=1,078,578` | `scripts/codex_efficiency_audit.py` 실측 (`var/.../codex_efficiency_90d.json`, `60/685` 표본, 스캐너 파일 `62` 중 `25`건 절단) | [`sol-04-quant-metrics.md:30-32`](sol/sol-04-quant-metrics.md#L30-L32) · [`sol-03-session-decisions.md:181`](sol/sol-03-session-decisions.md#L181) |
| `[현재 비교 가능]` | **문서 중복 읽기·출력 잘림 낭비 (`tokenWaste`)**: `agentsMdReads=12`, `skillMdReads=91`, `docRereadBytes=354,683`, `docMentionsOutBytes=1,729,430`, `truncatedOutputEvents=103` (`1,152,720` tokens), **추정 낭비 `estWastedTokens=1,241,390`** (`offloadRoi.delegationRatioObserved=0.0109`) | 동일 90일 감사 (`2026-12-13` 생성; `estRepeatTokensSaveable=2,046,156`은 추정치, 짝지은 대조군 없음) | `var/hist-know-restore-20261213/codex_efficiency_90d.json` |
| `[현재 비교 가능]` | **상주 규칙 바이트 슬림화**: **`3,077 B → 1,176 B`** (`-61.8%`); `CONTEXT_PACK.md` 상한 **`<=200줄, <=12KB`** | 에피소드·과거 이력을 온디맨드 회상으로 분리, 구조 압축 `450/650`자 가드 보존 | [`agy-skill-mem-git FINAL_REPORT.md`](../agy-skill-mem-git-20261206/FINAL_REPORT.md#L29) |
| `[현재 비교 가능]` | **Antigravity Desktop 세션 패턴 (`130` 등록 · `75` 적격 · `24` 표본)**: 도구 성공률 **`99.41%`** (`2,181/2,194`, `observed=2,362`), 캐시 점유 **`94.57%`**, **`repeatDriftRatio=3.2759`** (`early=0.0058→late=0.019`), `hookContradictionCount=0`, `checkpointCompactions=7` | `scripts/agy_desktop_session_patterns.py` JSON 스냅샷 (`var/.../agy_session_patterns.json`) | `var/hist-know-restore-20261213/agy_session_patterns.json` |
| `[현재 비교 가능]` | **codex-autonomy 저널-커밋 연결률**: 전체 **`4,608`건** 중 `verified 2,046`건 대비 커밋 SHA 기록 **`14건 (0.68%)`**, 전 상태 합계 `21건 (0.46%, partial 2건 포함)` | `mine_historical_corpus.py` 전수 파싱 (`AUTO:committed=` 또는 이벤트 `commits`) | [`sol-03-session-decisions.md:10-16`](sol/sol-03-session-decisions.md#L10-L16) |
| `[과거 참고 전용]` | `codex_session_friction.py` 90일 마찰 감사: 스캔 `713` · 매치 **`709`파일**, `token_usage_records=30,800`, `compactions=102`, `delegation_coordination_calls=916`, `secret_pattern_any=29` | 90일 rollout 전수 스캔 JSON 스냅샷 (`var/.../codex_friction_90d.json`) | `var/hist-know-restore-20261213/codex_friction_90d.json` |

---

## 5. 검색 + 그래프 + 재정렬 기법 조합별 성능

- **`[현재 비교 가능]` 구조 확인 (`1dc7f554`)**: `HybridRetriever` softmax/Weighted RRF/RRF 선택(2782~2784) → 융합 이후 그래프 보강(2120) · `SeededGraphWitness` · `DynamicContextCompressor` 유일 종단 경로 보존 → `ChatRerankStep` 재정렬.
- **미측정 공백**: 동일 질의·정답셋에서 **검색 단독 / 검색+그래프 / 검색+재랭킹 / 전체 조합** 4분할의 정밀도·인용률·지연시간 A/B 수치는 저장소 내 미측정 (`application.yml` 상 `RETRIEVAL_KG_NEO4J_ENABLED=false`, `ONNX_ENABLED=false`).

---

## 6. 기능 활성화 조건에 따른 성능 변화 (`4원 오프라인 JVM 통제 비교`)

- **측정 조건**: 2026-12-06 오프라인 JVM 통제 비교, 기준 HEAD `d325a1e2`, 동일 **12개 시나리오**(신규 미학습 `HO2-01..06` 6개 포함), 출처 `four_way_java_observed_comparison.json` ([`exp-absorb-uaw FINAL_REPORT.md:35-38`](../exp-absorb-uaw-20261206/FINAL_REPORT.md#L35-L38)).

| 활성 조건 | 전체 통과 (12) | 미학습 통과 (6) | 문맥 오염 | 금지된 `429` 폴백 | 비고 (`[현재 비교 가능]`) |
|---|---:|---:|---:|---:|---|
| Baseline | `2/12` | `2/6` | 6건 | 2회 | 기준선 |
| Context-Refinement-Only | `9/12` | `5/6` | 0건 | 0회 | 문맥 정제 단독 |
| Experience-Guided-Only | `2/12` | `1/6` | 6건 | 2회 | 단독 적용 시 미학습 `-1/6` 퇴행 (`DIRECT_ANSWER` 1회) |
| **Combined (문맥 정제 + 경험 가이드)** | **`12/12`** | **`6/6`** | **0건** | **0회** | 문맥 정제 단독 대비 전체 `+3/12`, 미학습 `+1/6` |

- **라이브 미측정**: `18180` 실서버에서의 `no-search` / 경량 검색 / Self-Ask ON·OFF 조건별 빈도 및 품질 비교.

---

## 7. 테스트 결과 및 회귀 검증 기록

| 구분 | 스위트 · 대상 | 결과 | 조건 / 커밋 기준 |
|---|---|---|---|
| `[현재 비교 가능]` | UAW 오프라인 후보 Gradle + Python | Gradle **7개 스위트 JUnit 93/93 PASS** (`0` fail, `0` skip) + **pytest 104건·subtest 34건 PASS** | `d325a1e2` · 독립 검수 `01a24a7e` (`FINAL_REPORT.md:6,35`) |
| `[현재 비교 가능]` | 공개 고정 스냅샷 `1dc7f554` Java/JS/BFF/픽스처 | `:compileJava` **exit 1** (선행 어댑터 참조 `b8547962` 포함 대조 시 **exit 0**으로 `EVIDENCE_INDEX.ko.md`에 보고됨; `b8547962`는 로컬 Git 미해석); Node JS **27/27**, Next BFF **22/22**, G2 **7/7**, cost **4/4** | `1dc7f554` (`EVIDENCE_INDEX.ko.md:35-38`) |
| `[과거 참고 전용]` | `PROTOTYPE_AUTH` 릴리스 게이트 수정 | `:compileJava exit 0`, release-gate 스위트 **29/29 PASS**, 라이브 `18180` HTTP `200` | `d7c829da` (2026-09-24) |
| `[과거 참고 전용]` | Devin Wave 23–35 스크립트 테스트 가속 | `test_agent_change_plane` **`77s→20s`**, `test_git_ship_easy` **`69s→34s`**, `test_git_ship_release_main` **`51s→30s`**, `test_script_standards` **`77s→62s`** | `d8c566d9`, `199be638`, `c0e11b6b`, `46c6ed8e` (2026-10-26) |
| `[과거 참고 전용]` | `codex90d.springDevCycleKpis` | 총 9회: Gradle 5, 재기동/리로드 1, 격리 JAR 스모크 3, 실패/재시도 0 (브라우저/배포/신선도 각 0) | `codex_efficiency_90d.json` |

---

## 8. 채택 vs 기각 정량 근거 및 접근 불가/미측정 한계

- **채택 근거**:
  - Combined 문맥정제+경험가이드 (`12/12`, 미학습 `6/6`, 오염 `0`, 금지429 `0`) -> 게이트 뒤 정선 경험만 결합.
  - 상주 `pwsh`/메모이제이션 (`77s→20s` 등) -> 스크립트 테스트 표준 패턴으로 채택.
  - 정적 카탈로그 선택 조회 (`17.85ms` 콜드 / `1.45ms` 웜, Git `0회`) -> 콜드 Git 회상 대체.
- **기각·철회 근거**:
  - 비캐시 콜드 Git 회상 (`201→7,672ms`, `38배` 악화) -> 영구 배제.
  - 경험 가이드 단독 적용 (`2/12`, 미학습 `1/6`, 문맥 오염 6건) -> 게이트 없는 단독 경험 주입 배제.
  - 공유 Pinecone 60섹션 대량 적재 (`Jaccard 0.0833`, 1위 보존 `3/60`, P95 `+207.6ms`) -> 전량 철회 및 기본 `false`.
- **미확인/접근 한계**:
  - **2026년 5월 커밋**: 현재 로컬 저장소 전체 참조(`refs/*`)에서 2026년 5월 커밋이 `0건`(2025-08·2026-01 이후 공백을 거쳐 2026-06부터 연속 재개)이므로 5월 기록은 로컬 Git/아카이브에서 복원 불가.
  - **`refs/notes/rationale` (273건) vs `ledger` (597건)** 1:1 대조 및 `4150b282`·`b80aca05`·`fabe35af` 부재 테스트의 현행 JDK 17 재실행은 별도 Java 세션에서 추가 검증 필요.
