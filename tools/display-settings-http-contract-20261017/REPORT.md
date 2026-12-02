설정 후보를 **오프라인 계약 PASS / 실기기 NOT_RUN**으로 종료합니다. 실제 Spring MVC 요청→생산 mapper 빈→실제 History/JPA/H2 저장→새 요청의 JSON 직렬화를 실행했고, 제품 결함은 재현되지 않았으므로 제품 소스는 수정하지 않았습니다. 새로운 불일치 근거가 없으면 이 후보와 성공한 검사를 반복하지 않습니다.

Project Root: `C:\AbandonWare\demo-1\demo-1\src`  
Task: `display-settings-http-contract-20261017-1219`

실행 결과는 다음과 같습니다.

- runId **`80b7fd41-a0bb-4f5b-bed0-43869281c563`**, exit **0**, verificationExit **0**.
- 2026-10-17 12:31:03.678–12:31:22.817 KST. 전체 검증 명령 시간 19.121초는 테스트 실행 시간이며 제품 지연 또는 개선 수치가 아닙니다.
- 새 JUnit testcase **1/1 PASS**, failures/errors/skips **0**. 계약 assertion **131**, 격리 guard **37**로 총 168개이며 168개 testcases라는 뜻이 아닙니다.
- **14회 MockMvc Servlet 요청**, 측정한 mock provider invocation **0**, providerBoundToMock=true. 소켓 서버는 시작하지 않았으며 메인18180·보조 포트·실제 API·운영 DB·사용자 프로필 접촉은 0입니다.
- 영수증/로그: `data/agent-handoff/codex-autonomy/display-settings-http-contract-20261017-1219/http-contract-03/{run.json,command.log}`.
- 보존된 실제 XML: 같은 디렉터리의 `TEST-com.example.lms.assist.NovaFocusSettingsHttpPersistenceTest.xml`; SHA256 `10c679b63551f270e9f385489ce4423742b9b84050d3735a2b4a908cfc1feac6`.

실제 실행 argv는 아래와 같습니다. recorder가 위 runId·소스 identity·지정 suite의 신선한 XML을 함께 검증했습니다. 일반 전체 테스트가 아니라 부모 소유 init에서 새 테스트 소스 한 개만 포함했습니다.

```powershell
cmd.exe /d /c gradlew.bat --offline -I data/agent-handoff/codex-autonomy/display-settings-http-contract-20261017-1219/focused.init.gradle :test --tests com.example.lms.assist.NovaFocusSettingsHttpPersistenceTest --no-daemon --console=plain '-Pawx.splitBuildOutputs=true' '-Pawx.buildHostId=desktop' '-Pawx.buildRootDir='
```

확인한 실제 경계와 대상 assertion은 다음과 같습니다.

| 경계 | 확인 내용과 정확한 앵커 |
|---|---|
| 테스트 저장소 | `src/test/java/com/example/lms/assist/NovaFocusSettingsHttpPersistenceTest.java:60`의 고유 `jdbc:h2:mem:settings_http_...`만 사용합니다. 실제 JPA entity manager/transaction과 History 서비스를 사용하며 운영 datasource를 등록하지 않습니다. |
| 실제 mapper 선택 | 테스트 `:92`의 Spring WebApplicationContext에 생산 `AgentToolOpsConfig`를 등록합니다. `:96`은 시스템/환경 property source를 빈 map으로 격리합니다. `:116`은 실제 production factory/method 선택을, `:119`는 History와 같은 mapper, `:123`은 MVC converter와 같은 mapper임을 검사합니다. 생산 factory는 `main/java/com/example/lms/config/AgentToolOpsConfig.java:64`입니다. |
| 요청→저장→조회 | `DisplayConversateController.java:142`의 raw JSON 요청과 `:137`의 조회 endpoint를 MockMvc로 실행합니다. `NovaFocusService.java:191`→History `:223/:248/:267/:341`→Service `:176` 경로이며, 가짜 merge store를 쓰지 않습니다. |
| JSON 형태·정확한 값 | 테스트 `:177`은 `Accept: application/json`과 JSON 응답 Content-Type을 검사합니다. `:192`의 `assertFields`는 prompt/preset의 존재·문자열 타입·정확한 값, 구조화 대본의 배열 타입·제목/문단 전체, 7개 false 필드의 존재→Boolean 타입→정확한 false 순서로 검사합니다. 누락을 `asBoolean()`의 false와 혼동하지 않습니다. |
| null·누락·비우기 | `:143`에서 prompt/preset/Luna list/Luna flag를 null로 보낸 뒤 새 READ에서 보존을 확인합니다. enabled 등 생략한 false도 유지합니다. `:148`의 `""`/`[]`는 저장 문구·대본의 명시적 삭제로 확인합니다. |
| 실패 원자성 | `:154`의 enabled:null→400, `:156`의 settings:null→400, `:158`의 stale CAS→409 이후마다 새 READ 전체 tree가 변하지 않았음을 검사합니다. 오류를 재시도하지 않습니다. |
| 외부 호출·초기화 격리 | `:159`의 `verifyNoInteractions(model)`과 실제 Mockito invocation 집계가 0입니다. 모든 production tool bean은 lazy이며 사용되지 않은 tool singleton·initializer·manifest runner가 초기화되지 않았음을 검사합니다. Boot 실행·컴포넌트 스캔·네트워크 서버는 사용하지 않습니다. |

위 생산 Java 기본 경로는 `main/java/com/example/lms/assist/`입니다. `PRODUCT_PREIMAGE.json`과 `PRODUCT_POSTIMAGE.json`에서 생산 Java 입력 6개의 해시가 일치합니다. 새 테스트 SHA256은 `807a84ba3c430188579c85e7ab898280ff6988e73f164c02620b079c62598cac`입니다. 이 테스트는 동일 assist/epoch에서 **새 HTTP 요청**으로 조회한 결과이며 창 닫기·물리 장비·운영 사용자 재로그인까지 검증했다는 뜻은 아닙니다.

초기 fixture 실패 두 건도 숨기지 않습니다.

1. `c8bac285-bd01-4b16-bead-9b6f0c3ec168`, exit1 / 1 testcase 실패: Spring 관리 `ConversateSessionService.sharedAdmission`에 필요한 테스트용 PublicChatAdmissionGuard 빈이 빠져 첫 요청에서 중단됐습니다. 계약 assertion 0 / 격리 guard 7. 테스트 빈만 보완했고 제품 RED가 아닙니다.
2. `189df9d3-3fc5-4ead-bc86-950fde544cf2`, exit1 / 1 testcase 실패: JSON Accept 없는 bare MVC fixture가 첫 응답을 XML로 협상하여 JSON parser가 `<`에서 중단됐습니다. 계약 assertion 1 / 격리 guard 8. 요청에 명시적 JSON Accept와 응답 타입 assertion을 추가했습니다. 실제 제품의 기본 content negotiation 결함으로 확정하지 않습니다.

두 실패는 설정 저장 assertion에 도달하지 않은 fixture 오류입니다. 각 실패 checkpoint를 정상 rollback하고 원본 초안은 Temp에 보존했습니다. 최종 test-cycle-03만 실제 계약 PASS로 검증했습니다. 제품 RED→GREEN이나 제품 버그 수정이라고 보고하지 않습니다. 완료된 이전 147 assertions·카메라 검증·기존 성공 Java 테스트는 반복하지 않았습니다.

현재 외부 조정 상태도 구분합니다.

- Grok 채널 **1258행 ACK**와 기존 executor 가용성 진술을 받았습니다. 1257행에는 별도 Devin CLAIM/run directory/PID52764가 있습니다. 대상은 `app.js`와 신규 `display-app-local-settings.test.cjs`로 Java 경로는 제외됐습니다. 본 작업이 만든 Devin dispatch는 0입니다.
- 해당 CLAIM은 **mode=dangerous**라고 기록돼 있습니다. 표기를 관측한 사실만 전달하며 그 의미·권한 검토·정상 완료를 확인하거나 해당 방식을 재사용하지 않았습니다. `swe-2-max`는 Grok 진술이고 계정 entitlement는 독립 확인하지 않았습니다.
- 현재 wiki refresh는 app.js 영향 1쪽을 지목했고, wiki lint는 `docs/wiki/meta-display-nova-focus.md`의 app.js 해시 STALE **1건**으로 실패했습니다(expected `7736c9b32aad`, actual `7b859482f183`). 이는 활성 Devin 소스 변경이며 이번 Java 테스트 실패가 아닙니다. 타인 writer 종료와 검증 근거가 오기 전 공통 위키를 덮어쓰지 않습니다.
- 사용자 승인 종료 시각은 **10/20 11:53 KST**입니다. Grok 1258행의 12:00 표기와 7분 차이가 있으므로 최종 채널에 정확한 종료 시각을 다시 전달합니다. 부모가 확인한 기존 시간별 자동화는 재등록하지 않았습니다.

본인 source/test·build/.gradle lease와 checkpoint 경로는 task 디렉터리의 scope-claim 기록으로 확인합니다. 빌드 예약은 각 실행 직후 정상 해제했습니다. 신규 산출물은 테스트 1개, focused init, REPORT/RESULT와 표준 영수증뿐입니다. production 설정·인증·스키마·Git·의존성·guest 설정 변경, 설치·권한 확대·정책 우회는 없습니다.

오프라인 설정 계약은 이 결과로 닫습니다. 소스 제품 적용 0 / 현재 main 송출 UNKNOWN / 실기기 NOT_RUN / 제품 속도·정확도·자원 개선 null입니다. 남은 독립 항목은 외부 Devin의 app.js 결과 검수와 그에 따른 위키 갱신, 실제 장비 관측입니다. 새로운 구체적 불일치 없이 본 설정 검사를 다시 실행하지 않습니다.
