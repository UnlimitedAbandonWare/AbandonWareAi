[CODEX GPT-6.2-SOL SUCCESS] Session: C:\AbandonWare\demo-1\demo-1\src\data\agent-handoff\agy-codex\20261213-082937-exec-hf29niqg

--- Output ---
# AbandonWareAi GitHub 이력 발굴 보고서

7~8월 사이드 브랜치에서 `/chat` 인용 보존, 답변 후처리, 근거 UI, 로컬 LLM 폴백의 구현 흔적이 확인된다. 현재 경로에 맞춰 검토할 우선 후보는 **최종 응답 복구 시 인용 보존**과 **로컬 LLM 폴백 라우팅**이다. 두 후보의 활성 AI recall 색인·로딩 여부는 허용된 두 입력으로 확인할 수 없다. [이력 스냅샷](<C:/AbandonWare/demo-1/demo-1/src/var/hist-know-restore-20261213/sol2_input.json>)

## 1. 2026년 6~10월 개발 이력

스냅샷의 기준은 HEAD `7491f893ca8c`, `originMain` `1dc7f554accc2`, `localMain` `b6ec55d147f7`이며, 집계에 잡힌 ref는 106개다. `inHead`는 이 스냅샷의 HEAD 도달성을 뜻한다. 전체 브랜치 월별 집계는 6~10월 **629건**이고, 별도 집계인 **`mayToOctSignalTotal`은 540건**이다. 월별 신호 상세는 9~10월 **220건(HEAD 포함 216건, side-only 4건)**만 제공된다. 나머지 **320건**의 월별 배분과 HEAD 도달성은 확인할 수 없다. [이력 스냅샷](<C:/AbandonWare/demo-1/demo-1/src/var/hist-know-restore-20261213/sol2_input.json>)

| 월 | 전체 브랜치 집계 | 확인된 개발 흐름 |
|---|---:|---|
| 6월 | 7 | 월별 건수만 제공된다. 기능별 변화와 side-only 건수는 미확인이다. |
| 7월 | 67 | 17일 앙상블 후처리·평가 무결성 기준선, 23일 삼자 판정 기준선, 24일 채팅 콘솔 근거 레일, 27일 최종 응답 복구의 인용 보존, 29~31일 S8 출력 계약·부정문 오버라이드 방어·후처리 soak 보고서가 이어진다. |
| 8월 | 42 | 1일 데스크톱 GPU 고정·모델 벤치마크, 3일 로컬 LLM 폴백 라우팅 강화, 4일 디버그 의도 분류 범위 제한, 8일 요청 외 레거시 감사 차단이 확인된다. |
| 9월 | 410 | 신호 164건 중 HEAD 포함 162건, side-only 2건이다. 23일 소스 아카이브, 27일 작업 트리 스냅샷과 배치 실패 탐침, 30일 Jev v2 반례 테스트가 확인된다. side-only 두 건은 29일 Cline의 인덱스 `8d2dc10d61`과 미추적 파일 `8b7bfb4d0a` 체크포인트다. |
| 10월 | 103 | 신호 56건 중 HEAD 포함 54건, side-only 2건이다. side-only 두 건의 SHA는 제공되지 않는다. 3일 Cline 브랜치 표본은 별도로 확인되며, 26일 HEAD 표본은 릴리스·스크립트 테스트 가속에 집중된다. `c0e11b6b6a`의 제목에는 51초→30초가 기록돼 있다. |

필터에 걸린 사이드 브랜치는 **32개**다. 아래 `unique`는 입력이 브랜치별로 제공한 수치다. 두 아카이브의 `b2eaba46`처럼 여러 브랜치가 같은 커밋 표본을 공유하므로 브랜치별 수치를 합산해 고유 커밋 총량을 산출할 수 없다. 현재 코드에 같은 기능이 다른 커밋으로 들어왔는지, GitHub PR이 병합됐는지는 확인되지 않았다. [이력 스냅샷](<C:/AbandonWare/demo-1/demo-1/src/var/hist-know-restore-20261213/sol2_input.json>)

## 2. Rationale 원장과 기본 비활성 설정 감사

- **`refs/heads/rationale/ledger`**에 파싱된 레코드는 **597건**, 명시적 근거는 **86건**, 추론 근거는 **511건**이다. 유형별로 백업 318건, 커밋 273건, 디스패치 4건, 편집 1건, 설정 1건이다. 9월 27일 추론 표본은 `why`에 커밋 제목을 사실상 반복한다. 이 표본은 변경 이력 탐색에 쓸 수 있고, 작성자가 직접 밝힌 의사결정 근거로 인용하기에는 부족하다. [이력 스냅샷](<C:/AbandonWare/demo-1/demo-1/src/var/hist-know-restore-20261213/sol2_input.json>)
- **`refs/notes/rationale`**에는 **273개 노트**가 집계됐다. 원장의 커밋 유형 레코드 수도 273건이다. 검증기 명세는 원장 JSON·MD 짝과 스키마·ID, `scan_clean`, 노트 ID와 대상 커밋의 양방향 대응, 로컬 저장소 `synced`와 원장 포함 여부의 양방향 일치, 중복 ID를 검사하도록 정의한다. 이번에는 명세와 초기 함수만 읽었으므로 실제 일대일 대응과 검증 통과 여부는 미확인이다. [이력 스냅샷](<C:/AbandonWare/demo-1/demo-1/src/var/hist-know-restore-20261213/sol2_input.json>) · [검증기 명세](<C:/AbandonWare/demo-1/demo-1/src/scripts/rationale_hub/ledger_verify.py:4>)
- **`main/resources/application.yml`의 기본 `false` 항목 79개**와 **`@ConditionalOnProperty` 209개**는 서로 다른 집계다. 표본에는 Focus Memory 로컬 경로, Prompt Context Refiner, Neo4j 검색, KG Anchor Map, GraphDB 학습과 함께 SSL·헬스체크·관리자 토큰·레거시 허용 정책도 섞여 있다. `ONNX_ENABLED`는 표본에서 214·223행에 반복된다. 활성 프로필의 설정값, 빈 로딩, 두 집계의 대응 관계는 확인되지 않았다. [이력 스냅샷](<C:/AbandonWare/demo-1/demo-1/src/var/hist-know-restore-20261213/sol2_input.json>)

## 3. 주요 산출물의 현재 유효성

`IMMEDIATE_REUSE`는 입력에서 확인 가능한 이력 자료의 재사용에 적용했다. `ADAPT_FOR_CURRENT`는 현재 제품 경로와 대조해 구현이나 회귀 시나리오를 적용할 후보, `NEEDS_VERIFICATION`은 적용 판단 전에 구현이나 실행 근거가 필요한 항목이다.

| 상태 | 산출물과 판정 근거 |
|---|---|
| `IMMEDIATE_REUSE` | **Rationale의 명시적 근거 86건과 notes 경로**를 이력 탐색에 활용할 수 있다. 추론 511건은 출처 표시를 유지해 검색 단서로 활용한다. 개별 노트의 대응은 검증 대상이다. |
| `ADAPT_FOR_CURRENT` | **`codex/conversation-first-chat-console`** · 7/24 · `unique=17` · `a76896fa`. 데스크톱 근거 레일의 표시 범위를 현재 `/chat` 근거 UI에 대조할 가치가 있다. `codex/chat-crlf-closure-audit`도 같은 표본을 제시한다. |
| `ADAPT_FOR_CURRENT` | **`codex/chat-citation-continuity-owned-v2`** · 7/27 · `unique=3` · `b80aca05`. 최종 응답 복구 시 인용을 보존하는 동작을 현행 복구 경로의 회귀 사례로 사용할 수 있다. |
| `ADAPT_FOR_CURRENT` | **`codex/global-prompt-postprocess-20260729`** · 7/30 · `unique=14` · `fabe35af`. 기만적 부정문 오버라이드 차단을 현재 후처리에 대조한다. S8의 명시적 출력 계약 `63ba6081`과 후처리 soak 보고서 `997e7aef`도 함께 살펴볼 근거다. |
| `ADAPT_FOR_CURRENT` | **`codex/local-llm-fallback`** · 8/3 · `unique=15` · `7d3978c2`. 현재 공급자 우선순위와 폴백 진입 조건에 라우팅 보강을 대조한다. `codex/local-llm-owner-repair`가 같은 표본을 공유한다. |
| `ADAPT_FOR_CURRENT` | **`codex/source-edit-probe-v2`** · 8/8 · `unique=23` · `4353e54a`. 요청하지 않은 레거시 감사가 시작되는 사례를 현행 소스 편집 도구의 회귀 사례로 활용할 수 있다. |
| `NEEDS_VERIFICATION` | **`codex/ensemble-postprocess-baseline`** · 7/17 · `unique=9` · `08653a42`. 직접 확인되는 표본은 컴파일 비교 기록이다. 같은 표본을 공유하는 S7 통합·런타임 관측 브랜치의 코드와 실제 호출 경로는 미확인이다. |
| `NEEDS_VERIFICATION` | **`codex/desktop-local-model-benchmark-v2`** · 8/1 · `unique=1` · `46215ac9`. GPU 고정·벤치마크 구현 제목은 확인된다. 수치 결과와 현재 장치·모델 재현성은 미확인이다. |
| `NEEDS_VERIFICATION` | **Focus Memory, Prompt Context Refiner, Neo4j/KG 검색, GraphDB 수동 학습**. 기본 비활성 설정은 확인된다. 개별 구현, 설정과 빈의 연결, 런타임 활성 여부는 미확인이다. |
| `CONFLICT_OR_OBSOLETE` | **`archive/main-old`** · 9/23 · `unique=2` · `b2eaba46`. 당시 소스 스냅샷은 이력 참조로 보존하고, 현재 소스 전체를 복원하는 후보에서는 제외한다. `archive/main-20260923-b2eaba46`도 같은 표본을 제시한다. |
| `FAILURE_LESSON_PRESERVE` | **Jev v2 반례 `4150b2822f`와 배치 실패 탐침 `16db7e774a`**. Jev 커밋 제목에는 11개 green과 2개 고정 RED가 기록된다. 현재 통과 여부를 판단할 수 없으므로 반례의 의도와 실패 재현 단서를 보존한다. Cline 체크포인트는 당시 작업 상태를 복원할 때 참조할 수 있다. |

표의 판정은 스냅샷의 브랜치·커밋 제목·설정 표본에 근거한다. [이력 스냅샷](<C:/AbandonWare/demo-1/demo-1/src/var/hist-know-restore-20261213/sol2_input.json>)

## 4. 활성 AI recall 누락 조사 후보

**구현 흔적이 있는 조사 후보**는 인용 보존 `b80aca05`, 후처리 오버라이드 차단 `fabe35af`, 채팅 근거 레일 `a76896fa`, 로컬 폴백 `7d3978c2`, GPU 고정·벤치마크 `46215ac9`, 레거시 감사 차단 `4353e54a`다. Rationale 원장·노트도 기존 의사결정 근거의 색인 후보에 해당한다. **현재 미색인·미로딩으로 확정된 기능은 없다.** 확정에는 각 커밋이나 대응 기능명이 활성 색인에 들어 있는지, 동일 항목이 실제 recall 요청에서 반환되는지에 대한 증거가 필요하다. Focus Memory와 Prompt Context Refiner의 `false` 기본값은 기능 조사 단서로 남긴다. [이력 스냅샷](<C:/AbandonWare/demo-1/demo-1/src/var/hist-know-restore-20261213/sol2_input.json>)

LOOP_CHECKS: 4/4
