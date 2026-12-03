# API Routing Spec (demo-1)

> 현재 호출 경로는 [API 지식 저장소](kb/api/API_INDEX.md)에서 확인한다. 아래에는 현재 오류·실행 계약과 날짜가 표시된 이전 인벤토리·설계 기록이 함께 있다.
>
> Snapshot date: 2026-09-18 (KST) · Machine: DESKTOP-M5NOV6K · Root: `C:\AbandonWare\demo-1\demo-1\src`
> **Never put secret values in this file, logs, skills, PRs, or chat.** Reference env var **names** only.

## Purpose

작업의 실제 호출 주체와 기능을 [API 선택과 대체](kb/api/API_ROUTING.md)에서 확인한다. 일반 공개 `/chat` 생성은 OAuth 전용이다. 다른 제품 경로의 일반 모델과 임베딩은 경로별 설정에서 API 우선 및 로컬 폴백 조건을 확인한다. 장애 기록에는 reason code, status, provider, endpoint class를 사용한다.

`main/resources/configs/api-routing.yaml`은 제품 런타임 클래스패스 리소스다. `configs/api-routing.yaml`은 운영 인벤토리 및 정책 검사에서 읽는 진입점이다. `policy.order`나 이전 비용 티어는 호출 표면의 실제 폴백과 함께 해석한다.
Agent skill: `.agents/skills/demo1-api-routing-inventory/`.
Provider limits SSOT (public docs, account details unknown): `docs/provider-limits/README.md`.
Related existing skills: `$demo1-local-llm-gpu-gateway`, `$demo1-rag-platform`.

## OpenAI complimentary API

2026-12-02 KST 확인. 조직의 OpenAI Data Controls에 일일 토큰 혜택과 선택 프로젝트에 한정된 API 입출력 공유 설정이 표시된다. 같은 API 조직이 ChatGPT Pro 200에 연결되어 활성 크레딧과 양수 잔액을 표시했고 자동 충전은 꺼져 있었다. 실제 지급액, 전체 잔액, 만료일을 각 실험 전에 Billing에서 조회한다. 기존 Usage 조회에서는 Standard 처리 등급만 관측했다. 인센티브와 비용은 Usage 및 Costs에서 프로젝트와 기간을 맞춰 대조한다. 이 화면에서 요청별 차감 출처는 확정하지 못했다. [Data Controls](https://platform.openai.com/settings/organization/data-controls/sharing) · [Usage](https://platform.openai.com/analytics/usage/responses-and-chat-completions) · [Credit grants](https://platform.openai.com/settings/organization/billing/credit-grants) · [ChatGPT 구독의 API 크레딧](https://developers.openai.com/api/docs/guides/chatgpt-api-credits)

2026-12-03 KST 읽기 전용 계정 확인에서 조직의 조건부 무료 토큰 등록과 선택 프로젝트 공유 모드를 확인했다. `Default project`의 선택값은 꺼져 있었다. `Default project`가 활성 컨텍스트인 2026-11-26부터 12-02까지의 Usage에서 처리 등급 그룹에는 `default`만 표시됐다. 유효한 지급 크레딧과 양수 잔액도 확인했다. 이 화면은 개별 요청의 차감 정보를 보여 주지 않는다. 조직 등록과 프로젝트 적격성을 함께 확인해야 하며 과거 프로젝트 설정이나 개별 청구를 현재 상태에서 추정하지 않는다. [데이터 공유와 무료 토큰 정책](https://help.openai.com/en/articles/10306912-sharing-feedback-evaluation-and-fine-tuning-data-and-api-inputs-and-outputs-with-openai)

### 혜택 및 과금 계약

| 조직 플랜 | 경량 모델군 공유 한도 | 고성능 모델군 공유 한도 |
| --- | ---: | ---: |
| 적격 Build | 2,500,000/일 | 250,000/일 |
| 적격 Launch·Grow | 10,000,000/일 | 1,000,000/일 |

적격 조직에서 공유를 활성화한 프로젝트의 적격 모델 입·출력에 적용된다. 매일 00:00 UTC(09:00 KST)에 초기화된다. 양수 잔액이 필요하며 평가, 미세 조정과 도구 사용은 제외된다. 공급자가 프로그램 종료 30일 전에 통지한다. Build 기준 내부 목표는 모델군별 80%인 200만과 20만이다. 계정의 남은 할당량이나 공급자 RPM·TPM을 나타내는 수치는 아니다. 한도를 넘기는 요청은 **요청 전체가 청구**된다. [OpenAI 데이터 공유와 무료 토큰 정책](https://help.openai.com/en/articles/10306912-sharing-feedback-evaluation-and-fine-tuning-data-and-api-inputs-and-outputs-with-openai)

Responses `service_tier`는 처리 등급을 선택한다. 조건부 무료 사용량은 적격 요청의 공유 일일 몫이고, 지급 크레딧은 연결 API 조직에 지급되어 사용 비용과 상계되는 잔액이다. 신규 현금 결제는 별도 승인이 필요하다. 유효한 지급 크레딧과 양수 잔액, 자동 충전 상태를 확인한 뒤 승인된 공개·합성 자료에 한해 소규모 실험을 진행할 수 있다. 가입 플랜의 기준 혜택과 당일 지급액은 Billing에서 따로 확인하며 일부 기간은 일할 지급된다. 한도와 집계에 적용 지연이 있으므로, 연결 조직의 다른 프로젝트·사용자·클라이언트 사용량까지 고려하여 요청 수와 상한을 보수적으로 제한하고 집계 전 소액 차감은 미확정으로 남긴다. 계획기는 `dispatchAllowed=false`, `execution=existing_approved_route`와 `scoped_credit_pilot_required`를 반환한다. 승인된 검증은 별도의 명시적 실행에서 이뤄진다. [Responses Create](https://developers.openai.com/api/reference/resources/responses/methods/create) · [프로젝트 한도](https://help.openai.com/en/articles/9186755-managing-projects-in-the-api-platform) · [OpenAI API 구독 크레딧](https://help.openai.com/en/articles/20001626-api-credits-benefit-for-eligible-chatgpt-subscriptions)

### 모델 명세 및 사용 후보

표의 요금은 Standard 단문 텍스트의 USD/100만 토큰이다. 추론 토큰은 출력 단가에 포함된다. 모델 카드에 명시된 장문·캐시 기록·기타 서비스 등급은 별도 요율을 따른다. 표의 API 모델은 공식 카드에 Responses, 구조화 출력과 함수 호출을 지원한다. 아래 모델 비교는 도구를 끈 텍스트 파일럿으로 실행했다. [요금](https://developers.openai.com/api/docs/pricing) · [추론 토큰](https://developers.openai.com/api/docs/guides/reasoning)

| 정확한 모델 ID | 혜택·상태 | 입력 / 캐시 입력 / 출력 | 컨텍스트 / 최대 출력 | `reasoning.effort` | 작업 후보와 제약 |
| --- | --- | --- | --- | --- | --- |
| `gpt-5.6-luna` | 경량 · API 제공 | 0.20 / 0.02 / 1.20 | 1,050,000 / 128,000 | none, low, medium(기본), high, xhigh, max | 분류·중복 후보·검색어 확장. 복합 코드와 최종 근거 판정은 별도 검토. [공식 카드](https://developers.openai.com/api/docs/models/gpt-5.6-luna) |
| `gpt-5.6-terra` | 경량 · API 제공 | 2 / 0.20 / 12 | 1,050,000 / 128,000 | none, low, medium(기본), high, xhigh, max | 근거 압축·문서 분석·관계 추출·작업 지시서. 출처 ID·방향·버전·반례 검증이 필요한 중간 결과로 취급. [공식 카드](https://developers.openai.com/api/docs/models/gpt-5.6-terra) |
| `gpt-5.4-mini-2026-03-17` | 경량 · API 스냅샷 제공 | 0.75 / 0.075 / 4.50 | 400,000 / 128,000 | none(기본), low, medium, high, xhigh | 경량 후보 대체 및 작은 구조화 작업. Luna보다 컨텍스트가 작고 `max` 추론을 지원하지 않는다. 유럽 지역 Fast/Priority 종료는 2027-01-11로 안내됐다. [공식 카드](https://developers.openai.com/api/docs/models/gpt-5.4-mini) · [종료 공지](https://developers.openai.com/api/docs/deprecations) |
| `gpt-6.1-sol` | 고성능 · API 제공 | 2 / 0.10 / 10 | 1,050,000 / 128,000 | low, medium(기본), high, xhigh, max | 공유 승인 공개 코드와 독립 검증, 테스트 가설. 반복 분류에는 고성능 그룹을 소비할 근거가 부족하다. [공식 카드](https://developers.openai.com/api/docs/models/gpt-6.1-sol) |
| `gpt-6-astra` | 고성능 · API 제공 | 10 / 1 / 50 | 1,050,000 / 128,000 | low, medium, high, xhigh, max | 복합 설계나 해결되지 않은 충돌의 추가 검토. 토큰 및 시간 비용을 검증한 뒤 승격. [공식 카드](https://developers.openai.com/api/docs/models/gpt-6-astra) |
| `gpt-6-luna` | 고성능 · API 제공 | 0.10 / 0.01 / 0.50 | 1,050,000 / 128,000 | none, low, medium(기본), high, xhigh, max | 추가 비교군. 일반 단가가 낮아도 고성능 몫을 쓰므로 현재 배정 목록에서 제외. [공식 카드](https://developers.openai.com/api/docs/models/gpt-6-luna) |
| `gpt-6.2-sol` | 기존 OAuth 주력 · API 혜택 목록에 없음 | 2 / 0.10 / 10 | 1,050,000 / 128,000(API) | low, medium, high, xhigh, max(API) | 통합·지휘·최종 판단. API 사양과 OAuth 계정의 실행 조건을 별도 확인. [공식 카드](https://developers.openai.com/api/docs/models/gpt-6.2-sol) |

GPT-5·5 mini·5 nano·o3는 2026-12-11 종료 예정이다. 적격 목록에 여전히 표시되는 `gpt-5.4-nano-2026-03-17`도 2027-04-01 종료 예정이므로 배정에서 제외한다. 공식 혜택 목록에 미등재된 `gpt-6.1-terra`는 가격만으로 승격하지 않는다. 표의 나머지 후보에 대한 일반 API 종료 일정은 확인일에 공지에서 관측되지 않았다. [API 종료 목록](https://developers.openai.com/api/docs/deprecations) · [적격 모델 목록](https://help.openai.com/en/articles/10306912-sharing-feedback-evaluation-and-fine-tuning-data-and-api-inputs-and-outputs-with-openai)

### 2026-12-02 KST 합성 호출 검증

연결 조직의 Playground에서 Standard 처리와 낮은 추론 강도로 후보 모델별 한 번의 결과를 얻었다. 모델 비교에서는 도구와 로그 저장을 껐다. 같은 합성 도서관 자료의 현재 권수·기간·출처 ID·이전 버전 ID 네 항목을 채점했다. 표시 토큰은 Playground 수치다. 요청별 캐시·추론 상세와 실제 지출은 이 수치로 확정할 수 없다.

| 호출 모델 | 서버 / 네트워크 시간 | 표시 입력 / 출력 토큰 | 엄격 일치 / 사실 보존 | 일반 토큰 예상액 |
| --- | --- | ---: | ---: | ---: |
| `gpt-5.6-luna` | 3.9초 / 1.2초 | 82 / 62 | 4/4 · 4/4 | $0.000091 |
| `gpt-5.6-terra` | 0.858초 / 1.1초 | 82 / 30 | 2/4 · 4/4 | $0.000524 |
| `gpt-5.4-mini-2026-03-17` | 1.5초 / 1.1초 | 82 / 60 | 4/4 · 4/4 | $0.000332 |
| `gpt-6.1-sol` | 2.1초 / 0.784초 | 82 / 28 | 4/4 · 4/4 | $0.000444 |
| `gpt-6-astra` | 2.3초 / 1.0초 | 82 / 28 | 4/4 · 4/4 | $0.002220 |
| `gpt-6.2-sol` (제품 OAuth, loopback 18180) | 전체 7.156초 | 미관측 | 4/4 · 4/4 | API 지출 비교 대상 제외 |

Terra는 출처 ID 두 개 앞에 `Source`를 붙였다. ID가 기계 판독 계약이면 원본 ID 집합과 정확히 일치시키거나 기존 검증기가 그 차이를 거절해야 한다. Luna는 이 단일 경량 과제에서 정확도와 추정 요금 기준을 충족했다. 독립 코드 검토·충돌 해결·긴 문서에서의 성능과 제품 채택률은 추가 비교가 필요하다. 도구를 끈 다섯 요청의 일반 단가 추정 합계는 약 $0.00361이다. 같은 시간대 Credit grants와 Billing에서 지급 크레딧과 총 잔액 차감을 관측했다. Usage는 `default`만 표시했고 무료 인센티브 차감은 관측되지 않았다. 프로젝트별 공유 설정에 조회 대상이 포함되는지 별도로 대조한다. 비용 표시는 집계 시간과 표시 정밀도를 따른다.

OpenAI Web Search는 같은 Luna와 같은 공개 질의에서 검색 미사용 시 확인하지 못한 종료일(2027-04-01)과 공식 종료 목록 URL을 반환했다. 같은 질의를 제품의 기존 경량 검색과 OAuth로 실행했을 때 웹 후보 2건이 계측됐고, 최종 답변에는 올바른 종료일과 공식 URL이 없었다. 검색 UI에는 공개 도메인 `developers.openai.com`과 낮은 검색 컨텍스트를 지정했다. 자동 인용은 종료 목록 대신 Responses 참조 문서를 가리켜 인용 수락조건을 통과하지 못했다. 도구 호출은 일반 요금으로 1회 $0.01이며 검색 콘텐츠 토큰은 해당 모델 입력 요율로 계산한다. 지출 원장의 기간 집계는 도구 호출과 모델 토큰을 분리해 표시한다. 제품에 연동하는 경우 기존 검색 근거의 결손을 확인한 요청에 한해 `max_tool_calls=1`을 적용하고 최종 인용이 해당 주장을 지지하는지 검증한다. [공식 종료 목록](https://developers.openai.com/api/docs/deprecations) · [Web Search 가이드](https://developers.openai.com/api/docs/guides/tools-web-search) · [도구 요금](https://developers.openai.com/api/docs/pricing)

제품의 동일 입력 비교에서 OAuth 응답과 실행 트레이스를 확인했다. 첨부형 RAG 검증은 첨부 업로드가 HTTP 403을 반환해 모델 호출 전에 중단됐다. 자동 근거 인수와 최종 인용 보존은 제품 경로에서 검증 전이다. 단일 합성 과제가 제품의 모델 추가 호출을 정당화하지 않으므로 현재 제품 배정은 기존 경로를 따른다.


### OAuth와 API의 합성 RAG 비교

제품의 합성 충돌 시나리오 C3는 유효 문서와 폐기 문서를 동시에 제시한다. 검증 기준은 현재 코드명, 시연일, 근거 문서 ID, 폐기 문서 ID, 대체 관계다. OpenAI 파일럿은 C3에서 공개할 수 있는 합성 사실만 사용했고 웹 검색과 로그 저장을 껐다. 화면의 표시 토큰을 Standard 단문 가격으로 계산했다.

| 단계 | 관측 품질 및 범위 | 비용·시간 |
| --- | --- | --- |
| GPT-5.6 Luna 근거 선별 | 엄격 5/5. 최신 값과 두 출처 ID를 보존. | 191/109 표시 토큰, 약 $0.000169. 서버 1.9초, 네트워크 2.0초. |
| GPT-5.6 Terra 문서·관계 분석 | 엄격 5/5. 같은 값과 출처·관계를 보존. | 191/60 표시 토큰, 약 $0.001102. 서버 1.5초, 네트워크 1.1초. |
| 제품 OAuth GPT-6.2 Sol의 최종 판단 | 동일 사례의 제품 질문에서 최신 값과 실제 첨부 출처를 화면에 표시. | 브라우저 생성 완료까지 28.057초. 위 API 하위 작업과는 출력 요구 및 측정 범위가 다르다. |

한 사례에서는 Luna가 더 낮은 예상 비용으로 동일한 근거 선별 결과를 냈다. Terra의 복합 관계 분석, Mini의 대체 경로, SOL·Astra 교차 검증은 별도 대조가 필요하다. 추론 토큰은 별도 청구 항목으로 가정하지 않는다. 캐시 및 실제 차감은 요청 ID로 조회할 수 있을 때만 기록한다. [Luna 모델 카드](https://developers.openai.com/api/docs/models/gpt-5.6-luna) · [Terra 모델 카드](https://developers.openai.com/api/docs/models/gpt-5.6-terra)

| 역할 | 기존 실행 경계와 증거 인수 기준 |
| --- | --- |
| 질의 생성, 분류, 중복 제거 | 정상화·중복 제거 규칙을 먼저 적용한다. 외부 공유 승인 자료의 질의 생성·분류에는 Luna를 우선 비교하고, 이미 결정된 작업에는 추가 모델을 호출하지 않는다. |
| 근거 선별, 컨텍스트 압축, 관계 분석 | Luna·Terra 출력의 자료 ID·유효 버전·관계 방향·반례를 원본과 대조한다. 원본 ID에 연결되지 않는 요약을 버리고 보유한 근거를 사용한다. 실제 대화·첨부·비공개 자료는 제품 내부 경계에 둔다. |
| 교차 검증과 최종 생성 | `ChatRunExecutionContext`의 실행·소유권을 유지하고 OAuth SOL이 최종 답변을 생성한다. 신뢰할 수 있는 근거가 충돌할 때만 승인된 독립 모델을 추가 비교한다. 각 단계가 동일 작업을 재실행하지 않도록 실행 ID로 귀속한다. |
| 검색 보완 | 기존 검색과 인용 검증을 먼저 수행하고 증거가 빠진 승인 공개 질의만 후보로 삼는다. 동일 요청에서 POST 1회와 검색 도구 1회, 상한 선예약을 적용한다. 기존 검색·OpenAI·Codex의 연속 호출은 같은 마감과 비용 상한 안에서 비교한다. |

첨부 403의 최초 구분점은 호출 경로였다. 이전 무인증 검증기는 인증이 필요한 `/api/attachments/upload`를 사용했다. 실제 화면의 `/api/chat/attachments`는 기존 소유권 검사를 그대로 호출한다. C3에서 업로드 및 스트림이 모두 HTTP 200이었고 첨부 두 개를 보내 확정 문서 인용을 화면에서 확인했다. 브라우저 검증기는 업로드 응답을 확인하고 401/403/429에서 이후 생성과 반복 업로드를 중단한다. 기존 C3의 실시간 스트림과 근거 표시는 통과했고 별도 저장 트레이스 조회는 404였다. 영속 인수 판정은 이 실시간 검증과 독립적으로 유지한다. [첨부 진입점](../main/java/com/example/lms/assist/ChatComposerSupportController.java) · [브라우저 회귀 검사](../scripts/chat_rag_golden_browser_tests.js)

수정된 검증기로 실행한 C2에서는 문서 한 개를 올린 뒤 생성까지 HTTP 200으로 진행했다. 실시간 트레이스에서 문서 1개가 프롬프트에 포함됐으나 인용 승격이 `citation_gate_blocked`였고 답변은 `verification_outcome_unknown`으로 보류됐다. C2는 OAuth 전송 7회와 검증 14.918초, 통과한 C3는 OAuth 전송 12회와 검증 16.460초를 기록했다. 두 회차 모두 검색을 보내지 않았다. 증폭을 줄일 때는 `ChatRunExecutionContext`의 전송·검증 단계 수와 원문-주장 결합을 같은 요청에서 비교하고, 보호 자료의 검증 경계를 유지한다. [근거 승격](../main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java) · [전송 집계](../main/java/com/example/lms/service/chat/ChatRunExecutionContext.java)

같은 제품 `/api/chat/sync` 경로에서 질문·OAuth 모델·웹 비활성 설정을 맞췄다. 원본 문서 두 개는 현재 값과 최종 근거 두 개를 반환했다. Luna가 맞힌 다섯 필드를 JSON으로 첨부한 회차와 출처 ID를 포함한 문장으로 정리한 회차는 모두 업로드와 생성이 HTTP 200이었고 현재 값과 최종 근거가 빠졌다. 세 회차의 `ragUsed=false`와 `finalContextCount=0`는 실패 지점을 특정하기에 부족하다. 입력 문서 수와 길이도 달라 차이를 형식이나 모델에 귀속할 수 없다. 자동 압축 채택은 원본 문서의 식별자와 인용 가능한 원문 구절을 보존한 상태에서 같은 요청의 근거 선택·프롬프트·최종 인용이 모두 확인되어야 한다.

기존 로컬 준비 경로에서는 선별 결과가 원본을 보존하고 있어도 준비된 프롬프트가 첨부 검증기가 읽는 `LOCAL DOCUMENTS` 블록을 생략했다. 준비된 원문과 기존 검증 블록의 식별자, 순번, 리비전, 위치와 본문이 전부 일치할 때만 표준 블록을 렌더링한다. 준비 패킷은 같은 구절을 다시 넣는 대신 해당 블록을 참조한다. 원문 두 개 중 하나만 선별한 회귀 검사에서 반대 근거와 두 출처 표지가 프롬프트에 남았다. 릴리스 기준과 로컬 준비 실행 조건은 그대로 적용된다. [표준 프롬프트](../main/java/com/example/lms/prompt/StandardPromptBuilder.java) · [원본 검증 회귀](../src/test/java/com/example/lms/prompt/StandardPromptBuilderEvidenceTest.java)

일반 소유자의 복원 검사는 세션 목록의 `lastTraceTurnId`와 세션 상세의 답변별 `executionTrace`·`evidence`를 사용한다. `/traces/.../html?format=json`은 관리자 진단 경로다. 실제 `/chat`의 C2·C3·C4에서 SSE ID와 저장 ID가 일치했고 저장 근거 수는 각각 0·2·0이었다. C2에서는 주장 검증이 통과했지만 동일 요청의 `contextCitationMin`과 실효 `citationMin`이 모두 2였다. 해당 문서 범위에서 필터를 통과한 인용 출처는 1건이었으므로 답변이 보류됐다. C4 역시 근거 부족으로 확인되지 않은 예산을 공개하지 않았고, 문서에 그 값이 없다는 명시적 안내는 관측되지 않았다. [소유자 응답 투영](../main/java/com/example/lms/api/ChatSessionDetailResponseBuilder.java) · [관리자 진단 계약](../src/test/java/com/example/lms/api/ChatApiMobileRestoreAndSearchFlagTest.java)

2026-12-03 C2 재현에서 `plan.minCitations=2`를 관측했다. `safe.v1`의 기본값과 별도 정책이 요구한 최소값을 구분해 저장한다. 자동 선택된 `safe.v1`에서는 요청 소유권이 검증된 첨부 한 개만 근거인 경우 해당 원문의 구절 하나로 승격을 시작할 수 있다. 독립 출처 교차 확인 요청은 같은 문서의 여러 구절로 충족할 수 없다. 인용 승격 후 원문·주장 검증과 소유자 응답 저장은 기존 계약을 적용한다. 격리 후보에서 SOL 6.2 OAuth를 사용한 C2·C3·C4는 모두 통과했고 정답에 연결된 원본을 화면에서 확인했다. 같은 실행 ID로 저장·복원한 근거는 각각 2·2·1건이었다. C4는 출처가 명시한 예산 부재를 인용했으며 OAuth 전송이 운영 표본의 4회에서 후보 1회로 줄었다. C2와 C3는 후보에서 각각 3회 증가했다. API 관계 보조 결과의 실제 채택과 Web Search 인용은 각각 동일 실행의 별도 증거가 필요하다. [기본 계획](../main/resources/plans/safe.v1.yaml) · [근거 승격](../main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java)

제품 후보의 격리 실행에서 `gpt-5.6-luna`의 OpenAI 검색 1회와 `gpt-6.2-sol` 최종 생성을 같은 요청 계보로 관측했다. 한 회차에서 검색 후보 1개가 나왔지만 최종 공개 인용은 0개였다. 다른 회차의 검색은 성공 HTTP였으나 인용을 채택하지 못했다. 출력의 인용 표지와 정규화 URL만으로 원문과 주장이 일치한다고 간주할 수 없다. `PageContentScraper.fetchEvidenceText`로 승인 원문의 해당 구절을 확인하고 동일 URL·구절·리비전으로 최종 인용까지 연결하는 것이 활성화 기준이다. 후보 구현의 기본 비활성 설정과 기존 OAuth 경계를 유지한다. [검색 합성](../main/java/com/example/lms/search/provider/HybridWebSearchProvider.java) · [원문 결합](../main/java/com/example/lms/service/rag/extract/PageContentScraper.java)

2026-12-03 로컬 후보는 OpenAI Web Search 응답에서 `rawSize`에 공급자의 URL 인용 표지 수, `parsedCount`에 정규화와 URL 중복 제거를 통과한 수, `resultCount`에 동일 HTTPS 원문을 확인하여 실제 반환한 후보 수를 기록한다. 인용 표지 부재는 `NO_PROVIDER_CITATIONS`, 정규화 탈락은 `CITATION_NORMALIZATION_REJECTED`로 기록한다. 정규화 뒤에는 원문 불일치·미확인, 원문 접속 제한, 시간 부족을 각각 기록한다. 원문은 기존 문서 바인딩을 적용해 최대 두 건을 확인하고 OpenAI에 보내는 요청과 전체 검색 시간 예산을 나눠 사용한다. 반환한 후보에는 기존 근거 승격·공급자 귀속·주장 검증이 적용된다. 화면과 복원에 나온 인용, 모델 비용 및 도구료 귀속은 각각 검증한다. [검색 어댑터](../main/java/com/example/lms/search/provider/OpenAiWebSearchService.java) · [요청 트레이스](../main/java/com/example/lms/service/ChatWorkflowRequestTraceEnvelope.java) · [OpenAI Web Search의 응답 인용](https://developers.openai.com/api/docs/guides/tools-web-search)

Responses 인용 범위가 구절 본문이나 인라인 표지를 가리키는 경우를 처리한다. 범위는 유니코드 코드 포인트로 해석하고, Markdown 표지의 링크와 어노테이션 URL이 동일한 정규화 주소일 때만 원문을 조회한다. 같은 URL의 후보 구절은 기존 원문 조회 한 번으로 대조하고 일치하는 구절만 웹 근거로 반환한다. 소유자 트레이스는 잘못된 오프셋, URL 검증 실패, 구절 부족을 각각 개수로 남긴다. 집중 검사는 공급자 응답 형식을 모사하며, 직전 실제 실패의 원본 응답은 보관되지 않아 해당 요청의 정확한 정규화 탈락 사유와 수정 후 실제 화면 인용은 추가 실측이 필요하다. [Responses 어노테이션](https://developers.openai.com/api/reference/resources/responses/methods/create) · [집중 검사](../src/chatUiTest/java/com/example/lms/search/OpenAiWebSearchFocusedTest.java)

제품의 현재 컨텍스트 준비 경로는 로컬 모델 실행을 요구한다. 관계 분석 직전에 준비 패킷을 한 번 확인한다. 준비가 끝났다면 같은 실행의 원본과 마커·원본 ID·리비전·위치·구절이 정확히 맞는 선별 및 반대 근거를 기존 승인 후보에서 먼저 고려한다. 관계의 유형과 방향은 원본 구절에서 계산한다. 준비가 늦거나 원본이 달라지면 기본 후보 순서를 사용한다. Luna·Terra의 합성 5/5는 독립 모델 검증이며 실제 API 준비 결과가 제품에서 채택된 영수증이 필요하다. 공개 `/chat`의 최종 생성은 기존 OAuth 경로를 사용한다. 별도 `C2-STRICT-S1` 검사는 유효 원본이 한 건일 때 요청 본문 `STRICT`와 `S1` 헤더를 적용하여 두 건 기준의 차단과 소유자 복원을 확인한다. [준비 경로](../main/java/com/example/lms/service/ChatWorkflow.java) · [인용 의도 인수](../main/java/com/example/lms/service/ChatService.java) · [브라우저 검사](../scripts/chat_rag_golden_browser.js)

기존 지급분의 $0.03 감소는 조직 집계이며, 도구 없이 실행한 다섯 요청의 $0.00361은 일반 텍스트 단가 추정치다. 별도 기간 지출 항목에는 웹 검색 호출료와 입력·출력·캐시가 따로 표시됐다. 프로젝트와 시간 창을 맞추기 전에는 집계 차액을 특정 요청에 배정할 수 없다. 격리 후보에서 확인된 다른 예시는 공급자 보고 검색 1회, 입력 8,271(캐시 4,379)·출력 237로, 해당 요율의 추정치는 검색료를 포함해 약 $0.01115다. 이 수치는 기존 $0.03 지출의 영수증을 대체하지 않는다. [도구·캐시 요금](https://developers.openai.com/api/docs/pricing)


### 활성 소스 및 다음 연결점

| 경로 | 현재 소유자와 적용 조건 |
| --- | --- |
| 공개 `/chat`, 검색, Self-Ask | [ChatApiController](../main/java/com/example/lms/api/ChatApiController.java)에서 비동기·동기 실행에 OAuth 보호를 붙인다. [ChatRunExecutionContext](../main/java/com/example/lms/service/chat/ChatRunExecutionContext.java), [PolicyBasedModelRouter](../main/java/com/example/lms/service/routing/PolicyBasedModelRouter.java), [DynamicChatModelFactory](../main/java/com/example/lms/llm/DynamicChatModelFactory.java), [LlmRouterAspect](../main/java/ai/abandonware/nova/orch/aop/LlmRouterAspect.java)가 이를 전달한다. 공개 대화에서 파생한 검색어도 이 경계에 남긴다. 공개 문서로 직접 만든 별도 합성 쿼리가 평가 후보이다. |
| Responses 계측 | [OpenAiResponsesChatModel](../main/java/ai/abandonware/nova/orch/llm/OpenAiResponsesChatModel.java)의 API 키·OAuth 전송 분기와 `input`, `reasoning.effort`, `max_output_tokens`를 재사용할 수 있다. 기존 LangChain4j 1.0.1 텍스트 변환의 구조화 `text.format`, 함수 호출 인수, 추론 토큰 세부 수치와 `store=false`의 전용 경로 계약은 통합 시험으로 증명해야 한다. 출력 길이 한도에는 추론도 포함한다. [Responses Create](https://developers.openai.com/api/reference/resources/responses/methods/create) |
| 사용량과 동시성 | [TimedChatModelCaller](../main/java/com/example/lms/llm/TimedChatModelCaller.java)는 실행·타임아웃·취소를 다룬다. [ChatUsageLedger](../main/java/com/example/lms/debug/ai/ChatUsageLedger.java)는 프로세스 내 사후 관측이다. 공유 배정량은 조직·UTC 날짜·모델군, 지급 크레딧은 조직·프로젝트·만료·비용 범위로 확인한다. 동시에 호출하는 경로를 운영할 경우 기존 영속 계층을 사용해 외부 사용량을 고려한 조직 단위 상한을 두고 송신 전에 원자 예약한다. 송신 여부가 불명확한 타임아웃·취소는 미정산으로 보존한다. |
| 근거·관계·비동기 결과 | [ChatWorkflow](../main/java/com/example/lms/service/ChatWorkflow.java)의 `composeForPrompt`와 [관계 근거 선택](../main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationEvidenceStep.java)의 계약을 합성 또는 공개 승인 자료에 대조한다. [프로젝트 내부 그래프의 출처 권한](../main/java/com/example/lms/service/rag/graph/GeneralGraphSourceAuthority.java)을 확인하고 외부 공유 권한은 별도로 확인한다. 출처 ID·리비전·관계 방향·반례를 검증한다. 비동기 결과는 실행 ID·권한·컨텍스트 버전·취소와 단일 채택을 기존 인수 경계에서 검사한 뒤 반영한다. Rule Breaker와 외부 전송 제한 입력은 기존 승인된 경로를 사용한다. |
| 실행자 | SOL 6.2는 OAuth를 통한 통합·판정과 독립 검증, Devin은 관리 큐를 통한 소스 작업을 맡는다. 반복 분류·근거 정리·지시서 초안·공개 코드 검토를 위 표에 매핑하되 최종 판단에는 기존 실행자의 책임을 유지한다. |

외부로 나갈 수 있는 데이터는 명시적으로 공유가 승인된 공개 문서·코드와 합성 데이터로 한정한다. `store=false`는 Responses 객체 저장 제어이며 입력·출력 공유 설정은 Data Controls에서 관리한다. 공개 채팅·첨부·메모리·비공개 소스·자격증명은 후보 생성에서 거절한다. 향후 전용 전송에는 지정 프로젝트 전용 자격증명과 공식 HTTPS 호스트 고정이 필요하다. 기존 `OPENAI_API_KEY` 경로를 이 용도로 사용하지 않는다. [API 데이터 관리](https://developers.openai.com/api/docs/guides/your-data) · [키와 프로젝트 관리](https://help.openai.com/en/articles/9186755-managing-projects-in-the-api-platform)

### 작업 시작과 유지 관리

이 절의 API 후보는 AbandonWareAi의 제품 기능과 그 기능을 검증하는 승인된 공개·합성 과제에 적용한다. 일반 개발 에이전트 작업은 기존 Devin·SOL 또는 승인된 대기 전환 경로에서 처리한다.

1. Devin·SOL은 모델 배정 또는 라우팅 작업 전 이 섹션과 [`configs/api-routing.yaml`](../configs/api-routing.yaml)의 `complimentary_openai`를 확인한다. 모델 ID·순서·한도·검증일은 이 YAML에서 관리한다. 제품 클래스패스 YAML과 일반 공급자 순서에는 이 작업 계획 블록을 추가하지 않는다.
2. 기존 작업 계획기의 `plan`에서 이미 확인한 공유 출처·역할·입력 추정량·출력 상한을 준다. `--data-class`는 담당자가 확인한 출처를 기록한다. 계획기는 원자료를 열거나 분류하지 않으며 호출 권한도 부여하지 않는다. 아래 명령의 `candidate`는 검토할 모델이다. `next`는 이 판정을 이어받는다. 역할 이름은 YAML `task_order`에서 확인한다.

   ```text
   python -B scripts/devin_task_orchestrate.py plan --brief "Synthetic evidence exercise" --model-task evidence-compression --data-class approved-synthetic --input-tokens 600 --max-output-tokens 200
   ```

3. 모델 추가·혜택 변경·종료·호출 오류를 발견하면 공식 모델 카드와 혜택·종료 문서를 대조한 뒤 같은 변경에서 YAML과 이 표를 함께 갱신한다. `401/403/429`를 재전송하지 않는다. 새 모델·설정은 검토일과 실제 권한, 사용량·청구 증거를 분리해서 기록한다.
4. 이 실호출 검증은 승인된 데이터와 인증 경로, 연결 조직의 유효한 지급 크레딧과 충분한 잔액을 확인한 뒤 수행한다. 공유 몫을 조회할 수 있더라도 이를 지급 크레딧의 대체 근거로 삼지 않는다. 앱 전용 경로는 요청 시간·입출력·비용 상한과 도구 호출 수를 적용한다. 모델·시도 수·시간·입출력/캐시/추론 토큰·채택 여부·실패 사유를 시각 및 프로젝트 범위에 묶어 Usage와 Costs 및 Credit grants를 대조한다. `complimentary` 사용량, 크레딧 차감, 별도 결제를 구분한다. 비교는 같은 입력과 수락조건을 사용한다.

### Accepted run, transport, and resource policy (2026-10-03)

The core accepted-execution budget split and Responses transport policy are
applied and covered by focused tests. Live verification, SDK-specific timeout
semantics, durable owner-loss handling, and the unapplied browser proposal are
tracked in `data/agent-handoff/codex-timeout-split-ae8f6e83/report.md`.
The migration contract below does not substitute for acceptance evidence.

| Lifetime | Contract | Protections retained |
|---|---|---|
| Accepted logical chat/task run | Completion, classified provider failure, or explicit cancellation determines the outcome. Elapsed wall time, delayed ACK, browser refresh, and transport detach do not terminate the run or authorize another attempt. | Exact run identity, cancellation/commit fencing, one final outcome, bounded retry count. |
| Ingress and transport | Apply finite limits to request-body reception, DNS/connect/TLS, pool acquisition, response headers, and time since the last read/progress event. SSE heartbeat/delta renews read-stall observation. A connection timeout detaches the transport and permits the same run to reattach. | Body size, phase deadlines, transport failure classification, connection cleanup. HTTP 408 applies only to incomplete request reception. |
| Resources and retention | Bound workers, queue depth, concurrency, tokens, cost, tool calls, and retry attempts. Retain completed results for a finite TTL. A running worker is not a terminal record to expire. | Existing bounded executors and overload rejection, terminal-only TTL, bounded shutdown drain, positive owner-loss fencing. |

Fallback requires a classified provider/transport failure and physical worker
exit or established fencing. `Future.cancel` acceptance or wrapper `isDone`
does not prove that the provider worker has exited. Explicit cancellation
causes remain distinct: `user_stop`, `api_cancel`, `session_delete`, and
`shutdown`. `transport_detach` is a connection event, not logical cancellation.

The imported `application-llm.yaml` remains the sole YAML source for
`public.request-budget.max-time-budget-ms`; `PUBLIC_REQUEST_MAX_TIME_BUDGET_MS`
still takes precedence. Preserve the existing key and value while moving its
application to ingress admission/body reception. The rendered legacy header
must not become an accepted-run deadline. No unlimited-wait sentinel value is
introduced by this contract.

Compatibility mapping (source migration; live verification tracked in the task report):

| Existing key | Intended purpose after migration | Status |
|---|---|---|
| `public.request-budget.max-time-budget-ms` | Bounded ingress/body reception; preserve existing env override. | Body reception remains finite; accepted chat/task execution hides the ingress budget. |
| `llm.timeout-seconds`, tier timeout keys, requested-model timeout key | Preserve names while separating route selection from provider transport phase policy. | Accepted execution bypasses total-wait caps; positive values remain transport policies. SDK timeout semantics outside Responses are not yet observed. |
| `spring.mvc.async.request-timeout` | Lifetime of the MVC connection; detach without cancelling accepted work. | Viewer detach preserves the run; ACK/disconnect regressions cover replay. |
| `chat.resume.inflight-idle-timeout-seconds` | Age diagnostic and owner-loss investigation; no age-only terminalization. | Nonterminal age is diagnostic; positive replacement-owner evidence fences old ownership. Store unavailability alone does not cancel. |
| `chat.resume.ttl-seconds` | Retention of terminal runs only. | Retained. |
| `RAG_BACKEND_TIMEOUT_MS` | BFF transport protection with `transport_timeout`; user Stop uses `user_abort`. | Header wait uses transport_timeout; caller abort uses user_abort. Accepted paths keep finite header protection; ordinary paths retain 15 seconds. |

Accepted chat and synchronous, persisted, and development task workers bind
an explicit execution scope. Context propagation retains this scope separately
from the finite ingress TimeBudget. Bounded search/tool waits remain fail-soft.

The current chat.js viewer timer still calls the same cancel API as user Stop.
The server cannot infer intent from identical requests. The task stores a
detach/reconnect proposal without applying it; full end-to-end
Stop-only cancellation remains pending separately authorized UI work.

Configured model IDs keep their existing provider/GPU endpoints. Preferred
selection and strict selection retain their existing eligibility rules.
Disabled/missing-key providers remain disabled; authenticating or changing
credentials is outside this migration.

Primary references checked 2026-10-03: [Java 17 Future](https://docs.oracle.com/en/java/javase/17/docs/api/java.base/java/util/concurrent/Future.html),
[Reactor Netty 1.1 HttpClient responseTimeout](https://projectreactor.io/docs/netty/1.1.11/api/reactor/netty/http/client/HttpClient.html),
and [Spring MVC asynchronous processing](https://docs.spring.io/spring-framework/reference/6.2/web/webmvc/mvc-ann-async.html).
The Spring 6.2 page supports the transport distinction only; the project remains
Spring Boot 3.3.4 / Spring Framework 6.1 and requires its own focused tests.

---

## 당시 자격 증명 인벤토리 (이름만)

Historical snapshot from Desktop User/Process env and/or `.secrets/providers.json` / `.env`+`shared.env` (hard-linked).

| Env var | Process/User env | Notes |
|---|---|---|
| `BRAVE_API_KEY_FREE` | operator-assigned free lane | Brave free plan; on quota exhaustion (402/429) auto-promote to `BRAVE_API_KEY` — pre-approved 2026-09-30, no per-call ask |
| `BRAVE_API_KEY` | set | Brave base lane (`gpt-search.hybrid.primary: BRAVE`) |
| `BRAVE_SUBSCRIPTION_TOKEN` | retired | Do not read. Leftover env is unused. Auth header remains `X-Subscription-Token` |
| `TAVILY_API_KEY` | set | Web search |
| `SERPAPI_API_KEY` | set | Web search |
| `NAVER_CLIENT_ID` / `NAVER_CLIENT_SECRET` / `NAVER_KEYS` | in providers store | Search; process env may be empty until `use_project_keys.ps1` |
| `DEEPGRAM_API_KEY` (+ `_SECONDARY`) | set | STT |
| `SONIOX_API_KEY` | set | STT realtime (`SONIOX_STT_MODEL=stt-rt-v5`, region `us`) |
| `SONIOX_STT_ENABLED` | true (store) | Explicit opt-in |
| `OPENAI_API_KEY` | set | Paid LLM / embedding fallback |
| `GROQ_API_KEY` | set | Cheap/fast cloud LLM |
| `GEMINI_API_KEY` | set | Cloud LLM |
| `ANTHROPIC_API_KEY` | unset in process; present in store | Use only if loaded into env |
| `OPENCODE_API_KEY` / `OPENCODE_GO_API_KEY` | in store | OpenCode Zen |
| `AI_GATEWAY_API_KEY` | in store | Gateway |
| `ZAI_API_KEY` | in store | Z.ai / GLM family |
| `PINECONE_API_KEY` | set | Vector |
| `UPSTASH_REDIS_REST_URL` / `UPSTASH_REDIS_REST_TOKEN` | set | Cache / rate limit |
| `UPSTASH_VECTOR_API_KEY` | in store | Vector (also `UPSTASH_VECTOR_URL` / `UPSTASH_VECTOR_TOKEN` props) |
| `OLLAMA_HOST` / `OLLAMA_BASE_URL` | unset | App uses `LLM_BASE_URL` / defaults `127.0.0.1:11434|11435` |
| `OPENROUTER_API_KEY` | unset | Manifest mentions; not live |

Loader: `. ./scripts/use_project_keys.ps1` (prints **names**, not values). Canonical file: `.env` ≡ `shared.env` (see `ENV_CONFIG_README.md`).

- ChatGPT OAuth lane: token file `.secrets/chatgpt_oauth_credentials.json` (env `CHATGPT_OAUTH_CREDENTIALS`); `python -B scripts/chatgpt_oauth_flow.py test-smoke` is the recognized live E2E check (exit 0 = valid token, real call).
- Agent session spend order (SSOT `configs/agent-api-spend-guard.yaml` + `$demo1-agent-api-spend-guard`, 2026-10-03): `codex_credits → external_paid_api → free_tier → local_ollama`, capability-first. Paid calls are ON by default for agent sessions — `AWX_AGENT_ALLOW_PAID_MODELS` is a kill switch (`='0'`/`false`/`no`/`off` blocks); `62,500` ChatGPT-plan credits authorized 2026-09-30 — allocation input, not observed balance; Vercel AI Gateway USD is a separate budget): `$env:AWX_CREDIT_BUDGET='62500'; $env:AWX_AGENT_SESSION='<taskId>'` — warn-log at 50,000 cumulative, hard bound stays the authorized budget. `AWX_AGENT_SESSION` is required by the Jev gateway spend ledger (`scripts/apikit/jev_ledger.py`); without it a live gateway send is refused `budget_refused:session-missing`.

---

## Ollama (installed 2026-09-18 KST — live SoT)

`ollama ls` on DESKTOP-M5NOV6K:

| NAME | SIZE | Role |
|---|---|---|
| `smtek/Qwen3.8-27B:Q3_K_XL` | 14 GB | **Preferred judge/coder** (VRAM-tight) |
| `qwen3.6:27b` | 17 GB | Judge/chat alt |
| `gemma4:31b` | 19 GB | High-quality chat / judge alt |
| `gemma4:26b` | 17 GB | **Default chat** |
| `gemma4:12b` | 7.6 GB | Fast/chat mid |
| `qwen3.5:9b` | 6.6 GB | **Default fast/light/hints** |
| `qwen3-vl:8b` | 6.1 GB | **Vision** |
| `qwen3-embedding:4b` | 2.5 GB | **Preferred embed** (lighter) |
| `qwen3-embedding:latest` | 4.7 GB | Embed |
| `nomic-embed-text:latest` | 274 MB | Embed alt |
| `bge-m3:latest` | 1.2 GB | Embed alt |
| `qwen2.5:32b` | 19 GB | All-rounder chat/coder/judge alt (Q4_K_M, 3090 lane, installed 2026-10-05) |
| `qwen2.5:14b` | 9.0 GB | All-rounder fast/chat alt (Q4_K_M, 3060 lane, installed 2026-10-05) |

**Role defaults (Spring / routing):** fast=`qwen3.5:9b` · chat=`gemma4:26b` · judge/coder=`smtek/Qwen3.8-27B:Q3_K_XL` · vision=`qwen3-vl:8b` · embed=`qwen3-embedding:4b`.

**Alias map (dead tag → installed; alias-only, never Spring default):**

| Dead / stale config string | Prefer installed |
|---|---|
| `qwen3:8b` | `qwen3.5:9b` |
| `qwen3:30b` / `qwen3-coder:30b` | `smtek/Qwen3.8-27B:Q3_K_XL` |
| `gemma3:27b` | `gemma4:26b` |
| `gemma3:4b` | `gemma4:12b` |
| `qwen2.5:7b-instruct` / `qwen2.5-7b-instruct` | `qwen3.5:9b` |
| `qwen3-embedding` (untagged) | `qwen3-embedding:4b` |

Ports (from existing docs / gradle homes): **11434** (common), **11435** / **11437** (dual-GPU / embed lanes). Probe live before assuming 11435.

OpenAI-compat base: `http://127.0.0.1:<port>/v1` · Native embed: `http://127.0.0.1:<port>/api/embed`.

---

## Providers by purpose

### 1) Web search / RAG retrieval

| Priority | Provider | Env | Base / auth | Cost | Fallback |
|---|---|---|---|---|---|
| 1 | Brave | `BRAVE_API_KEY_FREE` then `BRAVE_API_KEY` | `https://api.search.brave.com/res/v1/web/search` · `X-Subscription-Token` (header kept; env `BRAVE_SUBSCRIPTION_TOKEN` retired) | Free key; 402/429 auto-promote to base (pre-approved 2026-09-30) | Tavily → SerpAPI → Naver |
| 2 | Tavily | `TAVILY_API_KEY` | Tavily Search API · Bearer/key header per client | Dev/cheap | SerpAPI |
| 3 | SerpAPI | `SERPAPI_API_KEY` | `https://serpapi.com/search` | Paid | Naver |
| 4 | Naver | `NAVER_KEYS` or client id/secret | Naver Search Open API | Free-ish quota | disable fail-soft |

**Code seams:** `BraveSearchService`, `BraveSearchProvider`, `NaverSearchService`, `TavilyWebSearchRetriever`, `UnifiedRagOrchestrator`. Config: `gpt-search.hybrid.primary: BRAVE`.

### 2) Transcription (ASR)

| Priority | Provider | Env | Endpoint class | Notes | Fallback |
|---|---|---|---|---|---|
| 1 | Soniox | `SONIOX_API_KEY`, `SONIOX_STT_*` | Regional WS + Node sidecar | `stt-rt-v5`, region `us` | Java Soniox → Deepgram |
| 2 | Deepgram | `DEEPGRAM_API_KEY` (+ secondary) | Streaming WS listen | PCM16 mono; no auto key swap | fail soft |

**Code seams:** `SonioxSidecarManager`, `SonioxSttService`, `DeepgramSttService`, `ConversateCloudStt`. Docs: `docs/soniox-sidecar.md`, `docs/deepgram-stt.md`.

### 3) Embeddings / vector

> 임베딩 provider 순서는 2026-10-11 SSOT로 대체(아래 표의 Priority 열은 전환 전 레거시 목록): `api-primary → api-secondary → ollama-local` — `docs/agents-rules/DEMO1-EMBEDDING-API-FIRST.md`.

| Priority | Provider | Env / props | Endpoint | Fallback |
|---|---|---|---|---|
| 1 | Ollama embed | local | `11434`/`11435` `/api/embed` · model `qwen3-embedding:4b` (then `:latest`) | port failover 11435↔11434 |
| 2 | OpenAI embed | `OPENAI_API_KEY` | `text-embedding-3-small` | after local fast-fail |
| 3 | Pinecone / Upstash | `PINECONE_*`, `UPSTASH_VECTOR_*` | vector store | other store |

**Code seams:** `OllamaEmbeddingModel`, `DecoratingEmbeddingModel`, Matryoshka normalizer, `GET /api/diagnostics/embedding`. Doc: `docs/EMBEDDING_FAILOVER_ADVANCED.md`.

### 4) LLM chat / tools / vision / hints

| Priority | Lane | Model preference | Base | Auth |
|---|---|---|---|---|
| 1 free/local | chat high | `gemma4:26b` / `gemma4:31b` | `LLM_BASE_URL` or `http://127.0.0.1:11434/v1` | `LLM_API_KEY` placeholder `ollama` |
| 1 free/local | fast / hints | `qwen3.5:9b` | `LLM_FAST_BASE_URL` | same |
| 1 free/local | vision | `qwen3-vl:8b` | vision base | same |
| 1 free/local | judge / coder | `smtek/Qwen3.8-27B:Q3_K_XL` | high base | same |
| 2 cheap cloud | Groq | Llama-class via Groq | `https://api.groq.com/openai/v1` | `GROQ_API_KEY` |
| 2 cheap cloud | Gemini | Gemini models | Google AI | `GEMINI_API_KEY` |
| 2 cheap cloud | Z.ai / OpenCode | per store | provider docs | `ZAI_API_KEY` / `OPENCODE_API_KEY` |
| 3 quality cloud | OpenAI | `OPENAI_API_MODEL` / gpt-* | `https://api.openai.com/v1` | `OPENAI_API_KEY` |
| 3 quality cloud | Anthropic | Claude | Anthropic API | `ANTHROPIC_API_KEY` (if env-loaded); native route unsupported — `unsupported_anthropic_native_route`, catalog/env-dependent only |
| code-only | Mistral | route `mistral-medium` shipped, `enabled:false` default (`application-llm.yaml:558-567`); member of default api-first route-order (`:485`); env-dependent | `https://api.mistral.ai/v1` | `MISTRAL_API_KEY` (`HybridLlmGatewayProbeService.java:555`) |
| code-only | Cerebras | no shipped llmrouter route — key resolve only (`LlmRouterAspect.java:2034-2035,2198-2199`); env-dependent | `api.cerebras.ai` | `CEREBRAS_API_KEY` (`HybridLlmGatewayProbeService.java:557`) |
| code-only | OpenRouter | catalog-only `cloud-models.manifest.yaml:158-165` `openrouter-discovery` enabled=false (`LlmRouterAspect.java:2037-2038,2201-2202`); env-dependent | `openrouter.ai/api/v1` | `OPENROUTER_API_KEY` (`HybridLlmGatewayProbeService.java:558`) |
| code-only | Vercel AI Gateway | provider branch `LlmRouterAspect.java:1443`; manifest `cloud-models.manifest.yaml:195+` entries enabled=false; env-dependent | `ai-gateway.vercel.sh/v1` | `AI_GATEWAY_API_KEY` (`HybridLlmGatewayProbeService.java:560`) |

**Code seams:** `LlmRouterAspect`, `LlmRouterBandit`, `FallbackAwareChatModel` (same-request failover executor), `ChatFallbackPolicy` + `ApiRoutingPolicySnapshot` (provider-order gate from `configs/api-routing.yaml` `chat_fallback`), `OpenAiChatModel`, `OllamaNativeChatModel`, `ChatGptOAuthRegistration`, `KeyResolver`, `ProviderGuardConfig`, `main/resources/application-llm.yaml`, `configs/models.manifest.yaml`.
> 2026-11-28 소스 확인: 과거 `gpt-4`, `gpt-3.5-turbo` 기본값은 `LangChainConfig`와 `ChatOrchestrator`에서 각각 `gpt-5.6-sol`, `gpt-5.6-terra`로 교체되어 있다. [공식 중단 일정](https://developers.openai.com/api/docs/deprecations)
> 2026-10-13 확인: `gemini-2.5-flash`/`gemini-2.5-pro`(application.yml:449-455 기본값)는 종료일 미발표(공식 표 "No shutdown date")이나 2026-09-18부터 과거 사용 프로젝트만 접근 - 신규는 3.5 Flash-Lite / 3.8 Flash 권장 https://ai.google.dev/gemini-api/docs/changelog , https://ai.google.dev/gemini-api/docs/deprecations .

**Main-chat API-first mode (user decisions 2026-10-02/10-11; code-verified 2026-10-18):**
when `llmrouter.api-first.enabled` (`LLMROUTER_API_FIRST`, default `true` in
`application-llm.yaml:551`) is on — the main `/chat` posture — primary selection walks
`llmrouter.api-first.route-order` (default `openai-economy,openai-balanced,openai-premium,mistral-medium,gemini-pro,api3`;
`LlmRouterAspect.routeTier` ranks local providers `10000`, i.e. local is tried last and only
when `localSlotSaturated`/`contextPreparationReady` gates pass). Same-request failover runs in
`FallbackAwareChatModel` gated by the forward-only provider watermark `chat_fallback.order` =
`openai → gemini → groq → ollama_3090` (unlisted providers may enter the chain without moving
the watermark, so the terminal `ollama_3090` hop stays reachable; `FallbackAwareChatModel.java:325-399`).
The owner lane `chatgpt_oauth` (`ChatGptOAuthRegistration.PROVIDER`) is a first-priority
main-chat lane and a narrow owner fallback (`LlmRouterAspect.ownerOAuthFallback`); it is not a
`chat_fallback.order` member. The free/local-first table above describes the non-api-first tier
policy (`policy.order`) and the non-chat lanes only — under api-first it does not describe
main-chat selection order. Failover class table: see `configs/api-routing.yaml`
`chat_fallback.failure_policy`; note `PROVIDER_ERROR` is terminal under api-first (never fails
over), and legacy mode fails over only on GPU_DEVICE_LOST / VRAM_OOM / MODEL_MISSING /
local_backend_busy-429.
The `code-only` rows above are env-dependent — no shipped llmrouter route or not in
`chat_fallback.order` (unlisted = watermark rank MAX_VALUE, free to enter without moving it).
`chatgpt_oauth` is likewise code-only/unlisted but stays prose-only as the owner lane above
(audit: `data/agent-handoff/devin-gwfo-unlisted-audit-20261018/`).

**Display cue exception:** the priority order above governs the general chat/RAG lanes. Meta Display cue/hint generation is a separate policy surface — `ConversateCueRoutingPolicy` selects only the configured cloud routes in `application-meta-display.yml` (`conversate.cue.routes.*`: gpt-5.6-luna/terra/sol, gemini-3.8-flash, gemini-3.5-flash-lite, guarded Groq fallbacks) and excludes `local()` candidates; the local model participates only via the explicit `conversate.cue.local-support-enabled` fallback. Both orders are intentional — do not merge them or "align" one to the other.

`ProviderGuard` requires `llm.provider=local` when `require-local` is on. External keys must not be fed into local Ollama as if they were OpenAI.

### 5) Model install / route registration (2026-09-27, design+thin skeleton)

| Purpose | Tier | Route / seam | Registration path |
|---|---|---|---|
| Local model install | free/local | Managed Ollama `/api/pull` via `LocalLlmProcessManager` | `POST /api/chat/models/install {target:"local", model}` |
| Cloud route registration | low_cost first; paid only when named | `llmrouter.models.<key>` + manifest `enabled` + `remote-model-selection-routes` | `POST /api/chat/models/install {target:"cloud", route}` |

- Allowlist strategy: **approved routeKey add only** — never a blind global
  `app.ai.allow-remote-model-selection=true` (that would also open
  `openai-economy` and any other enabled route; observed 2026-09-27).
- Registration precondition = existing probe verdict: manifest↔route match,
  `enabled`, credential env present (names only), Groq guard clean. Registered
  route becomes selectable only via catalog refresh (cache expire).
- Runtime allowlist is in-memory; persistence across restart is the operator
  step (`CHAT_REMOTE_MODEL_SELECTION_ROUTES` / properties) — documented, not
  automated.
- Meta Display cue lane stays separate: `conversate.cue.routes.*` /
  `ConversateCueRoutingPolicy` is untouched; web install changes only the main
  chat picker surface.
- Details: `agent-prompts/devin-api-routing-web-install-skeleton-20260927/`
  (`INVENTORY-WP0.md`, `DESIGN-WP1.md`).

### 6) Vercel AI Gateway — Jev evaluation (ZDR rule SSOT)

- **ZDR default OFF.** Do not attach `zeroDataRetention` / `zero_data_retention` / `zero-data-retention` to Vercel AI Gateway requests by default. The team is on the **Hobby** plan and a ZDR request is rejected with HTTP 403 plan-entitlement error (`plan_gate`). Enable only on **Pro+ plans** via explicit config (`jev.gateway.zero-data-retention`, default `false`); never enable the dashboard team-ZDR toggle.
- Reason vocabulary (smoke + product code): `401`→`auth_invalid`; `403` + plan/Pro/ZDR wording→`plan_gate`; other `403`→`permission_denied`; `402`→`billing-blocked`; `429`→`rate_limited`; `5xx`→`upstream_error`. Do not collapse 401/403 into `auth-blocked`.
- Smoke: `scripts/jev_gateway_smoke.mjs` (delegated once by `scripts/jev_api_smoke.py --live`) reports `zdr:"off"`; one bounded call per run. Credential `AI_GATEWAY_API_KEY` resolves `.secrets/providers.json` first (same precedence as `use_project_keys.ps1` non-`-Runtime`); report key len/sha8/src only, never the value.
- Recurrence guard: `python -B scripts/zdr_guard.py` fails when a ZDR flag is hardcoded `true` without a config gate (stdlib, no Java/Gradle). Exemption: a file-level `zdr-guard: allow-file` marker (e.g. loopback mock fixtures).
- App budget knobs are report-only, not changed by agents: `demo.jev.mode=off`, `demo.jev.free-only=true`, `demo.jev.allow-paid=false` in `main/resources/application-meta-display.yml`; `JevDecisionAdvisor` may return `budget_skip` even when the live gateway answers 200.
- Product Java seam (`JevGatewayClient.java`, `JevGatewayClientTest.java`) is Codex-owned — handoff: `toss/TOSS-01.md`.
- Optional daily admission in `JevDecisionAdvisor`: `demo.jev.budget.enabled=false`, `demo.jev.budget.daily-max-calls=0` (Java defaults). When enabled, 0 blocks all calls with `budget_skip`; the process-memory counter counts dispatch attempts per UTC day, including failures/timeouts, refunds rejected submissions only, and resets on process restart. This only narrows existing admission; it is not a USD or multi-JVM ledger.

---

## Failure / debug contract

At every routing decision and HTTP/WS outcome, log structured fields **without secrets**:

- `purpose` = search|asr|embed|llm|vision|hint
- `provider`, `model` (or `n/a`)
- `endpointClass` = host+path template (no query tokens)
- `attempt`, `httpStatus` or `wsCloseCode`
- `errorClass` = missing_key|unauthorized|forbidden|not_found|rate_limited|quota|timeout|empty_result|network|disabled
- `fallbackTo` (next provider id or `none`)
- `keyPresent` boolean, `keySource` env/prop **name** only, `keyLen` optional

#### External API failure classification (SSOT — 2026-09-29)

Canonical vocabulary = `scripts/apikit/common.py` `ALL_CLASSES`. Every agent
report on an external provider API call **starts with** the evidence row
`provider | http | classification | key sha8 | cost | evidence`. A mock or
fixture pass is `NOT_RUN(실제 확인 안 함)` for real-provider verification.
The single check entry point is `python -m scripts.apikit check` (free only;
`call --paid` is explicitly paid). Never collapse several statuses into
`auth-blocked` — that label is the **local-server** verdict meaning
"server alive, login required" (`scripts/debug_rag_stack.ps1`) only.

| Signal | Canonical class | Smoke/product alias | Rule |
| --- | --- | --- | --- |
| key env absent everywhere | `KEY_MISSING` | `missing-env` | value never printed; report srcs/len/sha8 |
| sources disagree (Process/User/Machine/.secrets) | `KEY_MISMATCH` | — | fix sources before any verdict |
| HTTP 401 | `KEY_INVALID_OR_EXPIRED` | `auth-invalid`, `auth-blocked` | invalid/revoked/expired key; check `configs/api-key-expiry.json` |
| HTTP 403 + plan/paid-feature wording (`upgrade your plan`, `current plan`, `only available for Pro…`) | `PLAN_GATE` | `plan_gate` | plan restriction — Hobby must not request Pro-only flags (e.g. `zeroDataRetention`) |
| HTTP 403 other | `FORBIDDEN_REGION_OR_IP` | `permission_denied`, `auth-blocked` | permission/region/IP denial — needs body/code evidence, never assumed |
| HTTP 402 | `QUOTA_OR_BALANCE` | `billing-blocked` | balance/billing, not auth |
| HTTP 404 when provider confirms the model absent/retired | `MODEL_NOT_FOUND` | `not_found` | only with list/lookup evidence; otherwise `UNKNOWN` |
| HTTP 429 | `RATE_LIMIT` | `rate_limited` | unless body explicitly says quota → `QUOTA_OR_BALANCE` |
| HTTP 400 | `BAD_REQUEST_SHAPE` | — | request schema, not auth |
| timeout/DNS/TLS/conn refused | `NETWORK` | `timeout`, `network` | no HTTP evidence at all |
| HTTP 5xx | `SERVER_5XX` | `upstream_error` | provider-side |
| unparseable / unmapped | `UNKNOWN` | — | keep `response_snippet` (masked) |

- Key expiry ledger `configs/api-key-expiry.json` stores **metadata only**
  (`env`, `sha8`, `last4`, `expiresAt`): D-7 → `key_expiry=warn-dN`, past →
  `expired`, sha8 mismatch → `other_key`, missing metadata → `not_recorded`
  (never guessed). Key **values** stay in `.secrets/providers.json` / env only.
- Hobby-plan rule: requests, examples, prompts and test fixtures must not
  include Pro-only provider options (observed 2026-09-29: `zeroDataRetention`
  → 403 `plan_gate`, fixture `scripts/apikit/fixtures/vercel_403_zdr_plan.json`).
- Same-key mixed results (401 then 403 minutes apart) are a stale-scope or
  key-mismatch signal — record `key_srcs`/`key_sha8` per row before concluding.

Use existing helpers: `SafeRedactor`, `TraceStore`, `[ProviderGuard]` log prefix, `ApiRoutingDebug` (this change).

Never log: raw keys, Authorization headers, PCM audio, full prompts, or provider error bodies that echo credentials.

---

## How agents should use this

1. 현재 작업에 해당하는 [API 색인](kb/api/API_INDEX.md)과 제품 호출 범위를 확인한다.
2. 로컬 모델 대체를 검증하는 경우에만 Ollama 모델 목록과 해당 포트의 `/api/tags`를 확인한다.
3. 자격 증명은 기존 resolver의 이름 및 가린 상태로 확인한다.
4. 실행 정책, 승인된 예산과 입력·출력 호환을 충족하는 기존 경로를 선택한다.
5. Patch existing seams (`KeyResolver`, search services, Conversate ASR, embedding model) — do not add parallel stacks.
6. Keep LangChain4j at `1.0.1` purity (see `$demo1-rag-platform`).

---

## Inventory refresh command

```powershell
ollama ls
# names/lengths only — never print values
@(
  'BRAVE_API_KEY','TAVILY_API_KEY','SERPAPI_API_KEY','OPENAI_API_KEY','GROQ_API_KEY','GEMINI_API_KEY',
  'DEEPGRAM_API_KEY','SONIOX_API_KEY','PINECONE_API_KEY','UPSTASH_REDIS_REST_TOKEN','LLM_BASE_URL','OLLAMA_HOST'
) | ForEach-Object {
  $v = [Environment]::GetEnvironmentVariable($_,'Process')
  if (-not $v) { $v = [Environment]::GetEnvironmentVariable($_,'User') }
  if ([string]::IsNullOrEmpty($v)) { "$_ unset" } else { "$_ set len=$($v.Length)" }
}
```

## 2026-12-03 통합 후보의 근거 인수

같은 정규화 URL에서 다른 구절을 확인한 OpenAI 검색 후보는 기존 동일 출처 판정기가 기존의 각 구절과 상호 보완 관계로 분류할 때 보강 후보가 된다. URL 별칭·중복·상충을 동일한 출처 규칙으로 판정하며, 독립 출처 수와 최종 주장 검증은 기존 계약을 적용한다. 한글 구절, 선행 이모지, Markdown 링크와 URL 별칭은 공급자 응답 모사로 재현했다. Responses 문서는 인용 범위를 문자 위치로 설명하고 인덱스 단위는 명시하지 않는다. 운영 후보의 실제 범위와 화면·저장 귀속은 전용 실호출 영수증이 필요하다.

GraphRAG 준비 패킷에서 선택한 첨부 구절은 원본 리비전과 위치를 유지한다. 프롬프트 렌더러가 제거하는 끝 공백만 표시 본문 대조에서 제외하여 준비 패킷과 표준 `LOCAL DOCUMENTS` 절을 함께 전달한다. 격리 대조는 체크인된 C3 원문으로 선택 근거와 반대 근거의 관계 및 프롬프트 인수를 검증한다. API 및 OAuth 실응답의 최종 인용·소유자 복원은 별도 수락 대상으로 유지한다. [관계 대조](../src/test/java/com/example/lms/service/ChatPreparedRelationReplayTest.java) · [표준 프롬프트](../main/java/com/example/lms/prompt/StandardPromptBuilder.java)

2026-12-03 KST 지급 크레딧이 확인된 Default project의 격리 실호출에서 Luna Web Search 도구 1회와 입력 8,564·출력 114토큰을 관측했다. URL 정규화에서 후보가 거절되어 최종 인용은 0건이었다. 어노테이션 링크와 본문 링크를 비교할 때 원문 검증의 동일 HTTPS 문서 규칙을 재사용한다. 마지막 슬래시와 기본 포트 별칭은 집중 검사로 검증했다. 이 변경의 공급자 실응답 인수와 요청별 비용 정산은 미확인이다. Default project는 해당 시각 조직의 조건부 공유 대상에 포함되지 않았다. [통합 검증과 원장 대조](../data/agent-handoff/codex-autonomy/rag-final-live-20261203/REPORT.md)

### 2026-12-03 후속 검증

일반 RAG는 인용 가능한 원문을 모아 프롬프트에 전달한다. GraphRAG는 그 원문을 지지·반대 관계에 연결해 어떤 구절을 함께 검토할지 결정한다. 준비 결과를 채택할 때 실행 ID·소유자·원본 리비전·위치를 검증하고, 모델 전송 직전에도 원본 권한을 확인한다. 승인된 API 준비 경로는 현 제품에서 미실행 상태다. 현재 구성에서는 최종 모델이 OAuth면 로컬 준비 작업의 제출 조건을 충족하지 않으며, 준비 팩토리도 로컬 모델만 허용한다. 합성 API 비교의 다음 입력은 서버가 승인한 정확한 질문·구절 해시·리비전과 지정 프로젝트의 전용 자격 증명이다. [준비 제출](../main/java/com/example/lms/service/ChatWorkflow.java#L3693) · [준비 팩토리](../main/java/com/example/lms/llm/DynamicChatModelFactory.java#L101) · [전송 직전 원본 권한 검사](../main/java/com/example/lms/ensemble/DiverseSamplingOrchestrator.java#L185)

OpenAI 검색 보강은 기존 검색의 근거가 부족하거나 최신성·상충 확인이 필요한 승인 공개 질문에서만 실행된다. 검색 시도, 공급자 응답, 원문 검증, 최종 채택을 따로 기록한다. 응답을 받은 경우 공급자 요청 ID와 응답 ID는 각각 해시로 기록하고, 어노테이션 URL 거절과 본문 링크의 문서 불일치는 별개 사유로 기록한다. 후속 구절 패치는 한 페이지에서 복수의 원문 일치 구절을 전달하면서 출처별 첫 구절을 유지하고 기존 반환 상한을 적용한다. 독립 출처 수와 최종 기여는 기존 검증기에서 판정한다. [검색 조건과 시간 상한](../main/java/com/example/lms/search/provider/HybridWebSearchProvider.java#L498) · [OpenAI 원문 대조와 영수증](../main/java/com/example/lms/search/provider/OpenAiWebSearchService.java)

별칭 수정 이후 첫 실제 브라우저 실행은 OpenAI 클라이언트 대기 한도 약 7초에서 종료됐다. 해당 실행의 소유자 세션은 OAuth가 생성한 보류 응답과 인용 0건을 복원했다. 공급자 토큰·도구 횟수와 요청별 청구는 미확인이다. 조직 잔액의 스냅샷은 공유 설정·공급자 사용량·실제 청구 영수증과 별도 근거로 관리한다. [실제 브라우저 및 원장 대조](../data/agent-handoff/codex-autonomy/rag-close14-20261203/REPORT.md) · [공식 Costs API](https://developers.openai.com/api/reference/resources/admin/subresources/organization/subresources/usage/methods/costs)
