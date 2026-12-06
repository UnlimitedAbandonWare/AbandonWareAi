# AGY5 V2 — Antigravity Desktop 5세션 통합 지휘·실행 흔적 응용·동적 공정 배분 최종 보고 (2026-12-06)

> **지휘 세션**: Antigravity `77e5a203-e6fb-406c-8eb1-dd5a1d658ae6` · **기준 브랜치/커밋**: `codex/owned-runtime-browser-restart` @ `d325a1e2d00e7c45226ed7c455a543ad4feda6a7`
> **투입 에이전트**: SOL 6.2 Thinking ×5 (`SOL-1..4` V2 심층 설계 + `SOL-5` 구현 불참 독립 검증 R1~R7) · Devin ×20 (기존 플릿 `agy-ff4a9d80307275ef760a2380` 중복 재출격 없이 계승·회수)
> **산출물 및 검증 영수증**: `docs/ops/agy5-parallel-20261206/`, `var/agy5-parallel-poc/v2/`, `data/agent-handoff/agy5-parallel-20261206/MAP.md`

---

## 0. 핵심 결론 요약 (Executive Summary)

1. **기존 V1 자산 계승 및 라이브 플릿 진전 (`7 PASS → 14 PASS`, 고아 `d01` 라이브 회수)**:
   - 신규 Devin 20개 중복 출격 없이 기존 매니페스트(`agy-ff4a9d80307275ef760a2380.fleet-progress.json`)를 계승해 **`d02~d14, d17` 총 14건 검증 완료(PASS)**를 회수·색인했고, 로컬 타임아웃으로 `ledger.json` 기록 전 끊겨 `REGISTRATION_HOLD`에 묶여 있던 **`d01`의 원본 실행 ID(`20261206-073706-analyze-how-antigravity-desktop-14b183`)를 무중복 회수(`registered: 18 → 19`, `blocked: 1 → 0`)**했다. 나머지 `d15, d16, d18, d19` 4건은 공급자 복구 램프(`canonical_ramp`, cap 2) 대기열(`QUEUED/PENDING`)에서 활성 supervisor(`pid 34088`)가 관리 중이다.
   - 타 세션이 선행 반영한 외부 편집(`scripts/devin_fleet_supervisor_helper.py` `refresh_strategy=bool(ok)` 10줄)을 손상 없이 100% 보존했다.
2. **실행 흔적 및 반례의 능동적 응용 체계 구축 (`scripts/orch/trace_reuse_index.py` + `MAP.md`)**:
   - 89개 최근 플릿 계획(1,417개 작업) 분석 결과 **43.61%(618건)**가 세션 간 동일 목표 중복(`d07`)이었음을 실측했다. 무거운 외부 벡터 DB 추가 없이 표준 라이브러리 기반 **6단계 SHA-256 검증 흔적 인덱스**(`DIRECT_REUSE`, `CONDITIONAL_REUSE`, `ADAPTABLE_PATTERN`, `REVERIFY_REQUIRED`, `DEPRECATED_CANDIDATE`, `UNCONFIRMED`)와 **8대 반례 가드(`COUNTEREXAMPLE_GUARDS`)**를 구축하고 검증 완료된 32건을 정본 색인(`var/central-coord/verified_trace_index.jsonl`)했다.
3. **동적 공정 배분 Mode C 고도화 및 SOL-5 7차 독립 수락 (`ACCEPT_ISOLATED_V2`)**:
   - V1 정적 공정 배분(Mode B)의 3대 한계(① `600s` epoch 경계 + `prefetch=1`로 한도 16에서 최대 19~20석 초과, ② `60s` 폴링 공백으로 인한 `-1.2~-1.6%` 처리량 손실, ③ 의존성 차단 `READY` 수요 과대계상 및 누적 `served` 독점 기아)를 **Mode C**로 해결했다: **실행 가능 수요만 집계(`dep_blocked` 분리) + `os_running` 정확 차감 + 초과 0(`prefetch=0`) + 경합 잔여석 한정 단조 `lastGrantSeq`(`≤N`회 내 배정 보장) + P0 임계경로 우선권 + 바이트 락 좌석 원장(`fair_share_leases`) 및 `submit()` 건별 원자적 좌석 획득(`claim_seat=True`) + 지터 기반 `12~15s` 고속 보충**.
   - 구현에 일절 참여하지 않은 **SOL-5(`01a2485d-8e80-79e1-8de1-89327dac61be`)**가 4·5·6차에서 찾아낸 미묘한 경합 반례들(유령 피어 600s 잔류, `submit()` 중 45s 예약 만료 시 24건/17건 초과 등록, `result.json` 정규 해시 외 대체 해시 허용)을 전수 교정하여 **7차 최종 검증에서 코드·반례 전 항목 `PASS` 및 `ACCEPT_ISOLATED_V2`**를 획득했다(`228 passed / exit 0`, SHA-256 `16/16` 일치).
4. **지휘·훅·코디네이터 병목 실측 제거**:
   - Antigravity 12개 세션 트랜스크립트 실측(`d10`)에서 확인된 `>12KB` 한글 지시서의 `"yield to Codex"` 187~218회 중복 주입(세션당 ~92~107KB 컨텍스트 낭비)을 차단(`agy` 소유 매니페스트 승격 + 정적 크기 경고 `invocation ≤ 8` 상한, `mid_turn_hold`는 무제한 유지)하고, `awx_auto_trigger_engine.py`의 깨진 `vsr.resolve_ask` 호출을 실존 `vsr.resolve`로 복구했다.
   - 5×20 부하에서 88% `state-lock-busy`를 유발하던 `central_exec_coordinator.py`의 `reap_stale()` 매 클레임 92개 매니페스트 재스캔(21회 → **1회 공유**)과 `read_status(read_only=True)` 배타 락 대기를 제거했다(`d13`).
5. **운영 기본값 정책 (`HOLD_DEFAULT_OFF_PENDING_LIVE_CANARY`)**:
   - Mode C는 순수 경합(`S1`)에서 대기 `p90`을 **`4,714.5s → 30.0s(-99.36%)`**로 줄이면서 처리량 손실을 `-0.38%`(`C_TRACE` 결합 시 **`+14.3%`** 향상)까지 좁혔으나, 이질적 DAG(`S2`)에서는 공정 배분 고유의 꼬리 작업 지연(Price of Fairness)으로 완료시간이 `+5.19~10.57%` 증가했고 공급자 회복 직후라 라이브 3·4·5세션 카나리가 `NOT_RUN`이므로 **운영 기본값은 `AWX_FLEET_FAIR_SHARE=0`(OFF)으로 정직하게 유지**한다.

---

## 1. 이전 작업 계승 및 현재 상태 대조 결과

| 점검 항목 | V1 보고 시점 | V2 착수·마감 대조 결과 (실측 근거) |
|---|---|---|
| **Devin 20 플릿 (`agy-ff4a9d80307275ef760a2380`)** | 7 PASS, 11 공급자 대기, 1 등록 보류(`d01`), 1 선행 대기(`d20`) | **14 PASS**(`d02~d14, d17` 보고서 회수·색인 완료), **4 QUEUED/PENDING**(`d15, d16, d18, d19`), **1 고아 ID 라이브 회수**(`d01` → `20261206-073706-...`, `DELIVERY_UNKNOWN` 보존), **1 선행 대기**(`d20`) |
| **플릿 Supervisor 생존 상태** | `pid 39684` `RUNNING` 기록 | `pid 39684` 사망 상태로 `RUNNING` 잔류 확인 → `_supervisor_dead` PID 검증 패치 적용 및 신규 supervisor(`pid 34088`, `pidAlive=true`) 정상 재기동 |
| **타 세션 외부 편집 보존** | 확인 전 | `scripts/devin_fleet_supervisor_helper.py` 내 `refresh_strategy=bool(ok)` 10줄 SHA-256 대조 및 100% 보존(SOL-5 R4~R7 독립 검증 확인) |
| **SOL 6.2 Thinking 5세션** | V1 분석 종료 (`SOL-5` 3회 REJECT) | `SOL-1..4` V2 심층 설계 완료(`sol-01..04-v2-*.md`), `SOL-5` R4→R5→R6→R7 적대적 재검증 끝에 **`ACCEPT_ISOLATED_V2`** 달성 |
| **집중 회귀 스위트** | 신규 30 + 기존 306 통과(기존 무관 실패 1) | 신규 18개 V2 스트레스·반례 시나리오 포함 **9개 스위트 228 passed, 16 subtests passed, 0 failed (`exit=0`)** (`var/agy5-parallel-poc/v2/pytest_v2.json`) |

---

## 2. Antigravity 5세션 분업·시너지 아키텍처 및 동적 지휘 강도

```mermaid
flowchart TB
  subgraph Commanders["Antigravity Desktop High ×5 (탄력적 역할 + 동적 지휘 강도)"]
    A1["AGY-1: 코어 백엔드·계약"]
    A2["AGY-2: 오케스트레이션·도구"]
    A3["AGY-3: 프런트엔드·/chat UX"]
    A4["AGY-4: 흔적 색인·지식 맵(Trace/Know)"]
    A5["AGY-5: 독립 수락·카나리·런타임 게이트"]
  end
  CDX["Codex Desktop Sub-Dealer\n(<1.6KB 정밀 교정·독립 재검토)"]
  TRI["6-Tier Trace & Counterexample Index\n(verified_trace_index.jsonl + MAP.md)"]
  LEASE["central_exec_coordinator + fair_share_leases\n(claim-edit · portAuth · 원자적 좌석 예약)"]
  POOL["단일 전역 실행 풀\nDevin swe-2-1-max (cap ≤20 / ramp ≤16)\n+ SOL 6.2 (세션당 기본 2, 여유 시 4+1)"]

  Commanders -->|"1) 재출격 전 SHA-256 조회"| TRI
  Commanders <-->|"absorb-codex / subdealer-brief"| CDX
  Commanders -->|"2) Mode C 공정 좌석·리스"| LEASE
  LEASE -->|"3) 건별 좌석 확인 후 위임"| POOL
```

### 2.1 동적 지휘 강도 (Dynamic Command Intensity) 기준
- **단순·국소 작업 (≤2 파일, 명확한 재현)**: 20-워커 플릿 출격 금지 → 해당 Antigravity 세션 직접 처리 또는 `<1.6KB` Codex Sub-Dealer 브리프로 즉시 교정(관리 오버헤드 최소화).
- **중간 규모 멀티 파일 작업 (3~6 파일)**: 먼저 `trace_reuse_index.py lookup` 및 `know.py`로 기존 검증 흔적 재사용 후, `SOL 1(설계) + SOL 1(독립 검증) + Devin 3~6(비겹침 구현/테스트)`만 슬림 배정.
- **대규모 캠페인 (멀티 도메인)**: 5세션 역할 분담(`AGY-1..3` 도메인 소유, `AGY-4` 흔적·중복 제거, `AGY-5` 작성자 분리 독립 수락·단일 `portAuth` 런타임 검증) + Mode C 공정 배분 하에 여유 슬롯 차용 운용.

---

## 3. 실행 흔적 및 반례 응용 메커니즘 (5월~12월 자산 연결)

무거운 외부 DB나 상시 데몬을 추가하지 않고(`demo1-stack-fit-pushback` 준수), `scripts/orch/trace_reuse_index.py`와 `data/agent-handoff/agy5-parallel-20261206/MAP.md`로 과거 흔적과 현재 소스를 SHA-256으로 연결했다.

| 분류 등급 | 판정 조건 (`lookup_reusable_trace`) | 에이전트 행동 규칙 |
|---|---|---|
| **`DIRECT_REUSE`** | `read-only` + 대소문자·내부공백 보존 `goalSha256`·`contextSha256`·`acceptanceSha256`·`allowedPaths` 완전 일치 + 참조 소스 전체 라이브 SHA-256 일치 + `result.json` 정규 SHA-256(`resultSha256`) 일치 | 동일 읽기 전용 Devin 재출격 생략, 검증된 기존 `runId`·`resultDir` 즉시 채택 |
| **`CONDITIONAL_REUSE`** | 참조 파일 SHA-256은 현재와 일치하나 목표/문맥/접근권한(`edit`)이 다르거나 구형 스키마 행인 경우 | 기존 보고서를 참고 입력으로만 첨부하고 신규 작업 범위·리스·사후해시 검증 수행 |
| **`ADAPTABLE_PATTERN`** | 파일은 변경되었으나 대상 경로에 검증된 과거 패턴 또는 `COUNTEREXAMPLE_GUARDS`(`CE-SOL5-01..05`, `CE-D01/D10/D13`)가 존재하는 경우 | 반례 가드 및 회귀 테스트 ID를 브리프 필수 체크리스트에 자동 주입 |
| **`REVERIFY_REQUIRED`** | 동일 계약이나 참조 소스 SHA-256이 1바이트라도 변경되었거나 `result.json`이 누락·변조·해시 불일치인 경우 | 과거 PASS 채택 금지, 변경 파일 기준 재검증 실행 |
| **`DEPRECATED_CANDIDATE`** | 저장소 파일 열람이 필요한 작업에 저장소 접근이 없는 `provider="mcp_cli"` 폴백을 배정하려는 경우(`d14` 52/57 실패 원인) | 배정 즉시 차단하고 저장소 접근 가능한 경로로 전환 |
| **`UNCONFIRMED`** | 일치하는 검증 흔적이 없거나 인덱스가 비어 있는 경우 | 신규 표준 검증 절차 수행 후 `PASS` 시 `collect()`가 자동 색인 |

- **5~10월 레거시 vs 11~12월 현행 구분**: 5~10월 자산(`Abandon.md`, 구 `AgyAutoTriggerTick`, 10월 역할표 등)은 아키텍처 의도·장애 교훈(`ADAPTABLE_PATTERN`)으로만 참조하고, 실행 배정·판정은 반드시 현재 파일 SHA-256이 일치하는 11~12월 영수증과 `know.py`(`CURRENT`) 지도에만 바인딩한다.

---

## 4. 동적 자원 배분 고도화 (V1 Mode B → V2 Mode C)

| 설계 축 | 기존 Legacy (A) | V1 공정 배분 (Mode B) | V2 동적 공정 배분 (Mode C, 신규) |
|---|---|---|---|
| **수요 계산 (`fleet_job_demand`)** | 미적용 (`cap` 전체 제출) | 모든 비모델차단 `READY` 포함 | **실행 가능(`runnable`) `READY`만 집계**, 선행 미충족 DAG 꼬리(`dep_blocked`) 분리 → 유휴 좌석 즉시 피어 대여 |
| **외부 점유 차감 (`external`)** | 미차감 | `own_running=None` 시 `inflight` 차감(미시작분 과소차감) | `state=="RUNNING"`만 세는 **`os_running`** 차감 → 외부 15 + 자기 `PENDING/DISPATCHING` 5 = **신규 0건** |
| **초과 예약 (`prefetch`) 및 경계** | 세션당 `16` (`5×16=80`) | 전역 `prefetch=1` + `600s` 벽시계 회전(경계에서 19~20석 초과) | **`prefetch=0` + 벽시계 회전 제거** → 모든 시점 총 배정 `≤ 16` 엄수 |
| **동률 해소 및 기아 방지** | 선착순 독점 | 누적 `served` 오름차순(`served=(50,0..)` 시 200회 기아) | 경합 잔여석 한정 단조 **`lastGrantSeq`(LRU) + `p0_ready` 우선권** → 과거 차용 이력과 무관하게 **`≤ N`회 반환 내 전원 배정** |
| **동시 tick·장시간 `submit()` 원자성** | 락 없음 | 스냅샷 계산만 수행 | **`fair_share_leases` 바이트 락 내 피어 스캔 + `submit()` 건별 `claim_seat=True` 재검증 + 만료 후 디스크 정본 재조회** |
| **보충 주기 (`compute_dynamic_interval`)** | 고정 `60~120s` | 고정 `60~120s` (`-1.2~-1.6%` 손실) | 공급자 정상(`cap > 0`) 대기 시 **지터 `12~15s` 고속 보충**, 공급자 제한(`cap == 0`) 시 **`60~120s` 백오프 유지** |

---

## 5. 작업 생명주기 11단계 분리 및 공용 인프라(Dispatcher · MCP) 정밀 진단

### 5.1 생명주기 및 공급자 제한 분리
- 로컬 대기 타임아웃(`LOCAL_WAIT_TIMEOUT`), 원격 전달 미확정(`DELIVERY_UNKNOWN`, `sub_registration_owner_exited`), 공급자 속도 제한(`RATE_LIMITED` / `429` 재시도 0), 검증 대기(`VERIFYING`)와 최종 수락(`ACCEPTED`)을 분리 유지했다.
- **라이브 `d01` 고아 등록 복구 원인 및 해결**: `C:\Users\nninn\grokbot-tools\devin-sub\runs` 내 14,874개 디렉터리 중 `brief-*` 디렉터리들이 사전순으로 `20261206-*` 뒤에 위치해 `_recent_recs(250)`을 가리고 있었음을 실측 발견했다. `devin_fleet_progress.py`의 `REGISTRATION_READER`에 **`-<hash[:6]>` 접미사 기반 `RUNS` O(1) 매칭**과 `campaign` 유무 무관 `passive_hold_recovery`를 적용해 실제 `d01`의 원본 ID를 중복 출격 없이 회수했다.

### 5.2 공용 인프라(`grokbot-tools` / 사용자 전역 MCP) 진단 및 격리 후보 패키지
라이브 공용 경로(`C:\Users\nninn\grokbot-tools\*`, `~/.gemini/config/mcp_config.json`)는 무단 수정하지 않고, `var/agy5-parallel-poc/v2/shared-infra-candidates/`에 단위 테스트(`5 passed`)가 완비된 후보 패치를 격리 준비했다(**승인 대기**):
1. **Dispatcher `owner: codex-sub` 붕괴 (`d05`)**: `devin_sub.py`가 모든 브리프를 단일 `owner: codex-sub`로 제출해 세션 간 공정 큐잉이 무력화됨 → `logicalOwner`(`orchestrationSession` > `campaign` > `standalone:<id>`) 전파 및 라운드로빈 선택기 구현(`shared_infra_proposals.py`).
2. **Repo-blind `mcp_cli` 오배정 (`d14`)**: 57건의 `fallback_exited` 중 **52건(91.2%)**이 저장소 파일 분석 작업에 저장소 접근권이 없는 `mcp_cli` 폴백을 배정해 발생 → 저장소 경로 참조 시 `mcp_cli` 배정 차단 가드 구현.
3. **MCP 프로세스 구조 및 중복 등록 실측 (`d09` + stdio 프로브 `mcp_stdio_probe.json`)**:
   - Python MCP 1개당 2개 PID(`uv` venv 래퍼 ~3.9MB + CPython 자식 ~22~84MB) 및 호스트별 1:1 `stdio` 서브프로세스는 Windows/MCP 표준 정상 동작이다.
   - **실제 비효율 3가지**: ① `~/.gemini/config/mcp_config.json`(`agy_fleet`)과 플러그인 `.agents/plugins/demo1-agy-fleet-orchestrator/mcp_config.json`(`demo1-agy-fleet-orchestrator_agy_fleet`)의 **동일 `agy_fleet_mcp.py` 이중 등록**(세션당 여분 프로세스 쌍 + 구 스키마 캐시 불일치), ② `devin_sub_mcp.py:43-70`의 매 호출 `devin_sub.py`(213KB) 전체 재해싱(20건 배치당 4.27MB 불필요 I/O → `(mtime_ns, size)` 캐시 후보 구현), ③ `codex exec`(SOL 6.2) 실행 시 `~/.codex/config.toml` MCP 서버 자동 상속(세션당 ~150MB).

---

## 6. 외부 공식 기술 문서 원문 대조 반영

검색 스니펫이 아닌 공식 원문 본문(`HTTP 200`, `var/agy5-parallel-poc/v2/ext_docs/` 저장 및 SHA-256 기록)을 직접 열어 설계·수치 기준과 대조했다:

| 공식 문서 (T1 원문 확인) | 핵심 원리 | V2 아키텍처 반영 지점 |
|---|---|---|
| **Kubernetes — API Priority and Fairness** | 우선순위 레벨 격리 + 동시성 한도 내 공정 큐잉으로 코끼리 흐름(elephant flow) 독점 차단 | 세션 그룹별 progressive fill + `p0_ready` 우선권 + 과거 차용분 기아 차단(`lastGrantSeq`) |
| **Google SRE — Handling Overload** | 과부하 시 무제한 큐잉·재시도 대신 빠른 거절/지연 및 클라이언트 측 스로틀링 적용 | `effectiveModelCap==0` 시 즉시 등록 보류, `401/403/429` 자동 재시도 0, 디스패처 큐 폭주 방지 |
| **Google SRE — Canarying Releases** | 카나리 배포 전 정량 수락/중단 임계치를 사전 선언하고 대조군과 비교 후 점진 확대 | `CANARY_GATES` 사전 선언(`S2` 완료시간 `+5.19~10.57%` 초과를 근거로 운영 기본값 OFF 유지 결정) |
| **AWS Builders' Library — Timeouts, Retries, and Backoff with Jitter** | 동시 폴러의 동기화 군집(thundering herd) 방지를 위한 지터 적용 및 타임아웃·원격 상태 분리 | Mode C 고속 보충에 `crc32` 지터(`12~15s`) 적용, 로컬 타임아웃 시 `DELIVERY_UNKNOWN` 보존 |
| **MCP Specification (`2025-06-18` Lifecycle)** | `stdio` 전송은 클라이언트-서버 1:1 서브프로세스 생명주기가 표준 | 호스트별 프로세스 분리 자체는 정상으로 판정하고 동일 세션 내 `agy_fleet` 이중 등록만 제거 대상으로 특정 |
| **Devin Docs (`Models` / `API`) & Antigravity MCP Docs & OpenAI Codex Docs** | 모델 티어·세션 한도, MCP 설정 계층, Codex 비대화형 검증 경계 | Free `swe-2-1-max` 전용 가드 유지, MCP 설정 중복 원인 규명, `SOL-5` 읽기 전용 독립 검증 분리 |

---

## 7. 정량 비교 검증 (A vs B vs C vs `C_TRACE`, 3·4·5세션 × 20 시드 + 실 파일시스템 카나리)

원본 데이터: `var/agy5-parallel-poc/v2/abc_benchmark_results.json` (총 1,280회 고해상도 `dt=5s` 시뮬레이션 + 실 파일시스템 멀티 매니페스트 동시 스레드 카나리).

### 7.1 Suite S1 — 순수 경합 기준선 (Lognormal `p50=1064s, p90=2005s`, 동시 도착 `stagger=0`, 20 seeds 평균)

| 세션 수 (N) | 방식 | 처리량 (jobs/h) | 완료시간 (h) | 큐 대기 p50 / p90 (s) | P0 첫 시작 최대 (s) | Jain 공정성 | 유휴 슬롯 (slot·s) | 최대 총 인플라이트 (cap=16) |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| **3** | **A (기존)** | 37.39 | 1.637 | 1,247.2 / 2,488.5 | 1,750.5 | 0.986 | 1,356.8 | **48 (초과)** |
| **3** | **B (V1)** | 36.96 | 1.656 | 38.2 / 156.0 | 60.0 | 0.987 | 1,599.2 | **18 (초과)** |
| **3** | **C (V2)** | **37.28** | **1.643** | **12.5 / 60.0** | **60.0** | **0.987** | **1,440.5** | **16 (초과 0)** |
| **3** | **C_TRACE** | **42.73** | **1.430** | **12.9 / 60.0** | **60.0** | **0.980** | **1,280.0** | **16 (초과 0)** |
| **4** | **A (기존)** | 38.19 | 2.116 | 1,903.5 / 3,616.5 | 2,880.0 | 0.987 | 1,519.8 | **64 (초과)** |
| **4** | **B (V1)** | 38.97 | 2.083 | 37.5 / 151.5 | 90.0 | 0.990 | 1,729.8 | **19 (초과)** |
| **4** | **C (V2)** | **39.13** | **2.069** | **13.1 / 60.0** | **90.0** | **0.989** | **1,638.5** | **16 (초과 0)** |
| **4** | **C_TRACE** | **44.34** | **1.823** | **12.8 / 60.0** | **90.0** | **0.986** | **1,453.8** | **16 (초과 0)** |
| **5** | **A (기존)** | 41.42 | 2.431 | 2,513.2 / 4,714.5 | 4,108.5 | 0.993 | 1,776.2 | **80 (초과)** |
| **5** | **B (V1)** | 41.05 | 2.460 | 35.2 / 166.5 | 90.0 | 0.994 | 2,666.5 | **20 (초과)** |
| **5** | **C (V2)** | **41.26** | **2.446** | **11.6 / 30.0** | **90.0** | **0.992** | **1,859.5** | **16 (초과 0)** |
| **5** | **C_TRACE** | **47.35** | **2.130** | **11.9 / 30.0** | **90.0** | **0.988** | **1,640.8** | **16 (초과 0)** |

### 7.2 Suite S2 — 혼합 단기/장기 + P0 임계경로 + DAG 의존성 (`stagger=0`, 20 seeds) 및 트레이드오프 분석
- **N=5 동시 도착 기준**:
  - **큐 대기 `p90`**: Legacy A `2,347.5s` → Mode B `84.0s` → **Mode C `31.5s` (`-98.66%` 단축)**; **P0 첫 시작 최대 대기**: `1,810.5s(30.2분)` → **`90.0s(1.5분)` (`-95.0%` 단축)**; **최대 총 인플라이트**: A `70` / B `20` → **C `16(초과 0)`**.
  - **완료시간 트레이드오프(Price of Fairness)**: Mode C(`1.311h`, `76.36 jobs/h`)는 Mode B(`1.331h`, 유휴 슬롯 `-30.2%` 개선)보다 빠르나, 초기 세션을 30분간 굶기며 장기 작업을 먼저 소진하는 탐욕적 FIFO(Legacy A `1.241h`) 대비 전체 배치 완료시간이 `+5.32%`(`N=3~5` 전체 `+5.19~10.57%`) 길어졌다(`C_TRACE` 적용 시 `1.277h`로 격차 축소). 사전 선언한 엄격 카나리 기준(`≤ +0.5%`)을 정직하게 적용해 `allGatesPassed=false`로 기록하고 운영 기본값 OFF 유지를 확정했다.

### 7.3 실 파일시스템 멀티 매니페스트 동시 스레드 카나리 (`filesystemMultiManifestCanary`)
- `N=3`: `6 + 5 + 5 = 16석` (`capOvershoot=0`, 평균 `30.28ms` / 최대 `51.26ms`, `DIRECT_REUSE` 3/3 적중)
- `N=4`: `4 + 4 + 4 + 4 = 16석` (`capOvershoot=0`, 평균 `44.61ms` / 최대 `76.28ms`, `DIRECT_REUSE` 4/4 적중)
- `N=5`: `4 + 3 + 3 + 3 + 3 = 16석` (`capOvershoot=0`, 평균 `59.54ms` / 최대 `101.43ms`, `DIRECT_REUSE` 5/5 적중)

---

## 8. 18개 스트레스·반례 테스트 및 SOL-5 독립 검증 전 과정 (R1~R7)

- **자동화 검증 영수증**: `var/agy5-parallel-poc/v2/pytest_v2.json` — `scripts/test_v2_trace_and_synergy.py`(18개 필수 스트레스·반례 시나리오), `scripts/test_fleet_fair_share.py`(31개), `test_devin_fleet_progress.py`, `test_agy_fleet_mcp.py`, `test_central_coord_liveness.py`, `test_gongsa_orchestration.py`, `test_sol62_fallback_executor.py`, `test_agent_eye_acceptance_12scenarios.py`, `test_shared_infra_proposals.py` 총 **228 passed, 16 subtests passed, 0 failed (`exitCode=0`, 사후 파일 SHA-256 `16/16` 일치)**.

| SOL-5 회차 | 판정 | 핵심 발견 반례 | 근본 교정 내용 |
|---|---|---|---|
| **V1 1~3차** | `REJECT` ×3 | 호스트 hold 가림, 미시작분 외부 차감, 600s 경계 19석 초과, 처리량 비열등 미증명 | 기본 OFF 전환 및 Mode C 재설계 착수 |
| **V2 4차** ([원문](sol/sol-05-v2-round4-verdict.md)) | `REJECT` | ① `fleets_rec` 600s 유령 잔류(50s에 0석), ② `submit()` 중 45s 예약 만료 시 24건 호출, ③ `GateX→gatex`/허용경로 교체/결과물 부재 시 `DIRECT_REUSE` 및 가드 함수명 불일치 | `_lease_peer_alive` 정리 + `age>fresh_sec` 수정, `submit()` 건별 `claim_seat=True` 추가, 대소문자 보존·허용경로·결과물 검증 및 8/8 가드 바인딩 |
| **V2 5차** ([원문](sol/sol-05-v2-round5-verdict.md)) | `REJECT` (`R3-1·R3-2 PASS`) | ① 락 밖 피어 스캔 + `sync` 후 예약 제거 틈새에서 `16+1=17`건, ② `resultSha256` 불일치 및 `"a  b"→"a b"` 공백 축약 허용 | 피어 스캔을 바이트 락 내부로 이동 + `sync` 시 활성 인플라이트 예약 유지, 내부 공백 보존 + `result.json` 정규 해시 대조 + 구형 행 `CONDITIONAL_REUSE` 강등 |
| **V2 6차** ([원문](sol/sol-05-v2-round6-verdict.md)) | `REJECT` | ① `45.001s` 예약 만료 직후 구형 명시적 `peers={A:15}` 전달 시 1건 초과, ② `output.md` 해시를 `resultSha256`에 넣으면 통과 | 만료 후 명시적 `peers`에 대해 락 내부 디스크 매니페스트 정본 재조회 추가, `result.json` 정규 JSON 해시 단일 일치 강제 |
| **V2 7차** ([원문](sol/sol-05-v2-round7-verdict.md)) | **`ACCEPT_ISOLATED_V2`** / **`HOLD_DEFAULT_OFF_PENDING_LIVE_CANARY`** | **코드·반례 결함 0건** (`R3-1 PASS`, `R3-2 PASS`, `R3-3 PASS`, `V2-Trace PASS`, `16/16` SHA-256 및 `32/32` 정본 인덱스 무결성 확인) | 격리 코드 검증 최종 수락 완료; 라이브 3·4·5 카나리 전까지 기본값 OFF 유지 확정 |

---

## 9. 실제 반영 패치 목록 및 상태 구분 원장

### 9.1 수정·신규 파일 목록 (저장소 내부, 가역·하위호환 보장)
- `scripts/devin_fleet_supervisor_helper.py`: Mode C 공정 배분(`fleet_fair_share`, `fair_share_allocation`, `fleet_job_demand`, `_supervisor_dead`, `_lease_peer_alive`, `sync_fair_share_inflight`, 지터 `compute_dynamic_interval`). 기본값 `AWX_FLEET_FAIR_SHARE=0`(OFF).
- `scripts/devin_fleet_progress.py`: `REGISTRATION_READER` `RUNS` 해시 접미사 스캔 + `passive_hold_recovery`, `collect()` 검증 통과 시 `trace_reuse_index` 자동 기록, `submit()` 건별 `claim_seat=True` 게이트 및 Mode C 지터 연동.
- `scripts/orch/trace_reuse_index.py` (신규): 6단계 SHA-256 실행 흔적·반례 인덱스 CLI 및 라이브러리.
- `scripts/agy_fleet_hook.py` · `scripts/awx_auto_trigger_engine.py` · `scripts/central_exec_coordinator.py`: 5세션 지휘 승격 및 `>12KB` 프롬프트 경고 스팸 상한(`≤8`), `vsr.resolve` 복구, `reap_stale` 단일 lookup 및 `read_status(read_only=True)` 무잠금 조회.
- `scripts/test_v2_trace_and_synergy.py` (신규, 18 시나리오) · `scripts/test_fleet_fair_share.py` (31 테스트).
- 스킬 및 지식 맵: `.agents/plugins/demo1-agy-fleet-orchestrator/skills/demo1-agy-fleet-commander/SKILL.md`, `.agents/skills/demo1-shared-vision-orchestrator/SKILL.md`, `.agents/skills/demo1-symmetric-vision/SKILL.md`, `.agents/skills/demo1-orchestra-synergy/SKILL.md`, `data/agent-handoff/agy5-parallel-20261206/MAP.md` (`know.py` `CURRENT`).

### 9.2 최종 상태 명확 구분표 (실제 완료 / 격리 검증 완료 / 운영 미반영 / 공급자 대기 / 승인 대기 / 미완료)

| 상태 분류 | 해당 항목 및 근거 |
|---|---|
| **실제 완료 (운영 즉시 반영)** | ① `d01` 고아 실행 ID 라이브 회수(`REGISTRATION_READER` 해시 접미사 탐색, `registered: 19`), ② `_supervisor_dead` 사망 PID 즉시 감지 및 신규 supervisor(`pid 34088`) 기동, ③ `agy_fleet_hook.py` 187~218회 프롬프트 비대화 차단 + `awx_auto_trigger_engine.py` `vsr.resolve` 복구, ④ `central_exec_coordinator.py` `reap_stale` 단일 스캔 및 무잠금 읽기 상태 조회, ⑤ `trace_reuse_index.py` 구축·`collect()` 자동 색인·기존 32건 정본 백필·`MAP.md`(`CURRENT`), ⑥ 오케스트레이션 스킬 4종 정합화 및 228개 회귀 테스트 통과 |
| **격리 검증 완료 · 운영 미반영 (기본 OFF 유지)** | **Mode C 교차 세션 동적 공정 배분 (`AWX_FLEET_FAIR_SHARE=1`, `AWX_FLEET_FAIR_SHARE_MODE=C`)** — SOL-5 7차 검증에서 **`ACCEPT_ISOLATED_V2`**(R3-1~R3-3 전 항목 PASS)를 획득했으나, 라이브 3·4·5 카나리 미실행 및 `S2` 완료시간 트레이드오프(`+5.19~10.57%`)를 근거로 **운영 기본값은 OFF(`0`) 유지** (`HOLD_DEFAULT_OFF_PENDING_LIVE_CANARY`) |
| **공급자 대기** | 기존 플릿 `agy-ff4a9d80307275ef760a2380`의 잔여 Devin 작업 `d15, d16, d18, d19`(복구 램프 `canonical_ramp` cap 2 하에서 대기열 진행 중), `d01` 원격 미확정(`DELIVERY_UNKNOWN`) 정리 후 해금될 `d20`, 그리고 공급자 정상 한도(ramp 16) 복구 후 수행할 **라이브 3·4·5세션 A vs C 카나리 실측(`R3-4`)** |
| **승인 대기 (외부 공용 인프라 미수정)** | ① `C:\Users\nninn\grokbot-tools\devin-sub\devin_sub.py` 및 `devin_dispatch.ps1`의 `logicalOwner` 라운드로빈 전파·비캠페인 `sub_registration_owner_exited` 자동 승격·`_recent_recs` `brief-*` 정렬 교정, ② `provider_fallback.py`의 저장소 작업 `mcp_cli` 배정 차단, ③ `devin_sub_mcp.py` 213KB stat 캐시, ④ `~/.gemini/config/mcp_config.json` vs 플러그인 `agy_fleet` 이중 등록 단일화 (격리 구현·테스트 완료: `var/agy5-parallel-poc/v2/shared-infra-candidates/`) |
| **미완료 (잔여 한계)** | ① 라이브 공급자 정상 상태에서의 3·4·5세션 실측 PASS/h 및 `C_TRACE` 실제 세션 간 재사용률 실측(`NOT_RUN`), ② 이질적 DAG(`S2`)에서 장기 꼬리 작업 우선 스케줄링(LPT) 결합을 통한 Mode C 완료시간 `+5~10%` 격차 추가 단축, ③ `central_exec_coordinator.py` 읽기 중 JSON 파싱 경합 시의 드문 공유 락 폴백(안전 폴백으로 의도적 유지) |

### 9.3 점진적 카나리 전환 및 롤백 절차
- **카나리 절차**: 공급자 `effectiveModelCap ≥ 12` 정상화 시 단일 캠페인의 3→4→5세션 실험군에만 환경변수 `AWX_FLEET_FAIR_SHARE=1`, `AWX_FLEET_FAIR_SHARE_MODE=C`를 부여해 대조군(OFF) 대비 독립 수락 `PASS/h`, 등록→시작 `p90`, rate-limit 발생률을 비교한 뒤 기본값 전환 여부를 결정한다.
- **즉시 롤백**: `AWX_FLEET_FAIR_SHARE=0`(또는 환경변수 제거)으로 즉시 기존 동작으로 복귀하며, 파일 단위 원본은 `var/agy5-parallel-poc/v2/preimage/`(`SHA256SUMS.txt`)에서 무손실 복원할 수 있다.
