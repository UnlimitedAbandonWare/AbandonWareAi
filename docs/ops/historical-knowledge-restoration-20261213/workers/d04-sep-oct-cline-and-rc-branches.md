# d04 — 2026-09/10 Cline 체크포인트와 RC 브랜치 분석

기준 HEAD는 브리프가 지정한 `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76`이며, `var/hist-know-restore-20261213/corpus_snapshot.json`을 재사용했다. Git 조회는 `log/show/diff/merge-base/rev-list/ls-tree`만 사용했고 쓰기·체크아웃·커밋은 하지 않았다.

## 1. 결론 요약

1. **지식이 실제로 생긴 핵심 주간은 2026-09-23~30이다.** Focus memory, RTX3090 fallback, RuleBreaker MVC 등록, PROTOTYPE_AUTH 게이트 문서, Jev v2 레드팀이 이 기간에 들어왔다. 10월은 이 계열을 이어받은 RC/자동 올리기와 이후 테스트 가속이 섞인다. 카탈로그의 `period=2026-10`은 “운영상 주의 대상이 된 월”로만 읽어야 하며 커밋 작성월로 오독하면 안 된다.
2. **큰 숫자는 대량 스냅샷에 의해 부풀려진다.** 스냅샷 집계는 전체 브랜치 기준 9월 410건, 10월 103건이다. 그중 신호 커밋은 9월 164건(HEAD 162, side-only 2, trailer 162), 10월 56건(HEAD 54, side-only 2, trailer 26)이다. 내가 분류한 표제 기준으로 9월 신호 62건은 snapshot/자동 올리기/Cline checkpoint 계열이었고, 10월 신호는 test 23·fix 19·docs 3·bulk 2·기타 9였다. 근거: `corpus_snapshot.json`의 `monthlyCountsAllBranches`와 `mayToOct2026SignalCommits`; 로컬 집계 명령 exit 0.
3. **`release/rc-20261013`는 현재 HEAD에 완전히 흡수된 10/7 스냅샷이다.** 이름은 10/13이지만 tip은 `a3754a3f`(2026-10-07 `chore: 자동 올리기`)다. `git merge-base --is-ancestor release/rc-20261013 7491f893...` exit 0, `rev-list --count release/rc..HEAD`는 466, 반대 방향은 0이다. 이 RC는 9월 핵심 커밋과 `JevRedTeamCounterexampleTest`를 포함하지만 10/12의 Focus 게이트 회귀 `44129297`는 포함하지 않는다.
4. **`archive/main-old`는 분리된 무연고 2커밋 스냅샷이다.** tip `b2eaba46`(2026-09-23)과 부모 `117e358e`뿐이며 현재 HEAD와 공통 조상이 없다(`merge-base` 출력 없음, ancestor exit 1). 트리에는 `ChatWorkflow`가 있지만 `FocusMemoryEmbeddingConfig`와 `JevRedTeamCounterexampleTest`가 없다. 전체 복원 대상이 아니라 “공개 스냅샷/정화 이전 상태”의 경계 증거로만 사용해야 한다.
5. **`merge-staging/codex-to-main-20261009`는 무연고 아카이브와 당시 RC 계열을 잇는 2-parent 연결 커밋이다.** tip `360f91ac`의 parents는 `b2eaba46`(archive)와 `62c833928506`(2026-10-09 mainline)이다. 현재 HEAD 기준으로는 아직 병합되지 않은 3개 고유 커밋(`117e358e`, `b2eaba46`, `360f91ac`)을 갖는다. 다만 `git diff --quiet 360f91ac 62c833928506`은 exit 1이라, 이 커밋은 `release_to_main.py`가 설명하는 순수 “content=RC tree” 스냅샷과 다르다. 따라서 파일 단위 복원 후보를 찾을 때는 통합 결과와 RC 원형을 따로 비교해야 한다.
6. **복원 가치가 가장 큰 것은 구현 자체보다 “어느 보호 계약이 나중에 지워지거나 뒤집혔는가”이다.** Focus cloud opt-in, exact MVC 등록 테스트, Jev 레드팀, PROTOTYPE_AUTH 문서는 현재 HEAD에서 테스트/문서가 지워졌거나 참조가 끊겼다. 이들을 무작정 되돌리기보다 현재 설계 의도와 충돌 여부를 먼저 판정해야 한다.

## 2. 브랜치·체크포인트 지도

| ref / 범위 | 검증된 사실 | 해석 |
|---|---|---|
| `archive/main-old` | `git rev-list` = `b2eaba46` → `117e358e` 2건뿐; HEAD와 merge-base 없음; ancestor exit 1; `git ls-tree` 파일 5,083개 | 공개/정화 스냅샷. 현재 소스 복원 금지, 비교 기준선으로만 유효 |
| 태그 `archive/main-20260923-b2eaba46` | `b2eaba46`를 가리킴 (`git show` refs 출력) | `archive/main-old`와 동일 대상. 중복 복원 후보 아님 |
| `merge-staging/codex-to-main-20261009` | tip `360f91ac`; parents `b2eaba46` + `62c833928506`; HEAD에 미포함(ancestor exit 1); base 기준 고유 3건 | 무연고 이력 연결 실험/스테이징. 트리는 RC tip과 달라 blind reuse 불가 |
| `release/rc-20261013` | tip `a3754a3f`; HEAD의 조상(ancestor exit 0); base 기준 고유 0건 | 이름과 달리 10/7 상태. 10/12 회귀 이전의 유용한 비교점 |
| `cline/checkpoints/session_1790646775348_8dps2/2` | unique 3, tip `cc5cef29`, 9/29; `8d2dc10d`, `8b7bfb4d` 포함 | side-only Cline 작업 상태. 제품 설계 근거가 아니라 당시 작업 트리 복원 단서 |
| `cline/checkpoints/session_1790985774160_o9d9e/1` | unique 3, tip `5e73dbce`, 10/3; `aa71c230`은 `4150b282` 인덱스 체크포인트 | Jev 레드팀이 Cline lane에서 이어진 흔적. 신호 제목 외 내용은 실제 diff와 분리 판단 |
| 다수 `cline/*` | `847d3238`, `d7c829da`, `4150b282` 등을 같은 SHA에서 가리킴 (`git for-each-ref` 출력) | 별도 fork 구현이 아니라 동일 커밋을 향하는 bookmark가 많다 |

`release_to_main.py:2-11`은 왜 이런 연결이 필요했는지 설명한다: 2026-09-23 main snapshot과 `codex/owned-runtime-browser-restart`는 공통 조상이 없어서, 옛 main과 RC를 부모로 가지는 스냅샷 커밋을 만드는 방식이었다. 같은 파일 `release_to_main.py:39-43`은 기본 RC 브랜치와 archive tag/branch 상수를 고정한다. 이 계약은 브랜치 해석에는 유효하지만, 실제 `360f91ac` 트리가 RC와 다르므로 실행 결과까지 같은 방식이었다고 단정할 수는 없다.

## 3. Focus memory와 클라우드 임베딩

### 발생 순서

1. `50f08303`(2026-09-23) — Nova Focus를 ephemeral로 만들고 owner-scoped selected memory를 연결했다. 커밋 본문은 raw Q/A 자동 저장 중단, recall/save 동의 분리, revisioned selected facts, scoped semantic/local-graph retrieval, 취소 가드를 명시한다. 검증 주장은 Java 49, Display JS 29, Git Python 43 및 isolated-channel API다. 단, 같은 본문이 “실제 Ollama semantic embedding 품질은 미증명”이라고 제한한다.
2. `577cb7d7`(2026-09-23) — Focus semantic verification을 막은 RTX3090 전력 피크/로컬 GPU timeout을 분류하고 API fallback 결정 helper를 추가했다. 제품 Java가 아니라 skill/rule/helper/test만 변경했다.
3. `957c61c7`(2026-09-24) — `FocusMemoryEmbeddingConfig`를 추가해 Focus만 bounded API embedding을 사용하게 했다. 처음에는 `matchIfMissing=true`였다. 검증 주장은 Focus Java 56/15 suites와 client Node 29다.
4. `847d3238`(2026-09-26) — fallback key가 있는 것만으로 cloud bean이 켜지는 문제를 막기 위해 `matchIfMissing=false`로 변경하고 `FocusMemoryApiFallbackTest` 7건을 통과했다고 기록했다.
5. `44129297`(2026-10-12) — 사유 없는 대량 자동 올리기에서 `matchIfMissing=true`로 되돌리고 `application.yml`에 `cloud-enabled: ${FOCUS_MEMORY_CLOUD_ENABLED:true}`를 넣었다. `git show 44129297 -- FocusMemoryEmbeddingConfig.java application.yml`의 diff가 `-matchIfMissing = false` → `+matchIfMissing = true`를 보여준다.

### 현재 HEAD 상태

- 현재 `main/java/com/example/lms/config/FocusMemoryEmbeddingConfig.java:24-32`는 여전히 `matchIfMissing = true`이며 fallback 계열 자격증명/endpoint/model/dimension을 사용한다.
- 현재 `main/resources/application.yml:11-18`은 `focus.memory.embedding.cloud-enabled` 기본값을 `true`, local-enabled를 `false`로 둔다.
- `FocusMemoryService.java:22`의 계약 “one opt-in, owner-scoped memory lane / never indexes automatically”는 남아 있다. 저장은 confirmed/tier 검증 후이고(`FocusMemoryService.java:120-140`), cloud-first/local/dimension fingerprint 분리와 `focus_embedding_route_unavailable` 실패가 `FocusMemoryService.java:208-230`에 있다. 검색은 owner candidates 안에서만 vector/lexical/local-graph를 수행한다(`FocusMemoryService.java:270-340`).
- 그러나 `src/test/java/com/example/lms/assist/FocusMemoryApiFallbackTest.java`는 현재 HEAD에 없다. `git cat-file -e 7491f893:<path>` exit 128. 삭제 커밋은 `ed3ebf3e`(2026-12-01 dead legacy batch 59/153)다.

### 복원 판정

- **즉시 재사용 가능한 지식**: owner-scoped selected memory, 자동 raw indexing 금지, dimension/fingerprint lock, cloud/local를 조용히 섞지 않는 계약.
- **반례로 보존할 지식**: `847d3238`의 opt-in 게이트가 10/12 자동 올리기에서 뒤집혔고, 그 regression test가 12/01에 삭제됐다. 현재 상태가 의도적 cloud-by-default인지, 무사유 자동 올리기의 오염인지는 아직 미확정이다. 따라서 `matchIfMissing=false` 복원은 “확정된 정답”이 아니라 사용자 결정 또는 별도 수락 테스트가 필요한 변경 후보다.

## 4. RTX3090 power-peak fallback

`577cb7d7`는 로컬 Ollama/embedding timeout을 RTX3090 전력 피크 맥락에서 분류해 “GPU retry hammering”을 피하도록 만들었다. 현재 `scripts/gpu_power_fallback.py`는 살아 있으며 다음 계약을 갖는다.

- 읽기 전용, network/subprocess/Git/secret 없음(`gpu_power_fallback.py:1-10`).
- reason 패턴은 `gpu_lost`, `power_limit_suspect`, `driver_reset`, `oom_suspect`, `timeout`, `no_response`, `model_missing`이다(`gpu_power_fallback.py:31-59`).
- power/oom/driver/gpu_lost는 local retry 0, transient timeout/no_response는 최대 1이다(`gpu_power_fallback.py:61-64`, `195-223`).
- incident 모드에서 LLM은 `chatgpt_oauth`를 우선하고 embedding은 `ollama:11435`(3060) 우선 후 API로 간다(`gpu_power_fallback.py:215-223`).

정책 해석은 시간에 따라 바뀌었다. `docs/agents-rules/DEMO1-RTX3090-WATCH.md:3-10`은 전원 피크의 근본 원인이 보조 PSU feed로 해결됐다고 선언하고 “3090이 불안정하니 기본적으로 API를 우선한다”는 추론을 폐기한다. 그러면서도 2026-10-05 `GPU is lost` incident mode는 별도 예외로 유지한다. `DEMO1-EMBEDDING-API-FIRST.md:57-65`도 “전원 피크라서 API 임베딩 기본 우선”은 폐기라고 명시한다. 즉 API-first embedding의 현 근거는 품질/화력 정책이지 과거 전원 불안정 그 자체가 아니다.

실측 드리프트: 이번 분석에서 `python -B -m unittest scripts.test_gpu_power_fallback -v`를 실행했고 exit 1, 27건 중 24건 pass / 3건 fail이었다. 실패 3건은 모두 현재 `configs/api-routing.yaml:184-219`의 low-cost `gemini`가 아니라 폐기된 `groq`를 기대하는 오래된 테스트다(`scripts/test_gpu_power_fallback.py:92-97`, `187-196`, `238-241`). 이 실패는 helper의 분류 로직 전부가 깨졌다는 뜻이 아니라, 라우팅 SSOT 변경이 테스트에 반영되지 않았다는 뜻이다. Groq 복원 금지 규칙이 있으므로 수정 방향은 Groq를 되살리는 것이 아니라 테스트 기대를 현재 라우팅으로 갱신하는 것이다.

## 5. RuleBreaker canonical MVC interceptor

`7efc11e9`(2026-09-24)는 canonical `guard.rulebreak` bean이 있었지만 servlet MVC chain에 매핑되지 않아 `RetrievalOrderService.planDslOrder`의 `SPEED_FIRST` branch가 HTTP에서 도달 불가였다고 기록한다. `WebMvcConfig.addInterceptors`가 `/**`에 ObjectProvider 기반 fail-soft 등록을 추가했고, 등록 로그는 hash-only다. 당시 검증은 compileJava exit 0, focused 48/48, 그중 rewritten `WebMvcRuleBreakRegistrationTest` 7/7이었다. 중요한 제한은 “live reachability는 `retrieval.order.mode != fixed`가 필요하지만 기본 fixed는 바꾸지 않았다”는 점이다.

현재 `main/java/com/example/lms/config/WebMvcConfig.java:60-72`는 동일한 등록 구조를 유지한다. 현재 `RuleBreakPolicy.java:6`에는 `SPEED_FIRST`가 있고 `RetrievalOrderService.java:241-246`은 context가 valid하고 `SPEED_FIRST`일 때 ordering authority를 적용한다.

테스트 공백: `src/test/java/com/example/lms/config/WebMvcRuleBreakRegistrationTest.java`는 현재 HEAD에 없다. 삭제 커밋은 `fe94a7bd`(2026-12-01 dead legacy batch 69/153)다. evaluator/decorator 같은 하위 단위 테스트는 일부 남아 있지만, “MockMvc HTTP header → canonical MVC interceptor → RetrievalOrderService SPEED_FIRST 도달”이라는 통합 계약은 더 이상 active test로 고정돼 있지 않다. 복원 시 교훈은 인터셉터 재구현이 아니라 **중복 WebMvcConfigurer/nova/zerobreak 계열 우회 등록 금지와 exact chain 회귀 테스트 복원**이다.

## 6. PROTOTYPE_AUTH release gate

`d7c829da`(2026-09-24)는 제목에 매우 구체적인 검증을 담고 있지만, 실제 diff는 `docs/PROTOTYPE_AUTH.md` 한 파일 추가뿐이다(`git show --name-status` count 1). 커밋 제목의 주장은 “zero citable evidence/incomplete attribution metadata가 일반 RAG 본문을 HOLD하면 안 되고, unverified release는 body publish + durable memory skip(`evidence_unverified_release`)이어야 한다”이며 compileJava, release-gate 29/29, live probe HTTP 200을 언급한다.

문서 원문은 PROTO_OPEN의 위험을 명시한다. 로컬/개발 편의상 관리자 경로가 열리지만 공개 배포 전 `demo.auth.proto-open=false` 확인이 필요하다. 마지막 체크 항목은 evidence release를 auth가 아니라 답변 정책으로 분리하고, `evidence_unverified_release`에서는 `knowledgeWriteAllowed=false`라고 적는다.

코드상 해당 문자열은 `b43c4cff`(2026-09-27 main/java snapshot part 5/13)에서 처음 pickaxe로 잡힌다. 즉 `d7c829da`는 “코드 수정 커밋”이라기보다 검증된 작업 상태와 체크리스트를 문서로 봉인한 커밋이고, 실제 코드는 9/27 chunked snapshot 계열에 들어왔다고 보는 것이 정확하다. 현재 `ChatWorkflow.java:6469-6480`은 `evidence_unverified_release`에서 standalone concept question에 general-knowledge notice를 붙이는 조건을 갖고, `ChatWorkflow.java:10519-10535`는 verified retained release를 좁은 조건에서만 preserve한다. 현재 `AdminTokenGuardInterceptor.java:83-100`과 `ChatOpenSecurityConfig.java:63-68`은 proto-open bypass를 유지한다.

현재 drift는 문서 계약 쪽이 더 크다. `docs/PROTOTYPE_AUTH.md`는 현재 HEAD에 없고, `configs/vibe-open.yaml:1-6`은 SSOT 정책 본문으로 `docs/security/VIBE_OPEN.md`를 가리키지만 그 파일과 `docs/security/` 디렉터리도 현재 없다. 기존 `DEMO1-PROTOTYPE-AUTH-LIGHT`가 여전히 상위 규칙에 있으므로 기능 자체는 무근거가 아니지만, “release gate와 proto-open auth를 분리한다”는 문서 계약은 복원 후보다. 다만 공개 배포 보안 기본값을 완화하는 방향으로 복원하면 안 되고, 누락된 정책 문서와 evidence release 테스트만 되살려야 한다.

## 7. Jev v2 red-team suite (`4150b282`)

`4150b282`(2026-09-30)는 `src/test/java/com/example/lms/assist/JevRedTeamCounterexampleTest.java` 하나만 추가한 test-only 커밋이다. 커밋 본문은 13건 XML 중 11 green, 2 pinned RED를 명시한다. 모든 사례는 loopback fixture/in-memory transport이며 provider 호출·자격증명·유료 호출이 없다.

테스트가 고정한 계약은 다음과 같다.

- K1-K3: exact/alias model identity만 신뢰하고 prefix/proxy lookalike는 `wrong_model`.
- K4: credential이 없으면 network에 도달하지 않고 `jev_not_configured`.
- K5-K6/K12: redirect는 추적하지 않고, oversized response는 bounded, HttpClient는 timeout key별로 재사용.
- K7-K9: permit balance, busy는 budget을 소비하지 않음, credential rotation은 재시작 없이 반영.
- K10-K11: RED로 고정. K10은 no-answer dispatch가 daily counter를 소비하는 결함(`expected <0> but was <1>`), K11은 backward clock step이 새 allowance를 주는 결함(`expected <budget_skip> but was <ok>`)이다.
- K13: shadow log는 credential/Bearer를 출력하지 않지만 verdict/latency/httpStatus는 audit 가능해야 한다.

현재 production guard의 상당수는 유지된다. `JevGatewayClient.java:61-69`는 credential이 없으면 network 전에 실패하고 endpoint를 Vercel 또는 loopback으로 제한한다. `JevGatewayClient.java:93-108`은 bounded send, 401/402/403/429/5xx/redirect 분기를 갖는다. `JevGatewayClient.java:117-130`은 model verification과 answers object를 강제한다. `DEMO1-JEV-RERANK-BOUNDARY.md:4-21`은 evaluation-only, decorator pass-through, permission boolean 승격 금지, 실패 시 baseline 유지를 현재 규칙으로 고정한다.

두 RED의 현재 판정은 분리해야 한다.

- **K11 backward clock**: 현재 `JevEvaluationRuntime.java:332-349`은 `day=Math.max(utcDay(),current.epochDay())`를 사용하므로 과거로 clock이 이동해도 epoch day가 뒤로 리셋되지 않는다. 이 부분은 구조적으로 개선된 것으로 보인다.
- **K10 no-answer refund**: 현재도 `refundDailyCall`은 queued cancellation과 admission rejection 등에서는 호출되지만(`JevEvaluationRuntime.java:74-79`, `154-157`), transport가 실행되어 no-answer failure를 반환한 정상 completion에서는 보이지 않는다. 다만 현재 주석은 “UTC dispatch counter”라고 부르므로 의도가 응답 성공 카운터에서 dispatch 카운터로 바뀌었을 가능성도 있다. 활성 테스트가 없으므로 “fixed”라고 기록할 수 없고, 원래 K10 기대와 현재 dispatch-quota 의미론 중 무엇이 정본인지 확인이 필요하다.

`JevRedTeamCounterexampleTest`는 현재 HEAD에 없으며 삭제 커밋은 `462229a1`(2026-12-01 dead legacy batch 61/153)다. 복원 우선순위는 본문 생성 기능 추가가 아니라, evaluation-only 계약의 loopback red-team subset을 현재 `JevEvaluationRuntime` 구조에 맞게 갱신하는 것이다.

## 8. Cline lane의 의미와 한계

`cline/*` refs는 같은 커밋을 여러 번 가리키는 경우가 많다. 예를 들어 `847d3238`는 9개 이상의 `cline/` ref가 같은 SHA를 가리키고, `d7c829da`와 `4150b282`도 여러 ref를 갖는다. 이는 서로 다른 병렬 구현이 아니라 Cline session/checkpoint bookmark에 가깝다. side-only checkpoint 커밋(`8d2dc10d`, `8b7bfb4d`, `2674fabd`, `aa71c230`)은 작업 트리/인덱스 상태를 보존하지만 커밋 제목만으로 기능 의도를 읽으면 안 된다.

복원 파이프라인에서는 다음 순서가 안전하다.

1. canonical mainline SHA(`50f08303` 등)와 현재 HEAD 도달성을 확인한다.
2. `release/rc-20261013`처럼 HEAD에 흡수된 비교점을 baseline으로 사용한다.
3. Cline checkpoint는 파일 preimage가 필요한 경우에만 연다.
4. `merge-staging`은 병합 결과를 보여주지만 RC와 트리가 다르므로 파일 단위 preimage를 채택할 때 `git diff`로 어느 parent 계열 값인지 확인한다.
5. `archive/main-old`는 “정화된 공개 스냅샷” 경계로만 사용하고 현재 active sourceSet로 grafting하지 않는다.

## 9. 카탈로그 반영용 후보 판정

| 항목 | 판정 | 이유 |
|---|---|---|
| Focus memory owner-scoped 계약 | `IMMEDIATE_REUSE` | 현재 코드에 핵심 계약이 남아 있다(`FocusMemoryService.java:22`, `120-140`, `270-340`) |
| Focus cloud opt-in `matchIfMissing=false` | `NEEDS_VERIFICATION` | 9/26 보호 계약이 10/12 무사유 대량 커밋에서 뒤집혔고 regression test가 삭제됨 |
| RTX3090 power fallback helper | `ADAPT_FOR_CURRENT` | helper와 대부분 테스트는 현재 있지만 Groq→Gemini 라우팅 드리프트로 3개 테스트 실패 |
| RuleBreaker MVC canonical registration | `IMMEDIATE_REUSE` + 테스트 공백 경고 | production 등록은 현재 있지만 exact HTTP chain test가 삭제됨 |
| PROTOTYPE_AUTH/evidence release 분리 | `ADAPT_FOR_CURRENT` | 코드는 남아 있으나 정책 문서와 `docs/security/VIBE_OPEN.md` 참조가 끊김 |
| Jev red-team suite | `FAILURE_LESSON_PRESERVE` | evaluation-only guard는 유지되나 suite가 삭제됐고 K10 의미론은 unresolved |
| `archive/main-old` | `CONFLICT_OR_OBSOLETE` | 무연고 정화 스냅샷. 전체 복원 금지 |
| `merge-staging/codex-to-main-20261009` | `NEEDS_VERIFICATION` | 두 이력을 연결하지만 HEAD에 없고 RC와 트리가 다름 |
| `release/rc-20261013` | `IMMEDIATE_REUSE` (비교 baseline) | HEAD 조상이며 10/12 Focus 회귀 이전 상태 |

## 10. 남은 검증 질문

1. 현재 cloud-by-default Focus embedding(`matchIfMissing=true` + yml true)은 사용자 결정인가, 10/12 무사유 자동 올리기의 오염인가? 답 없이는 게이트를 되돌리면 안 된다.
2. 2026-12-01 “dead legacy” 삭제 판정은 왜 세 regression test를 dead로 분류했는가? 각 test는 production caller가 없어도 계약 테스트이므로 삭제 근거를 별도로 보존해야 한다.
3. K10의 daily counter는 응답 없는 transport failure를 refund해야 하는가, 아니면 dispatch quota로 바뀐 현재 의미론이 정본인가? 정본 결정 후 loopback 테스트를 복원해야 한다.
4. `merge-staging`의 tree가 RC `62c833928506`과 다른 513파일 차이는 어떤 merge resolution에서 생겼는가? release 재현 절차를 검증하기 전에는 복원 원천으로 쓰지 않는다.
5. `docs/security/VIBE_OPEN.md`와 `docs/PROTOTYPE_AUTH.md` 중 어떤 문서가 현행 SSOT인가? `configs/vibe-open.yaml`의 죽은 참조를 해소해야 한다.

## 부록 A. 이번 분석에서 사용한 대표 검증 명령

- `git merge-base --is-ancestor <sha|ref> 7491f893...` — key Sept commits `50f08303`, `577cb7d7`, `957c61c7`, `7efc11e9`, `d7c829da`, `847d3238`, `4150b282` 모두 exit 0; `b2eaba46`, `117e358e`, `360f91ac`는 exit 1; `release/rc-20261013`는 exit 0.
- `git rev-list --count 7491f893...<branch>` — `archive/main-old` 2, `merge-staging/codex-to-main-20261009` 3, `release/rc-20261013` 0.
- `git ls-tree -r --name-only <ref>` — file counts: archive 5,083; merge-staging 7,452; release rc 7,160; base 9,583. `JevRedTeamCounterexampleTest`는 merge-staging/release rc에 있고 base에는 없음.
- `git show --no-patch --format=%B <sha>` — 각 커밋 본문의 Reason/Verify/Constraint를 확인.
- `python -B -m unittest scripts.test_gpu_power_fallback -v` — exit 1, 27 tests / 3 failures (`groq` expected vs current `gemini`).
