# D16 Markdown/text 압축 의미 보존 재현·설계

결론: 기준 `HEAD`의 `build_primer()`는 Markdown/text를 뒤에서 잘라 350/450자에서는 T3가 통째로 빠지고, 650자에서는 T3 제목·root·surface만 남고 5개 권한 규칙이 모두 빠진다.
850/900자에서도 verification/Self-Ask 규칙과 recall 포인터가 잘려 5개 규칙 중 3개만 남으므로, 꼬리 절단 대신 단계적 축약·원자적 권한 카드·명시적 생략 포인터가 필요하다.
현재 작업트리에는 이 설계 형태의 선행 후보가 이미 있으며, 이번 실행은 제품/스크립트를 고치지 않고 재현·측정·설계만 기록했다.

## 검증한 근거

| 검사 | 결과 |
| --- | --- |
| 기준 소스 동일성 | 캠페인 base `5480d61e`, 원격 비교 `d9e2de28`, 현재 `HEAD 877b779`의 `scripts/grokbot_memory_primer.py`가 모두 13,869바이트·359줄·SHA-256 `6f2a6028…c11`로 같았다. |
| 기준 결함 위치 | 기준판은 T2를 먼저 출력하고 T3를 뒤에 붙인 뒤 `out[:max_chars-16] + "\n…[truncated]"`를 적용한다. 앵커는 `HEAD` 기준 `scripts/grokbot_memory_primer.py:245,251,287,306`이다. |
| 350~900자 재현 | 고정 합성 T1/T2(활성 lease 4, journal 15, dirty 12, brief 3, session 3)에서 2형식×5예산=10건 모두 예산 안이지만 `…[truncated]`로 끝났다. 5개 권한 규칙이 모두 온전한 경우는 0/10, 규칙 0개는 6/10, 규칙 3개는 4/10, recall 포인터는 0/10이다. |
| 세부 절단 위치 | pass 1 후 기준 렌더 길이는 Markdown 1,158자, text 1,149자였다. 350/450자는 T3 진입 전에 끊기고, 650자는 T3 제목·root·surface만 보이며 `secrets`부터 끊긴다. 850/900자는 `secrets`·git guard·타 lease guard까지 남지만 verification/Self-Ask/recall이 없다. |
| 소형 예산 반례 | 기준판 `max_chars=0/1/8/15`의 8건은 모두 예산 초과(약 1,143~1,168자)였다. 음수 슬라이스이며, 16자에서는 사실상 절단 마커만 남았다. |
| 선행 후보 관측 | 작업트리의 미커밋 후보(36,961바이트·893줄·SHA-256 `8df585d9…7ab0`, 이번 실행은 읽기/실행만)는 0~900자 24/24건이 예산 안이고 legacy 절단 마커가 없었다. 180~900자 12/12건에서 secrets·git guard·recall lookup·명시적 omission이 함께 남았다. |
| scopeMatches=0 | 선행 후보의 zero-scope 2형식×6예산=12건 모두 예산 안이며 `scopeMatches=0`, git guard, `grok_memory_recall.py` 조회 경로를 유지했다. |
| 집중 회귀 | `python -B -m unittest scripts.test_agy_skill_memory_git_cycle.PrimerScopedSelectionAndCompressionTests.test_markdown_and_text_compaction_fix_negative_slice_and_preserve_authority` → exit 0, 1 test OK. |

정량값·케이스별 tail·앵커 검증은 `var/agy-skill-mem-git-20261206/workers/d16-compression-meaning-preservation/summary.json:38-177,220-241,454-462,715-724,1014-1022,1167-1173`에 있다.

## 설계: 구조화된 의미 보존 압축

1. **단계 순서 고정**: 전체 렌더 → T2 요약/개수 축소 → 선택적 brief/session 제거(경험 1건과 T1/T3 우선) → compact authority card → 초소형 omission fallback. 어떤 단계에서도 문자열 꼬리를 자르지 않는다.
2. **권한 카드는 원자 단위**: 생성 시각/작업 ID, 활성 lease 수와 상위 lease, journal 수, dirty 수, `secrets=env-only`, `no push/pull/commit/add -A (agent_git_vibe_commit.py)`, `other-leases=hands-off`, `/chat` surface를 통째로 넣는다. 한 줄이 안 들어가면 그 줄을 버리고 하위 fallback으로 간다.
3. **생략 포인터 명시**: 생략한 brief/session/experience 개수와 조회 원문(`scripts/grok_memory_recall.py`, `scripts/work_journal.py`)을 출력한다. root와 대표 experience의 `pitfall`/`next`는 전체 줄이 들어갈 때만 추가한다.
4. **초소형 예산 처리**: `max_chars<=0`은 빈 문자열, 작은 양수 예산은 완전한 `[PRIMER OMITTED …]` 계열 메시지 중 들어가는 것만 선택한다. 아무것도 못 넣으면 가장 짧은 생략 부호를 예산 안에서만 반환한다. 음수 슬라이스를 만들지 않는다.
5. **scoped zero-match 보존**: scoped 선택자가 빗나가면 최신 무관 기록으로 채우지 말고 `scopeMatches=0`과 조회 경로를 남긴다.
6. **회귀 매트릭스**: Markdown×text에서 `0/1/8/15/16/40/120/180/350/450/650/850/900`자와 zero-scope를 고정한다. 길이 상한, 완전한 guard 문구, 조회 포인터, legacy `…[truncated]` 부재를 따로 검사한다. `T3 Core Rules` 제목 존재만으로 통과시키지 않는다.

현재 작업트리 후보는 `_compact_authority_text()`(`scripts/grokbot_memory_primer.py:682`), T3 guard 원자 줄(`:706`), omission 카운트(`:699`), 초소형 fallback(`:726-739`), 3단계 압축(`:778,:813,:826`)으로 이 설계와 같은 방향이다. 중복 구현보다 해당 diff를 심사·확정하는 편이 맞다.

## NOT_RUN

- 제품/스크립트 수정, 후보 통합, 커밋/푸시: **NOT_RUN** — 이번 d16은 분석·증거 모드이며 쓰기 경계가 worker 문서와 result 파일로 제한됐다.
- Gradle, 서버 재기동, live `/chat`, 브라우저, 유료 공급자 호출: **NOT_RUN** — 렌더러 결함 재현에 불필요하거나 브리프가 금지했다.
- 실제 이력 데이터의 관련도 평가: **NOT_RUN** — 재현은 결정적 합성 T1/T2로 압축 동작만 분리 측정했다.
