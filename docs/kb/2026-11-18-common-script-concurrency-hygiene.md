# 2026-11-18 다중 Devin 무충돌 동시성 보장 가이드 — 공통 스크립트 & Lease 위생 규약 (P0)

> **문서 ID**: `KB-20261118-COMMON-SCRIPT-CONCURRENCY-HYGIENE`
> **우선순위**: **P0 (최우선)**
> **수신 대상**: `devin`, `codex`, `agy`, `grokbot`
> **기준 일시**: 2026-11-18 12:32 KST (12:38 KST 1034 런 재검증 — §7 참조)
> **보조 스펙**: `data/agent-handoff/lease-conflict-guard.json` (awx.lease-conflict-guard.v1)
> **선행 문서**: `docs/kb/2026-11-18-codex-session-lease-conflict-remediation.md` (실 CLI 계약·완화 규약 SSOT), `data/agent-handoff/devin-orchestrator/disjoint_lease_registry.json`

---

## 1. 목적과 실측 근거

멀티 Devin/Codex 동시 가동에서 공통 스크립트(`__patch_drop__/source_edit_session.ps1`, `scripts/agent_scope_lease.py`, `scripts/codex_work_checkpoint.py` 등)가 lease 충돌을 일으키는 경로를 구조적으로 차단한다.

실측(2026-11-18 09:33 KST friction 계측, 24개 세션 꼬리 표본): 완료 명령 276건 중 26건 실패, `lease-conflict` 중복 제거 5건(실패의 19.2%)·귀속 7건. 3대 실패 패턴:

| 스크립트 | 호출/실패 | 패턴 |
|---|---|---|
| `scripts/codex_work_checkpoint.py` | 14/2 | lease 보유 구간(hold-window) 최장 61.8s — 동시 진입자의 check 충돌 창 확대 |
| `scripts/agent_scope_lease.py` | 12/2 | 지터 없는 동시 `claim` 경합 → exit 7 (최장 7.1s, 지연 아닌 경합) |
| `start-rag.bat` | 2/1 | 재기동 FREE 불변식인데 레거시 경로가 배타 락 검증 → 0.7s 즉실패 |

라이브 스냅샷(12:32 KST, 읽기 전용 열거): 잠금 디렉터리 **57개 전량 만료·전량 scoped**(targetPaths 보유), 하트비트 212, 대기자 잔여 30, 격리 87. **만료 lease도 회수 전까지 자기 경로를 차단** — 회수 부채가 상존한다.

---

## 2. 충돌 구조 맵 (소스 계약 기준)

- **싱글톤 조정 락**: `__patch_drop__/.promotion.lock` — `Open-AwxCoordinationHandle`(FileShare.None, 5초 타임아웃, 50ms 폴링). `begin/end/verify/heartbeat/recover/bind-scope` 전부 이 핸들로 직렬화. **`begin`은 핸들을 잡은 채 방치 lease 전수 스캔(회수)까지 수행** → 잠금 수 증가 = 임계구간 지연 = 전 웨이브 convoy.
- **충돌 판정**: `Get-AwxSourceEditConflictDecision` — 겹침 = 접두사 포함관계. **타깃 미선언(legacy)/손상 lease는 모든 scoped 호출과 충돌**(`source-lease-blocked`). 만료 lease도 차단(만료≠해제).
- **패치 큐 게이트**: `__patch_drop__/*.patch` 대기분이 대상과 겹치면 desktop 역할 `begin` 차단 → exit 5 `patch-queue-blocked`.
- **status 함정**: manifest 없는 `status`는 전역 인벤토리 — 임의 blocking lease 존재만으로 exit 7. 내 충돌은 반드시 `status -Json -TargetManifest`로 판정.
- **종료 코드**: 0 ok / 2 smb / 3 owner·identity / 4 promotion-lock-busy / 5 patch-queue-blocked / 6 증거·매니페스트 / 7 충돌·경로존재 / 8 생성실패.
- **소유자 접미사**: 같은 topic이라도 소유자가 다르면 `<topic>.<ownerHash16>.lock`으로 분리 — topic 재사용이 아니라 targetPaths 겹침이 진짜 충돌 단위.
- **index.lock**: `.git/index.lock` 존재 시 manifest 없는 `begin`은 exit 6 — scoped(manifest 제시) 호출은 지시적 경고 우회.

---

## 3. 무충돌 동시성 규약 8개

### 규약 1: 디스패처 측 100% 비겹침 파티셔닝 (자동화 대상)
- 모든 브리프 `수정 허용:` 목록을 정규화(소문자, `/` 결합, rooted/`..`/`.git`/후행 dot·space/DOS명 거부) 후 pairwise 접두사 포함관계 판정.
- 겹침 감지 시 후발 브리프 `CONFLICT_DEFERRED` — 절대 동시 기동 금지.
- 각 워커에는 단일 매니페스트(`targets[].path`+`sha256`, 신규 파일은 `null`+`reservePaths`)만 발행.

### 규약 2: 워커는 자기 스코프 수명주기만 호출
- `check → (지터 재시도) → claim → heartbeat → done|abort` 순서만 사용.
- `claim` 경로는 수정 허용 목록과 정확히 일치. 목록 밖 경로 claim = 규약 위반.
- lease는 **등록·검증 구간에만** 보유 — 편집/빌드/LLM 호출을 임계구간에 넣지 않는다(홀드 목표 ≤120s).

### 규약 3: 충돌 선제 확인은 scoped status로
- `status -Json -TargetManifest <자기 매니페스트>`의 `targetConflict.conflictingLeaseCount`만 본다.
- manifest 없는 전역 `status`의 exit 7은 "내 충돌"이 아니라 "레지스트리에 blocking lease 존재" — 오판 금지.

### 규약 4: 지터 재시도는 호출자 책임
- 스크립트는 재시도를 내장하지 않는다. exit 7/exit 4 시 **100~500ms 무작위 지터, 최대 3회** → 이후 `CONFLICT_DEFERRED` 기록하고 다른 일을 먼저 한다.
- exit 3(소유자/identity)·exit 6(증거/매니페스트)은 재시도 금지 — 입력을 고친다.

### 규약 5: 만료 lease 회수는 janitor만, 입증 기반
- 만료 lease는 `ownerState=dead` + heartbeat 부재·만료가 입증될 때까지 차단. 수동 삭제 절대 금지.
- 회수 순서: `who --json` → `reclaim|gc --dry-run` → 입증분만 적용 → quarantine + `receipt.json`.
- 웨이브 시작 전 스윕 권고(현재 회수 부채 57건).

### 규약 6: 기동 스태거로 싱글톤 락 레이스 해소
- 디스패처는 워커 기동을 **≥4초 간격**(실측 근거 `devin_7x_orchestrator.py launch-all`) — 대형 웨이브는 10s(`dispatch-admission-spec`).
- 워커는 기동 직후 첫 lease 호출 전 0~2s 자체 지터를 추가해도 된다.

### 규약 7: 공유 진행 파일은 네임스페이스 분리
- 실측 최다 충돌 타깃: `data/agent-queue/devin.md`, `var/codex-loop/*/progress.md`.
- 진행 파일은 `<name>-<taskId>.md` 네임스페이스로 쓰거나, 공유 파일은 claim 선점 후 한 번에 append.
- 채널(`GROK_DOT_CHANNEL.md`)은 UTF-8 no-BOM **단일 라인** append만 — 원자 append는 병행 안전.

### 규약 8: 18180 재기동 완전 개방 불변식
- 18180/18190 재기동은 lease 없이 100% 자유. 락 검증 경로를 요구하는 호출은 레거시 버그로 보고(fix or bypass).

---

## 4. 공통 스크립트 접근 격리표 (요약)

| 스크립트 | 워커 허용 | 워커 금지 |
|---|---|---|
| `source_edit_session.ps1` | 자기 매니페스트 scoped begin/end/verify/heartbeat, scoped status | manifest 없는 status, recover, 스크립트 수정 |
| `agent_scope_lease.py` | check/claim/heartbeat/done/abort/who/show/reclaim·gc --dry-run | reclaim/gc 실행(non-dry-run), 범위 밖 claim |
| `codex_work_checkpoint.py` | 자기 lease 스코프 최소 대상 | 타 작업 lease 위 실행, autoflow 증거 삭제 |
| `wiki_refresh.py` | 자유(읽기 전용, 락 없음) | — |
| `orchestra_signal.py` | new 1회/list/validate | 타인 신호 move/link |
| `orchestra_board.py` | 자기 신호 후 --md 재생성 1회 | 반복 재생성 |
| `devin_*x_orchestrator.py`, `devin_dispatch.ps1` | status/plan 읽기 | launch-all/supervise/재디스패치 |
| `rulecheck/run.py` | `--files <자기 변경분>` (의무) | `--worktree --files` 조합(상호배타) |
| lease.json/locks/** | 읽기 전용 | 수동 삭제·수정(전부 증거) |

---

## 5. 싱글톤 락 지연 해소 가이드

`.promotion.lock`은 등록 게시만 직렬화(편집 세션 미포함). 지연 해소 순서:

1. **임계구간 단축**: begin의 전수 회수 스캔이 잠금 수에 비례 → 잔여 잠금을 janitor 스윕으로 상시 ≤40개 유지.
2. **스태거+지터**: 기동 4~10s 간격 + 호출자 100~500ms 지터가 convoy의 직접 해법.
3. **측정**: `source-edit-events/*.jsonl`의 `waitMs`가 등록 대기 시간. warn p95>1000ms, alert ≥5000ms(타임아웃).
4. **분리 판정**: `source-lease-blocked`(unknown scope)와 `source-target-overlap`(진짜 겹침)를 구분 — 전자는 레지스트리 위생 문제, 후자는 파티셔닝 문제.
5. **대기 잔여 청소**: `source-edit-locks/waiters/` 잔여 30건처럼 취소된 대기 등록은 주기 정리.

방어 메트릭 임계치 전체는 `data/agent-handoff/lease-conflict-guard.json`의 `defenseMetrics` 참조.

---

## 6. 수용 기준 대응표

- 본 문서는 코드/테스트 변경 없는 운영 가이드 — 빌드·테스트 NOT_RUN(사유 명시).
- 실증: 09:33 friction 계측(6x-d1 검증 완료) + 12:32 읽기 전용 레지스트리 스냅샷.
- 계약 정합성: exit 코드·충돌 사유·회수 조건 전부 `__patch_drop__/source_edit_lease_contract.ps1`, `source_edit_session.ps1`, `agent_scope_lease.py` 실구현 대조 완료.

---

## 7. 재검증 로그

### 2026-11-18 12:38 KST — 1034 런(PASTE_DEVIN_7x-d4-common-script-concurrency_20261118-1034) 재계측

동일 브리프 후속 런이 독립 재측정으로 본 규약의 유효성을 재확인했다. 규약 본문 변경 없이 관측치만 갱신.

**재측정 1 — 꼬리 표본(12:35 KST, 최신 24세션 tail)**: 완료 명령 266건/실패 30건, lease-conflict 3건(python 1 + node 2). `agent_scope_lease.py`·`source_edit_session.ps1` **무실패(각 4 calls/0 failed)** — 스태거·scoped 호출 규약 하에서 공통 스크립트가 정상 수명주기로 동작 중임을 확인.

**재측정 2 — 3일 전체 창(12:36 KST, 462세션 전량)**: lease-conflict 귀속은 lease 도구군에 집중 — `agent_scope_lease.py` 31, `codex_work_checkpoint.py` 18, `source_edit_session.ps1` 16, `source_edit_lease_contract.ps1` 6, `uaw_autolearn_boot.py` 6, `work_journal.py` 6, `gradlew.bat` 6, `run_verified_command.py` 5. 실패 표본은 전부 `(no output)`이라 클래스 판정은 집계 시그니처 기반.

**신규 패턴 — 래퍼 귀속 유의**: `scripts/run_verified_command.py`는 자체 lease 코드가 없음에도 3일 창 lease-conflict 5건으로 집계된다. 감싼 명령의 stderr/stdout이 `lease|targetconflict` 텍스트를 물려주기 때문. 검증 래퍼가 lease 보유 명령을 감싸면 홀드 윈도가 검증 시간만큼 확장되므로 **검증 실행은 lease 해제 후**가 원칙이다(§3 규약 2의 홀드 윈도 예산과 동일 논리).

**라이브 레지스트리 재스냅샷(12:38 KST)**: 잠금 58개(active 1 + expired 57 + corrupt 0, 전량 scoped). 신규 active = `speed18-audio-finish.lock`(owner `speed18-parent`, 대상 `dabark/voice-input.js` + 테스트, 만료 03:54Z) — 정상 수명주기. 대기자 잔여 30, 격리 88(87+1), 이벤트 6800, conflict 누적 216/최근 2일 0건. 회수 부채 57건 지속 → §5 1순위(janitor 스윕) 유효.

**결론**: 규약 8개·격리표·지연 해소 5단 전부 현 상태와 정합. ENFORCED 유지.
