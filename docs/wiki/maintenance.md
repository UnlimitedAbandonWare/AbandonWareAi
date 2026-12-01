---
{
  "sources": [
    {
      "path": "build.gradle.kts",
      "sha12": "88f747d8ea4d"
    },
    {
      "path": "scripts/tb.ps1",
      "sha12": "9612a5d583ad"
    },
    {
      "path": "main/java/com/example/lms/config/CustomSecurityConfig.java",
      "sha12": "6cbea726352e"
    },
    {
      "path": "main/java/com/example/lms/security/AdminTokenGuardInterceptor.java",
      "sha12": "1a5ac2b17439"
    },
    {
      "path": "main/java/com/example/lms/service/rag/BiEncoderReranker.java",
      "sha12": "bc4449f18d93"
    },
    {
      "path": "scripts/test_wiki_tools.py",
      "sha12": "a73443cf370c"
    },
    {
      "path": "scripts/wiki_lint.py",
      "sha12": "98e8c3872cb8"
    },
    {
      "path": "scripts/wiki_refresh.py",
      "sha12": "eca087087e54"
    }
  ],
  "verified_at": "2026-10-11T05:16:11.980197+00:00",
  "owner_session": "codex-graphrag-rerank-followup-02",
  "verified_commit": "43848544624907800827477d9ec9875b8b2fc217",
  "facts": {}
}
---
# 위키 유지 규칙과 확인한 외부 규격

각 페이지의 front matter는 --- 사이의 JSON object다(JSON은 YAML-compatible subset). 필수 fields는 sources의 path/sha12, verified_at(시간대 포함), owner_session이며 verified_commit은 base HEAD다. facts에는 서로 비교할 globally named scalar 주장만 넣는다. 파일 기본값과 실제 effective 값에는 다른 이름을 쓴다. 본문 인용은 root-relative path:line을 backtick으로 감싼다(`scripts/wiki_lint.py:1`).

작업 후 `python -B scripts/wiki_refresh.py`는 source hash가 달라진 페이지만 알려준다. --changed는 지목 파일을 반복 지정하고 --since HEAD는 safely resolved commit부터 working tree의 read-only diff와 hash를 함께 사용한다(`scripts/wiki_refresh.py:1`). LLM 호출이나 문서 쓰기는 하지 않는다. mtime보다 byte hash를 기본으로 쓰므로 시각만 같은 변경과 미커밋 변경도 잡는다.

페이지 작성자는 changed source의 owner/lease/호출 경로와 실제 의미를 재확인하고 본문·인용·hash·verified_at을 함께 갱신한다. 이어서 `python -B scripts/wiki_lint.py`와 `python -B -m unittest scripts.test_wiki_tools`를 실행한다(`scripts/test_wiki_tools.py:1`). 해시만 일괄 갱신하면 사실 검증이 되지 않는다.

lint exit: 0은 evidence 구조/hash/라인/명시 facts 검사 PASS; 1은 STALE/BROKEN/UNDECLARED/CONFLICT; 2는 schema/I/O/unsafe input ERROR. refresh exit0은 작업 목록 생성 성공일 뿐 source나 product 검증 성공이 아니다. 임의 prose 모순, 줄의 의미 변화, 누락된 숨은 호출 관계는 자동 추론하지 않는다. sources hash는 줄이 존재해도 다른 내용으로 바뀐 파일을 STALE로 만든다. secret/env/auth-state 경로, 루트 탈출과 symlink/junction은 읽기 전에 거부한다.

공식 규격 확인일: 2026-10-11. 적용 환경: Java17 / Spring Boot3.3.4 / LangChain4j1.0.1(실제 선언 `build.gradle.kts:11`, `build.gradle.kts:140`); 초기 위키 작성은 dependency 변경을 하지 않았다. 후속 도구 연결은 test-only ArchUnit1.4.1과 JaCoCo0.8.13만 추가했다(`build.gradle.kts:151`, `build.gradle.kts:158`).

- [Spring Security 6.3.3 공식 session management 원문](https://github.com/spring-projects/spring-security/blob/6.3.3/docs/modules/ROOT/pages/servlet/authentication/session-management.adoc): 세션 지속/동시성은 필터 설정과 런타임에 의해 판단한다. 기존 chain과 대조할 소유자는 `main/java/com/example/lms/config/CustomSecurityConfig.java:61`이다.
- [Spring Security 6.3.3 공식 logout 원문](https://github.com/spring-projects/spring-security/blob/6.3.3/docs/modules/ROOT/pages/servlet/authentication/logout.adoc): logout 후 세션과 security context invalidation을 실제 보호 route에서 확인한다. 기존 logout 경계는 `main/java/com/example/lms/config/CustomSecurityConfig.java:97`이다. docs.spring.io의 6.3 archive URL은 Exa fetch에서 CRAWL_NOT_FOUND였으므로 공식 저장소의 버전 태그 원문으로 대조했다. 최신 reference가 반환한 7.1 내용은 현재 코드에 이식하지 않았다. 6.3.3은 비교 문서 버전이며 현재 resolved dependency를 실행해 증명한 값은 아니다.
- [Playwright Authentication](https://playwright.dev/docs/auth): 새 BrowserContext가 세션을 격리하며 saved storage state로 시작하는 것은 fresh credential login의 증거가 아니다. state 파일은 민감 쿠키/헤더를 담을 수 있다. 이번 브라우저 도구는 새 탭/새 대화만 증명했고 context isolation을 증명하지 못했다. 저장된 auth-state/trace/cookie를 만들거나 Git에 넣지 않았다.
- [Cohere Rerank v2](https://docs.cohere.com/reference/rerank): existing endpoint와 original-document index/[0,1] score 계약을 `main/java/com/example/lms/service/rag/BiEncoderReranker.java:152`, `main/java/com/example/lms/service/rag/BiEncoderReranker.java:190`와 대조했다. 모델 예시는 이식하지 않았다.

PROTO_OPEN에서 admin URL200은 실제 관리자 로그인이나 invalid/logout blocking의 PASS가 아니다. 기본 chain의 prototype branch는 `main/java/com/example/lms/security/AdminTokenGuardInterceptor.java:87`에 있다. 브라우저 요구사항과 정책 불일치는 보고하며 자동으로 auth mode를 강화하지 않는다.

이번 CUA capability 검사에서는 새 BrowserContext 생성과 원래 요청의 HTTP response capture가 지원된다는 증거를 얻지 못했다. 새 탭의 UI/trace 관찰만 보고하며 fresh-session HTTP 검증은 NOT_OBSERVED다. 유효한 관리자 계정 로그인은 NOT_RUN이다.

후속 toolbelt 작업(task codex-dev-toolbelt-20261011-5c02f411)은 Python Playwright1.55.0의 new_context로 각 질문과 인증 검사를 격리했다. HTTP/SSE allowlisted 메타데이터와 requestId를 연결했으며 storage state·쿠키·토큰·trace 파일은 저장하지 않았다. 질문3개에서는 HOLD/backend_unavailable이 관찰되지 않았고, 잘못된 계정 및 POST logout 뒤 admin URL200은 보호 실패로 기록했다. 정상 관리자 로그인은 여전히 NOT_RUN이다. 앞선 CUA 한계와 이 후속 Python 관찰을 혼동하지 않는다. 실행 진입점은 `scripts/tb.ps1:17`, 관찰 결과는 [검증 보고서](../../data/agent-handoff/codex-dev-toolbelt-20261011/EVIDENCE.md)에 있다.

- 2026-10-11 [Gateway Cohere-compatible API](https://vercel.com/docs/ai-gateway/sdks-and-apis/cohere-rerank): exact HTTPS /v2/rerank 및 REST results[index,relevance_score]를 기존 Java17 HttpClient와 대조했다(`main/java/com/example/lms/service/rag/BiEncoderReranker.java:152`, `main/java/com/example/lms/service/rag/BiEncoderReranker.java:190`). Gateway/direct key를 각각 Spring이 바인딩한다. 새로운 SDK, 키 읽기, provider 기본값 변경은 없다. 실제 합성1request 성공은 W5 품질이나 served main JVM 성공이 아니다.
