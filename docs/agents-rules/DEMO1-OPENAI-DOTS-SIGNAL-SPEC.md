# DEMO1-OPENAI-DOTS-SIGNAL-SPEC: Dot-Codex 에이전트 시그널 규격

> **문서 코드**: `DEMO1-OPENAI-DOTS-SIGNAL-SPEC`  
> **SSOT 레벨**: T1 규칙 / 에이전트 상호작용 인터페이스 표준  
> **목적**: 24/7 지속 에이전트(Dot)와 전문 엔지니어링 에이전트(Codex/Devin) 간의 고밀도·저잡음 기계 가독형 시그널 교환 규격 정의

---

## 1. 우선순위 정보 매트릭스 (Noise Filtered Priority Matrix)

에이전트는 하위 작업 수신 및 상태 전이 시 오직 **P0 ~ P3** 등급의 신호만 처리하며, 비구조화된 잡음 텍스트는 폐기한다.

| 등급 | 신호 카테고리 | 핵심 정보 정의 | 허용 페이로드 필드 |
| :---: | :--- | :--- | :--- |
| **P0** | **`DISPATCH_CORE`** | 하위 전문 에이전트(Codex/Devin) 실행 위임 | `target_lane`, `task_goal`, `allowed_files`, `acceptance_criteria` |
| **P1** | **`ISOLATION_GATE`** | 샌드박스 보안, MicroVM 권한 및 격리 수준 | `sandbox_tier` (`read-only` \| `workspace-write`), `ipi_containment` |
| **P2** | **`STATE_SYNC`** | 세션 지속성, 압축(`/responses/compact`), 체크포인트 | `session_token`, `compaction_digest`, `checkpoint_uri`, `turn_index` |
| **P3** | **`EXTERNAL_NOTIFY`**| 외부 연동(Slack/Teams/대시보드) 상태 전달 | `channel_hook`, `summary_line`, `blocker_severity`, `diff_stat` |

---

## 2. 기계 가독형 시그널 스키마 (JSON-RPC / Handoff Payload)

에이전트가 다른 에이전트의 신호를 수신하거나 채널(`chan.py` / `memsync.py` / `auto_route.cmd`)에 신호를 브로드캐스트할 때 사용하는 정형 페이로드 구조:

```json
{
  "$schema": "https://abandonwareai.kro.kr/schemas/agent-signal-v1.json",
  "signal_id": "sig_20261113_001",
  "timestamp": "2026-11-13T13:30:00+09:00",
  "priority": "P0",
  "event_type": "dot.dispatch.swe_task",
  "emitter": {
    "agent_role": "COORDINATOR_DOT",
    "instance_id": "agy_desktop_main"
  },
  "recipient": {
    "target_worker": "DEVIN_SWE2"
  },
  "context": {
    "goal": "OpenAI Dots 및 Codex 연동 메커니즘 지식베이스 동기화 및 에이전트 신호 규격 검증",
    "scope_files": [
      "docs/kb/2026-11-13-openai-dots-codex-mechanism.md",
      "docs/agents-rules/DEMO1-OPENAI-DOTS-SIGNAL-SPEC.md"
    ],
    "acceptance_criteria": [
      "1. 배경지식 공백(24/7 Always-on, MicroVM, JSON-RPC)이 명확히 해소될 것",
      "2. Codex 대체설 및 로컬/클라우드 혼동 오해가 교정될 것",
      "3. P0~P3 우선순위 기반 정보가 박혀 있을 것",
      "4. 단일 턴 자동 디스패치 및 실행 검증이 PASS될 것"
    ]
  },
  "runtime_guards": {
    "sandbox_tier": "workspace-write",
    "auto_approve": true,
    "max_budget_minutes": 30
  }
}
```

---

## 3. 에이전트 상태 전이 머신 (Finite State Machine)

```
[INIT] ──> [MONITORING] ──(P0 Task 감지)──> [DELEGATION_PENDING]
                 │                                  │
                 │ (유휴 장기화)                    ▼
                 ▼                           [WORKER_SPAWNED]
         [HIBERNATION]                              │
                 │ (트리거 복원)                    ▼
                 └──> [MONITORING]           [RUNNING_HARNESS]
                                                    │
                                                    ▼
         [COMPLETED] <──(P0 검증 PASS)─── [REVIEW_VERIFY]
              │                                     │
              │                                     ▼ (에러/권한)
              └─────────────────────────────> [BLOCKED_ESCALATE]
```

### 전이 상태별 에이전트 행동 규칙
1. **`MONITORING` (상시 감시)**: Dot 본체는 24/7 유휴 상태에서 외부 이벤트(Git 이슈, 슬랙 요청, 로그)를 감시.
2. **`DELEGATION_PENDING` (위임 대기)**: 고난도 SWE 작업 발생 시 자체 해결을 시도하지 않고 즉시 P0 디스패치 신호 생성.
3. **`WORKER_SPAWNED` (워커 기동)**: Devin(`agy_devin.py`) 또는 Codex(`codex_dispatch.ps1`)를 독립 서브프로세스로 기동.
4. **`REVIEW_VERIFY` (결과 검수)**: 워커 산출물 diff 및 테스트 결과를 P0~P1 기준으로 엄격 검증.
5. **`COMPLETED` (종결)**: 요약 라인 1줄 + 핵심 메타데이터로 보고 후 세션 체크포인팅.

---

## 4. 실무 디스패치 명령어 매핑 표

| 상황 | 송신 에이전트 | 수신 에이전트 | 트리거 명령어 (CLI) |
| :--- | :--- | :--- | :--- |
| **API / 서버 / 벌크 구현 위임** | Antigravity / Dot | Devin CLI | `python -B scripts/agy_devin.py launch --topic "<topic>" --goal "<goal>" --files <files>` |
| **코어 소스 검수 / 초정밀 아키텍처** | Antigravity / Dot | Codex SOL 6.1 | `powershell -ExecutionPolicy Bypass -File scripts/codex_dispatch.ps1 -Lane sol61 -TaskFile <task.md>` |
| **장기 실행 자동 감독** | Antigravity / Dot | Supervisor | `python -B scripts/agy_devin_supervisor.py start --brief <brief.txt>` |
| **세션 기억 상태 동기화** | 모든 에이전트 | Shared Memory | `python -B scripts/memsync.py tick --agent dot --print` |
