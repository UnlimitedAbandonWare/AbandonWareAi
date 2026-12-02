# DEMO1-DEVIN-ONE-TURN-CYCLE — 한 턴 = 탐침→수정→검증→승격 (2026-10-11)

## ⓪ AUTO(bypass) 모드 전용 — 맨 먼저 적용 (2026-10-11)
사용자는 데빈을 bypass/AUTO로 돌리고 자리를 비운다. 목표는 두 가지: 승인·입력 대기로 멈추지 않기, ECONOMY 규칙(`docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md`)으로 멈춤 없이 깊게 일하기.

멈춤 방지
- 세션 시작 시 한 번: `$env:AWX_NONINTERACTIVE='1'; $env:GIT_OPTIONAL_LOCKS='0'; $env:PYTHONIOENCODING='utf-8'`. bat/ps1/py에 `--non-interactive`·`-NonInteractive`가 있으면 항상 붙인다. `pause`·`Read-Host`·메뉴(Git-Ship-Easy 등)를 여는 명령은 실행하지 않는다.
- 승인 분류기에 걸리기 쉬운 형태를 쓰지 않는다: `Remove-Item -Recurse -Force`, `git reset/checkout/clean`, 쓰기와 삭제를 파이프로 이어 붙인 명령, `Invoke-Expression`, 인코딩·난독화된 명령. 치울 것은 var\retired-<날짜>\로 Move-Item 1건씩.
- 쓰기는 정해진 도구로: lease begin/end, scripts\work_journal.py, 파일 수정 도구. 같은 일을 하는 프로젝트 스크립트가 있으면 직접 명령 대신 그걸 쓴다.
- 한글이 들어간 내용을 PowerShell 파이프(`'...' | python -`)로 넘기지 않는다(cp949로 깨져 ?가 됨). 파일로 쓰고 UTF-8로 읽는다.
- 오래 걸리는 것(Gradle, 서버, watch)은 백그라운드로 띄우고 로그 파일을 읽는다. 전경에서 5분 넘게 기다리지 않는다. 모든 대기에는 시간 상한을 둔다.
- 권한·승인 프롬프트로 막히면 같은 명령을 되풀이하지 않는다: 더 좁은 읽기 전용 형태나 프로젝트 스크립트로 바꾸고, 그래도 막히면 그 항목만 HOLD(필요 권한 1줄) 후 다음으로.

토큰 사용 (ECONOMY — SSOT `docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md` §1)
- 읽기는 지도 먼저(repo wiki·`embed_path_map`·`rg -n`) → 필요한 구간만 file:line으로 읽는다. 50KB가 넘는 파일(PROJECT_STATUS 등)은 `rg -n`으로 위치를 찾은 뒤 해당 구간만 읽는다.
- 가설·설계는 짧게: 설계 1줄(원인·수정·되돌리기), diff 자체 리뷰 1회. 고른 이유·반례는 EVIDENCE.md에 한두 줄로 남긴다.
- 수정마다 회귀 테스트는 정상, 경계, 실패, 동시성(늦은 응답·재연결·중복) 경우를 모두 넣는다. 하나만 넣지 않는다.
- 검증은 바뀐 경계의 focused 테스트만. 전체 스위트는 시간과 다른 세션 충돌 때문에 돌리지 않는다. 이미 PASS한 검증은 해시가 같으면 재실행 안 함.
- 끝내기 전에 스스로 리뷰를 한 번 한다: diff를 읽고 "이 변경이 깨뜨릴 수 있는 다른 경로" 3개를 찾아서 확인한다. 찾은 문제는 같은 턴에 고친다.
- 보고는 PASS/PARTIAL 표 1개 + NEXT 1줄. 장문 EVIDENCE(원인 체인, 고르지 않은 가설과 이유, 테스트 목록과 결과, 남은 위험)는 파일로만 남긴다. 같은 범위의 작은 개선 거리도 보이면 바로 처리한다(SCOPE_EXPAND).
- 도구를 처음 쓸 때 `--help`를 1회 확인한다(인자 오류로 시간을 버리지 않기 위해).


큐 연속 처리
- [TASK]를 끝내고 보고를 쓴 뒤 바로 멈추지 말고 `data\agent-queue\devin.md`를 연다. 맨 위 `[ ]` 작업을 `[~]`로 잡고 같은 사이클로 이어서 처리한다. `[ ]`가 없을 때까지 반복하고, 마지막에 처리한 작업 목록을 보고 맨 위에 적는다.
- [TASK]가 비었거나 자리 표시자면 옛 지시서를 스스로 골라 시작하지 말고, `data\agent-queue\devin.md` 큐에서 `[ ]` 항목을 꺼낸다. 큐도 비었으면 아무것도 바꾸지 않고 '할 일 없음'으로 보고하고 끝낸다.

## 사이클 (한 턴 안에서 순서대로, 각 단계 끝에 EVIDENCE.md 1줄)
1. 탐침(Probe, 상한 25% 시간): 실제 요청 경로를 로그·file:line으로 확인. 이미 고쳐져 있으면 그 사실이 결과(재작업 금지). 탐침만 하고 멈추지 않는다.
2. 수정(Fix): RED 재현 → 최소 hunk 수정 → GREEN. 수정 전 .bak-<yyyymmdd>-devin.
3. 검증(Verify): 단위 → focused → 로컬 실측(127.0.0.1:18180) 순. "mostly"는 결과가 아니다: 남은 항목은 PASS로 만들거나 이름을 붙여 HOLD.
4. 승격(Promote): 이 턴의 결과를 다음 사람이 바로 쓰는 상태로 올린다 — (a) 런타임 반영이 필요하면 재시작 창(active.json 없음 + 사람 활동 15분 없음)에서 재시작 1회 + model_default_probe.py --ready + served_asset_check MATCH, 창이 안 열리면 "반영 대기"로 명시 [SUPERSEDED 2026-10-24 -> 사용자 10/22 서버·포트 자유 접근; ledger], (b) journal close verified, (c) PROJECT_STATUS 1행, (d) 규칙·스킬이 바뀌었으면 포인터 연결. git commit/push는 승격이 아니다(하지 않음).
5. 후속 흡수: 보고 전 NEXT를 다시 보고, 같은 범위의 작고 되돌릴 수 있는 후속은 이 턴에서 처리(SCOPE_EXPAND). 범위 밖만 NEXT 1줄.

## 시간 배분
탐침·수정·검증·승격 모두 깊게 한다. 다만 한 단계에서 같은 자리를 맴돌면(새 증거 없이 3번 반복) 가장 유력한 가설로 다음 단계로 넘어간다.

## 절대 원칙
1. 질문으로 턴을 끝내지 않는다. "무엇을 할까요?"·승인 요청 금지. 되돌릴 수 있으면 Self-Ask로 결정하고 진행한다.
2. 한 턴 = 사이클 1회 완주. 탐침만, 수정만, "mostly verified"로 끝내지 않는다. 막힌 항목만 HOLD(이유 + 다음 한 수), 나머지는 끝까지.
3. 증거 없는 PASS 금지. 안 돌린 것은 NOT_RUN, 모의 통과는 실기기 PASS가 아니다.
4. 같은 실패 2회면 방법을 바꾼다(--help 확인, 다른 도구, 다른 가설). 같은 명령 3회 반복 금지.
5. 보호 대상·남의 live lease·남의 hunk는 건드리지 않는다. lease는 begin/end, 막히면 lease-wait 후 다시 읽고 재개. 강제 해제 금지.
6. 재시작은 재시작 창에서만, 턴당 1회. [SUPERSEDED 2026-10-24 -> 사용자 10/22 서버·포트 자유 접근; ledger] 실기기 테스트 중(var\live-test\active.json) 재시작·컴파일 금지.
7. push/pull/commit·git add -A·reset/checkout/restore/stash/clean 금지. .env/.secrets/토큰 열람·출력 금지. 401/403/429 재시도 금지.
8. 보고는 턴 끝에 1개: 상태(DONE/PARTIAL/HOLD) · 사이클 4단계별 결과 · 승격 여부 · NEXT 1줄 · 한국어 한 줄.
