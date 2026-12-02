# 개발용 공개 웹 검색 운영

조사에 공개 웹 근거가 필요하면 Codex Desktop과 Antigravity 모두 아래 명령을
사용한다. 사용자가 웹 검색 또는 Devin 위임을 제외하면 그 요청을 따르고,
현재 체크아웃만으로 해결되는 문제는 로컬에서 확인한다. 위임에는 공개
제품명, 버전, 공식 문서·저장소 등으로 다시 쓴 질문 한 줄만 넣는다.
원문 사용자 요청, 대화, 사내 URL, 자격 증명, 비공개 로그는 전달하지 않는다.

```powershell
python -B scripts/devin_search_plugin.py research --query "Python 3.14 subprocess.run timeout"
python -B scripts/devin_search_plugin.py research --recent --depth deep --query "Python 3.14 release official notes" --query "Python 3.14 subprocess timeout API"
python -B scripts/devin_search_plugin.py research --dry-run --query "Python 3.14 subprocess.run timeout"
python -B scripts/devin_search_plugin.py research --host antigravity --query "Python 3.14 subprocess.run timeout"
```

## 배정과 판정

1. 첫 번째 Sol 6.2는 의도와 필요한 검증을 판단한다. 일반 검색은 질문 하나,
   복합 검색은 의존성이 없는 질문만 `--query`로 나눈다. 심층 검색은 `--depth deep`을
   사용한다. 작업당 최대 20개이며 중복 제거 후 등록한다. 상위 에이전트는
   동일 요청에서 이미 등록된 작업의 정확한 ID를 재사용한다.
   재실행의 공개 질문을 이전과 동일하게 유지하면 입력 캐시 키를 재사용한다.
   표현이 달라져 별도로 등록된 사례가 있으므로 기존 영수증에서 ID를 확인한다.
2. Devin은 기존 관리형 큐에서 읽기 전용으로 움직인다. 웹 검색 후 각 원문을
   열어 주장과 근거를 확인하고, URL별 요약·근거·관련성·신뢰도·불확실성을 보고한다.
   실제 동시 실행 수와 시작 시각은 무료 모델 자격, 쿨다운, CPU/RAM 여유,
   디스패처 정책에 따른다.
   공통 CLI가 수용하는 카드에는 `RESEARCH_CARD:` 한 줄과 짧은 출처 필드가
   필요하다. 현재 검증기는 주장 240자, 제목 110자, 근거 200자, 불확실성
   120자까지 허용한다. 원문의 핵심 근거를 짧게 요약한다. 관리형 실행이
   완료됐어도 필드 제약을 넘기면 `invalid_evidence`로 폴백한다.
3. 두 번째 Sol 6.2는 결론을 바꿀 주장과 상충하는 자료를 원문에서 확인한다.
   심층 검색에 서로 다른 원문 URL 두 개가 필요하다. 도메인이 같거나 같은
   원자료를 인용하면 독립 출처로 가정하지 않는다. 신뢰도와 원문 확인 여부는
   Devin의 보고이며, `CANDIDATE`와 캐시 카드의 `independentlyVerified`는
   `false`다. 최종 채택은 원문 검증 뒤에 한다.
4. `FALLBACK_REQUIRED` 또는 `PARTIAL`이면 호출자가 unresolved facet의
   `inputIndex`로 원래 공개 질문을 찾고 그 항목의 `fallbackTool`을 한 번 실행한다.
   해당 MCP가 이 호스트에 없다면 Codex의 웹 검색이나
   Antigravity의 네이티브 웹 검색을 쓴다. 대기 중인 Devin은 같은 요청으로
   다시 등록하지 않는다. 같은 ID의 후속 결과를 확인할 수 있다.
   401/403/429가 나온 경로는 재시도하지 않는다.

## 출력과 캐시

- `facets`의 쿼리 해시, 라우트, 사유, 정확한 run ID와 상태, 시작 여부,
  관측 모델, 요약 출처를 확인한다. 대기는 시작이나 검색 성공과 구분한다.
  `trace`는 중복 입력 수, 새 등록 수, 캐시 적중, 폴백 수, 경과 시간,
  대기 예산을 기록한다. 호스트 폴백 실행 결과는 호스트 도구 기록에서 확인한다.
- 검토할 출처 카드만 `var/devin-search-cache`에서 재사용한다. 기본 24시간,
  변경 가능한 최신 정보는 `--recent`로 15분을 사용한다. 진행 중인 요청은
  키당 하나만 등록하며, 대기 시간 초과는 동일 ID 재관측으로 이어진다.
- 기존 `search`와 `code-search`는 Exa/Gemini 직접 검색 진입점이다.
  Devin 자식은 이 경로나 자체 웹 도구로 원문을 열고 재위임을 피한다.

## 운영 검증

공개 검색 질문 집합을 고정하고 기존 호스트 직접 검색, 빈 캐시 Devin, 같은
질문의 캐시 재실행을 비교한다. 각 경로에서 확인한 주장/전체 주장, 사용한
원문 수, 검색 완료 시간, 실행된 외부 호출 수, 부모 도구 출력 UTF-8 바이트를
기록한다. 답변 모델과 토큰의 집계 범위를 맞출 수 있을 때만 토큰 차이를 보고한다.
세션 누적 토큰과 출력 바이트는 별도 지표다. 큐 상태와 결과 파일을 확인하고
원문을 열어 채택한 뒤에만 정확도 검증으로 집계한다.

공개 `/chat`은 요청 안에서 동작하는 `WebSearchProvider` 계약과 Brave/Naver
검색 및 RAG 경로를 사용한다. 개발 큐의 첫 실행 대기, 쿨다운과 검색어 보관은
현재 응답 시간·개인정보 경계에 맞지 않는다. 제품 적용을 검토할 때에는 합성
질문으로 공급자 인터페이스와 출처 보존을 시험하고, 동일 조건에서 최초 답변
시간·검색 지연·복구·답변별 실행 트레이스를 확인한 후에 판단한다.
