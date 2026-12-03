# DEMO1-CODEX-LONG-LOOP — 오래 걸리는 작업 = codex_loop (2026-11-12)

적용: Codex Desktop 최상위 대화만. `CODEX_LOOP_ID`/`AWX_AUTO_ROUTE_DEPTH`/`DEVIN_SUB_DEPTH`가 있거나 `codex exec` 자식이면 무시하고 직접 작업.

## 원인 및 배경
`codex exec`는 모델이 한 턴을 끝내면 종료되고(보통 4~25분), `auto_route wait --timeout 1500`도 25분이면 끝난다. 이어 줄 장치가 없으면 Desktop은 보고만 남기고 쉰다.

## 루프 실행 절차
여러 단계·수정·"해결해 줘"·"계속"·"몇 시간" 요청은 auto_route 한 번이 아니라 **루프**로 돌린다:
<!-- [HISTORICAL] 고정 180분 및 SOL 6.1 예시는 원문 앵커다. 현행 시작 명령은 아래 참조.
2. `C:\Users\nninn\grokbot-tools\codex-loop\codex_loop.cmd start --goal-file <파일> --budget-min 180 --tag <짧은이름>` (읽기 전용이면 `--sandbox read-only`). 출력의 `loopId`, `supervisorPid`를 채팅에 적는다.
3. 감독기가 SOL 6.1 ultra 레인(codex_dispatch.ps1, -Profile cli, workspace-write)을 턴마다 새로 띄우고, 각 턴 결과의 `LOOP_STATE: DONE|CONTINUE|BLOCKED`를 읽어 DONE/예산/최대 턴까지 이어 간다. 턴 사이 기억은 `var\codex-loop\<loopId>\PROGRESS.md`.
-->
1. 목표·대상·Acceptance(번호 목록)를 UTF-8 파일 `C:\Users\nninn\grokbot-tools\codex-loop\inbox\<yyyyMMdd-HHmmss>.md`로 저장(파일 쓰기 도구 사용).
2. 아래 현행 `start` 명령으로 시작하고 `loopId`, `supervisorPid`를 기록한다.
3. SOL 6.2 (`gpt-6.2-sol`, `ultra`) 레인은 `LOOP_STATE: DONE|CONTINUE|BLOCKED`와 필수 인수 증거를 확인한다. 턴 사이 기록은 `var\codex-loop\<loopId>\PROGRESS.md`에 둔다.
4. 진행 확인: `codex_loop.cmd status <loopId>` (heartbeat.json·STATUS.md). 멈춤: `codex_loop.cmd stop <loopId>`(kill 없음). 감독기가 죽었으면 `codex_loop.cmd resume <loopId>`.
5. Desktop 턴을 끝내야 하면 이 대화에 heartbeat 예약(30분 간격, 루프 끝나면 삭제)을 걸어 `status`를 읽고 DONE/BLOCKED일 때만 알린다. 같은 목표로 루프를 두 개 띄우지 않는다.

## 필수 완료 게이트
- **필수(t9u 2026-11-12):** 사용자가 "완료될 때까지"·"멈추지 말고"·"끝까지"·"90% 이상"·"에이전트/SOL·데빈 N개"를 말하면 Desktop 턴에서 직접 다 하지 말고 목표 전체를 위 1~2로 codex_loop에 넘긴다(필요하면 역할별 루프 여러 개, 파일 겹치지 않게). `auto_route wait`로 25분 막혀 있지 말고 loopId만 받아 heartbeat로 확인.
- **완료 게이트:** 각 필수 사용자 성공 조건에 대응하는 실행 영수증을 먼저 정한다. `--done-cmd`는 그 인수 조건을 검사해야 한다. 공개 검증은 대상 빌드와 동일 요청·실제 모델·설정에 연결한다. `LOOP_CHECKS`와 `--min-pass`는 보조 집계이며 필수 인수 근거가 누락된 경우 결과는 미완료다.
- **금지:** push·force-push·히스토리 재작성(로컬 커밋은 사용자 승인 2026-11-12), 401/403/429 재시도(감독기가 BLOCKED_AUTH로 멈춤), 루프 안에서 다시 위임. sandbox는 dispatcher 기본(maxperm) 유지.

## Desktop 다중 워커 지휘와 루프 책임 (2026-11-19)

다중 Devin·SOL 작업의 상위 Desktop이 종료 책임을 직접 맡으라는 사용자 결정이 적용되는 때에는 위의 전체 목표 위임 문구 대신 [부모 지휘 규칙](DEMO1-CODEX-SUPERVISOR-ORCHESTRATOR.md) §3을 따른다. 기존 `codex_loop`는 장기 작업이나 특정 SOL 역할을 이어가는 데 사용한다. 자식은 자신의 범위와 `--done-cmd`를 검증하며 재위임하지 않는다. 상위 세션이 그 결과를 회수해 남은 작업 배정, 변경 통합, 실제품 확인, 작업 전체 종료를 맡는다.

## 현재 시작 명령과 진척 판정 (2026-11-29)

이 절이 위 실행 절차의 모델과 시작 명령을 갱신한다. `codex_loop.cmd start --goal-file <파일> --done-cmd "<인수 검사>" --tag <짧은이름>`으로 시작한다. 모델·동시 한도는 현재 디스패처 설정에서 확인한다. `--budget-min`은 사용자 요청에 명시 상한이 있을 때만 지정한다. 기본은 `0`이며 완료 조건을 따른다. 읽기 전용이면 `--sandbox read-only`를 전달한다.

단일 인수 환경의 연속성 계약이 있으면 `--progress-task <taskId>`를 사용한다. 감독기는 목표·제약·필수 영수증을 현재 worktree의 `state.md`에 연결하고 최근 근거와 사용한 검사를 기존 `state.json`에 저장한다. 근거가 두 번 연속 그대로면 다른 가설·최소 재현·독립 검토로 전환한다. 새 관측을 얻거나 실행할 가치가 있는 검사가 있으면 같은 ID에서 계속할 수 있다.

Desktop Stop 훅과 체크포인트에 바인딩된 감독기가 같은 `remaining[].nextProbe`를 읽는다. 검사 종류(`source-check`, `focused-test`, `isolated-repro`, `independent-review`), 저장소 상대 `path`, 현재 파일의 `sha256`, 실제 소스의 `selector`를 기록한다. 현재 근거나 실행 가능한 다른 검사가 있으면 계속한다. 오래된 preimage, 사라진 심볼, 앞서 사용한 검사, 같은 근거의 재포장은 재개 근거가 되지 않는다. 읽기 전용 작업자는 결과와 검사 제안을 체크포인트 소유자에게 반환한다. 기존 권한·lease·운영·비밀 보호와 사용자 정지 신호를 먼저 적용한다. 가능한 검사가 소진되면 가설을 정리해 독립 검토로 넘기거나 장애와 재개 조건을 남긴다. DONE은 같은 worktree의 `--done-cmd`와 체크포인트 인수 조건을 모두 충족해야 한다.

압축이나 에이전트 인계에서는 기준 HEAD, 대상 경로와 현재 해시, 기존 run ID, 관측한 사실, 실패한 접근, 남은 인수 항목을 유지한다. 추정은 가설로 표시하고 현재 소스에 다시 대조한다. 영수증이 확인되지 않은 실행은 원 ID를 먼저 조정한다.
