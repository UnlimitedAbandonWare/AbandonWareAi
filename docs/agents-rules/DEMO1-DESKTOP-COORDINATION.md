# Antigravity·Codex Desktop 협업

여섯 지휘 세션(`agy-01..03` + `codex-01..03`)은 프로젝트의 기존 Shared Vision 명령에 `commander`를 붙여 같은 기록을 읽고 갱신합니다. 작업 담당권을 확보한 후 기존 `agent_scope_lease.py` 절차로 편집 권한을 확보합니다. 지원 요청과 인계는 수신 세션이 같은 신호 ID와 작업 ID를 지정해 ACK를 남깁니다.

| 슬롯 | 주요 역할 | 기본 SOL 6.2 | 배정 후보 상한(Devin) |
| --- | --- | ---: | ---: |
| `agy-01` | Antigravity A — 실행 인프라·포트·복구 안정화 | 2 | 20 |
| `agy-02` | Antigravity B — 소스 개발·에이전트 지휘·범위 조율 | 2 | 20 |
| `agy-03` | Antigravity C — 통합 검증·간섭 관측·조화성 계량 | 1 | 20 |
| `codex-01` | Codex 01 — 아키텍처·큐 소유·최종 통합 | 2 | 20 |
| `codex-02` | Codex 02 — 코어 소스·집중 하네스 개발 | 2 | 20 |
| `codex-03` | Codex 03 — 회귀 검사·브라우저 검증·증거 대조 | 1 | 20 |
| 합계 | 6개 상위 지휘 세션 (실행 상한: SOL 5 · Devin 20 · Ultra 28단위 비중복) | 10 (후보) / 5 (동시 목표) | 120 (전역 후보 풀; 실실행 상한 20 별도) |

기본값(`6 x 20 = 120`)은 **작업 배정 후보 상한**이며 120개 동시 출격을 뜻하지 않습니다. 전역 동시 실행 상한은 Devin 최대 **20개**(`passive_capacity.py`·`devin_dispatch.ps1`), SOL 6.2 목표 **5개**, Antigravity Ultra 통합 실행 예산 **28단위**(`3` 상위 세션 + `5` SOL + `20` Devin, 부모-하위 에이전트 중복 차감 금지 및 `taskKey` 중복 출격 차단)로 분리 관리합니다. `counts`의 `null`은 최근 활성 수 근거가 없다는 뜻입니다. `pulse --sol62 N --devin N --count-ref REF`로 정확한 실행 ID에 귀속되는 집계 영수증을 기록합니다. 세션에서 보고한 수에 출처와 관측 시각이 붙습니다. 활성 수와 상태는 15분이 지나거나 로컬 부팅 이후 새 관측이 없으면 다시 확인해야 합니다.

## Desktop에서 사용

프로젝트 루트는 `C:\AbandonWare\demo-1\demo-1\src`입니다. 각 Codex Desktop 지휘 대화의 터미널에서 `status`를 먼저 읽고 본인에게 지정된 슬롯으로 `pulse`를 실행합니다. 실행 환경의 `CODEX_THREAD_ID`는 명령 내부에서 지문화합니다. Desktop의 실제 출처를 확인할 때는 해당 대화의 첫 번째 세션 메타데이터나 신뢰된 네이티브 훅 영수증을 대조합니다.

```powershell
python -B scripts/shared_vision_hub.py commander status
python -B scripts/shared_vision_hub.py commander pulse --slot codex-01 --can-handoff
python -B scripts/shared_vision_hub.py commander inbox --slot codex-01
```

Antigravity에서는 운영자가 공식 클라이언트에서 협업 지시서를 열고 프로젝트 터미널에서 같은 명령을 사용합니다. 슬롯에 처음 연결할 때 임의 UUID를 만들고 다음 명령에서도 같은 값을 사용합니다. 상태에는 수동 연결 출처가 표시됩니다.

```powershell
$CoordInstance = [guid]::NewGuid().ToString()
python -B scripts/shared_vision_hub.py commander pulse --slot agy-01 --instance $CoordInstance --can-handoff
python -B scripts/shared_vision_hub.py commander inbox --slot agy-01
```

두 클라이언트에서 협업 명령은 프로젝트 내부 진입점으로 실행합니다. Antigravity의 샌드박스가 `D:\auto` 접근을 제한하는 경우에도 정본의 조회는 프로젝트 내 `status`로 합니다. D 드라이브 TXT 표시에 실패하면 명령이 `views=publish-required`를 반환합니다. 운영자가 프로젝트 터미널에서 `commander publish`를 실행하면 저장된 기록으로 표시 파일을 다시 만듭니다.

## 작업 및 요청

아래 예시는 Codex 슬롯의 읽기 검증입니다. 쓰기 작업은 `--read-only`를 빼고 경로를 추가합니다. 폴더와 하위 경로도 서로 겹치는 쓰기 범위로 처리합니다. 선행 작업은 `--depends-on`, 대기 이유는 `pulse --task TASK --state WAITING --waiting-for REASON`으로 기록합니다.

```powershell
python -B scripts/shared_vision_hub.py commander claim --slot codex-01 --task demo-review-01 --read-only --goal 'Shared Vision 회귀 확인' --accept-command python -B -m unittest discover -s scripts -p test_shared_vision_orchestration.py
python -B scripts/shared_vision_hub.py commander pulse --slot codex-01 --task demo-review-01 --state WORKING
python -B scripts/shared_vision_hub.py commander send --slot codex-01 --kind REVIEW_REQUEST --task demo-review-01 --to codex-02 --note '같은 작업 ID로 회귀 결과를 대조'
```

수신자는 `inbox`에서 신호를 확인하고 `ack --slot codex-02 --task demo-review-01 --signal SIGNAL_ID --receipt RECEIPT_ID`를 기록합니다. `RATE_LIMIT`은 `send --kind RATE_LIMIT --provider devin --ref RUN_OR_EVENT_ID`로 남깁니다. 인증 오류, 로컬 타임아웃, 전달 미확인은 `BLOCKED`와 각각 `AUTHENTICATION`, `LOCAL_TIMEOUT`, `DELIVERY_UNKNOWN`으로 기록합니다. 다른 슬롯에서 충돌 없는 작업이나 기존 결과 검증을 진행합니다. 기존 실행 ID와 공급자 입장 상태를 다시 확인한 뒤 같은 작업을 재개합니다.

`verify`는 처음 등록한 수락 명령을 실행하고 종료 코드, HEAD, 소유권 세대, 코드 파일 해시와 출력 해시만 로컬 영수증에 남깁니다. 쓰기 작업은 바뀐 파일마다 `--postimage`를 제공합니다. 이어 `complete`가 같은 입력과 성공 영수증을 대조해 담당권을 닫습니다.

담당권 확보 시 수락 명령을 정하지 못했다면 작업 소유자가 `plan-check --task TASK --accept-command COMMAND ...`로 한 번 등록할 수 있습니다. 중단하거나 다른 작업에서 이미 처리한 경우에는 작업자와 리스 상태를 대조하고 `release --task TASK --reason REASON --receipt RECONCILIATION_ID`로 이전 작업을 기록에 남겨 닫습니다.

```powershell
python -B scripts/shared_vision_hub.py commander verify --slot codex-01 --task demo-review-01 --receipt demo-review-01-check --run python -B -m unittest discover -s scripts -p test_shared_vision_orchestration.py
python -B scripts/shared_vision_hub.py commander complete --slot codex-01 --task demo-review-01 --receipt demo-review-01-check
```

## 인계와 재시작

1. 발신자가 `pulse --can-handoff` 후 `send --kind HANDOFF --task TASK --to SLOT --confirmed FACTS --evidence REF --next-check CHECK`를 실행합니다. 변경 위치는 `--changed`, 미해결 항목은 `--open-item`으로 남깁니다.
2. Antigravity와 Codex 사이에서는 기존 [Orchestra 수동 개발 인계 절차](DEMO1-SWE21-SOL-ORCHESTRATION.md#manual-development-handoff)를 사용합니다. 같은 작업의 기존 `--continuation` 신호를 `--orchestra SIGNAL_ID`로 연결하고 운영자가 수신 클라이언트에서 지시서를 엽니다. 기본 Orchestra 저장소의 하위 저장소는 `--orchestra-store`로 지정합니다.
3. 수신자가 `inbox`에서 확인한 뒤 `ack`를 실행합니다. 발신자는 활성 작업자와 기존 리스를 정리하고 `transfer --task TASK --signal HANDOFF_ID --ack ACK_ID`를 실행합니다. 현재 수신자 세대, 수정 파일 해시, HEAD, 기존 소스 리스를 대조한 뒤 수신 슬롯에 대기 중인 작업으로 넘어갑니다.
4. 재시작 후 동일 세션은 `pulse`하고 기존 실행 ID와 체크포인트를 대조합니다. 미완료 작업은 대기로 돌아가며 재시작 이전 ACK를 소유권 이전에 재사용할 수 없습니다. 새 세션으로 교체할 때는 기존 좌석이 `STALE`인 상태에서 이전 지문과 조정 근거를 `pulse --previous FINGERPRINT --reconciled RECEIPT_ID`로 함께 남깁니다.

기록 정본은 `var/shared-vision/commanders/protocol.sqlite3`(Python `3.11.15`/SQLite `3.50.4` WAL-reset 버그 회피를 위해 `journal_mode=DELETE`, `synchronous=EXTRA`, 짧은 `BEGIN IMMEDIATE` 트랜잭션 사용)과 `state.json` 미러입니다. `commander signal`(13개 표준 신호 `REQUEST`·`RESERVED`·`ACK`·`RUNNING`·`HEARTBEAT`·`THROTTLED`·`UNKNOWN`·`HANDOFF`·`COMPLETED`·`VERIFIED`·`ACCEPTED`·`FAILED`·`CANCELLED`), `commander protocol-status`, `commander reconcile-boot`로 양방향 11개 상태 필드를 대칭 조회·기록합니다. 로컬 통신 끊김·타임아웃은 원격 종료가 아닌 `UNKNOWN`으로 격리하며 원격 확인 전 재출격을 차단합니다. Windows Named Pipe(`\\.\pipe\awx-orchestra-*-<slot>`)는 비차단 `{revision, seq}` 깨우기 힌트만 전달합니다. `D:\auto\abandonware-agent-coordination`의 TXT/MD(`ORCHESTRATION_OVERVIEW.md`) 파일은 리비전 펜싱된 사람용 파생 현황이며 출격·소유권의 원본 저장소가 아닙니다. 상대방 결론은 `peerConclusionAdvisoryOnly`로 취급하고 충돌·오염 시 `isolate_polluted_attempt`와 독립 검증(`VERIFIED` by `verifier != owner`)으로 해결합니다. 비공개 대화, 인증정보, 로그 원문 대신 실행 ID, 검사 영수증 ID, 소스 경로와 확인된 사실을 입력합니다.


## 적응형 동적 자원 배분(초기 AGY 6 · Codex 3) 및 6차원 상호 시야 공유 (2026-12-13)

- **탄력적 데스크탑 비율과 비고정 역할**: 초기 운영 기준은 **Antigravity Desktop 6세션(`agy-01..06`) + Codex Desktop 3세션(`codex-01..03`)**이며(`roleLock=false`, `desktopBoundAgents=false`, `mutablePerWave=true`), `commander topology --agy-sessions N --codex-sessions M --center <agy-focused|balanced|codex-focused|demand-scaled>` 명령으로 활성 작업·기존 `runId`·체크포인트를 보존한 채 실시간 재배분할 수 있습니다. 각 세션의 역할 힌트는 `commander pulse --role-focus "<role>"`로 턴·웨이브 단위로 유연하게 전환합니다.
- **데스크탑 비종속 공용 풀 (`SOL 6.2 <= 5`, `Devin <= 20`)**: `scripts/orch/dyn/desktop_allocator.py`가 작업 범위, 기존 검증 흔적(`trace_reuse_index`), 재작업률, 호스트 CPU/RAM 및 공급자 입장에 따라 `DIRECT_DESKTOP` → `SURGICAL_HYBRID` → `SLIM_WAVE` → `FULL_ADAPTIVE_FLEET` 강도로 SOL 6.2·Devin을 필요한 시점에만 적정 배치하고, 활성 시 독립 검증 슬롯 1개를 유지합니다.
- **6차원 상호 시야 공유 (`scripts/orch/mutual_vision.py`)**: 진행·방향, 경험·판단(`git_experience_recall`·`agy-context-sentinel`·`know.py`), 소스·검증(`verifyQueue`·SHA-256·`trace_reuse_index`), 정량지표(`Agent Eye`·`allocation_strategy.json`·미관측 `NOT_OBSERVED`), 성공·실패 사례·개선점(`COUNTEREXAMPLE_GUARDS`), 가용 역량·자동화 브리지를 양방향 상보 관점으로 합성합니다.
  - Antigravity MCP: `agy_turn_cockpit(focus="vision:codex")`, `agy_turn_cockpit(focus="vision:mutual")`, `agy_turn_cockpit(focus="alloc:recommend")`
  - Codex Desktop CLI: `python -B scripts/codex_turn_start_cli.py --for codex --mutual-vision --json`
  - 공용 CLI: `python -B scripts/orch/mutual_vision.py inspect --for agy|codex --focus "<goal>" --max-bytes 2400 --json`
