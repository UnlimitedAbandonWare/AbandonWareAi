# DEMO1-CODEX-SUPERVISOR-ORCHESTRATOR (T1 SSOT)
> 기준일시: 2026-11-11 pt0u / 2026-11-16 관제 원칙

## 1. 상위 총괄 관제자 (Master Conductor / Supervisor) 원칙
- Codex Desktop 및 상위 관제 에이전트는 단순 메시지 중계자가 아니며, 하위 에이전트(Devin 실무, SOL 6.2 검수, 로컬 하네스)를 지속적으로 추적하고 조율하는 **총괄 관제자**이다.
- 작업을 하위 에이전트에 던져두고 유휴 대기(Idle Fire-and-Forget)하는 행위를 엄격히 금지한다.

## 2. UAW 5단계 관제 라이프사이클 (5-Stage Coordination Lifecycle)
1. **[Plan / Anchor]**:
   - 사용자 목표와 인수 기준(Acceptance Criteria) 분석.
   - 대상 파일, 필수 통과 검증 명령, 기대 결과를 고정.
2. **[Dispatch]**:
   - 하위 에이전트(Devin 또는 하위 레인)에 전달할 범위와 브리프 생성 및 디스패치 (`devin_dispatch.ps1` 또는 `auto_route.cmd`).
3. **[Tight Supervision]**:
   - 하위 실행기의 상태(DISPATCH -> RUNNING -> REVIEW -> DONE)를 주기적으로 관제.
   - 관찰창이 끝나면 같은 실행 ID와 체크포인트를 확인한다. 프로세스 정체나 반복 루프에는 다음 검사를 정해 개입한다. 부모의 완료 조건과 명시된 사용자 예산을 적용한다.
4. **[Circuit Breaker & Fallback]**:
   - 권한 거부(401/403) 또는 속도 제한(429) 시 `BLOCKED_AUTH`로 즉시 차단 및 알림.
   - Devin이 쉘 환경 지원 부족(`ESCALATE: needs-shell`)을 호소하거나 정체될 경우 상위 Codex(`gpt-6.2-sol`, `ultra`) 후속 작업으로 자동 전환.
5. **[Unified Verdict & Delivery]**:
   - 하위 에이전트가 반환한 증거(로그, 해시, 반환 코드)를 대조.
   - PASS / PARTIAL / BLOCKED / NOT_RUN 최종 판정 후 사용자에게 명확한 결론 보고.

## 3. 결과 회수부터 부모 종료까지 (2026-11-19 사용자 결정)

적용 대상은 Desktop 상위 대화가 지휘하는 다중 Devin·SOL 작업이다. 이 절은 자동 위임이나 장기 워커 루프의 종료를 전체 목표 종료로 읽을 수 있는 이전 문구에 우선한다.

1. **목표와 종료 조건을 연다.** 상위 Codex가 하나의 작업 ID로 필수 인수 항목, 실제 검증 명령과 기대 결과, 대상·포트·쓰기 소유권을 고정한다. 기존 작업 journal과 `state.md`에 미완 항목과 다음 행동을 기록한다. 계획·코드·실제품·배포·프로세스 정리의 증거를 실제 요청 범위에 맞춰 기록한다.
2. **가용 슬롯에 실제 일을 배정한다.** 독립 조사·구현·재현은 현재 관리형 Devin 디스패처로 보낸다. 요청한 인원을 목표로 삼고 새 작업은 파일·서비스가 겹치지 않을 때 입장시킨다. SOL은 구조 판단과 독립 검수에 쓰며, 사용자가 요청한 모델·개수를 판단 기준으로 삼아 실제 모델 영수증을 확인한다. 사용 가능한 슬롯과 필요한 독립 작업이 생기면 모든 앞 작업의 종료를 기다리지 않고 배정한다.
3. **결과가 오는 순서로 처리한다.** 부모가 실행 ID와 결과·검증 영수증을 비교해 채택·수정 요구·기각·보류를 기록한다. 대기 이유와 확인할 조건을 남기고 다른 항목을 진행한다. 응답 누락이나 불일치 때에는 기존 실행을 찾아 결과와 소유권을 확인한 뒤 다음 배정을 결정한다. 401·403·429 재시도 금지를 유지한다.
4. **세션을 교체해도 같은 업무를 이어 간다.** 패킷에는 부모 작업 ID, 이어받을 인수 항목, 바뀐 사실과 앞 실행의 결과 참조, 현재 파일·해시·쓰기 범위, 다음 검증과 기대값만 담는다. 반복 정체, 잘못된 전제 누적 또는 이미 끝난 범위가 많을 때 기존 실행·결과를 먼저 대조하고 다음 미완 범위를 새 Devin 세션에 맡긴다. 동시에 같은 쓰기 범위를 주지 않는다. 이전 산출물과 실패 기록을 보존한다.
5. **부모가 통합하고 현재 상태를 검증한다.** 상위 Codex가 결과를 직접 읽고 충돌을 판정하며, 적용할 조각과 보완 수정을 직접 반영한다. 불필요한 변경이면 현 상태가 요구사항을 충족하는 실행 증거를 남긴다. SOL 검수 결과와 별도로 원래 진입점에서 명령을 실행해 종료 코드와 현재 소스·런타임 귀속을 확인한다. 실패는 인수 항목을 다시 열어 원인을 확인하고, 가능한 범위에서 수정 또는 새 역할 배정 후 재검증한다.
6. **부모가 최종 종료를 승인한다.** 하위 route·pool·loop의 DONE, 실행 수, 하위 PASS는 진행 신호다. 부모가 인수 항목별 현재 증거를 대조한 뒤 통과한 항목만 `remaining`에서 제거한다. 확인 불가 항목에는 범위·근거·다음 확인을 남긴다. 요청된 필수 항목이 모두 통과하고 기존 완료 검사도 반환값 0일 때 종료한다. 사용자 중단 지시와 명시 예산은 그대로 적용한다.

완료 검사에는 [기존 작업 연속성 계약](DEMO1-TASK-CONTINUITY-DELIVERY.md)의 `checkpoint_doctor.py`를 쓴다. 각 필수 인수 항목의 로컬 검증 영수증을 작업 시작 시 `deliverables`에 `required: true`로 등록한다. 작업 디렉터리의 정확한 영수증 경로를 `method: file`의 원본·확인 경로로 쓰고 상태를 `NOT_STARTED`로 둔다. 상위 Codex는 명령·기대값·실제 종료 코드와 대상 해시 또는 런타임 소유 증거를 직접 대조한 뒤 검증된 파일의 해시·버전·현재 리비전·실행 환경을 연결해 `VERIFIED`를 기록한다. 실패한 항목은 `remaining`과 해당 영수증 의무에 유지한다. 필수 영수증을 등록하면 미완료 목록을 비워도 검증된 영수증 없이 종료할 수 없다.

```powershell
python -B scripts/checkpoint_doctor.py --state <taskDir>/state.md --latest-instruction-ref <currentUserRef> --expected-revision <currentRevision> --environment <verifiedExecutionEnvironment> --check-complete
```

부모 상태 검사에서 `task-work-incomplete`, `delivery-not-verified`, `delivery-evidence-stale` 또는 상태·리비전 불일치가 나오면 최종 완료 발화를 보류한다. 확인할 항목을 찾아 가능한 조치를 수행한다. 기존 루프에서 완료 조건을 실행할 때에는 같은 검사를 해당 루프의 `--done-cmd`에 현재 작업으로 연결한다. 워커 완료 검사는 해당 워커가 맡은 범위를 검증한다. 제품 검증기의 리스너와 요청 포트가 다르면 결과를 해당 인수 항목에 귀속시키기 전에 실제 서비스 소유 런처의 상태와 포트 소유 PID를 대조한다.

근거: `uaw.txt:6555` 일대의 결과 도착 순 처리·실행 검증, `scripts/checkpoint_doctor.py:518`의 상태 기반 종료 판정, `scripts/agent_work_pipeline.py:331`의 계획 완료와 구현 완료 구분.

### Desktop 실행 종료 훅

상위 세션은 최초 요구사항과 의존성을 작업별로 등록한다. 실행 중인 항목은
`remaining`에 `id`, `status`, 필요한 경우 `runId`를 둔다. 상태는
`PENDING`, `RUNNING`, `PARTIAL`, `BLOCKED`, `VERIFYING`, `COMPLETED`를 쓴다.
검증을 통과한 항목은 `remaining`에서 제거하고 필수 영수증을 유지한다. 외부 장애가
남은 항목에는 `evidence`, `resumeWhen`, `fallbacksExhausted`를 기록한다.
대기 중인 작업의 정확한 ID는 보존하고 독립 작업부터 진행한다.

```powershell
python -B scripts/task_completion_gate.py arm --task <taskId> --instruction <userRef>
```

Codex Desktop은 현재 턴을 기존 `vibe_chat_refresh.py begin` 표식에서 확인한다.
Antigravity는 첫 `PreInvocation`의 짧은 `--platform agy --session ... --execution ...`
인자를 함께 쓴다. 제품 소스 수정 작업은 경로마다 `--source <repo-relative-path>`를 추가하고
검증 영수증의 `evidence.sourcePostimages`에 실제 소스의 SHA-256을 기록한다.
후보 파일만 있거나 검증한 소스가 달라졌으면 후속 실행으로 돌아간다.

실행 훅은 바인딩된 작업만 확인한다. 완료한 작업 또는 명시적으로 일시정지·취소한 작업은
종료할 수 있다. 실행 가능한 일이 남으면 새 진행 상태에서 이어서 실행하며 `task_completion_gate.py`의 `MAX_CONTINUATIONS`를 따른다. [HISTORICAL] 최대 네 번.
진척이 없거나 한도를 소진하면 남은 항목과 정확한 다음 조치를 체크포인트에 보존한다.
훅 실행과 별개로 `checkpoint_doctor.py --check-complete`와 독립 SOL 검증을 통과해야
완료로 판정한다. Codex의 프로젝트 훅은 앱의 훅 신뢰 검토가 적용된다.

Codex가 같은 채팅을 복원하거나 문맥을 압축하면 `SessionStart`가 그 채팅에 바인딩된
미완료 체크포인트 경로를 전달한다. 세션 또는 프로세스를 교체할 때 같은
`state.md`, 플랜, `.fleet-progress.json`을 사용한다.
`advance`는 읽기 전용 등록 응답이 유실되면 기존 로컬 등록 원장을 제한된 횟수로 조회해
일치하는 ID를 회수한다. 편집 실행의 응답이 유실되면 기존 파일 소유권을 확인한 다음 처리한다.
단계가 `READY_FOR_REVIEW`여도 현재 영수증과 독립 검증을 확인한다. 외부 실행 관리자를
사용한 경우 그 관리자의 동일 실행 ID로 재개하며 장치 재부팅으로 종료된 앱은 자체 훅을
실행할 수 없다.

## 4. Devin 작업 지시서와 증거 확인

새 작업은 관리형 `devin_sub`의 `delegate_to_devin` 스펙으로 보낸다. `UAW.txt`의 전략 선택 절과 결과 인수 절차를 적용해, 현재 경로를 확인하고 결과를 채택할 근거를 먼저 정한다. 인수 조건이나 해결 대상이 다른 작업은 독립적으로 배정하고, 하나의 작업은 최소 쓰기 범위와 필요한 참고 파일만 가진다. 핵심 조건은 `goal`이나 `acceptance`에 둔다. 같은 요청은 저장된 ID로 이어 간다. 현재 브리지의 중복 키는 `goal`, `allowed_paths`, `acceptance`, `access`이며 제목과 `context`만 바꾸면 기존 ID가 반환된다.

### 복사해서 사용하는 스펙

```text
title: <한 가지 작업을 식별하는 짧은 제목>
goal: <작업 ID/인수 항목> <현재 파일·함수>에서 <관측된 문제>를 <완료 조건>까지 해결한다.
      <결과를 바꾸는 외부 사실이 있으면 적용 버전과 공식 근거를 구현 전에 확인한다.>
context: <이미 확인한 진입 경로·재현 사실·현재 리비전과 필요 시 파일 해시>
         <기존 구현에서 따를 패턴 한 곳과 확인되지 않은 사실>
allowed_paths: <프로젝트 루트 기준 상대 경로 목록. 읽기 전용이면 []>
access: <edit 또는 read-only>
acceptance:
  - <정확한 명령과 기대 판정. 결함이면 수정 전 실제 실패 신호와 수정 후 통과 조건>
  - <실제로 실행된 대상, 종료 코드, 리비전 또는 런타임을 구별할 증거>
```

- **웹 근거.** 외부 API·모델·라이브러리 버전·운영 정책처럼 바뀔 수 있고 결정에 영향을 주는 주장은 공식 문서나 해당 버전의 공식 소스로 확인한다. 보고에 주장, 대상 버전, 관측한 출처, 사용한 도구, 적용 여부를 남긴다. 검색으로 새 출처를 발견했는지, 지정 URL을 열었는지 구별한다. 현지 소스·테스트만으로 결정되는 항목은 `NOT_NEEDED`로 적고 진행한다. 외부 근거 조회가 막히면 해당 주장만 `NOT_RUN`으로 적고 독립 작업을 이어 간다. 선행 URL과 검색 요약을 출발점으로 삼고, 공식 원문이 실제로 뒷받침하는 범위를 기록한다. [Devin CLI 웹 검색 설정](https://docs.devin.ai/cli/enterprise/team-settings#enable-web-search)
- **RED → GREEN.** 결함을 재현하는 동일 범위의 검사에서 수정 전 예상 실패가 발생했는지, 수정 후 해당 테스트가 실제로 실행되어 예상 결과가 나왔는지 확인한다. 명령·대상·입력/픽스처·리비전과 종료 코드를 묶어 기록한다. 컴파일 단계 실패, `NO-SOURCE`, 대상 0건 실행은 해당 결함의 재현이나 통과를 증명할 수 없다. 조사·문서 작업은 지정한 사실과 결과 파일을 검증한다. Cognition의 90분 기준은 사람이 작업할 때의 규모이며, 실행 시간은 작업과 현재 입장 조건에서 관측한다. [Cognition 작업 분할 가이드](https://docs.devin.ai/use-cases/best-practices)
- **부모 인수.** 결과가 도착할 때 원래 run ID와 산출물의 브레드크럼, 변경 경로, 해시, 손상 여부와 실행 메타데이터를 확인한다. `result.json`에는 도구가 만든 스펙의 검사 문자열 그대로를 사용하고 실제 증거를 붙인다. 등록·시작·관측된 모델·종료·반환·부모 채택을 각각 기록한다. 여러 ID는 설치된 `devin_sub.py status --run-id <id> --run-id <id>`로 조회하면 대기열을 진행시키지 않고 읽을 수 있다. 브리지의 결과 계약 PASS 뒤에도 결론과 근거를 대조하고 필요한 검사를 부모가 다시 실행한다.

비교 평가의 정답표와 다른 워커의 결과는 워커가 읽을 수 없는 범위에 보관한다. 읽기 전용 배정은 쓰기 범위를 지정하므로 읽기 격리는 실행 환경에서 확인하고, 확인할 수 없으면 격리 미확인으로 기록한다. 정답표나 비교군 결과를 본 실행은 비교에서 보류하고 원본을 보존한다.

### 컨텍스트 문제가 발견됐을 때

컨텍스트 감시를 사용하는 플릿은 `data/agent-handoff/codex-autonomy/<taskId>/`
아래의 기존 `state.md`와 동일 폴더의 `.fleet-progress.json`을 연결한다.
최초 실행은 `devin_fleet_orchestrate.py advance`에 `--plan`, `--manifest`,
`--instruction-ref`, `--slots`를 전달한다. `--sol-review <최종검수대상 worker>`를
지정하면 검증된 결과의 동일 해시를 두 SOL 검수자에게 맡긴다. 진행 중에는
`--watch-sec` 범위 내에서 슬롯을 채우고, 이후에는 같은 플랜과 매니페스트로
재진입한다. Antigravity의 `agy_fleet_launch`에도 `instruction_ref`와
`sol_review_task`를 전달할 수 있다.

Sol의 기본 네이티브 자동 압축값은 262,000토큰이다. 관리형 Devin 감시는 계정
카탈로그의 모델별 컨텍스트에서 최대 응답 토큰을 확보하고, 작업별 마지막
요청의 입력 토큰을 비교한다. 사용량 또는 반복 신호가 확인되면 플랜·체크포인트
리비전·결과·트레이스·소스 해시를 남긴다. 현재 단발 Devin CLI 내보내기는
턴 경계에서 확인할 수 있다. 종료와 정리 증거가 확인된 읽기 전용 작업은
컨텍스트 초과나 지속적인 품질 신호에 따라 새 실행 ID를 한 번 등록한다.
쓰기 작업은 기존 인수 절차의 종료·소유권·소스 검증을 거친다.

1. 현재 작업과 맞지 않는 ID·리비전·범위, 현재 소스에 존재하지 않는 전제를 반복하는 답변, 이전 산출물을 새 실행의 증거로 제시한 경우를 근거와 함께 기록한다. 단순 대기, 검색 기능 부재, 종료 코드 0, 형식 오류 하나만으로 컨텍스트 오염 여부를 판정하기 어렵다.
2. 원래 ID의 결과와 네이티브 상태를 보존한다. 쓰기 배정은 이전 실행의 종료와 해당 쓰기 소유권 해제까지 확인한다. 소유권이 불명확하면 해당 쓰기만 보류한다. HTTP 401·403·429가 발생한 실행에는 교체 배정을 이용한 재요청도 금지한다.
3. 부모 `state.md`의 현재 리비전에 완료 증거, 남은 인수 항목, 아직 활성인 ID·소유권, 즉시 수행할 검사를 남긴다. 교체할 작업에는 부모 ID와 남은 인수 항목, 검증된 현재 경로·리비전·필요한 해시, 이전 결과 참조, 허용 범위와 다음 검사 한 개만 전달한다. 새 스펙의 `goal`에 남은 항목, 현재 리비전과 `replaces=<이전 run ID>`를 적는다. 동일 요청을 재조회할 때는 원래 ID를 사용한다.
4. 최신 `state.md`로부터 다음 행동을 재개하고 기존 ID를 먼저 재대조한다. 교체가 허용됐으면 관리형 디스패처에 새 스펙을 등록하고 반환된 ID가 이전 ID와 다른지 확인한 후 새 ID에서 시작·종료·결과를 확인한다. 교체를 완료하기 전에는 이전 산출물의 상태나 미검증 결과를 승계하지 않는다.


### 병렬 통합 후 중앙 배포·검증 연결 (2026-11-26)
- Devin 20기 워커는 파일 비겹침 편집과 집중 테스트만 수행하며 서비스 포트(`18180-18182`, `18190-18192`, `19950`) 종료·재시작 및 재기동 `.bat` 호출을 금지한다(`agent_work_guard.py`, `central_exec_coordinator.py`). 워커 완료 시 `enqueue-verify`로 검증 티켓만 적재한다.
- 모든 병렬 편집이 통합되고 리스·클레임이 해제된 시점에 상위 조율자(Codex Desktop / Antigravity)가 `python -B scripts/chat_patch_verify_cycle.py --target main` (또는 `devin_fleet_orchestrate.py finalize --manifest <m> --verify-chat`)를 1회 실행해 분리 빌드·테스트 → 포트 소유주 검사 → `19950` 후보 검증 → 안전 교체(실패 시 자동 롤백) → `/actuator/health` & `/actuator/info` → `https://abandonwareai.kro.kr/chat` 브라우저/`runtimeRelease.buildId` 검증 → `resolve-verify` 큐 드레인까지 완결한다. 상세: `docs/agents-rules/DEMO1-CHAT-CORE-ORCHESTRATION.md`.

## 5. 2026-11-28 동적 60~120초 감독 루프 및 DAG 자동 연계 (T1)
- **공통 감독 모듈 (`scripts/devin_fleet_supervisor_helper.py`):**
  1. `take_handoff`는 기존 `range(4)`·`900s` 하드캡 대신 `28800s`(최대 240사이클) 동안 상태 변화 시 `60s`, 동일 대기 지속 시 `90s -> 120s`로 간격을 동적 조정하며 매 사이클 `.supervisor/state.json`(`pid`, `cycle`, `lastHeartbeatUtc`, `nextCheckAtUtc`, `intervalSec`, `counts`, `waitReason`)을 원자적으로 갱신한다.
  2. DAG 의존성(`after` / `dependsOn` / `depends_on` / `on_failure`)이 선행 `PASS`/`FAIL`을 충족하면 동일 사이클 내에서 후속 Devin 웨이브를 자동 출격시킨다.
  3. `devin_fleet_orchestrate.py status|finalize`, `agy_fleet_mcp.py pulse|finalize`, `devin_fleet_rebalancer.py inspect_fleet`는 `devin-fleet-progress/v1` `jobs`와 `workers`/`runs`를 스키마 기반으로 일관 해석한다.
  4. `scripts/agy_codex_sol.py`는 기본 타임아웃 `600s`와 `exec-resume`(`threadId` 추출)로 SOL 6.2 #1(총괄/통합)·SOL 6.2 #2(독립 검증) 스레드를 중단 없이 이어간다.

## 6. 2026-11-29 현행 정합화 (T1 append)
- §3의 [HISTORICAL] "최대 네 번"(`MAX_CONTINUATIONS=4`)은 이전 규칙이다. 현행 규칙은 `SOL 6.2`(`gpt-6.2-sol` `ultra`, `exec-resume` 시 `-c sandbox_mode="..."` 명시 전파)와 `MAX_CONTINUATIONS=16` 및 세션 단위 비무장 활성 플릿 `Stop` 연속성(`task_completion_gate.py`), 그리고 `reviewReceiptGaps`/SOL 영수증/수리(`repairs`) 게이트를 통과해야만 `FINALIZED`를 기록하는 `finalize_progress_manifest`를 적용한다.
