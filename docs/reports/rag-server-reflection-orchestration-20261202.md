# RAG 서버 재시작·소스 반영 검증 보고서

2026-12-02 KST · SOL 6.2 Wing 4 · 편집 리스 `ce-sol62-w4-agy154e`

Wing 4는 5단계 반영 검증기, 배포 단계 보고, 작업 완료 게이트, 공용 작업 가드를 구현했다. 필수 회귀 63개와 인접 모듈 회귀 93개가 통과했다. 격리 11개 시나리오에는 실제 브리지 트랜잭션, 큐 및 코디네이터 상태 전이와 `ForceRestart-RAG.bat` dry-run이 포함된다. 운영 로컬 `/chat`은 HTTP 200으로 응답했으며 이번 변경의 운영 반영 판정은 `PENDING_SERVER_REFLECTION`이다.

## 지연 원인

- `var/chat-vibe-refresh/automatic/last-tick.json`에서 `main`, `deploymentPath=central-cycle`, `WAITING_FOR_SOURCE_LEASE`, `changedFiles=4`, `verifiedFiles=0`, `matchingQueueTickets=0`을 확인했다. `vibe_chat_autorefresh.py`는 활성 writer를 먼저 확인하므로 현재 표시는 리스 대기다. Writer가 해제된 뒤에도 정확한 현재 바이트에 대한 완료 턴·종료 리스·수락 티켓 중 해당 근거가 없으면 `WAITING_FOR_CODEX_COMPLETION`이 남는다. [갱신 결정 코드](../../scripts/vibe_chat_autorefresh.py#L1027)
- Wave 1 감사가 같은 소스 지문으로 식별한 Java 변경은 `NovaAnalyzeWebSearchRetriever`, `RetrievalOrderFeedbackAspect`, `ChatWebRetrievalStep`, `RagEvidenceAttributionService`다. 감사 영수증은 각각 완료 시점의 현재 사후 해시, 소스 종료 확인, 또는 해당 편집 시점의 리스와 완료 기록 연결이 빠졌음을 기록했다. 이전 운영 배포 성공 영수증은 이전 배치에 귀속된다. [정확한 Wave 1 감사 영수증](../../data/agent-handoff/devin-sub/20261202-081151-audit-uaw-bat-lifecycle-and-stal-d9ffa6/result.md)
- 기존 BAT 진입점은 시작·종료·강제 재시작의 소유권과 준비 상태를 서로 다른 경로로 처리했다. `Start-RAG.bat`은 ManagedMain `ensure` 경로를 사용하고, `Close-RAG.bat`은 PowerShell 종료 스택을 호출한다. `ForceRestart-RAG.bat`의 현재 Python 경로는 공용 브리지를 호출하며, dry-run은 계획만 출력한다. `manage.py`는 검증 JAR과 운영 포인터를 다룬다. 중앙 완료 티켓에는 현재 소스 사후 해시가 필요하며 포트 권한 및 수동 정지와 별도로 대조해야 한다. [시작 BAT](../../Start-RAG.bat) · [종료 BAT](../../Close-RAG.bat) · [재시작 BAT](../../ForceRestart-RAG.bat) · [관리자](../../run/g2-runtime/manage.py)
- 세션 큐는 병렬 인수의 별도 병목이다. 이번 플랜 원장에는 `slots=20`, `effectiveModelCap=10`, `reason=canonical_ramp`가 기록됐고, 세 Wave 1 실행의 상태도 산출물과 동시에 정산되지 않았다. 따라서 세션 큐 포화 여부는 실제 출격량과 대기 영수증으로 판단한다. 이 표본에서 확인한 운영 반영 차단은 소스 리스와 완료 근거이며, 세션 큐 포화가 네 Java 파일 배포 대기를 직접 일으켰다는 인과는 확인되지 않았다. [플랜 원장](../../data/agent-handoff/devin-fleet/agy-154e6440eb03d1693e26b28e.fleet-progress.json)

## 공통 운영 계약

1. 읽기 전용 `rag_restart_scanner.py`는 서버 프로세스, 빌드와 소스, 다른 에이전트, 활성 빌드, 진행 중 요청과 포트 권한, 재시작 예약과 수동 정지, 만료 잠금, 복구 준비도를 관측한다. 관련 없는 편집은 제외하고 소유자가 모호한 잠금은 보류한다. [스캐너](../../scripts/rag_restart_scanner.py)
2. `rag_restart_policy.py`의 상태 우선순위는 `MANUAL_STOP_ACTIVE` → `START_FAILED_ROLLBACK` → `BUILD_FAILED` → `RESTART_IN_PROGRESS` → `EXPIRED_LOCK_RECLAIMABLE` → `RELATED_WORK_IN_PROGRESS` → `TRANSIENT_CONFLICT` → `RESTART_READY`다. 공용 가드는 이 판정을 그대로 사용하고, 포트 권한 없는 워커의 브리지 실행은 기존 포트 가드에 포함한다. [정책](../../scripts/rag_restart_policy.py) · [공용 가드](../../scripts/agent_work_guard.py)
3. 반영 절차는 ① 편집 접수 ② 영향 분류 ③ 배치 병합 ④ 종료 전 빌드와 집중 테스트 ⑤ 스캔·잠금 회수·재판정 ⑥ 검증 가능한 핫 리로드 또는 브리지 재시작 ⑦ 실행 지문·기능 검증 ⑧ 성공 기록 또는 대기열 재개 순이다. 실제 `run`/`resume` 호출로 배치가 전진한다. 재시작 후 검증만 남은 배치는 재시작을 반복하지 않는다. [큐](../../scripts/rag_reflection_queue.py) · [오케스트레이터](../../scripts/rag_reflect_orchestrator.py)
4. 브리지는 생명주기·작업·코디네이터·포트 권한 잠금을 직렬화한다. 사용자가 정지하면 수동 정지 표식을 남긴다. 필요한 빌드·테스트가 실패하면 기존 서버를 유지하고, 후보 기동 실패 시 확인된 이전 빌드로 롤백한다. BAT와 브리지 수명 주기 영수증은 ledger로 추적한다. [브리지](../../scripts/rag_bat_controller_bridge.py) · [BAT 원장](../../scripts/bat_run_ledger.py)
5. 완료 단계는 `SOURCE_EDITED` → `BUILD_AND_TEST_PASSED` → `PENDING_SERVER_REFLECTION` → `SERVER_RESTARTED` → `SERVICE_REFLECTION_VERIFIED`다. 마지막 단계는 기대 빌드와 실행 빌드의 일치, 변경 기능 프로브 성공, 소스 사후 해시 일치를 요구한다. 완료 게이트에는 영향받은 소스 경로를 `--source`로 바인딩하고, 해시를 확인한 검증기 JSON을 필수 산출물로 전달한다. 공개 표면은 공개 응답에 기대 지문과 기능 증거가 함께 있을 때 독립적으로 검증할 수 있다. [검증기](../../scripts/rag_reflection_verifier.py) · [단계 보고](../../scripts/deploy_stage_report.py) · [완료 게이트](../../scripts/task_completion_gate.py)

공통 절차는 기존 바이트 뒤에 추가했다. [UAW](../../UAW.txt) · [Abandon_X](../../Abandon_X.txt) · [코어 운영 규칙](../agents-rules/DEMO1-CHAT-CORE-ORCHESTRATION.md)

## 실행 결과

| 검사 | 관측 결과 |
|---|---|
| 필수 unittest 명령 | 63/63 PASS. 검증기 10, 기존 완료 게이트 34, 반영 완료 게이트 5, 공용 가드 3, 통합 11 |
| 인접 모듈 회귀 | 93/93 PASS. 브리지, BAT 원장, 스캐너, 정책, 큐, 오케스트레이터, 잠금 회수, 기존 작업 가드 및 포트 권한 |
| 문서 검사 | `doc_tier_check: ERROR=0 WARN=0` |
| 로컬 `http://127.0.0.1:18180` | 검증기 CLI 종료 0, 유효한 JSON, `/chat` HTTP 200, PID `23416` 생존, release `boot-c6af346ea7605ec2f6b2`, build `37f98c9e-dirty-20261202-005438`. 기대 지문과 기능 프로브를 지정하지 않은 관측에서 `verified=false`, `PENDING_SERVER_REFLECTION`, `PID_OR_HTTP200_ONLY_INSUFFICIENT` |
| 공개 `https://abandonwareai.kro.kr/chat` | 최종 라이브 명령은 `--skip-public`. `checked=false`, `httpStatus=null`, `verifiedSeparately=false`. 독립 공개 반영은 미관측 |

| §9 | 격리 검증 결과 |
|---|---|
| 1 | PASS. 편집 접수 즉시 배치 처리, 기본 검증기 어댑터 연결과 반영 완료 확인 |
| 2 | PASS. 두 에이전트의 동시 편집이 한 빌드와 재시작으로 병합 |
| 3 | PASS. 관련 코디네이터 리스 해제 뒤 기존 배치 재개 |
| 4 | PASS. 관련 없는 문서 리스 활성 상태에서 재시작 허용 |
| 5 | PASS. 동시에 요청한 두 번째 재시작 중복 제거 |
| 6 | PASS. 종료가 입증된 잠금 회수, 모호한 잠금 유지 및 반영 대기 |
| 7 | PASS. 빌드 실패에서 기존 프로세스 유지 및 종료 호출 0건 |
| 8 | PASS. 후보 기동 실패 시 직전 검증 릴리스 롤백 |
| 9 | PASS. 브리지의 사용자 정지·시작으로 수동 표식 설정·해제 및 원장 확인. Windows에서 실제 ForceRestart BAT의 격리 dry-run 확인 |
| 10 | PASS. 사용자 수동 정지 후 자동 브리지 및 오케스트레이터 기동 차단 |
| 11 | PASS. HTTP 200만으로는 반영 미승인. 두 조건 충족 후 추가 재시작 없이 완료. 모의 공개 HTTP 200은 독립 반영으로 승격되지 않음 |

통합 테스트는 각 시나리오의 임시 디렉터리에서 실제 모듈과 파일 잠금을 사용했다. JVM 기동·종료·Gradle·기능 응답은 주입한 경계에서 실행했다. 운영 PID `23416`에는 읽기 전용 조회만 수행했다.

## Wave 1 인수와 후속 보완·보류 사항

| 정확한 Devin 실행 ID | 산출물 | `devin_sub` 상태 |
|---|---|---|
| `20261202-081151-audit-uaw-bat-lifecycle-and-stal-d9ffa6` | 수명 주기 및 네 Java 파일 감사 보고서 | `DONE` (`accepted: true`, Free `swe-2-1-max`) |
| `20261202-081155-build-deterministic-edit-impact-db55e1` | 영향 분류기와 집중 테스트 (`11/11` PASS) | `DONE` (`accepted: true`, `SWE-2.1 Max`) |
| `20261202-081159-build-multi-layer-stale-lock-ins-09fe27` | 다층 잠금 검사·회수 소스와 테스트 (`7/7` PASS) | `DONE` (`accepted: true`, Free `swe-2-1-max`) |

위 Wave 1 3기는 초기 시간당 대기(`dispatch_hourly_wait`) 이후 백그라운드에서 모두 `DONE`으로 수확되었으며(20개 계획 중 Devin `registered=3 / started=3 / returned=3 / accepted=3`), 나머지 17개 작업 범위는 가용성 재판정으로 **SOL 6.2 4개 윙(`gpt-6.2-sol`, `ultra`)**이 구현하고 독립 **SOL 6.2 #4 교차 검증기(`20261202-093137-exec`)**가 감사했다.

- **SOL 6.2 #4 교차 검증 후 즉시 반영 완료**:
  - `scripts/rag_reflect_orchestrator.py` 기본 브리지 어댑터의 `previous_build(self, last_good, incumbent)` 3번째 인자 전달 보정 및 테스트 추가([기본 기동 어댑터](../../scripts/rag_reflect_orchestrator.py#L155))
  - 재시작 후 재개 검증 시 `pending['build']`에 `featureProbe`/`probeUrl`/`expectedSubstring`/`expectedJsonField` 보존 및 테스트 추가([재개 상태 저장](../../scripts/rag_reflect_orchestrator.py#L258))
  - `_reclaim()`이 `rag_stale_lock_reclaimer`와 `central_exec_coordinator.inspect_and_reap_stale(verify_runs=True)`를 함께 호출해 `ttl_expired` 회수와 `HOLD_AMBIGUOUS` 보존을 스캐너와 일치시킴([잠금 회수](../../scripts/rag_reflect_orchestrator.py#L124))
  - `ForceRestart-RAG.bat`의 `AWX_FORCE_RESTART_DRY=1` 분기를 `bat_run_hook.cmd begin` 호출 위로 이동해 dry-run 원장 부작용 제거([ForceRestart-RAG.bat](../../ForceRestart-RAG.bat#L33))
- **운영 연결 보류 사항 (형제 함대 충돌 방지)**:
  - 형제 함대 `agy-7cbb9a67`이 `CONTINUE` 상태(`d04` `run/g2-runtime/manage.py` 리스 활성)이므로 `run/g2-runtime/manage.py promote --boot-jar`, `scripts/rag_main_lifecycle.py`, `scripts/vibe_chat_autorefresh.py`, `Start-RAG.bat`, `Close-RAG.bat` 직접 수정은 형제 함대 종료 이후 별도 인수 대상으로 분리 유지했다.
  - 기본 Gradle 빌드 어댑터는 변경별 기능 프로브 명세(`featureProbe`)를 자동 생성하지 않으므로, 호출자 또는 `build.featureProbe` 입력이 없을 때 검증기는 안전하게 `PENDING_SERVER_REFLECTION`을 유지한다.
  - 공개 `https://abandonwareai.kro.kr/chat`는 로컬 `127.0.0.1:18180`과 별도 배포·프록시 검증 경계로 분리되어 있다.
