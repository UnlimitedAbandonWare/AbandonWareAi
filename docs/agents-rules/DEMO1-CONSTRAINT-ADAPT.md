# DEMO1-CONSTRAINT-ADAPT

한 경로에서 제약이 보이면 그 경로만 제한하고, 공식적으로 허용된 대체로 구현과 검증을 계속한다.
이 파일은 실행 지침이다. `AGENTS.md`는 수정하지 않는다.

## 여섯 원칙

1. 제약이 보이면 그 경로만 제한한다. 다른 경로의 기본 동작을 같이 끄지 않는다.
2. 공식으로 허용된 대체를 찾는다. 약관, 인증, 인증서, 401/403/429 재시도 금지는 유지한다.
3. 그 대체만 구현한다. 새 클라이언트, 새 프레임워크, 공급자 삭제로 우회하지 않는다.
4. 바꾼 표면만 검증한다. 돌리지 못한 검사는 `NOT_RUN`이다. 없는 결과를 성공으로 적지 않는다.
5. 일부 경로의 한계를 작업 전체 불가로 확대하지 않는다.
6. 이미 확인한 사실은 다시 검증하지 않는다. 같은 실패가 반복되면 진행을 압축하고 다른 실행 경로로 옮긴다. HOLD는 실제 권한 또는 안전 차단에만 둔다.

## 이번 검색 인계에 적용한 범위

- Gemini가 정상이면 Gemini 근거만 쓴다. Grok과 섞지 않는다.
- Gemini `rate_limited` / `quota_exceeded`만 Grok 1회 후보이다. Gemini와 Gemini CLI는 다시 호출하지 않는다.
- Gemini 인증 실패와 설정 없음은 독립 단계(Brave, hybrid Naver, 이미 연결된 RAG)로 간다. Grok으로 넘기지 않는다.
- `gemini_grounding_missing`은 공급자 장애가 아니다. 제한된 청크를 격리하고 Grok 호출은 0이다.
- 공개 `/chat`의 `grok.search.handoff.enabled` 기본값은 false다. xAI 공식 `web_search` 문서가 있어도, 배포된 18180 프로세스가 그 서버 어댑터를 쓴다는 증거가 없으므로 실제 프로세스를 시작하지 않는다.
- 사용 가능한 어댑터가 없으면 호출 0이다. 시도 중 실패하면 그 요청에서 1회만 세고 독립 단계로 간다.
- Exa는 `HybridWebSearchProvider`에 이미 연결된 분기만 사용한다. 새 HTTP 클라이언트는 만들지 않는다. DuckDuckGo는 퇴역, JEV live 호출은 하지 않는다.

## 검증

집중 테스트는 `python -B scripts/search_handoff_smoke.py --check-only`가 출력하는 Gradle 명령 하나다.
격리 프로브는 `python -B scripts/search_handoff_isolated_probe.py --self-test`이며 18180에 바인드하지 않는다.
