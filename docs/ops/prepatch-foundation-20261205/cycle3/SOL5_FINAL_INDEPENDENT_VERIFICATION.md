실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0

# SOL #5 독립 최종 검증

**최종 수락 `REJECTED`**. 저장된 Cycle 3 JUnit 143건과 격리 부팅은 확인했다. QueryTransformer에는 같은 키의 다음 작업에서 취소 핸들이 유실되는 실행 순서가 남아 있다. A04 인벤토리와 이를 강제하는 테스트는 Cycle 3의 조건부 MP 랭킹 연결과 모순된다. 공개 `/chat`의 모델 불일치와 답변 검증 거절도 미해결이다.

- 대상은 `agy-cycle3-6f29e289`, 브랜치 `codex/owned-runtime-browser-restart`, HEAD `10c49d72fd2f97d4b49db69bac68a1a276ace27d`다. 작업트리와 인덱스를 보존했다. 이 검증 세션은 제품·테스트·fixed_core 파일을 수정하지 않았고 런타임을 재시작하지 않았다. 보고서 경로의 충돌 0건을 확인했고, 세션이 취득한 리스는 0개다.
- `CONFIRMED`와 `REFUTED`는 아래 개별 주장에 대한 독립 판정이다. `NOT_RUN`은 재실행이나 해당 층의 증거가 빠진 경우에 사용한다. `common_verifier.py:4–18,266–303`의 `VERIFIED_PENDING_APPROVAL`은 검증기 자체가 명령 실행, 실행 건수, 약화 검사, 검증 전후 동일 해시와 현재 해시까지 확인한 경우의 반환값이다. 저장된 영수증의 성공과 최종 수락은 별도 판정이다.
- `common_verifier.py`의 `adjudicate()`에 저장 실행의 종료 코드, XML 재집계와 20개 postimage를 전달하는 읽기 전용 판정에서 `REJECTED`가 반환됐다. 20개 모두 검증 실행 직전 핀을 입증할 맵이 영수증에 없어 `pinned-digest-NOT_PROVEN`에 해당한다. 편집 전 백업과 테스트 직전 핀의 시점은 다르다. 검증 명령 재실행은 `NOT_RUN`이며 `VERIFIED_PENDING_APPROVAL`을 발급할 근거가 없다.

## 바이트 대조와 테스트 무결성

아래 SHA-256은 파일 바이트를 직접 계산한 식별용 앞 12자리다. 실제 비교는 64자리 전체로 수행했다. 순서는 최초 보관 백업, 해당되는 후속 사이클의 입력, 현재 파일이다. 영수증 기준 경로는 `data/agent-handoff/prepatch-foundation-20261205/`다.

| 파일 | 저장 preimage 순서 | 현재 postimage |
|---|---|---|
| `SearchExecutorConfig.java` | `52a2a71e3445` → `b9ac35253682` | `f4e7634d885a` |
| `SubagentFlowRunner.java` | `031169d7cf1f` | `b561f5ceb729` |
| `CliSearchBridge.java` | `2ab12811e814` | `f3306845190d` |
| `ChatGenerationAdmissionFilter.java` | `6ecdf65f9f61` | `8ac33379d04c` |
| `NaverSearchService.java` | `c643560acfa6` → `3723bd8f3685` | `24cc1ea14a7f` |
| `QueryTransformer.java` | `2315131f288e` | `4e93f6eec349` |
| `QueryAnalysisService.java` | `bbee125b8a9e` | `d85e997e3b88` |
| `AcmeWebSearchAdapterConfig.java` | `699b9f5a13da` | `6fe3626aa722` |
| `prepatch_foundation_harness.py` | 보관본 없음 | `94362bad9e59` |
| `test_prepatch_foundation_harness.py` | 보관본 없음 | `f3a997a65384` |

- `cycle3/c3-verify-receipt.json` SHA-256 `26cabd6d9570b35a8747f1e094d30cb74f56e4db6567efede44013bb5db51a36`. 8개 제품 소스, Python 2개, Java 테스트 10개의 20/20 postimage가 현재 바이트와 일치한다.
- Cycle 1 선행 검사에 기록된 4개 소스 백업과 Cycle 3 선행 검사의 5개 백업은 모두 일치한다. 검색 풀의 Cycle 1 postimage는 Cycle 3의 `.cycle1-post.preimage`와 일치한다. Naver 소스의 Cycle 2 preimage는 Cycle 2 영수증과 일치하며, Cycle 2 postimage는 Cycle 3 preimage와 일치한다. Naver 테스트도 Cycle 2 postimage `ddf9e7fddee9`가 Cycle 3 preimage와 일치한다.
- Cycle 1의 10개 postimage 중 6개는 현재와 동일하다. 나머지는 검색 풀, 해당 테스트, Python 하네스와 그 테스트다. 검색 풀의 중간 바이트는 위에서 연결했고, 나머지 3개의 Cycle 1 당시 바이트는 해당 보관본이 없어 `NOT_RUN`이다. Python 두 파일의 최초 preimage와 다른 새 테스트들의 세대별 assertion 비교에도 같은 증거 공백이 있다.
- Cycle 3 영수증에 핀된 테스트 11개에는 `RE_DISABLE_MARKER` 일치가 0건이다. 실제 preimage가 보관된 Naver 테스트는 `RE_ASSERTION` 일치 9→12이며 기존 검사항목을 유지했다. Python 파일은 예전의 채워진 티어 전제를 키 완비·총합 검증으로 바꿨고, 현재 A04 문자열을 그대로 고정하는 검사는 아래와 같이 제품 계약과 충돌한다. XML 16개는 testcase 수준에서도 스킵 0건이다.

## 소스 판정과 최소 반례

| 대상 | 판정과 근거 |
|---|---|
| P-01 검색 CPU 풀 | **CONFIRMED**. `SearchExecutorConfig.java:99–130`은 고정 워커, 유계 `ArrayBlockingQueue` 또는 용량 0 handoff, `AbortPolicy`를 사용한다. 활성 Java 소스에서 `searchExecutor` 이름의 주입 소비자 0개를 확인했다. 같은 이름의 필드는 `searchIoExecutor`에 연결되므로 이 변경의 제품 트래픽 효과는 `NOT_RUN`이다. |
| Subagent 격리 | **CONFIRMED**. `SubagentFlowRunner.java:110–128,392–398,484–497`은 유계 풀을 쓰고 거절된 ordinal만 `queue_saturated`로 정산한다. 결과의 failure class는 `RATE_LIMIT_COOLDOWN`을 그대로 사용한다. 이 값만 소비하는 집계가 있으면 로컬 포화가 공급자 제한처럼 집계될 수 있으며 그 하류 영향은 `NOT_RUN`이다. |
| CLI 스크립트 위치 | **CONFIRMED**. `CliSearchBridge.java:29–53`에서 절대 경로 또는 절대 `awx.project-root`가 주어지면 CWD와 독립적이고, 기존 최종 파일 심볼릭 링크 거절을 유지한다. 루트 미지정 또는 상대 루트는 CWD에 의존한다. 부모 경로의 링크 검사나 실제 자식 프로세스 호출은 여기서 입증되지 않았다. |
| 격리 포트 목록 | **CONFIRMED**. `ChatGenerationAdmissionFilter.java:95–134`은 기본 18190, 유효 포트 목록, `local & !prod`, `127.0.0.1` 또는 `::1`을 동시에 요구한다. XML의 두 사례는 기본 18190 및 후보 포트에서 비루프백 차단을 확인한다. |
| Naver 로컬 포화 귀속 | **CONFIRMED**. `NaverSearchService.java:612–620,2345–2363,2873–2899,3995–4024`는 RRF/와이어/래핑 경로에서 로컬 거절을 `LOCAL_ADMISSION` 및 `providerAttemptObserved=false`로 귀속하고, 와이어 permit은 `completeAbandoned`로 정산한다. 4개 JUnit은 Reactor의 거절, 래핑, 원격 과부하를 구분한다. 동일 요청으로 전체 와이어·적응형 캐시·RRF 호출과 breaker 상태를 함께 관찰한 증거는 `NOT_RUN`이다. |
| QueryTransformer 동기 완료 | **CONFIRMED**. `QueryTransformer.java:809–890,892–903`은 완료 훅을 `computeIfAbsent` 밖에 등록한다. 거절과 인라인 실행의 동기 완료 사례가 통과해 재귀 갱신과 단일 요청에서의 정리를 입증한다. |
| QueryTransformer 동시 정리 | **REFUTED**. `QueryTransformer.java:833,837–843,895–899`의 이전 요청 A가 `inflight.remove(key, A)` 성공 직후 멈추면, 같은 키 요청 B가 작업 핸들을 넣을 수 있다. A가 재개해 `inflightTasks.remove(key)` 하면 B의 핸들이 지워진다. B 타이머는 같은 맵에서 취소 대상을 못 찾지만 결과를 완료할 수 있어 실제 실행이 더 남는다. 완료 콜백의 두 삭제 사이를 래치로 고정하고 B의 핸들 보존·취소를 검사하는 동시 실행 회귀는 `NOT_RUN`이다. |
| QueryAnalysis 포화 | **CONFIRMED**. `QueryAnalysisService.java:198,217–238`은 제출 거절을 `local-saturation`으로 표시하고 기존 휴리스틱/탐색 폴백으로 진행한다. `QueryAnalysisLocalSaturationTest`의 1건은 로컬 거절 사례다. |
| Acme MP 랭킹 | **CONFIRMED**. `AcmeWebSearchAdapterConfig.java:40–74`에서 조건부 MP 빈이 기본 `@ConditionalOnMissingBean` 빈보다 먼저 선언된다. 격리 컨텍스트는 어댑터를 켠 상태에서 플래그 미설정 시 Weighted RRF 단독, true 및 준비 stats에서 MP 단독과 벡터 가중 효과를 보여 준다. 명시적 false와 운영 컨텍스트 기동의 별도 실측은 `NOT_RUN`이다. |
| P-10 검색 I/O 풀 | **CONFIRMED**. `SearchExecutorConfig.java:208–272`의 확장형 큐는 워커가 모두 활동 중이고 최대치 미만일 때 먼저 확장을 유도한다. XML은 코어 4/최대 16 조건에서 네 부모의 내부 작업 및 최대 2/큐 2 조건의 빠른 거절을 확인한다. **REFUTED** 범용 교착 제거 주장. 최대 워커를 부모가 모두 점유하고 큐에 자리가 있으면 내부 작업은 큐에 들어간다. 모든 부모가 그 결과를 기다리면 내부 작업은 부모가 슬롯을 내기 전까지 진행하지 못한다. 시간 제한이 있는 호출자는 이 조건에서 타임아웃할 수 있다. 최대 워커를 동일 방식으로 채운 중첩 회귀는 `NOT_RUN`이다. |
| Python A03/A04 | **CONFIRMED**. `scripts/prepatch_foundation_harness.py:156–176`은 A03의 근접 중복 및 A04의 기존 합성 루머 오탐 개선 주장을 철회했다. A03의 해시와 validator 연결은 `SimHash64.java:9`, `RawSlotExtractor.java:38`, `DecisionTraceAspect.java:65,135`에서 확인했다. **REFUTED** 현재 A04의 `never instantiated` 및 빈 팩터리 0개 주장. Acme의 조건부 팩터리와 true 테스트가 직접 반증하며, Python 테스트 65행이 오래된 문구를 강제한다. |
| Python 의존성 검사 | **CONFIRMED**. `lint_plan_dependencies`의 R1/R2/R3 양성·정상 fixture를 쓰기 없이 직접 실행해 통과했다. **REFUTED** 일반적인 DAG 검증 범위. A↔B 순환에 독립 C·D를 더한 4개 작업을 직접 검사하면 초기 가용률 50%, R1 경고만 2개, `ok=True`다. 명세상의 초기 기아 검사와 전체 DAG 완결성에는 차이가 있다. |

## 저장 JUnit XML

`build/agyc3r2/test-results/test/`의 16개 XML에서 suite 속성, testcase 집계, 영수증별 경로와 집계가 모두 일치한다. 총 **143건, 실패 0, 오류 0, 스킵 0**이다. Cycle 1 XML은 5개 10건, Cycle 2 XML은 집중 1개 3건과 회귀 11개 132건을 각각 확인했다. Cycle 1 pytest 4건은 영수증 수준이며 현재 Python 하네스 전체 재실행은 `NOT_RUN`이다.

| JUnit suite | 실행 | XML SHA-256 앞 12자리 |
|---|---:|---|
| `SubagentFlowRunnerSaturationTest` | 2 | `e9d6d656cacb` |
| `CliSearchBridgePathResolutionTest` | 2 | `93c85f731663` |
| `GrokCliSearchBridgeCleanupTest` | 2 | `6fb52bb8453f` |
| `HybridBraveQuotaFailoverTest` | 12 | `6289a80a8083` |
| `SearchFallbackChainNormalizationTest` | 14 | `21d2a60c339d` |
| `ChatGenerationAdmissionPortListTest` | 2 | `4b5586477213` |
| `AcmeWebSearchMpRankingWiringTest` | 2 | `4d683d34eddf` |
| `SearchExecutorConfigBoundedPoolTest` | 4 | `7482b832a6df` |
| `ArtifactHarmonyCombinationBenchmarkTest` | 1 | `adaa1028ac84` |
| `CliProcessRunnerTimeoutCleanupFaultTest` | 2 | `8c756d5c5adb` |
| `HybridWebSearchAlwaysDualTest` | 10 | `a35bf8177db1` |
| `HybridWebSearchProviderBoundedFallbackTest` | 76 | `2b3e05898b69` |
| `DynamicRagSecurityAndFailureRegressionTest` | 7 | `3e925f5b44a6` |
| `NaverLocalSchedulerRejectionTest` | 4 | `bd616a5386b4` |
| `QueryAnalysisLocalSaturationTest` | 1 | `a31bd020eeda` |
| `QueryTransformerRejectionSafetyTest` | 2 | `dfc6a1b59aff` |

## 조합 벤치마크

`cycle3/combo-benchmark-receipt.json` SHA-256 `b756fd9e8e904903f7e06d6de174d8bd905f4f515f7500c61ca86fe1ac493db0`. 설정 C1–C9가 각 1회 포함되며 `MEASURED_OFFLINE`이다. `ArtifactHarmonyCombinationBenchmarkTest.java:80–154,203–267`의 24개 시나리오와 첫 측정 순회의 분모로 모든 백분율을 검산했다. 분모는 Top-1 24, 스팸 24, 반례 4, 결함 4, 정상 20이다. 설정마다 80회 워밍업과 200회 측정으로 산정하는 시간 표본은 4,800개이며, 품질 판정의 독립 사례는 24개다.

| 구성 | Top-1 /24 | 스팸 /24 | 반례 /4 | 결함 검출 /4 | 정상 오탐 /20 | p50 / p95 µs |
|---|---:|---:|---:|---:|---:|---:|
| C1 Weighted RRF | 9 | 8 | 4 | 0 | 0 | 13.8 / 62.0 |
| C2 MP RRF | 16 | 8 | 4 | 0 | 0 | 10.2 / 35.2 |
| C3 Authority | 24 | 0 | 4 | 0 | 0 | 12.2 / 24.0 |
| C4 Dual Hypothesis | 8 | 8 | 4 | 2 | 0 | 122.8 / 185.4 |
| C5 Decision Validator | 8 | 8 | 4 | 2 | 0 | 17.7 / 38.0 |
| C6 MP RRF + Authority | 24 | 0 | 4 | 0 | 0 | 9.8 / 14.1 |
| C7 Dual + Decision Validator | 8 | 8 | 4 | 4 | 0 | 127.6 / 208.7 |
| C8 Hard Authority | 24 | 0 | 0 | 4 | 0 | 131.7 / 197.2 |
| C9 Protected | 24 | 0 | 4 | 4 | 0 | 136.6 / 249.0 |

**CONFIRMED** 모든 설정에서 `falsePositiveDefectPct=0.0`. C8의 0.75 하드 필터는 S17–S20의 반례를 4개 모두 제거했고 C9는 4개 모두 Top 3에 유지했다. 재현 위치는 테스트 122–137, 416–442, 492–498행이다. C9의 비용은 C8 대비 p50 **+4.9µs (+3.72%)**, p95 **+51.8µs (+26.27%)**, 평균 **+12.60µs (+9.30%)**다. p95 차이는 영수증에 남은 단일 JVM 실행에서 관측한 값이다. 원시 시간 표본, 별도 JVM 재측정, 실제 트래픽 지연은 `NOT_RUN`이다. 485–490행의 StrategyConflictResolver 반환 계획은 순위에 반영되지 않으므로 이 표로 해당 resolver의 독립적 품질 기여를 입증할 수 없다.

## 격리 부팅과 공개 채팅

- **CONFIRMED** `build/agyc3r2/libs/src111_merge15.jar`의 바이트 SHA-256은 `8ac017ce68aa653282952a06b2c99d58914b149812f2c95415b8aa223a6142b1`이다. Cycle 3 영수증 및 `var/agy-cycle3-smoke-dbg/runtime.json`과 일치한다. 동일 run `d09fda70195149ef9363ddaacde108ab`에서 후보 25410, 관리 25411, 보조 25412·25413, health HTTP 200, 종료 및 리스 반환이 기록됐다. `application.log:208`의 Tomcat 관리 포트가 영수증과 일치한다. 스모크는 격리 후보의 저장 실행 근거다.
- **CONFIRMED** `data/agent-handoff/test-model-policy/practice-2026-12-05T12-21-48-408Z.md:7`은 공개 채팅에서 요청 `chatgpt-oauth:gpt-5.6-sol`, 실제 `gpt-6.2-sol`, HTTP 200, 오류 코드 `SILENT_FALLBACK`을 기록한다. `var/debug/chat-session-traces/20261205/s-6195df46a1ee.json`은 같은 모델 불일치, `fallbackCount=0`, `releaseStatus=REJECT`, `releaseReasonCode=verification_rejected`, `terminalStage=claim_verification`을 기록한다. 모델 대체의 구체적인 라우팅 분기와 이 후보로 고쳤다는 증거는 `NOT_RUN`이다. 이 기록은 Cycle 3 영수증 생성 전의 공개 채팅 결과이며 후보 JAR에 귀속되지 않는다.
- **REJECTED** 공개 승격을 뒷받침하는 최종 수락. 다음 확인은 동일 키 A/B의 정리 교차를 강제하는 경합 회귀이며, 공개 채팅의 라우팅·답변 검증은 별도 실측이 필요하다.
