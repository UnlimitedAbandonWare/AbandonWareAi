---
{
  "sources": [
    {
      "path": "build.gradle.kts",
      "sha12": "88f747d8ea4d"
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
# 위키 변경 기록

- 2026-10-11: 11개 source topic과 index/maintenance/benchmark를 생성했다. 현재 주력 sourceSets/의존성 인용은 `build.gradle.kts:830`, `build.gradle.kts:11`, `build.gradle.kts:140`이다.
- 초기 하네스의 STALE/BROKEN/CONFLICT 실패 계약을 먼저 만들고 lint/refresh를 구현했다(`scripts/test_wiki_tools.py:1`, `scripts/wiki_lint.py:1`, `scripts/wiki_refresh.py:1`).
- 독립 검토의 반례인 dot-prefixed citation, malformed numeric suffix, --since Git option injection은 각각 RED를 관찰하고 수리했다. 임시 저장소에서만 생성/검사하며 제품 소스 변경은 없다.
- 줄 번호 토큰 `1/garbage`를 정상 인용과 섞은 반례와 문장 끝 줄 번호 `1.`의 오탐을 추가로 RED 재현한 뒤 토큰 경계를 수정했다. 현재 회귀 테스트 22개 PASS, 제한된 도구 독립 검토 ACCEPT다(`scripts/test_wiki_tools.py:1`, `scripts/wiki_lint.py:21`).
- 동시 편집된 build.gradle.kts를 STALE로 감지했다. 현재 버전 선언과 활성 sourceSets를 다시 확인하고 인용 위치를 갱신했다. 이 기록은 외부 변경을 본 작업의 수정으로 계산하지 않는다.
- GraphRAG/rerank 기존 지도를 locator로 재사용했다. ApiFirstCrossEncoderReranker라는 별도 클래스로 단정하지 않고 현 BiEncoderReranker API 메서드를 확인했다(`main/java/com/example/lms/service/rag/BiEncoderReranker.java:147`).
- 실제 JVM·browser/provider 증거는 작업 보고서에 따로 보관한다. Wiki lint PASS를 product/runtime PASS로 바꾸지 않는다.
- 2026-10-11 후속(task codex-dev-toolbelt-20261011-5c02f411): test-only ArchUnit와 JaCoCo, 선택 toolbeltTest 및 XML 보고서 작업을 기존 Gradle에 연결했다(`build.gradle.kts:151`, `build.gradle.kts:165`, `build.gradle.kts:197`). main sourceSet·Boot·LangChain4j 계약을 다시 확인하고 build hash를 갱신했다. 선택 Java127개는 PASS, 전체 toolbelt208개 중 기존 검색 계약9개는 FAIL이다. 이 기록은 외부 product 변경을 본 작업의 변경으로 계산하지 않는다.

- 2026-10-11 Gateway 후속: 기존 BiEncoderReranker에 정확한 Gateway /v2/rerank 및 host 전용 credential binding을 추가. RED11/1 → focused13(12PASS/1explicit liveSKIP), 실제 공개 합성 canary1/HTTP200/backend API/1476ms/embedding0 PASS. Source/default/runtime/quality 판정을 분리한다. `main/java/com/example/lms/service/rag/BiEncoderReranker.java:161`에서 credential 선택을 확인했다.
