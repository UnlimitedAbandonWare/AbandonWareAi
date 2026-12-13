# Antigravity Desktop — DOT 위험 판정·2시간 점검 및 자동 보고 고도화 최종 통합 보고서

```text
RESULT: PARTIAL - 로컬 위험 판정·중복 억제·인과 병합·2시간 KST 증분 점검(AWX-DOT-RiskCheck-2H 실제 2회 기동)·Hyperconnect 계보/세션 결속 ACK 최소 수정 및 Common Verifier(17/17 PASS)·SOL-A5 독립 수락(PARTIAL_ACCEPT) 완료; 외부 ChatGPT UnlimitedAbandon DOT 클라우드 UI 예약 및 라이브 사용자 도달은 접근 제한(INACCESSIBLE)에 따라 PARTIAL/미확인으로 분리 보존
EVIDENCE: python -X utf8 -B scripts/common_verifier.py verify --spec var/dot-risk-2h-20261207/common_verifier_spec.json --root . -> code=0, verdict=VERIFIED_PENDING_APPROVAL, testCount=17, failures=0, digestMatches=true
```

- **보고 시각**: `2026-12-07 15:26 KST`
- **캠페인 / 작업 ID**: `dot-risk-2h-20261207` (`DOT-A-01`, `DOT-A-02`, `DOT-A-03` ↔ Codex 병행 `DOT-C-01`, `DOT-C-02`, `DOT-C-03`)
- **주 지휘 환경**: Antigravity Desktop 공식 클라이언트 (`Gemini 4 Carbon High`, 잔여량 미관측으로 `<30%` 인계 임계 미발동·주 지휘 유지)
- **기준 브랜치 / 로컬 `HEAD`**: `codex/owned-runtime-browser-restart` @ `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76` (원격 `main` `1dc7f554accc275affe8a57f676e832f5fb0a7eb`; 본 세션 Git 커밋·푸시 **0건**, 비밀 열람 **0건**, 제품 Java/Spring/`18180` 수정·재기동 **0건**, 종료 시 본인 리스 **0건**)

---

## 1. 에이전트 배치 및 실제 실행 영수증 (`SOL 6.2 × 5` · `Devin × 10` · `Hydrogen × 3`)

Codex Desktop이 별도 운용한 `SOL 6.2 × 5` 및 `Devin × 10`(`c01-may-jul-tree`~`c03-transport-regression`, `var/dot-codex-evidence-20261207/devin-registrations.jsonl`)과 단 1건의 중복도 없이 Antigravity 담당분(`SOL 6.2 × 5`, `Devin × 10`, `Hydrogen × 3`)을 독립 배치·검증했습니다.

### 1.1 Carbon & Hydrogen (`Gemini 4`) 네이티브 실행
| 역할 | 세션 / 대화 ID | 담당 범위 및 결과 |
|---|---|---|
| **Carbon (주 지휘)** | `7c35cfad-093c-44f8-9449-376625e55852` | 공통 신호 계약 확정, Self-Ask 3분지 판정(`AUTO`, 점수 `12`, 독립 출처 `19`건), 최소 수정·통합, 2시간 KST 예약 등록·2회 기동, Codex Orchestra 양방향 인계 |
| **Hydrogen-1** | `3ea78568-3a73-4e9d-a84f-463e99b55eab` | 2026년 5~10월 실패 패턴 vs 11~12월 보호 장치 6축 재평가 및 오탐 반례 5건 도출 (`ACCEPTED`) |
| **Hydrogen-2** | `53875a5a-d579-40de-a728-9ca1ed0046ab` | 기존 Windows 스케줄러 전수 목적 분류(타 목적 6종 무변경 경계) 및 `PT2H` KST 비상승 등록 규격 도출 (`ACCEPTED`) |
| **Hydrogen-3** | `5b2f4297-622f-4342-8199-f70c35a10ff5` | Codex `DOT-C-03` 두 결함(`hyperconnect-lineage`, `hyperconnect-local-ack`) `file:line` 원인 규명 및 3개 계약 무중복 필드 대조 (`ACCEPTED`) |

### 1.2 SOL 6.2 × 5 (`gpt-6.2-sol` 실관측 확인)
| 슬롯 | 전담 역할 (§7 매핑) | 네이티브 `threadId` | 관측 모델 / 강도 | 산출물 경로 (`SHA-256` 앞 16자) |
|---|---|---|---|---|
| `SOL-A1` | Carbon 측 지휘·위험 판정 정책·Codex 인계 (`DOT-A-01`) | `01a24f15-b5d7-7cb3-9134-5d461e71514d` | `gpt-6.2-sol` / `high` | `var/dot-risk-2h-20261207/sol/sola1-report.md` (`249bb2cc737e25c2`) |
| `SOL-A2` | 과거 위험 재평가·6축 피해·사용자 개입 기준 설계 | `01a24f15-b5cb-7bb1-ba06-bfdb2e33c844` | `gpt-6.2-sol` / `high` | `var/dot-risk-2h-20261207/sol/sola2-report.md` (`d13d10f4d1b37487`) |
| `SOL-A3` | 컨텍스트 오염·`riskId` vs `signalId` 중복·인과 병합 설계 | `01a24f15-cbf0-7370-a05f-6c073b40a083` | `gpt-6.2-sol` / `high` | `var/dot-risk-2h-20261207/sol/sola3-report.md` (`cc31a06a63c65e36`) |
| `SOL-A4` | 2시간 KST 예약·상태 보존·사용자 보고 7필드 정책 (`DOT-A-02`) | `01a24f15-b5de-7722-94db-d16bd2f3dd4a` | `gpt-6.2-sol` / `high` | `var/dot-risk-2h-20261207/sol/sola4-report.md` (`6952f1c8603d97db`) |
| `SOL-A5` | **구현 분리 독립 검증·반례·최종 통합 수락 (`DOT-A-03`, Round 1~3)** | `01a24f2b-b68d-7501-a44d-703401974d00` | `gpt-6.2-sol` / `high` (`read-only`) | `var/dot-risk-2h-20261207/sol/sola5-report.md` (`1eb8610bf321b43a`, **`PARTIAL_ACCEPT`**) |

### 1.3 Devin × 10 (`swe-2-1-max` Free, `costTier=Free`, `paidFallbackBlocked=true`, 유료/4xx `0건`)
매니페스트 `var/dot-risk-2h-20261207/devin10_manifest.json`에 10개 역할(`a01`~`a10`)을 단일 관리형 대기열로 1회 등록했습니다(Codex 선행 10건과 공유 큐 순차 회전):
- **완료·수락(`DONE / PASS`)**:
  - `a01` (`20261207-145640-a01-codex-agy-lineage-reconcile-81e00c`, `SWE-2.1 Max`, 세션 `young-stoplight`)
  - `a02` (`20261207-145646-a02-agy-dot-history-audit-5f9c06`, `SWE-2.1 Max`, 세션 `ambitious-popcorn`)
- **공용 무료 대기열 순차 대기(`PENDING`, 중복 재출격 금지 준수)**:
  - `a03`(`855cfc`), `a04`(`1f1f7e`), `a05`(`3d1130`), `a06`(`c61ec4`), `a07`(`2b87db`), `a08`(`3ce5a5`), `a09`(`dce639`), `a10`(`1dadec`) — 원 `run_id` 보존.

---

## 2. 변경·신규 파일 SHA-256 및 외래 리스 무침범 검증

| 구분 | 경로 | Postimage SHA-256 (`common_verifier_receipt.json` 일치) | 요약 |
|---|---|---|---|
| 최소 패치 | `scripts/awx_hyperconnect_relay.py` | `e91b233fc592c6b3817f446388c0f95b7d02b24454de9274000fc6890442f167` | `DOT-C-03` 계보 부모 자동 연결(`--parent`+`link`) 및 `record_ack` 공백 거부·세션 결속·지연 `READ` 역행 차단·`USER_REACHED` 분리 |
| 회귀 보강 | `scripts/test_awx_hyperconnect_relay.py` | `c0ebb7b0eb20d381ec97534d60086d868c8590f405a66ced604a5a6be0f3dbf8` | `DOT-C-03` 계보 최신성(`current=true`) 및 교차 세션·역행 차단 회귀 추가 (`11/11 PASS`) |
| 신규 엔진 | `scripts/agy_dot_risk_guard.py` | `3ac79998a6d92783d5703a092dbaa86aca69676f4397aa6b45590465885e2c75` | 위험 등급×신뢰도 분리, `riskId` 인과 병합, 오탐·툼스톤 억제, `O(Δ)` 2시간 증분 점검, §8 한국어 보고 검증기, 외부 예약 위임 잠금 |
| 신규 스케줄러 | `scripts/agy_dot_risk_schedule.ps1` | `f43e67613b9b20e38b671ecd1bf16ac7c4d937c92f77cc2dc735fae5a6e32a71` | KST `+09:00` `AWX-DOT-RiskCheck-2H`(`PT2H`, `Limited`, `IgnoreNew`) 설치·회차 결속 기동·타 목적 스케줄 6종 보호 |
| 신규 테스트 | `scripts/test_agy_dot_risk_guard.py` | `d91e15272d8d3f9435007286dda63bf0a41a3b474b5b7996137ccbddd09c18a9` | A02~A10 단위·반례·재시작 복원·12시간 쌍대 효율 비교 스위트 (`6/6 PASS`) |
| 계약 문서 | `docs/ops/dot-risk-2h-20261207/SIGNAL_RISK_CONTRACT.md` | `(신규 문서, doc_tier_check ERROR=0 WARN=0)` | `awx.dot-risk-signal-contract.v1` 및 5~12월 위험 재평가 정본 |

- **외래 라이브 리스(`62d3e95c6563409187b1e0cfd514162d`) 0바이트 보존 확인 (`SOL-A5` 독립 재검산 완료)**:
  - `scripts/agy_dot_relay.py`: `33aa881268a9a2b21a99fb4f0744b04b13c7daca6ca6f9b0f644e8b67e46690b` (불변)
  - `scripts/agent_signal_bus.py`: `b24be238653640c927a44051524d791904c5a77dccf1d7891dd2bfdeb33f0dfc` (불변)
  - `scripts/agy_fleet_hook.py`: `20b7f970711b...` (불변)
- **Codex ↔ Antigravity Orchestra 계보 복구 및 반환 영수증**:
  - 기존 `a5c7923bfa2b` (rev1) → `d8a440c1c299` (rev2) 양방향 `link` 복구 완료 (`d8a440c1c299` `current=true`, 두 원본 ID 보존).
  - Codex 인계 신호 `313760c31ab2` (`DOT-C-03`)에 대한 공식 수신·검증 반환 신호 **`fadbbffe92db`** (`data/agent-handoff/orchestra/inbox/codex/fadbbffe92db.json`, `parentId=313760c31ab2`, `roundtrips=1`, `current=true`) 등록 완료.

---

## 3. 수락 기준 (`A01 ~ A10`) 최종 대조 판정표 (`SOL-A5` Round 3 반영)

| 검증 | 수락 조건 | 최종 판정 | 실제 실행·관측 근거 |
|---|---|---|---|
| **A01 예약 단일성** | 동일 목적 30·60분 예약 통합 및 2시간 단일화, 타 목적 보존 | **`PARTIAL`** *(로컬 `PASS` / 외부 UI `미확인`)* | Windows 로컬에 30·60분 DOT 위험 점검 예약 0건 확인 후 `AWX-DOT-RiskCheck-2H`(`PT2H`, KST `+09:00`, 다음 자동 기동 `16:00 KST`) 단일 등록; 타 목적 6종(`AWX-DevinDocumentationRefresh`, `GrokBot-RationaleHourly`, `DEMO1PcAudit`, `GrokBotAutoWatch`, `DEMO1-DOT-Bounded-Autonomy`, `DotSignalCollectorTick`) 전량 `untouched=true`. 외부 ChatGPT `UnlimitedAbandon DOT` 클라우드 UI 예약은 단일 위임 잠금(`sched-del-72ccf3b67cef`) 발행 후 Codex `REPORT.ko.md:10` 관측(`INACCESSIBLE`)에 따라 회수(`RECLAIMED_BY_AGY`) 및 `PARTIAL_INACCESSIBLE`(`미확인`) 유지. |
| **A02 정상 억제** | 변화 없는 위험·정상 종료·유휴·429 대기·경미 문제 반복 보고 억제 | **`PASS`** | 연속 두 실제 예약 회차(`cycle-20261207-151739-d15293`, `cycle-20261207-152223-1e9cf3`) 모두 `reportsEmitted=0`, `unchangedSuppressed=5`; 단위 회귀(`test_a02`)에서 정상 종료·유휴·429 대기·외부 UI 미접근·P3 자체 해결 및 문구/시각 변형 재보고 `0건` 검증. |
| **A03 중대한 위험 탐지** | 실제 근거 있는 신규 중요 위험 탐지 및 P0 개수 상한 예외 | **`PASS` (로컬 계약) / `PARTIAL` (실원장 P0 0건)** | 실환경 평가(`cycle-20261207-151027-07cd1b`)에서 조건부 P0(`risk-50f773b0ca1d80fd`) 및 P2(`risk-35dafead3e611f46`) 2건 정확히 선별; `test_a03`에서 P0 4건 + P1 5건 동시 유입 시 **P0 4건 전량 무누락 통과 + 비P0 3건 상한 적용(2건 이월)** 검증. |
| **A04 재보고** | 위험 상승·새 핵심 근거·사용자 개입 변화만 델타 재보고 및 조건부 해결 통지 | **`PASS` (회귀) / `PARTIAL` (실원장 이력)** | 실원장 연속 점검 무변화 재보고 `0건` 및 `test_a04`에서 `P1→P0` 상승 시 `[변경:TIER_ESCALATED:P1->P0]` 델타 보고, 사용자 조치를 요청했던 위험 해결 시 1회 해결 통지 후 과거 신호 재생 차단(`RESOLVED_REPLAY_IGNORED`) 검증. |
| **A05 근거 신뢰도** | 타 에이전트 보고·추정·접근 불가를 확정 사실로 전달 금지 | **`PASS`** | 비-`DIRECT_VERIFIED` 입력의 확정 `P0~P2` 승격 원천 차단(`UNCONFIRMED` + `conditionalTier` 분리), `DOT_USER_RISK_SIGNAL_20261207.md`에 `미확인(조건부 P0) / 간접 추정` 명시, `common_verifier_receipt.json` UTF-8 무결성·5개 파일 해시 일치 검증. |
| **A06 상태 복원** | 재시작·세션 전환 뒤에도 위험 ID·마지막 보고 상태·사용자 범위 유지 | **`PASS`** | 프로세스 분리된 별도 Windows 예약 기동 간 `state-scope-b2d83dcc0c2358bc.json` 커서(`api_fail_offset=552`, `dot_relay_sha`)·위험 5건·인과 병합 별칭·범위 격리(`foreign_scope_isolated`) 복원 확인. |
| **A07 실제 전달** | Codex 영수증과 DOT 수신·사용자 도달 증거 대조 및 모의 검증 구분 | **`PARTIAL`** *(Codex 인계 `PASS` / 외부 DOT 도달 `미확인`)* | Codex `313760c31ab2` 수신 검증 및 Antigravity 반환 신호 `fadbbffe92db`(`roundtrips=1`, `current=true`)·Hyperconnect `d8a440c1c299`(`parentId=a5c7923bfa2b`) 대조 완료. 외부 ChatGPT `UnlimitedAbandon DOT` 라이브 UI 도달은 모의 테스트(`APPROVED_TEST`)와 엄격 분리하여 `SENT_UNCONFIRMED`(`userReached=false`, `미확인`)로 보존. |
| **A08 운영 검증** | 최소 2회 실제 예약 실행 및 전달/정상 억제 확인 (사용자 도달과 분리) | **`PARTIAL`** *(실예약 2회 기동 `PASS` / 외부 도달·2h 자연 도래 `미확인`)* | Windows Task Scheduler `AWX-DOT-RiskCheck-2H` 별도 실제 기동 2회(`15:17:17+09:00 → cycle-20261207-151739-d15293`, `15:22:22+09:00 → cycle-20261207-152223-1e9cf3`, 양쪽 `lastTaskResult=0`, `reportsEmitted=0`, `unchangedSuppressed=5`) 영수증 확인. 첫 자연 `16:00 KST` 타이머 도래 및 외부 클라우드 DOT 실사용자 도달 1회는 `미확인(PARTIAL)`. |
| **A09 효율·품질** | 동일 표본에서 불필요 호출·보고 감소 및 핵심 위험 탐지 품질 유지 | **`PASS`** | `var/dot-risk-2h-20261207/paired_efficiency_metrics.json`(12시간 동일 6사건 스트림 비교): 기존 30분 단순 점검 대비 실행 횟수 **`24회 → 6회` (`75.0%` 감소)**, 발송 보고 **`144건 → 2건` (`98.6%` 감소)**, 오탐 **`96건 → 0건`**, 중요 위험 누락 **`0건 → 0건`** 확인(신규 상주 데몬 0개). |
| **A10 작업 충돌** | 두 데스크탑의 소유권·staging·유효 변경·영수증 보존 | **`PASS`** | 외래 Wave-2 리스 3개 파일 바이트 해시 100% 보존, Codex `var/dot-codex-evidence-20261207/**` 무침범 읽기 전용 대조, 단일 설정 위임 잠금 회수(`agyWriteFrozen=false`), 본인 리스 전량 해제(`source-edit-locks=0`). |

---

## 4. 사용자 개입 필요 항목 (§8 표준 DOT 위험 신호 패킷) 및 남은 담당 작업

실제 평가에서 선별된 사용자 확인 필요 항목 2건(`data/agent-handoff/dot-risk-2h/DOT_USER_RISK_SIGNAL_20261207.md`)은 다음과 같습니다:

```text
[DOT 위험 신호 — 2026-12-07 15:10 KST] 현재 워킹트리 삭제(2,095건)가 의도된 정리 작업인지 확인해 주십시오
사용자에게 필요한 행동: 현재 워킹트리 삭제(2,095건)가 의도된 정리 작업인지 확인해 주십시오
위험도 / 근거 상태: 미확인(조건부 P0) / 간접 추정
발생 환경·작업 ID: codex_desktop+antigravity_desktop · DOT-C-01 (riskId=risk-50f773b0ca1d80fd, signalId=live-dot-c03-worktree-20261207)
확인된 문제 또는 이전 보고 이후 변화: 워킹트리 추적 파일 삭제 표식 2,095건(활성 소스 586개 index blob은 Git 객체 저장소 내 건재 확인)의 작성자·의도 미확인
실제 근거: var/dot-codex-evidence-20261207/REPORT.ko.md:5 (observed=2026-12-07T06:10:27+00:00)
예상 피해: 비의도 삭제일 경우 커밋·정리 시 활성 소스 워킹트리 복구 비용 발생
사용자 개입 필요 여부 및 권장 대응: 필요 (불확실성 존재·권장 확인 포함) — 의도된 삭제가 아니면 git index blob 기준 선택 복원 전 범위 확인

---

[DOT 위험 신호 — 2026-12-07 15:10 KST] 2026-12-09 17:00 KST 만료 시점 전후 공식 무료/대체 모델 정책 확인
사용자에게 필요한 행동: 2026-12-09 17:00 KST 만료 시점 전후 공식 무료/대체 모델 정책 확인
위험도 / 근거 상태: P2 / 직접 관측 및 검증
발생 환경·작업 ID: antigravity_desktop · dot-risk-2h-20261207 (riskId=risk-35dafead3e611f46, signalId=live-swe21-cutoff-20261207)
확인된 문제 또는 이전 보고 이후 변화: Devin swe-2-1-max 무료 프로모션 종료(2026-12-09 17:00 KST) 시 paidFallback=false로 신규 착수 자동 보류 예정
실제 근거: data/agent-handoff/LIVE_STATE.md:35 (observed=2026-12-07T06:10:27+00:00)
예상 피해: 만료 후 공식 카탈로그 재확인 전까지 신규 Devin 큐 대기 전환
사용자 개입 필요 여부 및 권장 대응: 필요 — swe21_policy.py check --model swe-2-1-max 만료 24시간 전 재점검
```

### 접근 제한 및 남은 작업 (`PARTIAL → PASS` 전환 조건 2가지)
1. **외부 ChatGPT `UnlimitedAbandon DOT` 클라우드 UI 예약 및 사용자 도달 1회 확인 (`DOT-A-02` / `A01`, `A07`, `A08`)**:
   - ChatGPT 웹/앱 내 **UnlimitedAbandon DOT → Scheduled** 사이드바에 동일 목적의 30분·60분 점검 예약이 존재한다면 일시정지 또는 2시간 주기로 조정하고, 위 `DOT_USER_RISK_SIGNAL_20261207.md` 패킷(또는 `DOT_PASTE_PACKET.md`)이 실제 DOT 대화창에서 사용자에게 도달했음을 확인한 뒤 영수증을 기록하면 `A01`, `A07`, `A08`이 최종 `PASS`로 전환됩니다.
2. **Codex Desktop 후속 수신 확인 (`DOT-C-02` / `DOT-C-03`)**:
   - Codex Desktop은 `data/agent-handoff/orchestra/inbox/codex/fadbbffe92db.json`(`parentId=313760c31ab2`) 및 복구된 `d8a440c1c299.json`(`current=true`)을 수신 처리하고, 공용 대기열의 잔여 읽기 전용 Devin 작업들이 자연 종료되면 결과를 회수합니다.
