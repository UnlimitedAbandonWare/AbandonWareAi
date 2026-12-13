[CODEX GPT-6.2-SOL SUCCESS] Session: C:\AbandonWare\demo-1\demo-1\src\data\agent-handoff\agy-codex\20261213-083111-exec-crgtrdxa

--- Output ---
# AbandonWareAi 정량·출처 감사 | SOL 6.2 #4

**오프라인 통제 비교에서는 문맥 정제와 경험 가이드를 함께 적용한 후보가 가장 많은 시나리오를 통과했습니다.** 현재 공개 `/chat`의 검색 품질, 인용 정확도, 지연 개선을 판정할 동일 조건의 실측은 지정 입력에서 확인되지 않았습니다.

`[현재 비교 가능]`은 입력에 기준 아티팩트와 대조 조건이 명시된 비교에만 붙였습니다. 적용 범위는 해당 오프라인 실험 또는 고정 소스 검사입니다. `[과거 참고 전용]`은 이전 실행 기록, 운영 로그 집계, 출처를 확인하지 못한 과거 주장에 붙였습니다. 지정한 세 입력만 읽었고 연결된 원본 아티팩트와 라이브 환경은 조회하지 않았습니다.

## 1. 검색 정밀도·재현율

- **[과거 참고 전용]** 초기 경험 트레일러 실험의 **수락률 10/12 → 12/12**. 조건은 구조화된 `Pattern:`·`Failed-Approach:`를 사용한 초기 Git 경험 회상 실험이며 관련 커밋은 `a42736ba`, `2fc0a09c`, `f8d89568`입니다. 입력에 관련 문서 정답셋, 질의 목록, 검색 깊이 `k`가 없어 이 결과로 검색 precision@k·recall@k를 계산할 수 없습니다. [FINAL_REPORT.md A.1](C:/AbandonWare/demo-1/demo-1/src/docs/ops/exp-absorb-uaw-20261206/FINAL_REPORT.md:14)
- **[과거 참고 전용] 벌크 업서트 `Jaccard 0.0833` 철회 반례 — 출처 미확인.** 요청문에 제시된 값이며 허용된 세 입력에서 값과 원본을 찾지 못했습니다. 비교 집합, 표본 수, 전후 조건, 커밋·아티팩트, 철회 기록이 모두 미확인입니다. 정량 판정에서 제외했습니다.
- **라이브 미측정:** 동일 질의·인덱스 스냅샷·정답셋 기준 precision@k, recall@k 및 업서트 전후 집합 유사도.

## 2. RAG 답변 품질·인용 정확도

- **[과거 참고 전용]** 이전 인용 E2E의 D **4/7**, 별도 E 실제 요청 **1/8**. 입력은 두 결과를 서로 다른 실패 경계로 기록합니다. 원본은 인덱스가 지목한 `astra-interview-citations-20261208/REPORT.ko.md`이며 질의별 채점과 후보 바이트는 허용 입력에서 확인되지 않습니다. [EVIDENCE_INDEX.ko.md E08](C:/AbandonWare/demo-1/demo-1/src/docs/portfolio/EVIDENCE_INDEX.ko.md:16)
- **[현재 비교 가능]** 공개 고정 그래프 JS `1dc7f554accc275affe8a57f676e832f5fb0a7eb`를 SOL-03 후보 검사에 연결한 결과 **6 PASS·2 FAIL**. 작업트리 후보 그래프 UX와 답변 렌더러 검사는 **12/12 PASS**. 각 픽스처의 결과는 확인되며, 테스트 집합이 달라 전후 인용 정확도의 변화량은 산출할 수 없습니다. [EVIDENCE_INDEX.ko.md 인용 경계 교차 검사](C:/AbandonWare/demo-1/demo-1/src/docs/portfolio/EVIDENCE_INDEX.ko.md:41)
- **라이브 미측정:** 포트폴리오 감사에서 실제 모델 송신 **0건**. 현재 답변의 사실성, 주장별 인용 지지율, 인용 누락률, 브라우저에서의 인용 복원은 미검증입니다. [EVIDENCE_INDEX.ko.md E08](C:/AbandonWare/demo-1/demo-1/src/docs/portfolio/EVIDENCE_INDEX.ko.md:16)

## 3. 응답 지연·검색 처리 시간

- **[과거 참고 전용] `CEX-COLD-RECALL-001` — 201 ms → 7,672 ms, 약 38배 악화.** `a42736ba`·`2fc0a09c`·`f8d89568` 초기 경험 회상 실험에서 비캐시 콜드 요청마다 서브프로세스와 Git 스캔을 실행한 조건입니다. 지연 반복 횟수, 분포, 하드웨어는 미기재입니다. 수락 개선이 기록됐지만 이 런타임 회상 방식은 배제됐습니다. [FINAL_REPORT.md A.1](C:/AbandonWare/demo-1/demo-1/src/docs/ops/exp-absorb-uaw-20261206/FINAL_REPORT.md:14) · [배제 결정](C:/AbandonWare/demo-1/demo-1/src/docs/ops/exp-absorb-uaw-20261206/FINAL_REPORT.md:42)
- **[과거 참고 전용]** 오케스트레이션 보드 **75쌍**, **32개 클레임** 조건의 p95 **24.580 → 4.578 ms**, 정규화 값 **73,728 → 2,304**. **0/1개 클레임** 조건에서는 개선이 관측되지 않았습니다. 정규화 값의 단위는 인덱스에 미기재입니다. 정책 `1385d20f`, ADR `550d71f00d5fd136b83418dd791b32b183a119bf`에 연결된 보드 측정입니다. [EVIDENCE_INDEX.ko.md E18](C:/AbandonWare/demo-1/demo-1/src/docs/portfolio/EVIDENCE_INDEX.ko.md:26)
- **라이브 미측정:** 현재 `/chat`의 첫 토큰·완료 지연과 검색·그래프·재랭킹 단계별 처리 시간, 콜드·웜 조건별 분포.

## 4. 토큰 사용량·에이전트 워크플로 효율

- **[과거 참고 전용] `codex90d.totals` 관측값 전체:** `commands=1750`, `failed=195`, `repeatRuns=6`, `repeatExtraCalls=8`, `interactiveWaits=1`, `encodingErrors=29`, `compactions=1`, `waitCalls=25`, `sessionTokens=447596760`, `sessionsWithTokens=54`. JSON의 HEAD 필드는 `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76`입니다. 집계의 정확한 시작·종료일, 전체 세션 수, 명령과 토큰의 세션별 대응은 미기재입니다. [sol4_input.json `codex90d.totals`](C:/AbandonWare/demo-1/demo-1/src/var/hist-know-restore-20261213/sol4_input.json:4)
- **[과거 참고 전용]** 동일 JSON의 `offloadRoi`는 로컬 명령 **1,750회**, 위임 실행 **19회**, 위임 조정 **23회**, `delegationRatioObserved=0.0109`, `delegationSharePct=1.07`, `commandSuccessRate=0.8886`을 기록합니다. `estTokensPerCall=255769.6`과 추가 반복 **8회**에 대한 `estRepeatTokensSaveable=2046156`은 추정입니다. 실제 절감량을 확인할 짝지은 대조군은 없습니다. [sol4_input.json `offloadRoi`](C:/AbandonWare/demo-1/demo-1/src/var/hist-know-restore-20261213/sol4_input.json:17)
- **[과거 참고 전용]** 같은 JSON의 `tokenWaste`는 `agentsMdReads=12`, `skillMdReads=91`, `docMentionsOutBytes=1729430`, `inputTokens=322300980`, `outputTokens=1078578`, `docRereadBytes=354683`, `truncatedOutputEvents=103`, `truncatedOutputTokens=1152720`, `estWastedTokens=1241390`입니다. 이 하위 집계의 표본·산식과 `sessionTokens`와의 대응은 미기재입니다. [sol4_input.json `tokenWaste`](C:/AbandonWare/demo-1/demo-1/src/var/hist-know-restore-20261213/sol4_input.json:30)
- **라이브 미측정:** 동일 작업의 직접 실행·위임 A/B에서 수락 결과당 토큰, 경과 시간 및 조정 비용. `/chat` 요청당 입력·출력 토큰도 미측정입니다.

## 5. 검색 + 그래프 + 재랭킹 조합 성능

- **[현재 비교 가능]** 공개 고정 커밋 `1dc7f554accc275affe8a57f676e832f5fb0a7eb`의 인덱스에서 Hybrid/RRF 융합 호출부, 융합 이후 그래프 경로, `ChatRerankStep`, 동일 URL 보존 테스트 소스를 확인할 수 있습니다. 해당 경계의 실행 결과와 각 구성요소의 독립 성능 수치는 입력에 없습니다. 아래 4원 비교가 바꾼 조건은 문맥 정제와 경험 가이드입니다. [EVIDENCE_INDEX.ko.md E05](C:/AbandonWare/demo-1/demo-1/src/docs/portfolio/EVIDENCE_INDEX.ko.md:13) · [E11](C:/AbandonWare/demo-1/demo-1/src/docs/portfolio/EVIDENCE_INDEX.ko.md:19)
- **라이브 미측정:** 동일 질의에서 검색 단독, 검색+그래프, 검색+재랭킹, 전체 조합의 검색 품질·인용 품질·지연 변화량.

## 6. 기능 활성화 조건별 차이

**[현재 비교 가능]** 2026-12-06 오프라인 JVM 통제 비교. 동일 **12개 시나리오**, 그중 신규 미학습 `HO2-01..06` **6개**. 보고서 기준 HEAD `d325a1e2d00e7c45226ed7c455a543ad4feda6a7`, 결과 출처 `four_way_java_observed_comparison.json`. [FINAL_REPORT.md B.2](C:/AbandonWare/demo-1/demo-1/src/docs/ops/exp-absorb-uaw-20261206/FINAL_REPORT.md:35)

| 활성 조건 | 전체 통과 | 미학습 통과 | 문맥 오염 | 금지된 `429` 폴백 |
|---|---:|---:|---:|---:|
| Baseline | 2/12 | 2/6 | 6건 | 2회 |
| Context-Refinement-Only | 9/12 | 5/6 | 0건 | 0회 |
| Experience-Guided-Only | 2/12 | 1/6 | 6건 | 2회 |
| Combined | 12/12 | 6/6 | 0건 | 0회 |

- **[현재 비교 가능]** 같은 시나리오에서 Combined는 문맥 정제 단독 대비 전체 **+3/12**, 미학습 **+1/6**. 경험 가이드 단독은 Baseline과 전체 수락이 같았고 미학습에서 **−1/6**이었습니다. `DIRECT_ANSWER` 경험 조회는 경험 가이드 단독 **1회**, Combined **0회**였습니다. [FINAL_REPORT.md B.2](C:/AbandonWare/demo-1/demo-1/src/docs/ops/exp-absorb-uaw-20261206/FINAL_REPORT.md:37)
- **라이브 미측정:** 실제 경량 검색, `no-search`, 정정 턴, Self-Ask 조건별 활성화 빈도와 품질·지연 차이.

## 7. 테스트·회귀 기록

- **[현재 비교 가능]** UAW 오프라인 후보에서 격리 Gradle **7개 스위트, JUnit 93건·실패 0·스킵 0**, Python **pytest 104건·subtest 34건 통과**. 기준 HEAD는 `d325a1e2d00e7c45226ed7c455a543ad4feda6a7`이며, 독립 검수는 `01a24a7e-0628-7e60-97e9-6b5aa3251c23`에 귀속됩니다. [FINAL_REPORT.md 독립 검수](C:/AbandonWare/demo-1/demo-1/src/docs/ops/exp-absorb-uaw-20261206/FINAL_REPORT.md:6) · [B.2](C:/AbandonWare/demo-1/demo-1/src/docs/ops/exp-absorb-uaw-20261206/FINAL_REPORT.md:35)
- **[현재 비교 가능]** 공개 고정 `1dc7f554accc275affe8a57f676e832f5fb0a7eb`, 오프라인 JDK 17에서 `:compileJava` **exit 1**. 같은 Gradle·캐시에 선행 어댑터 `b85479623184`만 넣은 대조는 컴파일·버전 검사 **exit 0**. 같은 공개 스냅샷의 압축 추출 픽스처는 대역 javac 오류 **12건**, 테스트 **0건 실행**, **exit 1**입니다. [EVIDENCE_INDEX.ko.md 공개 Java·압축 검사](C:/AbandonWare/demo-1/demo-1/src/docs/portfolio/EVIDENCE_INDEX.ko.md:35)
- **[현재 비교 가능]** 같은 공개 고정 스냅샷의 Node JS 검사 **27/27**, 합성 fetch·스트림 사용 Next.js BFF **22/22**, 공개 blob 기반 G2 기한 픽스처 **7/7**, 방법 비용 픽스처 **4/4**. 각 수치는 해당 검사 집합에 귀속됩니다. [EVIDENCE_INDEX.ko.md 새로 실행한 검사](C:/AbandonWare/demo-1/demo-1/src/docs/portfolio/EVIDENCE_INDEX.ko.md:38)
- **[과거 참고 전용]** `codex90d.springDevCycleKpis`는 **9회** 중 Gradle **5**, 재기동·리로드 **1**, 격리 JAR 스모크 **3**, 실패·재시도 각각 **0**을 기록합니다. 같은 집계에서 브라우저 검증·배포·빌드 최신성 검사는 각각 **0회**입니다. [sol4_input.json `springDevCycleKpis`](C:/AbandonWare/demo-1/demo-1/src/var/hist-know-restore-20261213/sol4_input.json:41)
- **미실행:** UAW의 `18180` 운영 JVM 반영·실브라우저 OAuth 대조, 공개 고정본의 Java RED 이후 JUnit·JAR·기동, 독립 외부 클론의 전체 빌드·기동 수락. [FINAL_REPORT.md B.3](C:/AbandonWare/demo-1/demo-1/src/docs/ops/exp-absorb-uaw-20261206/FINAL_REPORT.md:42) · [EVIDENCE_INDEX.ko.md 이전 기록의 증명 범위](C:/AbandonWare/demo-1/demo-1/src/docs/portfolio/EVIDENCE_INDEX.ko.md:50)

## 8. 채택·배제의 정량 근거

- **[현재 비교 가능]** Combined의 오프라인 후보 채택 근거는 §6의 전체·미학습 통과 및 오염·금지 폴백 결과입니다. 콜드 서브프로세스 회상은 §3의 지연 반례로 배제됐습니다. 위험 분류 교정과 배지 확장은 활성 리스 때문에 보류됐으며 성능 판정값은 없습니다. [FINAL_REPORT.md B.2–B.3](C:/AbandonWare/demo-1/demo-1/src/docs/ops/exp-absorb-uaw-20261206/FINAL_REPORT.md:35)
- **[과거 참고 전용]** UAW 캠페인 `agy-exp-uaw-20261206.fleet-progress.json`은 Devin 역할 **20개 계획**, 네이티브 큐 **4개 등록·대기**, SOL 폴백 **4개 투입 중 3개 채택·1개 전달 만료 보류**, 감독기 **12개 대기**를 기록합니다. 분모 **4**인 폴백 수락과 분모 **20**인 계획은 별개입니다. [FINAL_REPORT.md D](C:/AbandonWare/demo-1/demo-1/src/docs/ops/exp-absorb-uaw-20261206/FINAL_REPORT.md:65)
- **[과거 참고 전용]** 별도 포트폴리오 배치는 2026-12-08 22:49:43 KST 관리 큐에서 등록·네이티브 시작·반환·종료 **20/20**, `conversation.export`의 SWE-2.1 Max **20/20**, 브리지 공식 수락 **19/20**을 기록합니다. D06은 지정 테스트가 없어 `NEEDS_CONFIRM / NOT_RUN`으로 남았습니다. [EVIDENCE_INDEX.ko.md 에이전트 실행](C:/AbandonWare/demo-1/demo-1/src/docs/portfolio/EVIDENCE_INDEX.ko.md:54)
- **라이브 미측정:** 통합 후보의 운영 채택 후 효과. 벌크 업서트 철회의 정량 근거는 §1의 원본 결손으로 확인할 수 없습니다.

`LOOP_CHECKS: 8/9` (감사 항목 8개 검토 완료, 벌크 업서트 반례의 원본·철회 기록 확인 1개 미충족)
