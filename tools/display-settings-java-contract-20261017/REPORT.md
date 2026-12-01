실제 Java 저장·조회·DTO 계약을 대조했으나 **새 설정 유실 결함은 확인하지 못했습니다.** 기존 테스트에 대응 assertion이 있어 재실행하지 않았으며, 제품 코드·기존 테스트 변경과 운영 DB 접근은 0입니다.

Project Root: `C:\AbandonWare\demo-1\demo-1\src`  
Task: `display-settings-java-contract-20261017-1210`  
범위: 2026-10-17 12:10 KST 시작, 12:40 KST 이내의 독립 회차. 가설은 아래 H1/H2 두 개만 조사했습니다. 이전 147 assertions와 카메라 취소 검증은 반복하지 않았습니다.

| 가설 | 현재 소스와 기존 assertion | 판단 |
|---|---|---|
| H1: 부분 저장의 누락/null이 prompt·대본을 지운다 | `DisplayConversateController.java:91`은 raw JsonNode를 보존하고 `:145`는 `configurePatch`로 보냅니다. `NovaFocusHistoryService.java:223`은 CAS 후 기존 DTO를 JSON tree로 만들고, `:248`에서 재귀 병합, `:267`의 허용 필드 null 보존, `:239`의 DTO 검증을 거쳐 `:341`에서 JSON과 다음 버전을 저장합니다. `NovaFocusHistoryTest.java:527`은 enabled:false·누락 필드·prompt/preset:null·중첩 정책 보존을, `:547`은 prompt `""`/대본 `[]` 비우기를 직접 assert합니다. `:554`는 잘못된/null-core/stale CAS가 저장 상태를 바꾸지 않음을 assert합니다. | 새 결함 근거 없음 |
| H2: DTO/직렬화 또는 READ가 명시적 false를 기본 ON으로 바꾼다 | `DisplayConversateHttpTest.java:827`은 enabled:false, wakeWord 누락, settings:null의 raw 요청 형태를 직접 assert합니다. `NovaFocusHistoryTest.java:365`부터 missing/null/false/true Luna를 구분하고, `:376` 값·버전, `:377` Luna 외 JSON tree 동일성, `:388` 새 History 인스턴스의 재조회를 assert합니다. `NovaFocusService.java:169`의 History 값을 `:179`에서 그대로 LocalStore.settings에 넣습니다. | 새 결함 근거 없음 |

위 파일의 기본 경로는 제품 `main/java/com/example/lms/assist/`, 테스트 `src/test/java/com/example/lms/assist/`입니다. 실제 sourceSets는 `build.gradle.kts:830`에서 main/java·main/resources, `:840`에서 src/test/java를 사용합니다. 다른 소스 트리를 실제 실행 대상으로 대입하지 않았습니다.

필드별 확인 범위는 다음과 같습니다.

- **프롬프트/프리셋:** raw PATCH에서 누락·null은 기존값 보존, 명시적 `""`은 저장 문구 비우기입니다. `NovaFocusHistoryTest.java:118`은 실제 store SAVE→READ와 구형 payload의 두 필드 생략 후 보존을 검사합니다. `NovaFocusSettings.java:219`의 effective instruction은 INTERVIEW 기본 문구를 적용할 수 있으므로 저장된 빈 문자열과 effective 문구를 혼동하면 안 됩니다.
- **텔레프롬프터 대본:** 누락·null은 보존, `[]`은 삭제입니다. `NovaFocusHistoryTest.java:540`의 보존과 `:547`의 삭제가 직접 assertion입니다. `:570`은 새 서비스·새 assist·epoch에서 선택 index 복원과 중복 저장 없음까지 검사합니다.
- **명시적 false:** enabled:false는 raw PATCH로 유지되고 enabled:null은 strict primitive 검증에서 거부됩니다. Luna false는 null/누락의 호환 기본값 해석 대상이 아닙니다. 정상 저장한 기억 OFF도 `NovaFocusHistoryTest.java:485`에서 marker·READ·새 서비스 재조회 후 보존됩니다.
- **스코프:** 실제 저장 키는 `NovaFocusHistoryService.java:60`의 owner+channel입니다. `:209`의 조회는 해당 scope만 읽고, `NovaFocusService.java:169`가 바인딩된 channel로 전달합니다. 새 assist만으로 저장값이 초기화되는 코드는 이 경계에서 확인되지 않았습니다.
- **JSON 원자성:** `NovaFocusHistoryService.java:223`의 transaction 안에서 CAS→병합→검증→저장 순서입니다. 실패 상태 무변경은 위 기존 테스트가 검사합니다. 이전 모의 서버의 일부 필드 먼저 변경 후 오류 동작을 실제 Java의 RED로 해석하지 않았습니다.

이전 오프라인 모의 서버가 실제 Java 전체를 대체하지 못하는 차이도 확인했습니다.

1. 실제 Java는 타입·범위·enum·명령 충돌·대본 크기를 검증합니다. `NovaFocusSettings.java:162`는 대본의 CRLF/앞뒤 공백을 정규화하고, `:221`은 prompt의 CRLF/앞뒤 공백을 정규화합니다. 이전의 정상 범위 합성 벡터는 이 차이를 자극하지 않았습니다.
2. `NovaFocusHistoryService.java:175`는 marker 없는 구형 기억 기본값을 조회 중 이행할 수 있습니다. 정상 저장은 `:341`에서 marker를 기록하므로 이후 명시 OFF는 보존됩니다. 이는 기존 이행 계약이며 이번 새 결함이 아닙니다. 운영 프로필을 읽거나 이행하지 않았습니다.
3. Luna missing/null의 ON 해석은 History `:115`의 호환 처리입니다. raw DTO helper `NovaFocusSettings.java:237`의 null→OFF와 같은 층의 값으로 간주하면 안 됩니다.
4. 현재 Java 선언에서 대상 필드의 false 생략·필드명 변경 설정은 발견하지 못했습니다. `main/java/com/example/lms/config/AgentToolOpsConfig.java:64`의 조건부 mapper 빈은 기본 ObjectMapper+module 등록입니다. `main/java/com/example/lms/service/vector/VectorSidService.java:44`의 NON_NULL은 복사한 mapper에만 적용됩니다. 실제 런타임에서 어떤 조건부 빈/외부 설정이 선택됐는지는 미확인입니다.

기존 Java 검사는 단순 모의 JSON merge만을 검사하지 않습니다. `NovaFocusHistoryTest.java:90`은 테스트 전용 H2 인메모리 datasource·JPA entity manager·transaction manager·실제 History 서비스로 구성됩니다. 이 회차에서는 해당 검사를 실행하지 않았으므로 **새 Java PASS, RED, GREEN, runId 또는 개선 성능을 주장하지 않습니다.**

남은 검증 한계는 실제 `settings/read` MVC 응답에서 대상 필드의 **존재와 값**을 한 번에 확인하지 않았다는 점입니다. 살펴본 좁은 기존 테스트에는 이 검사가 없었습니다. 이는 coverage 한계이지 재현 결함은 아닙니다. 구체적 응답 불일치가 관측되면 `NovaFocusIntegrationTest.java:164`의 기존 MockMvc/mapper와 test-only History seam을 재사용해 `has()`·`isBoolean()`·정확한 prompt/대본 값을 검사하는 최소 RED부터 시도할 수 있습니다. `asBoolean()`만으로 누락을 false와 같게 비교하면 안 됩니다. 새 기능·새 서버·운영 DB·사용자 프로필은 필요하지 않습니다.

Grok에는 채널 1252행으로 새 회차 CLAIM과 이전 검수 ACK/기존 승인 Devin 실행기 가용성 영수증을 요청하고 원문 prefix 보존·읽기 확인을 남겼습니다. 송신·읽기 확인은 Grok ACK 또는 Devin 실행 증거가 아닙니다. 실제 회신/현재 모델·계정 entitlement/새 실행 runId는 최종 채널 관측 기록을 기준으로 구분합니다. 응답 미확인은 독립 소스 조사의 차단 조건으로 삼지 않았습니다.

루트 AGENTS.md 디스크 읽기 1회는 PermissionError로 거부됐습니다. 재시도·elevation·대체 읽기·정책 변경은 0이며, 사용자가 대화에 제공한 AGENTS 지침과 읽을 수 있는 관련 규칙을 적용했습니다. cloud 스킬 참조 2개는 제공 리소스 읽기 실패여서 본문 절차와 직접 소스 근거로 범위를 한정했습니다.

산출물은 이 REPORT.md와 RESULT.json 두 개뿐이며 자체 lease/checkpoint로 작성했습니다. 현재 소스·테스트 식별자, 메타데이터 검증 runId/exit, 최종 채널 관측과 본인 lease 종료는 task 디렉터리의 `SOURCE_READS.json`, `verification/`, `FINAL_NOTICE.json`, `scope-claim-display-settings-java-contract-audit.json`에 남깁니다. 메타데이터 검사 성공은 Java 제품 테스트 성공이 아닙니다.

소스 적용 0 / 송출 미확인 / 실기기 NOT_RUN입니다. 새 Java 실행·속도·정확도·CPU/메모리 개선 측정은 NOT_RUN/null이며 실제 API·main18180·검증 서버·운영 DB·사용자 프로필 접촉은 0입니다. 인증·스키마·Git·의존성·guest 설정 변경과 새 설치·권한 확대도 0입니다. 다음 잔여 항목은 구체적인 HTTP field-presence 불일치 증거 또는 Grok 검수 회신입니다.
