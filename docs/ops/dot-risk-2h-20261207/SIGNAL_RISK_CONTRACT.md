# DOT-A-01 · 공통 위험 신호 계약 및 위험도 판정 정책 (`awx.dot-risk-signal-contract.v1`)

- **작성일 / 소유자**: `2026-12-07 KST` · Antigravity Desktop (`DOT-A-01`, 주 지휘 `Carbon`, 병렬 분석 `Hydrogen-1~3` + `SOL-A1~A4`)
- **대조 근거 (Codex 병행 관측)**: `var/dot-codex-evidence-20261207/AGY-RETURN.md`, `var/dot-codex-evidence-20261207/REPORT.ko.md`, Orchestra 인계 신호 `313760c31ab2` (`fromTask="DOT-C-03"`, `valid=true`, `current=true`)
- **기준 브랜치 / 로컬 `HEAD`**: `codex/owned-runtime-browser-restart` @ `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76` (원격 `main` `1dc7f554...`, 로컬 `HEAD` 원격 미게시)
- **계약 버전**: `awx.dot-risk-signal-contract.v1`

---

## 1. 역할 및 소유권 경계 (`DOT-C-01~03` ↔ `DOT-A-01~03`)

| 논리 작업 ID | 단일 소유자 | 책임 범위 | 쓰기 대상 분리 |
|---|---|---|---|
| `DOT-C-01` | Codex Desktop | Desktop(`computer-use`)·로컬·Git 5~12월 관측 및 근거 수집 | `var/dot-codex-evidence-20261207/**` |
| `DOT-C-02` | Codex Desktop | 기술적 신호 전달·수신 확인·연결 어댑터 검증 | `data/agent-handoff/orchestra/inbox/agy/313760c31ab2.json` |
| `DOT-C-03` | Codex Desktop | 실환경 검증·전달 영수증(`AGY-RETURN.md`, `REPORT.ko.md`) | 읽기 전용 공유 |
| `DOT-A-01` | Antigravity Desktop | 위험 분류·공통 신호 계약·보고 정책 + `awx_hyperconnect_relay.py` 계보/ACK 최소 수정 | `docs/ops/dot-risk-2h-20261207/**`, `scripts/awx_hyperconnect_relay.py`, `scripts/test_awx_hyperconnect_relay.py` |
| `DOT-A-02` | Antigravity Desktop | 2시간 KST 증분 점검(`AWX-DOT-RiskCheck-2H`)·중복 억제·상태 보존·외부 예약 위임 잠금 | `scripts/agy_dot_risk_guard.py`, `scripts/agy_dot_risk_schedule.ps1`, `data/agent-handoff/dot-risk-2h/**` |
| `DOT-A-03` | Antigravity Desktop (`SOL-A5` 독립 검수) | 판정·반례·실제 2회 예약 실행 검증 및 A01~A10 최종 통합 수락 | `scripts/test_agy_dot_risk_guard.py`, `docs/ops/dot-risk-2h-20261207/FINAL_REPORT.md` |

- **외래 라이브 리스 보호**: `agy-dot-relay-wave2-20261207-b41e9c20-138b95c1`(`62d3e95c6563409187b1e0cfd514162d`)이 보유한 `scripts/agy_dot_relay.py`, `scripts/agent_signal_bus.py`, `scripts/agy_fleet_hook.py`, `docs/agents-rules/DEMO1-OPENAI-DOTS-SIGNAL-SPEC.md` 등은 **0바이트 무변경 보존**하며 읽기 전용 조합으로만 참조한다.
- **지휘권 전환 기준**: Gemini 잔여 쿼터가 공식 화면 또는 귀속 가능한 로컬 영수증에서 **`< 30%`로 직접 관측된 경우에만** Codex Desktop으로 주 지휘를 인계한다(`30%` 정각은 유지). 현재 Codex `computer-use` 및 로컬 관측에서 잔여량은 `미확인(UNCONFIRMED)`이므로 Antigravity Carbon 주 지휘를 유지한다.

---

## 2. 공통 위험 인계 계약 (`awx.dot-risk-signal-contract.v1`, 중복 필드 0)

기존 3대 신호 규격(`awx.orchestra-signal.v1`, `awx.hyperconnect-signal.v1`, `awx.agy-dot-relay-card.v1`)이 이미 보유한 필드는 복제하지 않고 참조 매핑하며, 위험 판정·중복 억제·사용자 도달 추적에 고유한 최소 필드만 정의한다. 확인되지 않은 값은 추정 채움 없이 `"UNCONFIRMED"`로 남긴다.

### 2.1 기존 규격 참조 매핑 + 위험 판정 전용 필드

| 구분 | 필드명 | 기존 규격 매핑 또는 정본 규칙 |
|---|---|---|
| 식별 | `taskId`, `runId`, `signalId` | `orchestra`(`fromTask`, `-`, `id`/`parentId`), `hyperconnect`(`taskId`, `executionId`, `signalId`), `agy-dot-relay`(`taskId`, `runId`, `signalId`/`eventId`). 없는 값은 `"UNCONFIRMED"`. |
| 위험 식별 | `riskId` | `risk-<sha256(["risk/v1", scopeKey, anchorId, normalizedTarget, causeKey])[:16]>`. 여러 `signalId`가 동일 `riskId`로 귀속 가능(N:1). |
| 환경·시각 | `environment`, `occurredAtUtc`, `observedAtUtc` | 표면(`codex_desktop`, `antigravity_desktop`, `gptpro_web`, `chatgpt_dot`, `windows_scheduler`) 및 발생·관측 UTC 시각 분리(미관측 시 `"UNCONFIRMED"`). |
| 소스 지문 | `branch`, `commitSha`, `fileFingerprints` | 활성 브랜치, 40자 Git SHA, 관련 파일 상대경로→SHA-256 맵(해당 시). |
| 계보·소유 | `contractVersion`, `owner`, `priorState` | `"awx.dot-risk-signal-contract.v1"`, 단일 조치 소유자(`agy` / `codex` / `user`), 직전 판정·전달 상태. |
| 신뢰·위험도 | `riskTier`, `conditionalTier`, `evidenceGrade` | 위험 등급(`P0`, `P1`, `P2`, `P3`, `UNCONFIRMED`)과 근거 신뢰도(`DIRECT_VERIFIED`, `PEER_REPORTED_UNVERIFIED`, `INDIRECT_INFERRED`, `INACCESSIBLE`)를 엄격히 분리. |
| 영향·후속 | `impactCandidates`, `nextCheck` | 구체적 피해·전파·재작업 후보 리스트 및 단일 다음 확인 명령/조건. |
| 도달 분리 | `deliveryState`, `userReached` | `NOT_SENT` → `SENT_UNCONFIRMED` → `DELIVERY_UNKNOWN_HELD` → `DOT_RECEIVED` → `USER_REACHED`. 발송/로컬 기록 성공을 수신·복원·실행·사용자 도달로 자동 승계 금지. |

### 2.2 위험 등급(`riskTier`) × 근거 신뢰도(`evidenceGrade`) 분리 정책

1. **근거 신뢰도 4단계 (`evidenceGrade`)**:
   - `DIRECT_VERIFIED` (`직접 관측 및 검증`): 동일 표면·저장소·격리 재현에서 바이트 해시·종료 코드·원장 레코드로 직접 확인한 사실.
   - `PEER_REPORTED_UNVERIFIED` (`타 에이전트 보고(독립 미검증)`): 타 에이전트 보고서·채널 행에 기록되었으나 원시 영수증을 독립 대조하지 않은 주장.
   - `INDIRECT_INFERRED` (`간접 추정`): 정적 코드 구조나 인접 지표로부터 추론한 잠정 가능성.
   - `INACCESSIBLE` (`접근 불가`): 외부 클라우드 UI(`chatgpt.com/dots`, `GPT Pro Web`) 등 승인된 로컬 인터페이스가 없어 조회 자체가 불가능한 상태 (**자동 장애 확정 금지**).
2. **위험 등급 5단계 및 사용자 전달 규칙**:
   - **`P0`**: 데이터·소스 손실, 심각한 오염의 다중 에이전트 전파, 복구 곤란, 유효 인계 전면 차단 → **회차당 개수 상한(1~3건) 예외로 최우선 즉시 보고** (허용된 기존 경로만 사용; 미지원 실시간 감시 미보장).
   - **`P1`**: 핵심 작업 실패, 검증 없는 허위 완료, 중대한 인계·세션 귀속 오류 → **우선 보고** (회차당 기본 1~3건 예산 내).
   - **`P2`**: 반복적 비효율, 조건부 성능·자원 저하, 단일 표면 보조 드리프트 → **누적 피해 임계 도달(`occurrences >= 3`) 또는 사용자 판단 필요 시에만 보고**.
   - **`P3`**: 일반 진행 상황, 에이전트가 자체 해결 가능한 경미한 문제 → **사용자 발송 금지(내부 원장만 유지)**.
   - **`UNCONFIRMED` (`미확인`)**: 확정 결함으로 표시 금지. 단, `conditionalTier in {"P0", "P1"}`이면서 **사용자 개입·확인이 실제로 필요한 경우에만** 불확실성(`미확인`)과 권장 확인 1가지를 명시해 보고한다.

---

## 3. 2026년 5~10월 vs 11~12월 위험 재평가 결과 요약

Codex `REPORT.ko.md`의 5~12월 실측(5~9월 희소 이력, 10월 명령 실패 `53/488`, 11-16 단일 관리형 큐 전환, 11~12월 동일 실패 연속 재시도 `0건`)과 Antigravity 자체 DOT 중계 기록을 대조해 우선순위를 재조정했다.

| 구분 | 위험 항목 | 초기 후보 | 재평가 등급 / 신뢰도 | 근거 및 조정 사유 |
|---|---|---|---|---|
| 확정 결함 (신규·잔존) | `R04/N01` 동일 실행 Orchestra 무부모 중복 발행으로 인한 `ambiguous` 인계 차단 (`DOT-C-03/hyperconnect-lineage`) | 매우 높음 | **`P1` (연쇄 차단 시 `P0`) / `DIRECT_VERIFIED`** | `awx_hyperconnect_relay.py:482` `--parent` 누락으로 `a5c7923bfa2b`·`d8a440c1c299` 양쪽 `current=false`. 본 세션에서 즉시 수정·계보 복구. |
| 확정 결함 (격리 재현) | `R05/N01` 로컬 ACK 빈 세션·타 세션 `APPLIED`·지연 `READ` 역행 (`DOT-C-03/hyperconnect-local-ack`) | 높음 | **`P1` / `DIRECT_VERIFIED`** | `awx_hyperconnect_relay.py:527-550` 격리 재현 확인(실제품 피해 0건). 본 세션에서 세션 결속·단조 전이·`USER_REACHED` 분리로 즉시 수정. |
| 조건부 미확인 중요 위험 | `R01` 워킹트리 대량 삭제 표식(`2,095`건, 활성 소스 `586`개 index blob은 Git 객체 내 건재) 의도·작성자 미확인 | 최상 | **`UNCONFIRMED` (조건부 `P0`) / `DIRECT_VERIFIED`(객체 건재) + `INDIRECT_INFERRED`(의도)** | `REPORT.ko.md:5`에서 Git index blob 생존 확인으로 즉시 소실은 아니나, 비의도 삭제 여부 사용자 확인 권고 대상. |
| 미전달·외부 경계 | `R05/N02` Wave 2 DOT 카드(`0268230c...`) 및 GPT Pro 초안의 로컬 `RECORDED`/`DRAFT` 정체 (`DOT-C-03/dot-staged`) | 높음 | **`UNCONFIRMED` (조건부 `P1`) / `DIRECT_VERIFIED`(로컬 상태) + `INACCESSIBLE`(클라우드 UI)** | 외부 웹/클라우드 푸시 API 부재로 로컬 스테이징만 완료(`liveCrossProductVerified=false`). 사용자 수동 붙여넣기 또는 승인된 게시 필요 시 안내. |
| 운영 임박 위험 | `R09/N03` `swe-2-1-max` 무료 프로모션 종료(`2026-12-09 17:00 KST`) 후 `paidFallback=false` 보류 경계 | 높음 | **`P2` (만료 24h 내 `P1`) / `DIRECT_VERIFIED`** | `LIVE_STATE.md:35` 과금 차단 정상 작동 중; 만료 전 공식 카탈로그 재확인 필요. |
| 완화 완료 (하향·보존) | `R02/R06/R07/R08/R10` 폐기 기억(`Neon`/`Groq`/`DDG`/구 상한) 재주입, 압축 소실, 4xx 재시도, 일상 Self-Ask 과호출 | 최상~조건부 | **`P2~P3` (감시 하향, 과거 이력 보존) / `DIRECT_VERIFIED`** | `agy_dot_relay.py` 세대·1B 드리프트·0B 건강 턴 우회(`481s→1ms`) 및 `awx_hyperconnect_relay.py` 7종 툼스톤 격리로 상시 방어 확인. |
| 정상 동작 반례 (억제) | 정상 세션 종료(`TURN_COMPLETE`), 유휴 상태, 공급자 429/용량 대기(`free_capacity_wait`), 외부 UI `INACCESSIBLE`, 문구·시각만 다른 동일 신호 | 오탐 후보 | **보고 제외 (`NORMAL_SUPPRESSED`)** | 장애로 오인·발송 금지(A02·A05 회귀 테스트 고정). |
