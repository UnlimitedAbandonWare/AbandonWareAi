# Nova 게스트 체험 — 격리 설계와 적용 상태

2026-10-12 확인: Java 17, Spring Boot 3.3.4, Spring Security 6.3.3, LangChain4j 1.0.1.
> 2026-10-13: LangChain4j 1.0.1은 의존성 호환성 때문에 의도적으로 고정(pinned 1.0.1 on purpose due to dependency compatibility). dependency-compat 지시서 없이 업그레이드 금지(do not upgrade without a dependency-compat brief).

기존 `NovaFocusService` → `NovaFocusAnswerService` → `ChatService`를 재사용한다. 새 답변 서비스나 Display producer/relay를 만들지 않는다. `nova.guest-demo.enabled=false`가 기본이며 공개 승인은 이미 부여됐다. 실제 일일 비용 상한·Devin 요청 반영 후 OFF/ON·신원 부정5종이 전부 PASS일 때만 활성화한다.

| W0 경계 | 현재 소스 근거 | 판단 |
|---|---|---|
| Conversate owner | `ConversateController.java:126` | interview demo 분기에서는 auth 여부와 관계없이 local-interview-demo. 일반 모드에서는 익명 거절, 인증 user:principal 해시. guest가 이 고정 demo owner를 재사용하면 안 됨 |
| Display owner | `DisplayConversateController.java:772`, `web/ClientOwnerKeyResolver.java:47` | auth 대신 ownerKey/gid/요청 파생값을 사용. 같은 owner cookie를 계속 쓰면 auth 상태가 달라도 같은 Display owner가 됨. 게스트 ingress는 정상 owner-cookie와 auth principal을 상속하지 않아야 함 |
| producer/relay | `DisplayConversateController.java:124`, `:418`, `:715` | 기존 Focus binding은 producer 권한까지 연결됨. guest controller는 이 경로를 호출하지 않으며 사용자 live 채널을 공유하지 않음 |
| Focus 소유 확인 | `NovaFocusService.java:154` | owner / assistId / epoch 검증. 게스트 ID는 서버 등록 Session에서만 도출 |
| 설정/복구 | `NovaFocusService.java:135`, `NovaFocusHistoryService.java:60` | 기존 attach의 영구 settings/recover 호출을 RED로 확인한 뒤, guest 분기에서는 RAM 설정만 사용하고 복구를 건너뜀 |
| 기억 | `FocusMemoryService.java:74`, `NovaFocusService.java:202`, `:212`, `:218` | 게스트는 조회·저장·삭제·retrieval을 서버에서 차단. UI OFF만으로는 충분하지 않음 |
| 모델 입력 | `NovaFocusAnswerService.java:83`, `:145` | EPHEMERAL / sessionId=null / useRag(false)와 기존 projected budget 유지. 게스트 memoryScope=null로 개인 기억 경로 제거 |

서버가 임의 UUID와 2시간 만료를 HMAC으로 서명하고 HttpOnly / SameSite=Strict 쿠키에 담는다. HTTPS에서는 Secure다. 서명과 서버 등록 Session이 모두 일치해야 한다. 접두 문자열이나 클라이언트 owner만으로 신원을 인정하지 않는다. 동시 등록은 5명, 질문은 세션당 10개로 원자 예약한다. 같은 요청 ID·같은 질문은 재실행하지 않고, 다른 질문이면 409 guest_request_conflict다. 요청 ID와 본문 해시만 RAM에 보유한다.

게스트 ingress는 /demo/nova와 그 API에 한정한다. 쿠키 부재/손상/만료 복구는 새 guest 등록으로 분리하고 이전 사용자 상태를 상속하지 않는다. 상태 변경 POST는 새 토큰 발급 후 자동 재실행하지 않는다. 이전 유효 등록은 만료까지 동시 상한에 남으므로 쿠키 삭제로 기존 세션의 질문 수를 초기화하지 않는다. /chat 일반 익명 접근과 PROTO_OPEN 정책은 이 작업에서 바꾸지 않는다.

게스트 Slot은 임시 설정/대화를 RAM에만 보유하며 만료/종료 시 제거한다. 설정은 답변 길이만 변경하고 기억 OFF·사진 OFF·서버 웹 정책을 유지한다. 게스트 cookie로 기억·사진·기록·내보내기·관리자·일반 producer API에 접근할 수 없다. rendered receipt는 검증된 게스트의 현재 instance/activation/turn/version/ticket과 모두 같아야 한다. 미리보기 DOM receipt는 실제 안경 표시 증거가 아니다.

신원/필터/quota/기본 OFF 배너/UI/controller와 NovaFocusService guest 분기를 현재 소스에 적용했다. 동시 실행 가드는 등록된 guest owner의 SHA-256만 actor로 받으며, 기존 owner 및 guest 판정은 유지한다. 기능 ON 시 `/demo/nova`와 기존 projection 스크립트 두 개만 stateless 익명 보안 체인에 들어간다. 관리자 경로와 기존 `/chat` 정책은 이 체인의 대상이 아니다. 쿠키 Path는 `/demo/nova`로 제한해 같은 브라우저의 기존 Nova API를 보존한다. 복구된 GET은 새 nonce를 반환하고 복구된 POST는 409 `guest_session_renewed`로 중단한다. UI는 별도 bootstrap만 수행하고 질문을 재전송하지 않는다.

2026-10-12 추가 비용 검증: Nova/guest/STT Java243, 일반 API budget64, 별도 빈 H2 HTTP·새 브라우저 runtime2가 모두 PASS(skip0)다. 일일 10,000원 합성 최대값·동시 예약·재시작·KST 자정 이월·장부 손상과 일반 STT 경로 별칭을 고정했다. 현재 전체 wire 가격/FX 견적은 없으므로 실제 게스트 질문은 생성 전 503 guest_cost_unverified로 차단하고 질문 수는 0을 유지한다. 공개 승인은 이미 부여됐으나 (a) 실제 최대비용, (b) 요청 반영 후 새 OFF/ON은 PARTIAL이므로 공개 ON은 실행하지 않았다. 다섯 HTTP 부정 테스트는 서버 owner guest:*만 사용하며 개인 기억 조회0을 확인했다. 바인드127.0.0.1은 실측했지만 외부 포트 실패 관찰은 인스턴스 종료 뒤라 노출 판정 PARTIAL이다. 최신 상태: data/agent-handoff/codex-autonomy/nova-guest-daily-budget-0285ba07/STATUS.md.

별도 한계: 기존 Display 클라이언트 settings roundtrip 테스트 1개는 transcriptCorrection 필드 기대값 불일치로 FAIL이며 이번 작업에서 수정하거나 건너뛰지 않았다. 전체 wiki lint는 다른 세션 소스 해시와 오래된 문서 해시의 불일치가 남아 있으므로 PASS로 보고하지 않는다. 공개 활성화와 실제 모델 응답 검증은 별도 단계다.

이후 다중 사용자 확장은 기존 인증 주체와 owner/channel scope를 연결하고 producer별 relay를 유지하는 순서다. 게스트 토큰은 계정/관리자 권한으로 승격되지 않는다. 사용자 기억/설정/producer를 이동하거나 덮어쓰지 않는다.

공식 규격은 2026-10-12 확인했다. [Spring Security 6.3.3 CookieCsrfTokenRepository](https://docs.spring.io/spring-security/site/docs/6.3.3/api/org/springframework/security/web/csrf/CookieCsrfTokenRepository.html)와 [CsrfFilter](https://docs.spring.io/spring-security/site/docs/6.3.3/api/org/springframework/security/web/csrf/CsrfFilter.html)를 현재 Jakarta Servlet 코드와 대조했다. 브라우저는 [Playwright의 컨텍스트 격리](https://playwright.dev/docs/browser-contexts)와 [인증 상태 보관 지침](https://playwright.dev/docs/auth)을 따르며 쿠키·토큰·storageState를 Git/공개 산출물에 저장하지 않는다.


일일 비용 예약은 기존 ConversateSttBudget.reserveGuestDaily에 통합했다. 검증된 요청 전체 최대 KRW를 마이크로원 단위로 올림 예약하고 timeout/cancel/실패에도 돌려주지 않는다. KST 날짜와 다음 날 이월 최대값, 요청 해시를 checksum append 장부에 유지하며 lock/force와 손상 시 차단을 사용한다. 일반 STT 장부와는 생성 전 부모 real path 및 기존 파일 identity로 분리한다. PublicRequestBudgetGuard.verifiedGuestMaximumCost는 현재 null이며 기존 보조 USD 가격을 전체 모델·검색·재시도·fallback·환율 견적으로 간주하지 않는다. 따라서 실제 비용 gate는 PARTIAL이며 임의 가격/FX나 기본 장부 경로를 설정하지 않았다. 일반 /chat 및 STT quota·관리자 권한 정책은 변경하지 않았다.

공식 규격 확인: 2026-10-12, Java SE17. [Path.toRealPath](https://docs.oracle.com/en/java/javase/17/docs/api/java.base/java/nio/file/Path.html#toRealPath(java.nio.file.LinkOption...))와 [Files.isSameFile](https://docs.oracle.com/en/java/javase/17/docs/api/java.base/java/nio/file/Files.html#isSameFile(java.nio.file.Path,java.nio.file.Path))로 경로와 실제 파일 identity를 구분했다. Spring Boot3.3.4 / LangChain4j1.0.1은 유지했다.
