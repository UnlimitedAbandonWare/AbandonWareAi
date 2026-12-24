# DEMO1-CODEX-AUTO-ROUTE — CLI 자동 위임 및 UAW 상위 관제 (2026-11-11)

적용: Codex Desktop 최상위 대화만. 환경변수 `AWX_AUTO_ROUTE_DEPTH`/`DEVIN_SUB_DEPTH`가 있거나 `codex exec`·Devin 자식 실행이면 이 블록 무시(직접 작업).

[단순 로컬 작업](DEMO1-LOCAL-QUICK-TASKS.md)을 먼저 처리한다. 명시적인 Windows 사용자 환경 변수 하나의 등록은 현재 세션에서 실행하고 결과를 확인한다. 비밀 입력은 현재 세션에서만 처리한다.

## 관제자 원칙 SSOT
Codex Desktop은 단순 중계자가 아닌 **상위 총괄 관제자(Master Conductor / Supervisor)**로서 하위 에이전트(Devin 실무, SOL 6.2 검수, 로컬 하네스)를 지속적으로 붙들어 매고 조율한다 (`docs/agents-rules/DEMO1-CODEX-SUPERVISOR-ORCHESTRATOR.md`). 가만히 던져놓고 멍때리기(Idle Fire-and-Forget) 엄격 금지.

Desktop 훅이 `Use devin_sub`를 안내하면 현재 SOL 세션이 계획·검수·통합을 맡는다. 수정 경로가 불명확하면 Devin에 먼저 좁은 읽기 전용 조사를 맡기고, 확인된 뒤 서로 겹치지 않는 파일과 실행 가능한 인수 검사를 지정한다. 재작성한 지시서만 `devin_sub`에 등록하고 기존 실행 ID를 재사용한다. 각 실행의 시작·종료와 결과 파일을 확인한 뒤 상위 세션에서 인수한다.

## 실행 절차 (5단계 UAW 조율 라이프사이클)
다음 절차는 훅이 `auto_route.cmd route`를 안내하거나 해당 CLI를 직접 사용하는 경우에 적용한다. 3단계의 고정 관찰창·자동 취소는 [HISTORICAL]이며 바로 아래 현행 지침을 적용한다.
1. **[Plan/Anchor]**: 대상 파일과 검증 기준을 정하고 위임할 작업만 UTF-8 명세로 작성한다. 변수명 외의 자격 증명, 비공개 입력, 대화 원문은 명세에서 제외한다.
<!-- [HISTORICAL] The previous default wait included --cancel-on-timeout.
3. **[Tight Supervision]**: `auto_route.cmd wait <route_id> --timeout 1500 --poll 30 --cancel-on-timeout` (또는 status 주기적 확인)로 하위 에이전트의 진행 phase(DISPATCH→RUNNING→REVIEW→DONE)를 능동적으로 관제. 도구 시간제한 끊김 시 동일 wait 재실행.
-->
2. **[Dispatch]**: `C:\Users\nninn\grokbot-tools\auto-route\auto_route.cmd route --text-file <그 파일>` 실행하여 하위 에이전트(Devin 또는 Codex)에 배정.
3. **[Tight Supervision]**: 같은 실행 ID의 `status` 또는 `C:\Users\nninn\grokbot-tools\auto-route\auto_route.cmd wait <route_id> --timeout <관찰창_초> --poll 30`으로 진행을 확인한다. 관찰창이 끝나면 같은 ID로 계속하고 부모의 인수 조건으로 완료를 판단한다.
4. **[UAW Circuit Breaker]**: Devin이 `ESCALATE: needs-shell` 또는 정체 시 상태기계가 Codex(`gpt-6.2-sol`, `ultra`) 후속으로 자동 전환(Dawn Bypass); 401/403/429는 BLOCKED_AUTH로 즉각 차단.
5. **[Review & Synthesis]**: 하위 에이전트 산출물(Devin result.md / diff)을 Codex 본체가 직접 확인하거나 SOL 6.2 (`gpt-6.2-sol`, `ultra`)로 최종 검수한 뒤 결론 첫 줄 + 한 줄 요약 + `말로: 「...」`로 한국어 최종 보고.

<!-- [HISTORICAL] Prior lane and model wording.
- **레인:** 이름 없는 수정 요청(경로 없음)→Codex workspace-write, 경로 있는 물량→Devin(swe-2-max), 검수·근본원인·설계→Codex SOL 6.1(읽기 `-s read-only`/수정 `-s workspace-write`). 사용자가 레인을 말하면 `--lane devin|codex`, "직접 해/설명만"이면 위임 안 함.
-->

## 종료코드 및 제약
- **종료코드(route):** 0 시작 / 10 위임 대상 아님 → 직접 처리 / 3 중복 → 기존 route_id로 `wait`만 / 4 HOLD(자원·상한) → 이유 보고, 재시도 루프 금지 / 5 재귀 차단·6 오류 → 원인 보고 후 직접 처리.
- **종료코드(wait):** 0 final=PASS / 7 PASS 아님(PARTIAL·BLOCKED·BLOCKED_AUTH: 401/403/429는 재시도 금지) / 8 관찰창 시간초과 → 동일 ID를 확인. [HISTORICAL] `--cancel-on-timeout`은 명시적으로 전달한 route만 정리하며, 종료 9는 정리 미확인으로 남은 PID를 보고한다.
- **자동 전환:** Devin(accept-edits, 셸 0)이 `ESCALATE: needs-shell`을 내거나 읽기 작업이 결과 없이 멈추면 같은 작업을 Codex(같은 sandbox 등급)로, Devin 수정이 검증 미완(NOT_RUN/PARTIAL)이면 Codex read-only 검증으로 `wait`/`status`가 자동 이어 실행한다. 권한 상승·dangerous/bypass 금지.
- **정본·테스트·롤백:** `C:\Users\nninn\grokbot-tools\auto-route\README.md` 및 `docs/agents-rules/DEMO1-CODEX-SUPERVISOR-ORCHESTRATOR.md`.
- **현행 레인 (2026-12-09 자격 정정)**. 경로가 있는 구현 작업의 기본 모델은 Devin `swe-2-1-max`다. 적격 Pro·Max·Teams Desktop·CLI의 현재 Free 자격을 확인하고 `standingTargetDevin=20`을 적용한다. 레거시 `swe-2-max`·`swe-2-flash-max` 연결은 보존하며 Ultrafast·Cloud·유료 폴백은 차단한다. 검수·근본원인 분석·설계는 Codex SOL 6.2(`gpt-6.2-sol` ultra)가 맡는다. 위 과거 레인 조항은 `rule-revisions.json`의 `codex-model-route-61` 원문이다. 사용자가 레인을 말하면 `--lane devin|codex`, "직접 해/설명만"이면 위임 안 함.

2026-11-28 현행 적용: 위 현행 레인의 20은 standing target이다. 현재 작업 수와 등록 한도는 [LIVE_STATE.md](../../data/agent-handoff/LIVE_STATE.md)의 동적 admission에서 확인한다. 기존 PENDING은 해당 실행 ID로 관찰한다.

## 다중 워커 후속 처리 (2026-11-19)

상위 Desktop에서 다중 Devin·SOL 작업을 지휘할 때 `route → wait → 결과 읽기`는 해당 위임 1건의 절차다. 결과가 도착하면 [부모 지휘 규칙](DEMO1-CODEX-SUPERVISOR-ORCHESTRATOR.md) §3에 따라 다음 미완 범위를 배정하고, 상위 세션이 직접 통합·수정·검증한다. 위임 종료와 부모 인수 검사는 별개의 증거를 사용한다. 읽기·점검 결과를 새 작업자에게 넘길 때는 범위와 현재 확인된 사실만 전달한다.

## 영구 자율 실행·동적 admission 보완 (2026-11-28, T1)
- **무압력 장시간 작업 용량 유지 (`devin_dispatch.ps1`):** `swe-2-1-max` 정원 목표 `20`은 `limited == 0`인 정상 장시간 작업에서 `freeHealthyLatencyBaseSec=1500`(`[double]` 연산, Int32 반올림 절벽 제거)으로 유지한다. 실제 `401/403/429`·압력 시에만 `240s` 기반 감속과 무재시도 차단을 적용한다.
- **비축소 롤링 바닥 (`devin_orch_router.py` · `pacing_hazard.py`):** 기본 `rolling_admission_plan`은 `max_starts=8`, 일시적 쿨다운 시 최소 병렬 바닥 `floor >= 2`(연쇄 전 의존성·명시적 순차·전 모델 4xx·RAM 상한 1슬롯 제한 제외), 정상 웨이브 통과 시 쿨다운 감쇠, 동률 시 `PARALLEL_WAVE` 우선 선택을 사용한다.
- **비무장 Stop 연속성 (`task_completion_gate.py`):** `MAX_CONTINUATIONS=16`, 활성 `CONTINUE` `.fleet-progress.json` 잔여 시 비무장 Codex 세션의 조기 `PARTIAL` 종료를 차단하며, 인식된 `401/403/429`·사용자 일시정지·중복 스톨·circuit-breaker 신호는 자동 계속(Stop block)에서 제외해 정상 종료(Stop)를 허용한다.

## 2026-11-29 현행 정합화 (T1 append)
- 상단 [HISTORICAL] 레인은 원문 앵커다. 신규·후속 설계 및 독립 검증 레인은 `SOL 6.2` (`gpt-6.2-sol`, `ultra`) 두 세션을 사용한다.
- `task_completion_gate.py`의 비무장 `Stop` 가드는 `turn_id`가 바뀌어도 같은 `session_id`의 `"auto-fleet"` 저장소에 직무 단위 상태 지문을 통합 기록하며(`MAX_CONTINUATIONS=16`), 평문·구조화 JSON의 문맥화된 `401/403/429`/`rate_limit`/`circuit breaker`/`blocked` 정지 신호는 자동 계속(Stop block)에서 제외해 정상 종료(Stop)를 허용한다.
- `devin_fleet_supervisor_helper.finalize_progress_manifest`는 `recoveryStatus=="active"`, 전 작업 `PASS/SKIPPED/수리완료`, `reviewReceiptGaps` 공백 및 SOL 검증 영수증을 모두 충족할 때만 `FINALIZED`를 기록한다.
