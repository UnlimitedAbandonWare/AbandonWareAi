# AbandonWareAi 중단 세션 복구 및 후보 검증 보고서

RESULT: PARTIAL - 2026-12-13 KST에 두 세션을 복구했다. 격리 후보의 Java 508건과 JS 17건이 통과했다. 공유 소스 반영과 운영 성능 판정은 보류했다.

EVIDENCE: `python -B var/chat-practical-output-20261213/recovery/verify_archive.py --tests` → code=0, sha256=fa45e454efaa04aa34260b9bd6c230cdc7723b0419f63122ab05164d790516fa

작업 ID는 `rec13-dual-01a26d19-d6c1cf24`다. 아래의 R은 [복구 디렉터리](../../../var/chat-practical-output-20261213/recovery/)를 뜻한다. [체크포인트](../../../var/chat-practical-output-20261213/recovery/checkpoint.json)와 [최종 검증 기록](../../../var/chat-practical-output-20261213/recovery/receipt.json)에 검사별 근거와 다음 절차를 남겼다.

## 1. 원본 복구와 재사용 판단

Conversation ID별 원본 DB의 존재와 해시를 확인하고 같은 ID의 Antigravity transcript와 작업 로그, Codex 실행 기록, 결과 파일을 대조했다. 비공개 원문은 인계물에 넣지 않았다. 두 세션의 중단 사유는 사용자가 전한 사용량 소진과 원본의 관련 언급을 근거로 기록했다. 당시 계정의 한도나 잔량은 따로 확인할 수 없었다.

| 원본 대화 | 확인한 범위 | 인계 결과 |
|---|---|---|
| `2538abdd-48e0-4a91-aa14-ac88a1f024cf` | 출력·인용·검증, 해당 작업명 30개 단계, 마지막 682 | task-571·653·659, 680~681의 후속 수정, w3 산출물과 JUnit XML |
| `65513f76-d56a-47b1-a5a8-eafcd97f7720` | 임베딩·리랭크·Python, 해당 작업명 54개 단계, 마지막 443 | task-341·352·416·427, bakeoff 결과, Python 계측과 반례 |

- task-341은 자식 프로세스가 0으로 끝났고 상위 검증은 `uaw-evidence-unverified`로 1이었다. 이번에는 `bakeoff.py --self-test`가 0으로 끝났고 코퍼스, 정규화, 코사인, 문서 중복 제거, 평가 공식을 통과했다.
- task-352의 종료 코드는 0이다. [SOL #4 반례](../../../data/agent-handoff/embed-rerank-pyperf-20261213/w1/SOL4_COUNTER.md)의 비교 한계를 유지했다. task-416은 `registry-busy`로 실행 전 실패했다. 별개 task-427은 종료 코드 0이며 [SOL #3 Python 계측](../../../data/agent-handoff/embed-rerank-pyperf-20261213/w1/R7R8_SOL.md)을 남겼다.
- task-571의 작업 로그는 0바이트였다. 연결된 실행 `20261213-094056-exec-0c10xww0`은 종료 코드 0이고 시간 초과가 없었다. 마지막 응답과 [SOL-5 감사](../../../var/chat-practical-output-20261213/w3/sol5-independent-verification.md)의 판정은 **REJECT**로 일치했다. 메타데이터에 요청 모델은 있으나 관측 모델은 비어 있었다.
- [네 Codex 스레드](../../../var/chat-practical-output-20261213/recovery/codex-runs.json)의 완료 이벤트와 해시를 대조했다. 이번 SOL 5개 역할은 4B 재계산 검토, 가드 반례, 브라우저와 빌드 대응, 구현 호환성, 회귀 범위를 분담했다. 기존 Devin 18개를 먼저 회수했고 독립 감사 2개만 같은 관리 큐에 추가했다. [ID별 상태](../../../var/chat-practical-output-20261213/recovery/checkpoint.json)는 시점별 기록이다. 대기·실행 중·추가 확인 상태는 합격 근거에 포함하지 않았다. 이전 제한 응답은 재시도하지 않았다.

## 2. 계측과 모델 판단

[우선순위와 전체 표](../../../data/agent-handoff/embed-rerank-pyperf-20261213/PRIORITY.md) 및 [재계산 결과](../../../var/chat-practical-output-20261213/recovery/rank-summary.json)를 참조한다. 로컬 모델 다섯 설정 모두 동일 300문서·1,202청크·84질의에서 검증했다. 문서별 최고 청크 점수로 순위를 정하고 각 질의에서 정답 한 건을 기준으로 네 지표를 계산했다. 기존 자료와 420건 모두 지표가 일치했다. 새 결과에는 각 질의의 문서 300개 순서를 보존했다. 기존 자료에는 전체 순위가 없어 비정답 문서의 순서까지 과거와 동일한지는 확인할 수 없다.

| 설정 | Recall@5 | Recall@10 | MRR@10 | nDCG@10 | 이번 질의 임베딩 p50 |
|---|---:|---:|---:|---:|---:|
| Qwen3 8B Q5_K_M 4096 instruct | 0.9048 | 0.9286 | 0.7733 | 0.8113 | 35.77 ms |
| Qwen3 4B 2560 raw | 0.8452 | 0.8690 | 0.7574 | 0.7850 | 20.75 ms |
| BGE-M3 1024 | 0.7976 | 0.8452 | 0.6719 | 0.7142 | 16.38 ms |

8B instruct는 4B 2560보다 RR@10이 높은 질의가 12개, 같은 질의가 66개, 낮은 질의가 6개였다. 정답 문서 12개를 군집으로 재표집한 차이의 95% 구간은 −0.03165~+0.07118이다. 8B raw의 MRR은 0.7561로 지시문 유무도 영향을 준다. 기존 모델 메모리 계측은 각각 약 6,766 MiB와 3,867 MiB였다. 현행 1536차원 공간에 4096·2560차원 벡터를 섞을 수 없다. 1536으로 자르더라도 임베딩 공간을 교체할 때에는 별도 재색인과 검증이 필요하다. 전체 문서량과 과금 단가를 확인하지 않아 재색인 금액은 산정하지 않았다. 공급자·모델·Pinecone 설정을 유지한다.

[동일 8B BiEncoder 재계산](../../../var/chat-practical-output-20261213/recovery/rerank-result.json)에서 top-20 청크와 상위 문서 순서가 변한 질의는 각각 0/84였다. MRR 차이는 0.0000, 추가 지연 p50·p95는 1,758.75·2,088.63 ms였다. 기존 측정은 1,770·2,039 ms였다. 이 결과는 동일 표현으로 재임베딩한 조건에만 적용한다. 외부 임베딩, Cohere, 승인 대기 Cross-Encoder는 모두 `NOT_RUN (APPROVAL_REQUIRED)`로 보존했다.

Python 도구 관측 171회·45개 도구 중 상위 20개와 10개 도구의 일반 5회·프로파일 5회 기록을 회수했다. `know.py`의 MAP 탐색은 기존 median 511.4 ms, p95 529.1 ms였다. 정렬 및 파일 변경 감지의 동등성이 확인되기 전 캐시 적용과 추정 절감액 반영은 보류했다.

## 3. 실패 재현과 최소 수정

task-653은 `ChatWorkflow.java:4911`에서 `officialCitationVerificationRequired` 심벌이 없어 컴파일에 실패했다. task-659는 컴파일 이후 15개 클래스의 376건 중 6건이 실패했다. 원래 XML과 당시 수정 이력을 보존했다. 680~681의 후속 변경이 있는 현재 소스를 다시 실행하니 2건이 남았다. 두 건 모두 검색 계약 분기 문제로 재현했다.

| 관측 | 후보 동작과 검증 |
|---|---|
| 선택 RAG를 시도하지 않은 경우 검증된 웹 부분 답변을 보류함 | 요청·허용·현재 근거의 승격을 확인하고 로컬·벡터가 명시적으로 미요청이었던 경우만 선택 경로로 처리 |
| 검색 실패·빈 결과의 사유가 혼합됨 | 필수 검색의 공급자 실패, 소진, 비활성, 확인된 빈 결과를 분리하고 필요한 보류를 유지 |
| 인용 없이 링크가 남거나 메타데이터만으로 인용이 생김 | 표시할 실제 링크의 표식과 URL을 해당 발췌의 근거에 대조. 여러 줄·인용문·참조식 링크·코드 안의 인용 및 추가 링크를 검사 |
| 공급자 예외 시 정책 불일치 | 대체 경로 네 곳에 동일한 자격 조건을 적용. CONFLICTING, rejected, STRICT 및 ENFORCE 경계와 본문 변조를 검사 |
| 근거 일부만 확인됨 | 확인된 발췌와 미검증 설명을 분리하고 불확실성을 표시. 허용되지 않은 기억 저장을 차단 |
| 익명 로그인에서 아이콘 요청과 콘솔 오류 발생 | 기존 아이콘을 로그인 템플릿 안에 포함. 인증·권한·공급자 설정은 유지 |

[7개 파일 변경분](../../../var/chat-practical-output-20261213/recovery/integration-v2.patch)은 현재 사본 기준이다. 애플리케이션은 ChatWorkflow, PracticalAnswerReleaseResolver, RagControlRuntimeAdapter, FactVerifierService 및 로그인 템플릿을 다룬다. 테스트는 ChatHallucinatedCitationAndProviderDegradeTest와 RagControlSixPathPresentationTest에 반례를 추가했다. EvidenceAwareGuard와 나머지 선행 수정은 보존했다. 기존 376개 테스트의 클래스·이름·중복 수가 최신 결과에 모두 남았고 기존 검증 조건을 완화하지 않았다.

## 4. 후보 실행 검증

- [최종 빌드](../../../var/chat-practical-output-20261213/recovery/green3.log)는 Windows JDK 17, 기존 LangChain4j 1.0.1, 분리 출력, 오프라인 Gradle에서 2분 11초에 성공했다. [JUnit 집계](../../../var/chat-practical-output-20261213/recovery/junit-v2.json)는 집중 15개 클래스 380건, 연관 8개 128건이며 실패·오류·건너뜀 모두 0건이다. [JS 17건](../../../var/chat-practical-output-20261213/recovery/js.log)도 통과했다. 전체 프로젝트 테스트는 실행하지 않았다.
- 과거 SHA가 `583d9a590e7e`로 시작하는 빌드와 중간 후보 `16deccf76bb9`를 구분했다. 최신 [JAR](../../../build/rec13-candidate/libs/src111_merge15.jar)은 `fa45e454efaa`로 시작한다. [대응 확인](../../../var/chat-practical-output-20261213/recovery/binding-v2.json)에서 교체한 운영 Java 4개의 주·중첩 클래스 41개, 정적 파일과 템플릿 3개가 일치했다. 내장 커밋은 unknown이므로 JAR SHA와 파일별 해시가 식별 기준이다.
- [격리 실행](../../../var/chat-practical-output-20261213/recovery/browser2/runtime.json)에서 25120~25123을 사용했다. 헬스 200, /chat 컴포저와 chat.js·chat-trace-ui.js의 상태 200 및 해시 일치를 확인했다. [소유자 검증](../../../var/chat-practical-output-20261213/recovery/owner6/receipt.json)은 별도 H2·정상 로그인·25082에서 실시했다. 두 실행 모두 종료, 포트 임대 해제, 실행 전후 JAR 동일을 확인했고 [임시 DB 정리](../../../var/chat-practical-output-20261213/recovery/cleanup.json)를 마쳤다.
- [Chrome에서 같은 턴 확인](../../../var/chat-practical-output-20261213/recovery/owner6/browser.json) 결과 루프백 검색 1회, 프롬프트 웹 문서 1개, 인용 근거 1개, 벡터 근거 0개였다. 실제 ChatGPT OAuth의 SOL 6.2가 질문에 없던 합성 문서의 라벨을 반환했다. 검증은 APPROVE·verification_accepted였고 최종 스트림과 DOM의 라벨 및 링크, 펼친 실행 기록을 확인했다. 다른 링크와 콘솔 오류는 각각 0건이었다. 검색 공급자는 로컬 모의 응답이었다.
- [420건 연결 검사](../../../var/chat-practical-output-20261213/recovery/rank-binding.json)는 실제 검색 상위 10개 문서 ID를 합성 V 표식과 URL에 대응시킨 뒤 JAR의 부분 답변 처리기에 전달했다. 정답이 검색된 371건은 정확한 링크를 유지했고 정답이 없는 49건은 승격되지 않았다. 잘못된 문서 표식, 허위 URL, 본문 인용 누락, 근거 10개 선언 후 링크 1개만 표시한 반례는 각각 420건 모두 거부했다. 검색 후보와 실제로 인용할 발췌를 분리했다. 이 검사는 생성 모델이 정답을 선택할 확률을 측정하지 않는다.

### 남은 검증

실제 브라우저에서 `finalAnswer.outputPath`가 null이었다. [같은 JAR의 독립 검사](../../../var/chat-practical-output-20261213/recovery/probe.log)에서는 분류값 GROUNDED_FULL이 TraceStore, 스냅샷, 컨트롤러, 직렬화 왕복을 통과했다. 일반 진단 필터는 값을 변경하지만 실제 스트림 경로에 적용됐다는 증거는 없다. 원인을 확정하지 않았고 필터도 수정하지 않았다. 다음 검사는 동일 턴의 분류 직후, 컨트롤러 캡처 직전, SSE 전송 직전에서 해당 허용 필드의 존재 여부만 기록한다.

[수치 비교](../../../var/chat-practical-output-20261213/recovery/quantitative_comparison.json)의 과거 B0 20회 평균 첫 토큰은 17,838.9 ms, 전체는 19,125.75 ms다. 이번 단일 합성 요청과 비교할 모집단이 다르다. 같은 질문·모델·검색 조건으로 새 빌드의 20회 지연과 답변 성공률을 재측정해야 운영 회귀 여부를 판정할 수 있다. 과거 `eval_practical_benchmark.py`의 고정 집계와 이전 w3 결과는 보존하고 새 수치는 새 XML에서 계산했다.

## 5. 통합 경계와 재개

작업 브랜치는 `codex/owned-runtime-browser-restart`, HEAD는 `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76`이다. GitHub에서 읽은 main은 `1dc7f554accc275affe8a57f676e832f5fb0a7eb`이다. 공통 조상 43848544에서 양쪽 고유 커밋이 456개와 349개였다. 선행 패치 대응 5c713118→5e4d091e, 5480d61e→9cbbe46f, abdf6b25→dfe85168을 확인했다. UAW.txt의 지시는 구현과 분리해 소스와 테스트로 검증했다. 기존 작업 트리에는 수천 건의 변경이 있었으며 이번 검사에서 스테이징은 시작·종료 모두 0건이었다.

[16개 파일 검토용 패치](../../../var/chat-practical-output-20261213/recovery/recovered-series.patch)는 과거 백업 9개, 미추적 신규 파일 5개, 복구 시점의 원본 2개를 기준으로 한다. [파일별 명세](../../../var/chat-practical-output-20261213/recovery/recovered-series.json)의 모든 파일을 메모리에서 줄바꿈을 통일해 재구성했고 비밀값 패턴 탐지 수는 0이다. 깨끗한 HEAD 또는 GitHub main에 바로 적용할 수 있다는 의미는 없다. 두 패치를 중복 적용하지 않는다.

[충돌 검사](../../../var/chat-practical-output-20261213/recovery/lease-final.json)에서 Antigravity의 `chat-practical-output-20261213-r2` 소유권과 8개 경로가 겹쳤다. 1,200초 대기 후에도 소유자 상태가 미확정이었다. 기존 Git index.lock도 유지했다. `demo1-lease-conflict-autoflow` 및 `scoped-blocker-recovery` 절차에 따라 공유 파일을 덮어쓰지 않고 분리된 후보를 빌드했다. 사용자 지정 공개 홈페이지와 18180의 응답 200은 기존 서버의 도달성만 확인한다. 운영 배포, 원격 Git 쓰기 및 새 비용 발생 작업은 수행하지 않았다.

[재개 절차](../../../var/chat-practical-output-20261213/recovery/RESUME.ko.md)에 잠금 재검사 명령과 소스 대조, 검증 명령을 남겼다. 소유권 해제와 새 쓰기 권한 확인, HEAD 및 원본 해시 일치, 편집 전 사전 검사 후에만 현재 사본용 변경을 통합한다. 병합된 사본에서 새 JAR과 브라우저 근거를 다시 확보한다.