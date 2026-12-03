# OpenAI API와 웹 검색 운영 명세

공식 문서와 계정 화면은 **2026-12-02~03 KST**에 확인했다. 제품 채팅의 최종 생성, API 모델 역할 후보, 데이터 공유 혜택, 크레딧, 도구 과금은 아래의 각 실행·결제 근거로 확인한다.

## 모델 역할과 제품 경로

| 경로와 모델 | 배치 기준 | 컨텍스트와 도구 |
|---|---|---|
| OAuth `chatgpt-oauth:gpt-6.2-sol` | 공개 `/chat` 기본 최종 생성, 근거 충돌 판단, 교차 검증. 사용량과 속도는 해당 세션과 실제 시도에서 관측한다. | `ChatRunExecutionContext`가 소유자·실행 정책을 고정한다. 계정에서 노출하는 모델은 `/api/chat/models`로 확인한다. API의 모델·도구 표를 OAuth 권한으로 간주하지 않는다. |
| OAuth `gpt-5.6-terra` | OAuth 정책의 대체 후보. 관련 제한과 실제 응답 모델을 같은 실행에서 기록한다. | OAuth 카탈로그 및 정책을 사용한다. |
| API `gpt-5.6-luna` | 짧은 공개 질의 확장·분류·중복 검사의 평가 후보. 공개 허용 질의의 Responses 웹 검색 어댑터 모델. | 1.05M 컨텍스트, 128K 출력, Responses 웹 검색·함수 호출·구조화 출력. API Standard 백만 토큰당 입력 $0.20, 출력 $1.20. |
| API `gpt-5.6-terra` | 공개 근거 압축과 관계 추출 벤치마크 후보. 엔티티·관계 정확도와 근거 ID 보존으로 채택을 판정한다. | 1.05M 컨텍스트, 128K 출력, Responses 웹 검색·함수 호출·구조화 출력. Standard 입력 $2.00, 출력 $10.00. |
| API `gpt-5.4-mini-2026-03-17` | Luna 대비 저비용 비교 후보. 파싱·일관성·지연을 동일 입력으로 측정한다. | 400K 컨텍스트, 128K 출력. 등록 모델 및 지원 도구는 모델 카드와 계정 카탈로그를 대조한다. |
| API `gpt-6.1-sol`, `gpt-6-astra` | 공개 코드의 독립 검증과 근거 충돌 비교 후보. 실제 긴 입력과 도구 비용을 먼저 계산한다. | 1.05M 컨텍스트, 128K 출력, Responses 도구는 모델 카드별 지원 범위를 적용한다. |
| API `gpt-6.2-sol` | OAuth 용량을 보완하는 유상 API 비교 후보. 확인일 기준 일일 무료 대상 목록에 등재되지 않았다. | 1.05M 컨텍스트, 922K 입력, 128K 출력. 웹 검색, 컴퓨터 사용, Multi-Agent beta. Standard 입력 $2.00, 출력 $10.00. |

설정 카탈로그에서 확인한 OAuth 선택지는 `gpt-6.2-sol`, `gpt-6.2-astra`, `gpt-6.1-terra`, `gpt-reserve`, `gpt-6.1-sol`, `gpt-6-astra`, `gpt-6-sol`, `gpt-6-luna`, `gpt-5.6-sol`, `gpt-5.6-terra`, `gpt-5.6-luna`, `codex-auto-review`다. 실행 전 실제 세션의 모델 선택 가능 상태를 확인한다.

OAuth의 구독 제한과 API의 프로젝트 한도는 별개다. 공개 브라우저 요청의 생성 및 보조 추론은 현재 OAuth 실행 계약을 따른다. 일반 API 라우팅은 `PolicyBasedModelRouter`, `DynamicChatModelFactory`, `LlmRouterAspect`의 기존 표면별 정책을 사용한다. 공개 앱의 자유 입력·세션 기록·첨부·검색된 사내 자료를 공유 프로젝트에 보내는 API 텍스트 경로에는 별도의 전송 정책과 동등 입력 검증이 필요하다. `configs/api-routing.yaml`의 `complimentary_openai`와 `scripts/devin_task_orchestrate.py`는 개발 계획 후보를 산출한다. 계획 후보의 런타임 모델 전환, 무료 사용 또는 호출 가용성은 실제 실행에서 확인한다.

검색 정제 및 그래프 근거는 기존 reranker와 요청 단위 근거 추적을 사용한다. 역할별 승격 기준은 동일한 공개 데이터로 정답률·스키마 준수·누락률·근거 URL 정확도를 먼저 비교하고, p50/p95 지연·제한 오류·토큰·도구 비용을 기록하는 것이다. 독립 검증에는 초안 공급자와 다른 모델 또는 검증 규칙을 적용한 뒤 출처를 대조한다.

구독 크레딧과 조건부 일일 토큰은 AbandonWareAi 기능과 제품 검증에 배정한다. 개발 오케스트레이션은 관리형 Devin Free와 기존 로그인 SOL 레인을 사용한다. 공개 채팅의 기본 생성은 OAuth SOL 6.2다. 별도 API 생성 및 검증 역할은 표면 정책, 승인된 데이터 범위와 동일 입력에서 관측한 품질 이득을 갖춰야 한다.

기존 크레딧 파일럿의 동일 합성 입력 1건에서 Luna·5.4-mini·6.1 Sol·6 Astra는 엄격 기준 4/4, Terra는 엄격 기준 2/4와 의미 기준 4/4였다. API 서버 표시 지연은 약 0.86~3.90초였고 OAuth 6.2 Sol은 엄격 기준 4/4와 앱 왕복 7.16초였다. 측정 구간이 다른 지연은 순위를 매기는 데 사용하지 않는다. 이 표본으로 제품 자동 배치는 활성화하지 않는다. [기존 모델·크레딧 파일럿](../../API_ROUTING_SPEC.md#2026-12-02-kst-합성-호출-검증)

## 무료 토큰, 크레딧, 도구 비용

- 일일 토큰은 **선택한 공유 프로젝트의 적격 입력·출력**에 적용되며 양수 계정 잔액이 필요하다. Build는 GPT-6.1 Sol·6 Astra 등이 속한 그룹 250K, GPT-5.6 Luna·Terra·5.4-mini 스냅샷 등이 속한 그룹 2.5M이다. Launch·Grow의 해당 그룹은 1M과 10M이다. 그룹별 합계는 UTC 00:00에 갱신된다. 한도를 넘기는 요청 전체가 정상 단가로 청구될 수 있다. 웹 검색 등 도구 사용, 파인튜닝 및 평가에는 일일 혜택을 적용하지 않는다. OpenAI는 프로그램 종료 30일 전에 공지한다고 명시한다. 플랫폼 Analytics의 서비스 티어별 입력·출력 및 비용을 대조한다. [OpenAI 데이터 공유 정책](https://help.openai.com/en/articles/10306912-sharing-feedback-evaluation-and-fine-tuning-data-and-api-inputs-and-outputs-with-openai)
- 적격 Pro $200 플랜의 월 크레딧은 연결한 API 조직에 적용된다. 첫 지급은 결제 주기 잔여 일수로 일할 계산되며, 이후 자격을 유지하는 동안 갱신 시 지급된다. 이월 없이 결제 주기 말에 만료된다. 연결 조직의 Responses, 웹 검색 등 도구 비용을 충당한다. 크레딧 소진 후 구매 크레딧이 있으면 자동 사용될 수 있다. 결제 수단과 자동 충전 조건은 조직에서 확인한다. [ChatGPT 구독 API 크레딧](https://developers.openai.com/api/docs/guides/chatgpt-api-credits)
- Responses `web_search`는 검색 호출 1,000회당 $10에 검색 컨텍스트 및 모델 토큰 비용이 추가된다. 캐시 입력과 일반 입력을 분리한다. 새 경로는 도구 사용을 일일 무료 토큰으로 상계하지 않고, 운영자가 승인한 비용 상한을 콜 전에 예약한다. 프로젝트 예산 알림은 소프트 한도다. [OpenAI 가격표](https://developers.openai.com/api/docs/pricing) · [프로젝트 예산](https://help.openai.com/en/articles/9186755-managing-your-work-in-the-api-platform-with-projects)

## 검색 실행 계약

1. 기존 Brave·Naver·Exa 등의 검색 계획을 수행한다. 근거가 충분한 안정 질의는 추가 호출을 생략한다. 공개 자동 검색에서 최신성, 근거 부족, 권위 검증이 필요한 경우 승인한 질문만 OpenAI 후보가 된다. 명시적 Codex 검색 모드는 해당 기존 경로를 사용한다.
2. `HybridWebSearchProvider.searchPublicLightWithCodex`가 남은 요청 시간을 확인해 `OpenAiWebSearchService.search`를 선택한다. 송신 입력은 운영 설정에 저장한 공개 문구의 정확한 일치 항목이다. 사용자 원문·기록·첨부·기존 검색 스니펫은 송신 본문에 합치지 않는다. `KeyResolver.resolveOpenAiApiKeyStrict`로 기존 키를 해석하고 공식 엔드포인트로만 전송한다.
3. `POST /v1/responses`에 `store:false`, `web_search`, 필수 도구 선택, 낮은 검색 컨텍스트, 최대 도구 1회, 출력 768 토큰과 명시적인 Standard 서비스 티어를 사용한다. 완료된 검색 액션과 `url_citation`을 모두 요구한다. 인용된 문장과 안전한 공개 URL만 검색 스니펫 형식으로 변환한다. [Web Search 가이드](https://developers.openai.com/api/docs/guides/tools-web-search) · [Responses 요청 명세](https://developers.openai.com/api/reference/python/resources/responses/methods/create)
4. URL을 정규화해 기존 검색 결과와 중복을 제거한다. 새 근거가 없거나 시간·인증·지출 한도에서 멈추면 기존 결과 및 허용된 기존 후속 검색을 사용한다. 401/403/429는 동일 응답에서 재시도하지 않고 일시 냉각한다. 보강 후 근거가 충분하고 기존 출처 충돌이 없으면 같은 단계의 Codex 추가 호출을 생략한다.
5. `ChatWorkflowRequestTraceEnvelope`는 동일 실행과 요청에 귀속된 사전 검색 영수증을 복원한다. `AnswerExecutionTrace`에 요청·검색 실행 ID, `responses_web_search`, HTTP 상태, 검색 완료 수, 후보 수와 실제 보고된 토큰을 투영한다. 공급자가 `tool_usage.web_search.num_requests`를 제공하면 완료 액션 수와 별도로 보존한다. 결과가 인용·관계 자료로 채택됐는지는 `RagEvidenceAttributionService`와 동일 답변의 최종 출처에서 대조한다. 비용 정산과 무료 혜택 적용은 조직의 결제 기록에서 확인한다.
6. `HybridWebSearchProvider`에서 채택한 결과 인스턴스를 실제로 소비한 경우에만 `ChatWebRetrievalStep`과 `WebSearchRetriever`가 OpenAI 출처를 표시한다. `ChatWorkflow`는 최종 URL, 마커, 순위, 본문 버전을 대조한다. 압축본은 확인 가능한 원본 버전과 이어진 경우에만 기여로 기록한다. 미사용 사전 검색과 이후 Brave 결과의 URL·본문이 같아도 Brave 결과의 기여가 유지된다.
7. `ChatApiController.freezePublicAnswer`가 공개 후보 출처를 철회한 경우, `capturePublicAnswerTrace`는 SSE와 동기 응답 및 저장 영수증에서 출처 기여와 관계 그래프 연결을 함께 철회한다. 새 검색 없이 이전 출처를 재사용한 요청에도 적용한다. 공개에 성공한 출처·그래프, 출처 없이 만든 사용자 전제 그래프, 검색 실행 및 사용량 기록은 보존한다. 화면의 완료 검색 액션과 공급자 보고 검색 요청은 별도 수치이며, 미보고 수치는 그대로 표시한다.
8. `FactVerifierService.recoverPartialClaimCandidate`는 근거 부족으로 한 번 교정한 답변에 기존 허용 출처의 정확한 마커가 남아 있으면 검증된 부분에 대해 출처별 확인을 한 번 수행할 수 있다. 기존 요청 예산과 교정 횟수 상한을 적용한다. 출처별 판정을 이미 시도했거나 마커가 유효하지 않으면 이 경로를 사용하지 않는다. 부분 판정과 메모리 저장 제한은 그대로 적용된다.

## 설정과 검증

| 속성 | 기본값과 계약 |
|---|---|
| `gpt-search.openai.enabled` | `false`. 승인된 검증 환경에서만 활성화한다. |
| `gpt-search.openai.public-queries` | 비어 있음. 파이프 문자로 구분한 사전 검토된 공개 질문을 지정한다. |
| `gpt-search.openai.allowance-file` | 비어 있음. 동일 검증·지급 범위의 인스턴스가 공유할 기존 부모 디렉터리 아래 절대 경로. 잠금·기록 실패 시 호출을 생략한다. |
| `gpt-search.openai.verified-until` | 비어 있음. 사용자 확인 크레딧과 가격 유효 구간의 이른 끝을 UTC 시각으로 지정한다. |
| `gpt-search.openai.approved-cents` | `0`. 적격 프로젝트와 실제 확인 잔액 이내의 운영 배정액. 한 번에 10센트를 선예약하고 실패·타임아웃도 되돌리지 않는다. |

예약 원장은 이 어댑터의 상한을 관리한다. 동일 계정의 다른 앱·기존 호출·구매 잔액은 플랫폼 Usage와 Costs에서 대조한다. 프로젝트나 공유 범위가 변경되면 동일 프로젝트에서 설정과 지급 내역을 먼저 대조한다. 제품 활성화 전에는 한 후보 빌드에서 요청 ID로 모델 선택, 실제 도구 호출과 검색 완료, 사용량, 최종 인용, 그래프 관계 증거, 새로고침 후 답변 트레이스를 확인한다. `OpenAiWebSearchFocusedTest`는 합성 응답에 대해 전송 경계, 인용 채택, 원장 만료·소진, 동일 실행 및 접근 제한 재호출 억제를 검사한다.

2026-12-02 계정 점검에서 Build와 일일 무료 토큰 등록 문구를 확인했다. 입력·출력 공유는 선택 프로젝트 모드이고 `Default project`는 선택되지 않았다. 관리 앱 키의 공유 프로젝트 귀속과 해당 호출의 무료 사용 항목은 아직 확인이 필요하다. 관리 키를 사용한 어댑터 실측은 HTTP 200, 완료 검색 및 공급자 보고 검색 각각 1회, 공개 인용 1건, 입력 8,271·출력 232 토큰이었다. `OpenAiSearchPrefetchTraceFocusedTest`는 사전 검색 영수증을 같은 요청에 복원하고 다른 요청의 영수증을 차단한다.

격리 빌드의 실제 `/chat`에서는 OAuth `gpt-6.2-sol` 최종 응답과 OpenAI 검색 모델 설정 `gpt-5.6-luna`, 검색 1회, 입력 8,271·출력 237 토큰이 동일 답변의 세션 재조회 트레이스에 남았다. 최종 공개 출처는 0건이었다. 다른 공개 질의에서는 기존 RAG 후보 4건이 승격됐고 최종 주장 검증은 `unknown`으로 끝났다. 최종 인용과 관계 근거 검증은 미완료다. 봉인된 Java 검증 영수증은 `cv-1ca79e5219db4175`이며 집중 회귀 10건과 `bootJar`가 통과했다.

후속 재현에서 구조적으로 인용 가능한 근거 4건이 프롬프트까지 전달된 뒤 메타 판정과 교정이 `INSUFFICIENT`로 종료됐다. 같은 요청의 OpenAI 보강은 8.011초에 `TIMEOUT_OR_BUDGET`이 기록됐고 공급자 응답은 관측되지 않았다. OAuth 최종 응답과 검색 시도 영수증은 세션 조회에서 복원됐으며 최종 출처는 0건이었다. 기존 `unknown`의 세부 원인은 별도다. 기존 주장 판정기의 응답 형식과 보류 기준을 적용한다.

최종 출처가 없을 때 기존 검색 경로와 OpenAI 기여를 구분하는 회귀, 사용하지 않은 사전 검색, 동일 URL의 다른 본문, 압축 원본, 공개 직전 보류, SSE 및 세션 복원은 봉인된 `cv-bc90ecfa393e4c70`에서 확인했다. Java 385건과 `bootJar`가 통과했다. 전체 회귀 중 압축기의 동일 앵커 중복 문장 테스트는 이전 정확한 JAR에서도 같은 실패를 재현했다.

### 2026-12-03 격리 후보 실측

같은 JAR `501be8492f741`에서 같은 공개 관계형 질문과 OAuth SOL 6.2를 사용했다. 두 실행은 OpenAI 허용 여부만 다르게 설정했으며 공급자 응답 구성은 달랐다.

| 측정값 | OpenAI 보강 허용 | 기존 검색 대조군 |
|---|---:|---:|
| 전체 응답 | 71.157초 | 54.094초 |
| 완료된 OpenAI 검색 / 공급자 보고 검색 / 반환 근거 | 1 / 1 / 1 | 0 / 0 / 0 |
| 프롬프트의 전체 인용 가능 근거 | 8건, 위치 5개 | 0건 |
| 종단 판정 | `claim_verification / partial` | `meta_check / insufficient` |
| 최종 공개 출처 | 0건 | 0건 |

보강군 `hash:9159c0319b36`에서 `GRAPH_RAG`와 그래프 준비가 관측됐다. 공개 관계 노드와 연결은 각각 0개였다. 최종 답변의 일부는 결합된 근거로 검증됐고 최종 주장별 출처 확인을 통과한 마커는 없었다. `ChatWorkflow`의 `verification_supported_subset` 정책은 이 경우 인용을 보류한다. 재조회 시 지연 6.420초, 입력 8,637, 캐시 입력 4,359, 출력 270 토큰이 동일 검색 시도로 복원됐다. 보강군의 프롬프트 근거 8건은 모든 검색 경로의 합계다. 이 표본은 최종 인용 또는 의미 품질 향상을 입증하지 않는다.

공식 Standard 단가로 보강군의 Responses 사용량을 단순 환산하면 약 $0.0113이다. 공급자 보고 검색 1건, 입력·출력·캐시 단가를 사용한 추정치이며 앱은 1회 $0.10을 선예약했다. 계정 차감은 Usage/Costs에서 따로 검증한다. [OpenAI 웹 검색 단가](https://developers.openai.com/api/docs/pricing) · [Luna 토큰 단가](https://developers.openai.com/api/docs/models/gpt-5.6-luna)

동일 후보의 단일 주장 질문은 `chatgpt_oauth_refresh_failed`로 종료됐다. 최종 응답 본문과 공개 출처를 얻지 못했다. 재조회에 있는 모델 필드만으로 대체 생성의 실행을 판정할 수 없다. 실제 공개 운영 릴리스와 OAuth 인증 실패 시 승인된 대체 생성은 별도 인수가 필요하다.

2026-12-03 계정 화면에는 12월 2일 지급된 $74와 12월 14일 만료가 표시됐다. 사용량 화면은 프로젝트의 토큰과 웹 검색 집계를 제공한다. 제품 트레이스의 요청 ID와 계정의 차감 행, 관리 키의 공유 프로젝트 귀속 및 다음 $200 갱신에는 요청별 확인이 필요하다.

### 2026-12-03 인용 및 관계 그래프 후속 검증

이전 보강군의 `reverification_partial`은 답변을 교정하고 다시 검사해 부분 판정을 받았다는 뜻이다. `claimVerifier.sourceCoverage=complete`는 초안의 주장 추출 범위를 나타낸다. 두 값만으로 개별 주장과 출처의 대응 관계를 확인할 수 없다. 합성 회귀에서 정확한 출처가 남은 부분 답변도 기존 교정 횟수 검사 때문에 출처별 확인을 건너뛰었다. 그 경우에만 기존 확인을 수행한다. 축약 중복 회귀는 이전 JAR에서도 재현됐으며 이 실행의 인용 실패와의 인과관계는 확인되지 않았다.

최종 공개 출처가 비워진 뒤 그래프 연결이 남는 경우를 새 검색 요청과 이전 출처 재사용 요청 양쪽에서 재현했다. 정상 공개와 출처 없는 사용자 전제 관계를 유지하면서, 출처가 철회된 연결과 가설이 저장된 실행 기록에 남지 않도록 수정했다. 회귀 영수증은 `cv-f563925dab134769`, `cv-d083c5a6c5da42d1`, `cv-b87b5785c3ab4819`다.

관계형 질문을 다시 보낸 격리 후보 `f07e4e18106`에서는 요청 `hash:fafda6827a31`의 OAuth SOL 6.2 응답과 OpenAI 웹 검색 1회가 관측됐다. 검색은 6.649초, 전체 응답은 55.953초였다. 검색 후보 1건은 인용 개수 조건을 통과했지만 근거 품질 게이트에서 탈락했다. 프롬프트와 최종 공개 인용은 각각 0건이었고, `meta_check / insufficient`로 종료됐다. 저장 후 답변 지문과 검색 영수증이 일치했다. 이 실행은 교정 후 출처 검증에 진입하지 않았다.

동일 실행의 검색 도구 단가는 $0.01, 보고된 Luna 입력 8,503개·캐시 입력 4,359개·출력 271개의 Standard 요금 환산은 약 $0.00124다. 앱의 $0.10 선예약, OAuth 생성, 조직의 실제 계정 차감은 각각 별도의 관측이다. 공식 Costs API도 일 단위로 집계하며 제품의 요청 ID를 연결하는 필드를 제공하지 않는다. [OpenAI 가격표](https://developers.openai.com/api/docs/pricing) · [조직 Costs API](https://developers.openai.com/api/reference/resources/admin/subresources/organization/subresources/usage/methods/costs)

최종 JAR `27570ce7fe90`의 공식 도구 단가 질의 `hash:93783b797e9a`는 OAuth SOL 6.2와 OpenAI 검색 1회를 확인했다. OpenAI 가용 후보 1건과 전체 프롬프트의 인용 가능 근거 3건을 구분했다. 근거 품질 게이트는 통과했으나 `ordinaryExact.draftBound=false`였고, 메타 검증이 `INSUFFICIENT`로 종료돼 교정은 실행되지 않았다. 답변에 요구한 요율과 공개 출처는 없었다. 검색은 4.309초, 전체 응답은 41.110초였으며 저장된 답변 지문과 동일 검색 시도가 복원됐다. 요청별 차감, 정상 인용의 복원, 실제 관계 그래프 UI 검증은 남아 있다.

공개 `/chat` 입구의 OAuth 고정 정책은 등록된 `oauth_api` 분기보다 먼저 적용된다. OAuth 갱신 실패 시 기본 화면에서 다른 API로 생성하는 동작의 실측은 보류다. 공개 운영 승격에는 동일 빌드 검증과 별도 승인이 필요하다.

모델별 최신 지원 및 단가는 [GPT-5.6 Luna](https://developers.openai.com/api/docs/models/gpt-5.6-luna) · [GPT-5.6 Terra](https://developers.openai.com/api/docs/models/gpt-5.6-terra) · [GPT-5.4 mini](https://developers.openai.com/api/docs/models/gpt-5.4-mini) · [GPT-6.1 Sol](https://developers.openai.com/api/docs/models/gpt-6.1-sol) · [GPT-6 Astra](https://developers.openai.com/api/docs/models/gpt-6-astra) · [GPT-6.2 Sol](https://developers.openai.com/api/docs/models/gpt-6.2-sol)에서 확인한다.
