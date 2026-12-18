# DEMO1-CODEX-LONG-LOOP — Desktop 장기 실행

적용: Codex Desktop 최상위 대화만. `CODEX_LOOP_ID`/`AWX_AUTO_ROUTE_DEPTH`/`DEVIN_SUB_DEPTH`가 있거나 `codex exec` 자식이면 무시하고 직접 작업.

## 실행 경로 선택

- 짧은 작업은 현재 턴에서 수정과 검증을 완료한다. 복합 작업은 상위 Desktop이 [부모 지휘 규칙](DEMO1-CODEX-SUPERVISOR-ORCHESTRATOR.md#3-결과-회수부터-부모-종료까지-2026-11-19-사용자-결정)에 따라 하나의 상태 파일, 필수 검사와 영수증, 실행 ID를 먼저 고정한다. 신뢰 검토가 끝난 Stop 훅을 사용하는 경우 해당 턴을 상태 파일에 바인딩한다. 훅 상태가 확인되지 않으면 현재 턴에서 직접 검증을 이어 가거나 기존 관리 감독기를 사용한다.
- 사용자 요청으로 등록된 네이티브 Goal은 설치된 클라이언트에서 기능과 스레드 상태가 확인되고, 여러 턴에 걸칠 결과·검증·중단 기준이 있는 경우에 사용한다. 같은 Goal과 인수 계약을 이어 간다. 일반 복합 작업은 현재 턴의 게이트를 우선 사용하며, 별도 프로세스에서 지속할 필요가 있는 경우에만 기존 감독기를 사용한다. 같은 범위를 실행하는 감독기는 하나만 유지한다. [Goal 등록 규칙](DEMO1-CODEX-GOAL-INTAKE-CONTINUE.md)
- 단일 `codex exec`는 첫 턴의 종료에서 반환한다. `auto_route wait` 제한은 상태 조회의 대기 창이다. 대기 창 만료 후 원 실행 ID의 상태를 다시 확인한다. 진행 시간은 실제로 남은 인수 조건, 관측된 진척, 사용자 상한에 따라 사용한다. 경과 시간이나 진행 알림만으로 최종 답변을 선택하지 않는다.
- 기존 승인 범위의 다음 가역 작업이 남으면 현재 소유자가 바로 진행한다. 결과나 소유권이 달라진 지점에서 간단히 알리고 계속한다. 비용·운영·권한·비가역 작업의 승인 경계는 해당 항목에 적용하며 독립 항목을 진행한다.

## 루프 실행 절차

1. 목표·대상·Acceptance(번호 목록)를 UTF-8 파일 `C:\Users\nninn\grokbot-tools\codex-loop\inbox\<yyyyMMdd-HHmmss>.md`로 저장(파일 쓰기 도구 사용).
2. `codex_loop.cmd start --goal-file <파일> --done-cmd "<인수 검사>" --tag <짧은이름>`으로 시작하고 `loopId`, `supervisorPid`를 기록한다. 모델·동시 한도는 현재 디스패처 설정을 따른다. `--budget-min`은 명시된 사용자 상한이 있을 때 지정한다. 기본은 `0`이며 완료 조건을 따른다. 읽기 전용 작업에는 `--sandbox read-only`를 전달한다.
3. SOL 6.2 (`gpt-6.2-sol`, `ultra`) 레인은 `LOOP_STATE: DONE|CONTINUE|BLOCKED`와 필수 인수 증거를 확인한다. 턴 사이 기록은 `var\codex-loop\<loopId>\PROGRESS.md`에 둔다.
4. 진행 확인: `codex_loop.cmd status <loopId>` (heartbeat.json·STATUS.md). 멈춤: `codex_loop.cmd stop <loopId>`(kill 없음). 감독기가 죽었으면 `codex_loop.cmd resume <loopId>`.
5. 상위 세션은 실제 heartbeat와 반환 영수증을 확인하고 다음 독립 검사를 진행한다. 턴 밖의 확인은 설치된 예약 경로에 실제 등록 영수증이 있을 때 사용한다.

## 필수 완료 게이트
- **완료 게이트:** 각 필수 사용자 성공 조건에 대응하는 실행 영수증을 먼저 정한다. `--done-cmd`는 그 인수 조건을 검사해야 한다. 공개 검증은 대상 빌드와 동일 요청·실제 모델·설정에 연결한다. `LOOP_CHECKS`와 `--min-pass`는 보조 집계이며 필수 인수 근거가 누락된 경우 결과는 미완료다.
- **금지:** push·force-push·히스토리 재작성(로컬 커밋은 사용자 승인 2026-11-12), 401/403/429 재시도(감독기가 BLOCKED_AUTH로 멈춤), 루프 안에서 다시 위임. sandbox 인자를 생략하면 `codex_loop.py:1228`대로 `workspace-write`가 기본이다. `--sandbox default`는 dispatcher에 `-Sandbox`를 넘기지 않아 dispatcher 기본(maxperm)에 위임하고(`codex_loop.py:267-268`), 읽기 전용 작업에서는 시작 절차 2의 `--sandbox read-only` 지정이 우선한다.

## 진척 판정

Desktop 완료 게이트에 등록한 연속성 계약은 같은 worktree에서 `--progress-task <taskId> --progress-session <sessionId> --progress-execution <turnId>`로 감독기에 연결한다. 감독기는 활성 Desktop 턴의 작업·소스 범위·필수 영수증을 저장하고, 재개할 때 같은 바인딩을 확인한다. DONE 전후에는 Desktop과 동일한 수락 검사로 실제 적용 파일의 해시와 필요한 런타임 증거를 확인한다. 작업 ID만 저장된 기존 실행이나 다른 Desktop 턴으로 바뀐 실행은 소유자가 현재 바인딩을 대조할 때까지 보류한다. 근거가 두 번 연속 그대로면 다른 가설·최소 재현·독립 검토로 전환한다.

Desktop Stop 훅과 체크포인트에 바인딩된 감독기가 같은 `remaining[].nextProbe`를 읽는다. 검사 종류(`source-check`, `focused-test`, `isolated-repro`, `independent-review`), 저장소 상대 `path`, 현재 파일의 `sha256`, 실제 소스의 `selector`를 기록한다. 현재 근거나 실행 가능한 다른 검사가 있으면 계속한다. 오래된 preimage, 사라진 심볼, 앞서 사용한 검사, 같은 근거의 재포장은 재개 근거가 되지 않는다. 읽기 전용 작업자는 결과와 검사 제안을 체크포인트 소유자에게 반환한다. 기존 권한·lease·운영·비밀 보호와 사용자 정지 신호를 먼저 적용한다. 가능한 검사가 소진되면 가설을 정리해 독립 검토로 넘기거나 장애와 재개 조건을 남긴다. DONE은 같은 worktree의 `--done-cmd`와 체크포인트 인수 조건을 모두 충족해야 한다.

압축이나 에이전트 인계에서는 기준 HEAD, 대상 경로와 현재 해시, 기존 run ID, 관측한 사실, 실패한 접근, 남은 인수 항목을 유지한다. 현재 입력과 일치하는 PASS는 재사용하고 바뀐 입력이 영향을 준 검사와 미통과 검사만 다시 실행한다. 아직 허용된 대안이 있는 항목에는 현재 해시와 다음 검사를 남긴다. 외부 장애로 종료하려면 근거, 재개 조건, 승인된 대안의 소진이 필요하다. 영수증이 확인되지 않은 실행은 원 ID로 대조한다.

<!-- Historical rule anchors retained for the revision ledger.
2. `C:\Users\nninn\grokbot-tools\codex-loop\codex_loop.cmd start --goal-file <파일> --budget-min 180 --tag <짧은이름>` (읽기 전용이면 `--sandbox read-only`). 출력의 `loopId`, `supervisorPid`를 채팅에 적는다.
3. 감독기가 SOL 6.1 ultra 레인(codex_dispatch.ps1, -Profile cli, workspace-write)을 턴마다 새로 띄우고, 각 턴 결과의 `LOOP_STATE: DONE|CONTINUE|BLOCKED`를 읽어 DONE/예산/최대 턴까지 이어 간다. 턴 사이 기억은 `var\codex-loop\<loopId>\PROGRESS.md`.
-->

> 현행 정정(2026-12-16): 위 historical anchor의 `SOL 6.1` 표기는 revision anchor 보존용 원문이다. 현행 루프 검수는 SOL 6.2 ultra 레인이다. <!-- economy-ok: sol62 -->
