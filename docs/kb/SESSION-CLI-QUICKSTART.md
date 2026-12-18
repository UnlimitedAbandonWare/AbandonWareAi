# Codex 세션 CLI 빠른 시작

## 먼저 볼 운영 카드

1. 단순 작업은 상위 Codex가 처리한다. 여러 역할이 필요할 때만 기존 CLI에
   역할별 작은 handoff를 주고 `--scope-only`를 붙인다. 원문·전체 세션·도구
   목록을 각 워커에게 복제하지 않는다.
2. 조사 워커는 근거, 구현 워커는 담당 파일의 변경, 검수 워커는 반례와 실행
   증거를 반환한다. 상위 심판은 채택·보류·기각을 구분하고 한 응답으로 합친다.
   점수나 DONE만으로 채택하지 않는다.
3. 시작 실패면 지시서 형식·검증 명령·현재 lease를 먼저 확인한다. 결과 파일이
   없으면 완료로 세지 않는다. 인용문과 실제 도구 실패, 파일 언급과 실제 읽기,
   누적 토큰과 해당 기간 사용량을 구분한다.
4. 조사 요청마다 아래 제한된 표본부터 집계하고, 질문을 해결할 증거가 부족할
   때만 범위를 넓힌다. 자동 실행은 세션 읽기 요청 때이며 정기 감시는 추가하지 않는다.

CLI 역할 전달 예시:

```powershell
C:\Users\nninn\grokbot-tools\auto-route\auto_route.cmd route --text-file "<source-file>" --handoff-file "<role-json>" --scope-only --lane codex --access read-only
```

Devin은 `--lane devin`을 사용한다. 수정 역할은 `--access edit`와 명시적인
`--allow` 경로, assignment 안의 해당 역할 `Acceptance:`와 실제 검증 명령이
필요하다. CLI 옵션은 전달 범위를 줄인다. 도구 카탈로그나 파일시스템 권한을
격리했다고 주장하지 않는다. 역할 JSON과 검사 계약은
`C:/Users/nninn/grokbot-tools/auto-route/README.md`에 있다.

## 긴 세션과 여러 기기 사이의 작업 인계

- 압축·모델 전환·기기 전환 전에 기존 작업 저널의 `RESUME.md` 인계 카드에
  확정 목표와 인수 기준, 정본 루트와 Git `HEAD`, 파일별 담당자·lease 식별자와
  SHA-256(수정 전 값, 이미 쓴 파일은 마지막 검증 값), 실행한 검사·결과·근거
  위치, 다음 검사 한 가지를 남긴다. 원문 로그·프롬프트·비밀값은 빼고 해당 역할에
  필요한 요약만 전달한다. 변경 체크포인트는
  `python -B scripts/codex_work_checkpoint.py status --run "<checkpoint-path>"`로 조회한다.
- 재개 후 쓰기 직전에 정본 루트(다른 기기라면 실제 공유 대상 포함), `HEAD`,
  파일 해시를 다시 대조한다. `scripts/agent_scope_lease.py`의 `who`로 현재
  소유권을 보고, lease가 필요한 쓰기는 `verify --task "<task-id>"`로 해당 파일에
  대한 자신의 유효한 lease를 확인한다. 해시가 달라졌거나 소유자·범위·만료를
  확인할 수 없으면 그 파일 쓰기만 `HOLD`로 두고 근거와 재확인 조건을 적는다.
  독립 범위는 계속 진행하고 다른 작업의 lease는 보존한다.
- 실행 quota에 걸리면 현재 레인 계획과 자원 한도를 확인하고 그 실행만 보류한다.
  `python -B scripts/codex_lane_quota.py status --plan "<lane-plan>"`으로 quota를
  조회하며, 파일 소유권은 위 lease 검사로 별도 확인한다. 압축은 대화 문맥을
  줄이는 작업이다. `python -B scripts/codex_context_status.py status --latest --concise`는
  로컬 세션 지표를 보여 준다. 지표로 대상 요청의 진행 상태를 확정할 수 없으면
  `UNKNOWN`으로 기록한다. 요청 상태를 잃었으면 기존 요청·실행의 상태와
  결과 영수증, 체크포인트를 대조하고 중복 실행 여부와 남은 인수 항목을 확인한
  뒤 재개한다. 확인하지 못한 검증은 `NOT_RUN`으로 남긴다.

### 계속성·모델 admission·lane 보호 명령 포인터 (2026-12-16)

- 정확한 작업 상태는 `python -B scripts/work_journal.py status --task "<task-id>" --compact`로 조회한다. `show` action은 없으며 `status`가 정식 계약이다(`scripts/work_journal.py:1313-1325`, `scripts/work_journal.py:1340-1346`). `list --active`와 post-boot 표시는 최대 256행의 bounded projection이므로 전체 open journal 수로 인용하지 않는다. 2026-12-16 직접 inventory는 4,754개 중 380개 `in_progress`였다. close는 lease release와 별도의 opt-in 동작이며, dispatched run에서는 `close ... --no-status-doc`를 사용한다(`scripts/work_journal.py:1381-1382`, `scripts/work_journal.py:1440-1450`).
- Devin 모델 live launch admission의 정본은 저장소 밖 `C:\Users\nninn\grokbot-tools\devin-dispatch\swe21_policy.py`다. launch 직전 예: `python -B C:\Users\nninn\grokbot-tools\devin-dispatch\swe21_policy.py check --model swe-2-1-max --refresh --no-write-alert`; `--refresh`는 cache를 건너뛰고 live catalog/account를 probing한다. `--refresh` 없는 `check`는 유효 캐시가 있으면 cache 결과일 수 있으므로 cached check로 구분하고 live launch admission으로 인용하지 않는다. 창 상태만 필요하면 같은 파일의 `window` 하위 명령을 사용한다. CLI 계약은 `check|window|trace`이고 `check`는 불가 시 exit 78을 반환한다(`C:/Users/nninn/grokbot-tools/devin-dispatch/swe21_policy.py:823-865`). 이 파일이나 캐시를 repo로 복사해 새 정본처럼 취급하지 않는다. catalog/account 불확실, 401/403/429, 유료·cloud·Ultrafast 차단은 재시도나 우회 없이 해당 lane만 보류한다.
- compound 승인 문장의 기본 계약은 여전히 lane-wide `ask-compound`일 수 있다. `--lane-mode`는 opt-in 기능이므로 사용 전에 `python -B scripts/codex_question_classifier.py --help`에 플래그가 있는지, 또는 focused `scripts.test_codex_question_classifier` 통과 영수증이 있는지 확인한다. 지원이 확인되면 `questionUnits[]`/`autoUnits[]`/`blockedUnits[]`와 lane 단위 계속 정보를 사용해 독립 lane만 진행한다. 지원이 없거나 불확실하면 플래그를 발명하지 말고 질문을 수동으로 작은 lane으로 나눈다.
- 활성 diff 보호: `scripts/codex_question_classifier.py`, `scripts/test_codex_question_classifier.py`, 공유 docs처럼 병렬 작업이 잦은 파일은 쓰기 전에 read-only `git diff -- "<path>"`와 현재 SHA-256/lease를 다시 확인한다. foreign hunk를 revert/checkout/reset으로 지우지 않으며, preimage가 바뀌었거나 소유권을 확인할 수 없으면 그 파일만 HOLD로 남기고 독립 파일은 계속한다.
- read-only SOL review의 UAW 함정: `codex_sol_mcp.py`는 review brief를 `read-only`로 만들고 non-shared launch를 직렬화하지만(`C:/Users/nninn/grokbot-tools/codex-sol/codex_sol_mcp.py:130-139`, `:153-161`, `:183-201`), UAW gate의 non-Devin 검사는 scope-like 각 줄만 본다(`C:/Users/nninn/grokbot-tools/uaw-gate/uaw_gate_lib.ps1:143-147`, `:180-184`). 따라서 agent lane의 `SCOPE`/`OWNERSHIP`/허용 파일 줄에는 `UAW*.txt`를 넣지 않는다. 현재 gate에서 `SCOPE: UAW.txt READ-ONLY`는 줄이 `SCOPE`로 시작해 read-only regex에 맞지 않으므로 그대로 `uaw_txt_write`다. 인식되는 예외는 줄 시작의 `READ-ONLY: UAW.txt` 형태 또는 정확한 `(read-only otherwise)`뿐이다(`uaw_gate_lib.ps1:145,183`). 사람/오케스트레이터 소유 UAW 파일을 읽기 참조해야 하면 scope 선언이 아니라 본문 참조로 분리한다.
- Orchestra inbox `status=new`는 전송 완료가 아니다. 수동 move/close와 exact parent-child receipt가 있어야 continuity로 인정하고, `orchestra_resume.py freeze/check`는 입력 지문을 확인할 뿐 recovery를 실행하지 않는다. 2026-12-16 관측에서 160개 inbox row가 `new`였으므로 inbox 존재만으로 인계 완료라고 쓰지 않는다.

### Codex 데스크톱과 Antigravity의 관리형 큐

2026-11-16 운영 전환 결정에 따라 demo-1의 자동 접수 및 모델 실행은 `devin_dispatch.ps1` 단일 관리형 대기열로 통합되었습니다.
현재 설정과 시작 가능량은 `LIVE_STATE.md` §0~2 및 관리형 디스패처의 최신 입장 영수증에서 확인합니다. 계획의 요청 수와 시작 가능량은 별도로 기록합니다.
| 역할 | 배정 | 담당 범위 |
| --- | --- | --- |
| Sol 6.2 첫 세션 | 1 | 설계·우선순위와 인수 기준 확정, 작업별 경로·검증 범위 지정, 큐 관제. |
| Devin 작업자 | 요청된 한도 이내 | 범위가 독립인 탐색·원인 분석·패치·집중 테스트, 파일 해시와 검증 영수증 반환. |
| Sol 6.2 두 번째 세션 | 1 | 독립 반례 검사, 범위·해시·근거 확인, 통합 및 최종 판정. |

20기를 요청한 작업도 실제 시작은 독립 작업 수, 현재 Free 모델·쿨다운, RAM·CPU와
파일 소유권을 적용한 관리형 디스패처가 결정한다. 외부 자동 배정은 기존 `devin_sub`,
`devin_fleet_orchestrate.py` 또는 `agy_fleet`의 관리형 인계를 통해 같은 Devin·Codex
실행 체계로 연결한다. 사용자가 공식 Antigravity 세션에서 Orchestra 인계서를 열고,
받는 쪽은 원래 작업 ID와 인계 신호를 대조한다.
이미 접수된 일은 기존 run ID로 조회한다. `PENDING`은 대기이며, 미관측 상태에서는
기존 ID의 조회를 복구한 뒤에 재배정 여부를 판단한다. 실제 모델은 실행 영수증에서 확인한다.

두 번째 Sol은 통합 대상의 작업 lease가 반납되면 파일 해시와 쓰기 소유권을 재확인한다.
공개 `/chat` 배포는 중앙 검증 티켓 및 예약 새로고침의 영수증으로 확인한다.
UAW와 아카이브는 배경 자료로 사용하고, 현재 권한·실행 상태는 코드와 영수증을 따른다.

### 역할별 스킬 인계

- 상위 세션은 역할을 나눌 때 목표에 맞는 스킬을 골라 역할별 handoff에
  스킬 이름과 확인된 `SKILL.md` 경로, 해당 역할에 적용할 절차, 검증 명령과
  기대 결과를 적는다. 추가 지침이 필요한 경우 그 지침의 경로와 적용 조건도 함께 적는다.
- 실행 레인은 받은 범위에서 필요한 스킬 원문을 세션당 한 번 확인하고 계획에 반영한다.
  문서가 그대로이고 인계에 확인 기록이 있으면 다음 턴에서도 그 기록을 사용한다.
  경로가 없거나 지침이 현재 역할과 충돌하면 상위 세션에 경로·충돌·영향을 남긴다.
  실행 레인은 다시 디스패치하거나 하위 에이전트를 시작하지 않는다.
- Devin 레인은 담당 범위의 변경과 검증 근거를 반환한다. SOL 검수 레인은 기존
  실행 영수증과 파일·명령 근거로 결과를 대조한다. 파일 소유권 확인과 검수 권한은
  역할별로 적용하며, 상위 세션은 대기·실행 중·검증 완료를 구분해 보고한다.


## 세션 읽기 요청을 받았을 때

Windows의 `UserPromptSubmit` 훅은 “최근 코덱스 세션을 읽어줘”처럼 세션 읽기를
직접 요청하면 `SESSION_ANALYSIS` 지시를 주입한다. 작업 에이전트가 아래 두 명령으로
계량한 뒤 결과를 요약한다. “정량 분석은 생략해” 또는
`AWX_SESSION_ANALYSIS_DISABLE=1`이면 자동 지시를 건너뛴다.

```powershell
python -B scripts/codex_session_read_stats.py --days 3 --mode shell-read --max-files 24 --tail-kib 1024 --top 10
python -B scripts/codex_session_friction.py --tool-summary --days 3 --max-files 24 --tail-kib 1024
```

특정 범위는 첫 명령의 `--sessions`, `--since`, `--until`과 둘째 명령의
`--sessions-dir`, `--since`로 지정한다. 둘째 명령의 기본 창은 로컬 달력
날짜로, 첫 명령의 `--days`는 72시간 전을 시작 경계로 계산한다. 명시적인
`--until`이 없으면 상한은 없으며 결과의 `until_utc`는 null이다. 두 분모를 비교할 때
각 명령이 반환한 범위와 집계 대상 수를 함께 적는다.

## 결과 해석

- `shell-read`는 인식된 셸 읽기·검색 구문에 등장한 문서 경로의 근사치다.
  `calls`는 도구 입력별 경로 언급, `occurrences`는 경로 문자열의 출현을 센다.
  파일별 출력 바이트는 문서를 여러 개 언급한 호출에 중복 귀속될 수 있다.
  `totals.out_bytes`는 ID가 유일하게 짝지어진 출력의 UTF-8 바이트 합이다.
  현재 체크아웃에서 존재가 확인된 상대 경로만 이름으로 표시한다. 외부·미확인
  문서는 부모 폴더명 대신 `abs:SKILL.md`, `abs:agents-rules.md` 같은 고정 범주로 집계한다.
  전체 friction 보고서의 이유 값도 알려진 코드만 유지하며 나머지는 `other_reason`으로 센다.
- 토큰은 파일마다 마지막으로 관측한 누적 스냅샷의 합이다. 열린 파일 수와
  스냅샷이 있는 파일 수를 함께 적는다. 잘린 접두부, 깨진 레코드, 짝이 없는
  호출·출력이 있으면 해당 표본의 수치가 불완전하다고 표시한다.
- `--tool-summary`의 `commands`는 완료 셸 이벤트 수다. `toolFamilies`로
  호출·실패·시간을 보고, `knownScriptMentions`로 현재 체크아웃에 존재하는
  스크립트의 언급과 반복 지점을 찾는다. 한 명령이 여러 스크립트를 언급할 수 있다.
- `mcpToolFamilies`는 별도로 기록된 완료 MCP 이벤트를 유형별로 센다. 래퍼
  내부나 훅에서 발생한 호출은 별도 이벤트가 있을 때 집계된다. 모든 결과에서
  로그 원문, 명령 인수, 세션 식별자와 미분류 MCP 이름을 제외한다.
- `desktopProjection`은 읽은 구간의 Desktop 표시용 레코드를 센다. `files`는
  해당 형식이 관측된 파일 수다. 명령과 MCP의 `recorded` 중 `completed`와
  `failed`에 들지 않은 레코드는 상태 미확정이다. 같은 실행의 이벤트 원본과
  표시용 레코드가 함께 있을 수 있으므로 두 수치를 더하지 않는다.

## 소스 작업과 도구 선택

- 소스 수정은 `rg`로 대상과 호출 경로를 확인하고 소유권·체크포인트를 확보한다.
  Desktop이 `SOURCE_BROWSER`를 전달하면 수정 전에 영향을 받는 로컬 화면을
  Browser 도구로 열고, 같은 화면에서 변경 후 동작을 확인한다. 브라우저 연결이
  끊겼다면 상태를 기록하고 기존 소스 게이트와 집중 검사를 계속 적용한다.
- 유지 우선순위는 호출 빈도, 반복 실패, 해당 작업의 인수 조건을 기준으로 정한다.
  호출 빈도가 낮아도 소스 쓰기·결과 검증의 필수 도구는 우선한다. 브라우저 품질
  캠페인과 서버 추적 요약은 해당 화면이나 서버 장애를 조사할 때 실행한다.
- 공개 `/chat` 모델·RAG 변경은 같은 질문과 실제 응답 모델로 가상 브라우저에서
  기준선과 후보를 비교한다. 대기 문구와 첫 답변 본문 시간, 공급자 첫 응답,
  전체 완료 시간은 각각 기록한다. 근거가 필요한 케이스는 답변 주장과 연결된
  출처를 확인한다. 새 브라우저, 저장된 사용자·세션, 관리자 기본값 경로는
  현재 릴리스와 연결된 증거로 인수한다.
- 첨부 검증 실패는 같은 요청의 판정 모델, HTTP 결과, 최종 보류 사유를 함께
  대조한다. 답변에 근거가 없을 때에는 제공된 문서가 해당 정보의 부재를 직접
  명시하는지 확인하고, 예산 질문에서는 추정 금액이 나오지 않는지 검사한다.
  장기 기억은 새 대화의 동일 사용자 회상, 별도 사용자 격리, 사용 중지와 삭제를
  확인한다. 폴백은 공개 브라우저 기본 경로와 같은 배포 파일로 띄운 격리 환경에서
  대체 공급자의 실제 응답과 해당 대화 추적이 일치할 때 PASS로 기록한다.
- 후보 도구는 같은 입력에서 성공 건수와 분모, 실패 이유, 실행 시간, 재시도를
  기존 경로와 비교한다. 동일 조건의 근거와 작업 인수 결과를 함께 남긴다.
  브라우저 영수증에는 실제 탭, 로컬 HTTP, 합성 테스트 중 관측한 범위를 적는다.

## 확인된 참조만 열기

- 도구 이름·인수 오류: `C:/Users/nninn/grokbot-tools/jev-tool-router/TOOL_CALL_GUIDE.md`.
- CLI 역할 전달·재검수: `C:/Users/nninn/grokbot-tools/auto-route/README.md`,
  `C:/Users/nninn/grokbot-tools/devin-sub/README.md`.
- 수정 소유권: `scripts/agent_scope_lease.py`, `__patch_drop__/source_edit_session.ps1`.
- 종료 검사: `scripts/rulecheck/run.py --files "<changed-files>" --enforce`.
- 자동 계량: `.agents/skills/session-evidence-analysis/SKILL.md`.

2026-11-13 확인 시 예전 라우팅 표와 RULECHECK 문서의 작업 트리 경로가 없었다.
#### 규칙 또는 스킬 경로가 없을 때

1. handoff에 지정된 경로를 `Test-Path -LiteralPath "<path>"`로 확인한다.
   같은 문서의 확인 기록은 경로와 파일 해시가 일치하는 다음 턴에 재사용한다.
2. 작업 트리에 없는 저장소 문서가 현재 역할에서 열람 가능하면
   `git cat-file -e 'HEAD:<저장소 상대 경로>'`로 확인한다. 종료 코드가 0이면
   `git show 'HEAD:<저장소 상대 경로>'`로 그 문서만 참고하고 `HEAD`의 사본임을 기록한다.
3. 현재 적용해야 할 지침을 확인할 수 없거나 경로 열람이 금지된 경우, 경로와
   영향받는 단계를 상위 세션에 남긴다. 독립된 확인은 계속하고, 해당 단계는
   필요한 지침을 확인할 때까지 보류한다.

## 이번 표본에서 확인한 반복 지점

2026-11-13 최종 소스 실행의 24개 표본에서 완료 명령 899건 중 비영(실패)
상태는 115건, 연속 반복 스크립트 언급 추가 건수는 31건이었다. 12개 파일은
끝 1MiB만 읽었다. 따라서 12.8%는 이 표본의 명령 상태 비율이며 전체 세션의
실패율이나 모델 품질 점수가 아니다. `rg`의 검색 결과 없음(exit 1)도 포함될 수 있다.
집계·범위 원본은 `data/agent-handoff/uaw-session-orchestration-20261113-parent/session-friction.json`.

이번 실제 경로에서는 작은 handoff의 길이 제한, 쓰기 경로 누락, 검증 명령 누락,
기존 소유자 lease, 검수 지시서의 READ-ONLY 형식이 순서대로 걸렸다. 이 항목을
먼저 확인하면 문서 전체를 다시 찾는 일을 줄일 수 있다. Devin의 토큰 과다계상
단정과 스코프 격리 보장 제안은 독립 검수에서 그대로 채택되지 않았다.

명령 실패가 옵션 오류로 모이면 실제 CLI 계약에서 인수를 확인한다. 셸 읽기나
Git에서 권한·경로 오류가 반복되면 같은 명령을 되풀이하기 전에 대상 파일의
존재와 접근 경계를 확인한다. 관찰 결과와 재현에 성공한 원인을 구분해 적는다.

## 세션을 재사용 가능한 근거로 정제하기

기존 `scripts/tool_learning_rag.py`와 로컬 분석 산출물을 사용한다. 전체 기록을
새로 수집하거나 서비스를 추가하기 전에 위의 제한 표본에서 원인 하나를 고른다.

1. **원본과 분석을 구분한다.** manifest의 `key`가 같은 자료를 다시 분석해도
   독립 근거가 늘어난 것은 아니다. `merge_lessons`의 `n_sessions`는 원본 키 수,
   `n_analysis_runs`는 분석 이력 수다. `sessions`와 `sources`에는 분석 이력을
   보존한다. 키 없는 예전 자료는 분석 이력에 보존한다. `n_reporting_sources`에는
   원본 키와 근거를 보고한 완료 분석만 센다. `n_failed_analysis_runs`는 실패 분석을
   따로 센다. `confidence`는 보고 점수 중 최대 0.8의 참고값이며 반복으로 합산하지 않는다.
2. **문제에서 검증까지 연결한다.** 카드 하나에 목표, 최초 실패 경계, 가설,
   시도, 수정, 실행한 검사와 결과, 반례, 적용 조건을 적는다. 사용자 판단과
   AI 구현 및 독립 검증을 각각 구분한다. 기존 예시는
   `var/session-pattern-assets-20261113/session-card.template.json`과
   `SESSION_PATTERN_GUIDE.md`이며, 과거 관찰을 현재 증거로 승격하지 않는다.
3. **성공 판정을 분리한다.** `DONE`, 종료 코드 0, 검색 점수만으로 개선을
   인정하지 않는다. 실패 교훈은 회피 규칙이나 후보로 보존하고, 검증 명령과
   실제 결과가 연결된 수정만 검증된 사례로 표시한다. 근거가 없으면 `NOT_RUN`이다.
4. **적용 전에 반례를 실행한다.** 원본 재분석, 별도 원본, 키 없는 예전 기록,
   분석 이력 보존은 아래 오프라인 검사로 확인한다. 실패 분석만 있는 교훈은 기록에
   남고 검색 후보가 되지 않는다. 근거 필드가 없는 예전 추천 청크와 질의에 일치하는
   토큰이 없는 청크도 결과에서 제외한다. 기존 기저율 청크는 `basis=base-rate`로 표시한다.
5. **설명할 수 있는 결과를 남긴다.** 면접용 설명은 “문제 → 내 판단 → AI에
   맡긴 부분 → 검증 → 남은 한계”로 쓴다. 자료량, 누적 토큰, 비용 할인,
   복잡성만으로 개발 역량·모델 품질·인지 향상을 입증했다고 말하지 않는다.

```powershell
python -X utf8 -B scripts/test_tool_learning_rag.py
```

이 검사는 합성 자료만 사용한다. 집계 수정은 다음 `aggregate` 또는 `grow` 실행에 반영된다.

실행 여부는 `codex_session_review_audit.py` v2의 `reviewBridge.calls`에서 구조화된
완료 이벤트로 확인한다. `references`는 호출을 언급한 기록이다. `coverage`는
파일에서 읽을 수 있었던 범위를 나타낸다. 잘린 기록의 미관측은 미사용으로 해석하지 않는다.

메모리 효과 비교는 `devin_accuracy_eval.py`에서 `track: memory`로 준비한다.
모델·프롬프트·가중치는 고정하고 메모리 corpus 해시만 바꾼다. 고정 문항으로
유효 기억 보존(`retention`), 최신 근거로 정정(`correction`), 근거 부족 시 유보
(`unsupported`), 다른 소유자 자료 배제(`wrong-owner`)를 센다. `cohortSha256`으로
문항·출처 그룹·기준 근거가 동일한지 확인하고 `scoredCases`와 `totalCases`를 함께 본다.
`accuracyEvidence`의 하한은 표본의 독립성과 대표성을 검증하기 전까지 조건부 수치다.
