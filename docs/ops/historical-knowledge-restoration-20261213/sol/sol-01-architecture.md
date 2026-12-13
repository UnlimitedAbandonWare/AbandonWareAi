[CODEX GPT-6.2-SOL SUCCESS] Session: C:\AbandonWare\demo-1\demo-1\src\data\agent-handoff\agy-codex\20261213-082951-exec-gc2z0n7m

--- Output ---
# AbandonWareAi 역사 개발 지식 복원 설계

검토 기준은 입력에 기록된 HEAD `7491f893ca8c`입니다. 지정된 다섯 입력의 허용 범위에서 원인과 설계 계약을 정리했습니다. 아래의 스키마, 순위 가중치, 성능 한도는 구현 제안값입니다.

## 1. 기록이 보이지 않은 원인

- **검색 범위가 기록 범위를 덮지 못했습니다.** 입력 요약상 `git_experience_recall.py`는 HEAD만 대상으로 `min(40, max(12, limit*4))` 깊이에서 조회합니다. 2026-06~10 신호 커밋 540건은 이 경로에서 보이지 않았습니다. 복원 범위는 2026-05~10이며, 5월의 누락 건수와 분포는 지정 입력에서 확인되지 않습니다. `orch/know.py`도 위키와 `MAP.md`의 정확한 부분 문자열만 검사해 별도 자료를 발견하기 어렵습니다. [SOL #1 입력](/C:/AbandonWare/demo-1/demo-1/src/var/hist-know-restore-20261213/sol1_input.json)
- **판단 근거가 별도 저장소에 고립됐습니다.** `refs/heads/rationale/ledger`의 597건은 추론 511건과 명시 86건입니다. SOL #3은 이 모집단에서 커밋 연결 273건을 보고했고, SOL #1 입력은 recall에 연결되지 않은 Git notes 273건을 별도로 기술합니다. 두 집계의 일대일 대응은 확인되지 않습니다. 공유 경로의 `PREFIXES`도 `docs/kb/`, `docs/adr/`, `docs/architecture/`, `docs/portfolio/`를 포함하지 않습니다. [SOL #1 입력](/C:/AbandonWare/demo-1/demo-1/src/var/hist-know-restore-20261213/sol1_input.json) · [SOL #3 저널 대조](/C:/AbandonWare/demo-1/demo-1/src/docs/ops/historical-knowledge-restoration-20261213/sol/sol-03-session-decisions.md:19) · [공유 경로 상수](/C:/AbandonWare/demo-1/demo-1/src/scripts/git_shared_context.py:40)
- **`verified`와 커밋 출처는 별개로 기록됐습니다.** 파싱된 저널 4,608건 중 `verified`는 2,046건입니다. 저장된 `result`의 `AUTO:committed=<sha>` 또는 이벤트의 `commits` 목록으로 포착된 `verified` 저널은 14건(0.68%), 링크가 기록되지 않은 것은 2,032건입니다. 전 상태에서 링크가 있는 저널은 21건이고 그중 `partial`이 2건입니다. 링크가 없는 2,032건을 읽기 전용·미커밋·기록 누락으로 나눌 근거는 없습니다. 커밋 객체 존재, 브랜치 도달성, 검증 수락, 배포도 각각 별도 증거가 필요합니다. helper 호출에서 빠진 `--agent`는 확인된 귀속 결함이며, 이 누락이 0.68%에 기여한 규모는 확인되지 않습니다. [SOL #3 저널 대조](/C:/AbandonWare/demo-1/demo-1/src/docs/ops/historical-knowledge-restoration-20261213/sol/sol-03-session-decisions.md:6) · [커밋 helper 호출](/C:/AbandonWare/demo-1/demo-1/src/scripts/git_auto_commit_orchestrator.py:178)

## 2. 카탈로그와 조회 계약

`docs/kb/historical-dev-knowledge-catalog.json`은 리뷰를 거친 항목과 출처를 보관하는 UTF-8 파일입니다. `scripts/dev_knowledge_catalog.py`는 표준 라이브러리만 사용합니다.

| 객체 | v1 필드 |
|---|---|
| 루트 | `schemaVersion: 1`, `entries: Entry[]` |
| `Entry` | `id: str`, `kind: decision\|pattern\|counterexample\|measurement`, `validity: current\|historical\|superseded\|retired\|retracted`, `domains: str[]`, `aliases: str[]`, `pathPrefixes: str[]`, `summary: str`, `observedAt: YYYY-MM-DD\|null`, `sources: Source[]`, `supersededBy: id\|null` |
| `Source` | `type: doc\|journal\|commit\|ledger\|note`, `ref: str`, `basis: explicit\|inferred` |

- `id`는 고유하며 `sources`는 한 건 이상입니다. 문서 `ref`는 저장소 상대 `path[:line]`, 나머지는 감사에서 확인된 저널 ID·전체 커밋 SHA·원본 레코드 식별자를 사용합니다. `supersededBy`는 `superseded`에서만 필수이며 유효한 대상 ID를 가리킵니다. 저널 상태나 커밋 SHA는 `validity`의 근거 중 하나로만 취급합니다. 기존 SOL #3의 세부 `status`와 수치는 검토 후 `validity`와 `summary`에 반영하고 원본 앵커를 보존합니다. [SOL #3 항목 예시](/C:/AbandonWare/demo-1/demo-1/src/docs/ops/historical-knowledge-restoration-20261213/sol/sol-03-session-decisions.md:21)
- `current`는 현재 지침과 대조한 재사용 후보, `historical`은 과거 설명 및 감사 조회용, `superseded`는 대체 항목을 가리키는 이력입니다. `retired`는 명시적으로 폐기된 기술, `retracted`는 철회한 변경이나 실험입니다. 자동 추천은 `current`만 대상으로 합니다. `retired`와 `retracted`가 요청 문구나 대상 경로에 일치하면 금지·철회 사유와 출처를 경고로 반환합니다. DuckDuckGo와 Groq API는 경고 대상이며, 토큰 경계가 있는 별칭으로 xAI Grok CLI와 구별합니다. [SOL #3 폐기 결정](/C:/AbandonWare/demo-1/demo-1/src/docs/ops/historical-knowledge-restoration-20261213/sol/sol-03-session-decisions.md:45) · [SOL #3 대량 적재 철회](/C:/AbandonWare/demo-1/demo-1/src/docs/ops/historical-knowledge-restoration-20261213/sol/sol-03-session-decisions.md:109)
- `lookup(query, *, domains=(), paths=(), mode="auto", max_bytes=2048)`는 `{status, warnings, entries}`를 반환합니다. NFKC와 `casefold()`로 질의·별칭을 정규화합니다. 경로 접두사는 디렉터리 경계에서 비교합니다. 점수는 **ID 정확 일치 100 + 별칭의 연속 토큰 일치 40 + 경로 접두사 일치 25 + 도메인 일치 15 + 명시 출처 존재 5**입니다. 항목별 각 조건은 한 번만 합산하고, ID·별칭·경로 중 하나 이상이 일치해야 후보가 됩니다. 동점은 `observedAt` 최신순, 날짜 미상은 마지막, 이후 `id` 오름차순입니다. `mode="audit"`은 다섯 상태를 같은 규칙으로 조회합니다.
- 카탈로그 원본은 최대 **256 KiB**, 조회 결과는 경고 우선으로 최대 **2,048 UTF-8 바이트**입니다. 최종 직렬화한 바이트를 기준으로 항목 전체를 넣거나 건너뜁니다. 누락·손상·버전 불일치는 이유 코드와 빈 결과로 처리합니다. 필수 경고를 전부 담을 수 없으면 경고 초과 상태를 반환하고 자동 추천을 비웁니다.
- 조회는 저장소 기준 상대 경로의 파일 한 개를 읽고 검증한 뒤, 정규화한 인덱스를 프로세스 안에서 재사용합니다. **빈 캐시 Git subprocess 0회**, 네트워크 0회가 계약입니다. 입력 상한 크기에서 새 프로세스의 첫 함수 호출을 측정해 첫 파일 읽기·파싱·조회·직렬화를 포함한 **p95 <15ms**를 통과시킵니다. 프로세스 기동 포함 시간은 따로 측정합니다. 승인된 별도 배치에서 출처를 검수하고 카탈로그 후보를 만들며, 시작 경로에는 Git 전체 이력 순회나 제품 RAG 대량 적재를 넣지 않습니다. 입력 요약의 회귀는 콜드 Git **201→7,672ms**, 60개 섹션 대량 적재의 Jaccard **0.0833**입니다. [SOL #1 반례](/C:/AbandonWare/demo-1/demo-1/src/var/hist-know-restore-20261213/sol1_input.json)

## 3. 진입점별 소유권

| 제안 경로 | 소유 동작 |
|---|---|
| `scripts/dot_tool_pick.py` | 요청과 이미 해석된 도메인·경로를 `lookup()`에 한 번 전달합니다. 구조화된 결과를 컨텍스트 팩에 넘기며 출력 본문에서 역사 지식을 별도로 렌더링하지 않습니다. |
| `scripts/build_codex_context_pack.py` | Codex 컨텍스트 팩의 유일한 렌더러입니다. 전달받은 결과를 재사용하고, 독립 실행에서는 질의가 있을 때만 조회합니다. 항목 ID로 중복을 제거하고 현재 규칙 뒤에 출처를 붙여 표시합니다. |
| `scripts/vibe_preflight.py` | 사전 점검의 기술 상태 경고만 소비합니다. 전달받은 결과가 있으면 재사용합니다. 판단과 차단에는 기존의 유효한 정책을 적용하며 카탈로그 장애는 별도 상태로 표시합니다. |
| `scripts/grokbot_memory_primer.py` | GrokBot 요청에 한해 같은 조회 API로 관련 항목과 경고를 표시합니다. Codex 컨텍스트 팩을 호출하는 의존성은 두지 않습니다. |

임대 경계는 입력의 `codex-harmony-amp-20261213-44e80348`에 따릅니다. 위 네 경로에서 직접 읽기 전용 API를 호출하고 `git_experience_recall.py`, `orch/know.py`, `codex_turn_start_cli.py`는 패치와 진입점 변경 대상에서 제외합니다. 실제 호출 순서와 인자 전달 계약은 구현 전 해당 소유 경로에서 확인해야 합니다. [SOL #1 임대 제약](/C:/AbandonWare/demo-1/demo-1/src/var/hist-know-restore-20261213/sol1_input.json)

## 4. GitHub에 남길 기록의 선별

- **트레일러 계약.** `Decision: <catalog-id> <채택한 판단>`, `Report-Ref: <저장소 상대 경로[:줄]>`, `Metric-Delta: <지표> <기준값> -> <변경값> <단위> <검증 참조>`를 제안합니다. 값은 각각 단일행, 최대 UTF-8 320바이트입니다. 승인된 경로·출처만 허용하고 기존 자격증명 검사를 적용합니다. `codex_git_inspect.py`의 `EXPERIENCE_TRAILERS`에 세 키를 추가해 작성과 조회 계약을 맞춥니다. [트레일러 허용 목록과 값 한도](/C:/AbandonWare/demo-1/demo-1/src/scripts/codex_git_inspect.py:55)
- **귀속과 영수증.** `git_auto_commit_orchestrator.py`에서 검증된 `args.agent`를 `("--agent", args.agent)`로 helper에 전달하도록 파서와 호출부를 맞춥니다. 실제 SHA 영수증은 `taskId`, `agent`, `commits: [sha]`, `acceptanceRef`를 담은 저널 이벤트에 연결합니다. 동일 `(taskId, sha)`는 한 번만 기록합니다. 기존 `--preserve-foreign-staged`와 SHA를 보존하는 사후 오류 분기를 유지하고, SHA가 있는 사후 오류는 링크 정합성을 복구합니다. [helper 인자 및 사후 오류 처리](/C:/AbandonWare/demo-1/demo-1/src/scripts/git_auto_commit_orchestrator.py:178) · [저널 링크 검출 조건](/C:/AbandonWare/demo-1/demo-1/src/docs/ops/historical-knowledge-restoration-20261213/sol/sol-03-session-decisions.md:17)
- **기록 가치 기준.** 추적 대상에 실질 변경이 있고, 출처가 확인된 계약·정책 변경, 재발 방지 결정, 동일 조건에서 검증된 지표 변화 중 하나 이상이 있을 때 해당 트레일러만 붙입니다. 지표는 작업 수락 기준에 명시된 임곗값 또는 판정 경계를 충족해야 합니다. 읽기 전용·재실행·서식 변경·반복 보고는 저널로 남기고 메타데이터 전용 커밋을 만들지 않습니다. 이 기준은 트레일러 생성에 적용하며 기존 커밋 자격 판정은 그대로 사용합니다. 과거 연결 누락은 출처 검증을 거친 카탈로그 항목으로 보완합니다.
- **공유 범위.** `git_shared_context.py`의 `PREFIXES`에 `docs/kb/`, `docs/adr/`, `docs/architecture/`, `docs/portfolio/` 네 접두사를 추가합니다. 기존 `METADATA_EXTENSIONS`가 `.md`와 `.json`을 이미 포함합니다. GitHub 반영에는 기존 승인된 게시 경로를 사용합니다. [공유 경로 및 확장자 상수](/C:/AbandonWare/demo-1/demo-1/src/scripts/git_shared_context.py:40)

구현 수락은 한글 바이트 한도와 폐기 기술 경고, 독립 실행과 전달 실행에서의 중복 삽입 방지, `--agent` 전달과 SHA 복구의 멱등성, 네 접두사의 경계 일치, 콜드 조회 성능을 각각 검사합니다. 이번 작업은 읽기 전용 명세 작성까지 수행했으며, 코드 변경·벤치마크·GitHub 반영은 실행하지 않았습니다.

LOOP_CHECKS: 4/4
