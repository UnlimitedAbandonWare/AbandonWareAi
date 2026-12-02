# 2026-11-18 코덱스 세션 임차 충돌(lease-conflict) 완화 및 동시성 락 규약 표준 (P0)

> **문서 ID**: `KB-20261118-LEASE-CONFLICT-REMEDIATION`  
> **우선순위**: **P0 (최우선)**  
> **수신 대상**: `codex`, `devin`, `grokbot`, `agy`  
> **기준 일시**: 2026-11-18 KST (09:33 재검증)  
> **실증 출처**: `scripts/codex_session_friction.py --tool-summary --since 2026-11-16 --max-files 24 --tail-kib 1024` — 원본 리포트: `data/agent-handoff/devin-6x-d1-session-lease-20261118-0915/friction-tool-summary.json`

---

## 1. 배경 및 실증 계량 데이터

2026-11-18 09:33 KST 재계측 기준, 창 `2026-11-16~19`의 최신 24개 세션 꼬리 표본(대상 424개 중 24개 선택, 5개 파일은 끝 1MiB만 판독)에서 완료 셸 명령 **276건 중 26건 실패**가 관측되었습니다. `lease-conflict`는 **중복 제거 기준 5건(실패의 19.2%)**, 사고 귀속(attribution) 기준 7건으로 집계되었습니다:

1. **`scripts/codex_work_checkpoint.py`**: 14회 호출 중 2회 실패 (`lease-conflict`), 누적 86.2s / 최대 61.8s — 표본 내 최장 wall
2. **`scripts/agent_scope_lease.py`**: 12회 호출 중 2회 실패 (`lease-conflict`), 최대 7.1s — 획득 경합이며 지연 아님
3. **`start-rag.bat`**: 2회 호출 중 1회 실패 (`lease-conflict`), 최대 0.7s
4. **미귀속 python/other 패밀리**: family 합산 python=3, other=2 (named-script 귀속분 포함); 09:12 스냅샷(268/25/422)에서는 미귀속 2건이 별도 버킷으로 잡혀 총 7 attributions

**타임아웃 상관**: `timeout` 클래스는 other=3, node=1에만 존재하며 lease-conflict가 난 스크립트 행에는 timeout 0건 — 두 클래스는 이 표본에서 분리됩니다. 상관은 인과가 아니라 **보유 시간(hold-window) 경로**: checkpoint의 61.8s 최장 wall이 동시 진입 워커의 `check` 충돌(exit 7) 창을 넓힙니다. `repeatExtraCalls=10`은 충돌 후 재시도 폭풍의 크기입니다.

이러한 충돌은 대규모 멀티에이전트(Devin 최대 10+, Codex 동시 세션)가 동일하거나 인접한 작업 경로에 동시 진입할 때 파일 락 경합 및 Stale(미해제) 임차로 인해 발생했습니다.

---

## 2. 근본 원인 분석

1. **선점 확인(check) 생략 + 동시 획득 지터 부재**:
   여러 워커가 `check` 없이 거의 동일한 밀리초 단위로 `claim`을 호출하여 원자적 잠금 경쟁에서 탈락(exit 7). 스크립트는 재시도를 내장하지 않으므로 호출자 지터가 없으면 즉시 실패로 기록됨.
2. **Stale Lock 방치 (반납 누락)**:
   비정상 종료된 워커가 `done|abort`로 반납하지 못한 lease는 TTL/heartbeat 만료 후에도 **소유자 사망이 입증될 때까지** 겹치는 대상을 계속 차단. `recover`/`reclaim`/`gc` 입증 절차가 돌지 않으면 후속 워커는 영구 대기.
3. **checkpoint 장기 보유 창(hold-window)**:
   `codex_work_checkpoint.py`의 begin/seal은 `--lease`로 받은 target-scoped lease 위에서 최대 61.8s(표본 최장) 실행 — 보유 창이 길수록 동시 진입 워커의 충돌 확률이 커짐.
4. **18180 기동 시 불필요한 락 요구**:
   `start-rag.bat` 기동은 프로젝트 규칙상 **100% 전면 자유(FREE)**임에도 일부 레거시 호출 경로에서 배타적 포트/파일 락을 검증하려다 실패 유발.

---

## 3. 표준 완화 규약 (SSOT)

### 규약 1: 100% 비겹침(Disjoint) 파일 스코프 선언
- 모든 Devin 및 Codex 작업 지시서(Brief)는 `수정 허용:` 목록에 서로 겹치지 않는 배타적 파일 경로만 지정해야 합니다.
- 스코프가 겹치는 파일이 감지될 경우, 디스패처는 해당 브리프의 실행을 즉시 스케줄링 대기(`CONFLICT_DEFERRED`) 처리합니다.

### 규약 2: check → claim 선점 확인 및 지터 재시도 (실 CLI 계약)
- 쓰기 전에 항상 `check`로 충돌을 선제 확인합니다(충돌 시 **exit 7**):
  ```powershell
  python -B scripts/agent_scope_lease.py check --path <경로> --task <TASK_ID>
  ```
- exit 7이면 호출자 측에서 100ms~500ms 무작위 지터 후 최대 3회 재시도한 뒤 `claim`으로 lease를 개시합니다:
  ```powershell
  python -B scripts/agent_scope_lease.py claim --agent <devin|codex|grok> --task <TASK_ID> --path <경로> --ttl <1-540분, 기본 180>
  ```
- 스크립트는 자동 재시도를 내장하지 않습니다 — 지터·재시도는 **호출자(디스패처/래퍼) 책임**입니다.
- 보유 중에는 `heartbeat --task <TASK_ID>`로 TTL을 갱신하고, 완료·중단 시 `done|abort --task <TASK_ID>`로 반드시 반납합니다.

### 규약 3: Stale Lock 자가 소거 — '소유자 사망 입증'이 전제 (Janitor Sweep)
- **만료만으로는 절대 회수하지 않습니다.** 계약상 만료된 lease도 `recover`/`reclaim`이 같은 호스트의 소유자 사망을 입증할 때까지 겹치는 대상을 계속 차단합니다.
- 입증 순서: `who`로 상태 확인(`live|stale|orphan`) → 소유자 PID/heartbeat 사망 확인 → `reclaim`/`gc` 실행:
  ```powershell
  python -B scripts/agent_scope_lease.py who --json
  python -B scripts/agent_scope_lease.py reclaim --targets <대상> --task <내TASK_ID> --stale-grace <분> --dry-run
  python -B scripts/agent_scope_lease.py gc --task <내TASK_ID> --dry-run
  ```
- `--dry-run`으로 먼저 확인하고, `claim` 경로의 자동 회수(`staleReclaim.reclaimed`)는 입증된 stale에 한해 작동합니다.
- 자기 lease 유효성 재확인: `verify --task <TASK_ID>` (쓰기 직전 필수), 특정 작업 상태: `show --task <TASK_ID>`.

### 규약 4: 18180 및 서버 재기동 완전 개방 불변식
- 18180/18190 포트 재기동 시 배타적 lease 획득을 요구하지 않습니다.
- 브리프나 지시서에 "재시작 금지"를 명시하는 것 자체가 엄격히 금지됩니다.

---

## 4. 검증 및 인수 기준 (Acceptance)

- [x] `data/agent-handoff/devin-orchestrator/codex-session-lease-audit.json` 정량 등록 — 09:33 KST 실계측으로 재검증(276 commands / 26 failed / dedup 5 events / 7 attributions)
- [x] 타임아웃 상관 분석 등록 — timeout 클래스(other=3, node=1)와 lease-conflict는 분리된 클래스; 상관은 checkpoint hold-window 경유 간접 경로
- [x] 실 CLI 계약(`who|check|claim|verify|heartbeat|done|abort|recover|reclaim|gc|show`)과 규약 명령 정합화 — 이전 판의 `acquire --timeout-sec`·만료 즉시 회수 기술은 실 계약과 불일치하여 교정
- [x] Stale lock은 `who` → 소유자 사망 입증 → `reclaim|gc --dry-run` 순서로만 회수(만료 단독 회수 금지)
- [x] 6대 출격 데빈 간 100% 독립 파일 배정 준수
