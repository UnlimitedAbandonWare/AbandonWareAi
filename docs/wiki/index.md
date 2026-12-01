---
{
  "sources": [
    {
      "path": "build.gradle.kts",
      "sha12": "88f747d8ea4d"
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
  "verified_at": "2026-10-11T03:26:05.452394+00:00",
  "owner_session": "repo-llm-wiki-20261011-098ba90d",
  "verified_commit": "43848544624907800827477d9ec9875b8b2fc217",
  "facts": {
    "build.spring_boot": "3.3.4",
    "build.langchain4j": "1.0.1",
    "source.main_java": "main/java"
  }
}
---
# 저장소 LLM Wiki

이 위키는 source-first 탐색을 줄이는 file:line 지도다. 현재 코드보다 우선하지 않는다. 먼저 필요한 주제만 읽고, 변경 대상의 현재 owner/lease/소스·테스트를 확인한다.

| 주제 | 다루는 경계 |
|---|---|
| [chat-request-flow](chat-request-flow.md) | 메인 chat 요청 흐름 |
| [retrieval](retrieval.md) | Dense · BM25 · 융합 경로 |
| [web-search](web-search.md) | 웹 검색과 0건/장애 분류 |
| [embedding](embedding.md) | 임베딩 provider · 차원 · 캐시 · 폴백 |
| [graphrag-kg](graphrag-kg.md) | GraphRAG 쓰기 · 읽기 · 권한 |
| [rerank](rerank.md) | 기존 reranker와 API 경로 |
| [prompt-and-memory](prompt-and-memory.md) | PromptBuilder와 memory 경계 |
| [meta-display-nova-focus](meta-display-nova-focus.md) | Display · Nova Focus |
| [agent-ops](agent-ops.md) | 작업대장 · lease · checkpoint |
| [environment-bootstrap](environment-bootstrap.md) | 환경 doctor · preflight · 제한된 수리 |
| [config-map](config-map.md) | 주요 설정 키 → 현재 소비자 |
| [runtime-ops](runtime-ops.md) | 실행 · 재시작 · 확인 · Caddy |

활성 sourceSets는 `build.gradle.kts:830`의 main/java, main/resources, src/test/java다. Spring Boot 3.3.4는 `build.gradle.kts:11`, LangChain4j 1.0.1은 `build.gradle.kts:140`에서 확인했다. Java/runtime 계약은 프로젝트 지침과 실제 toolchain으로 다시 확인한다.

2026-10-11 후속 도구 연결(task codex-dev-toolbelt-20261011-5c02f411): 선택한 기존 provider 테스트와 새 구조 테스트만 컴파일하는 toolbeltTest sourceSet은 `build.gradle.kts:165`, 독립 Test 작업은 `build.gradle.kts:184`, JaCoCo XML 작업은 `build.gradle.kts:197`이다. 실행 계약과 실제 PASS/FAIL은 [도구 보고서](../../data/agent-handoff/codex-dev-toolbelt-20261011/TOOLS.md)에서 확인한다. 이 후속은 build 근거만 갱신하며 다른 주제의 초기 검증 시각을 확장하지 않는다.

사용: `python -B scripts/wiki_refresh.py` → 지목된 페이지의 근거와 의미를 다시 읽고 갱신 → `python -B scripts/wiki_lint.py`. 린트 구현은 `scripts/wiki_lint.py:1`, refresh 구현은 `scripts/wiki_refresh.py:1`이다. 해시만 자동 재기록해 stale을 감추지 않는다.

[유지 규칙/규격 교차검증](maintenance.md) · [변경 기록](log.md) · [3질문 읽기량 비교](benchmark.md)

verified_commit은 작업 트리의 base HEAD를 뜻한다. 미커밋 변경은 sources.sha12로 식별한다. verified_at은 소스 확인 시간이며 runtime/provider/browser/device 성공 시각이 아니다. ChatWorkflow/rerank의 동시 편집은 각 페이지의 경계에 표시했다. 컨텍스트 전송에 실패한 GLM 검토를 PASS로 세지 않는다.
