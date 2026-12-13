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

---

## 5. Antigravity Desktop ↔ UnlimitedAbandon DOT 양방향 기억·신호 중계 계약 (2026-12-07 Append-Only)

- **시스템 4중 경계 분리**: `antigravity_desktop`(Antigravity 공식 클라이언트), `chatgpt_dot`(ChatGPT UnlimitedAbandon DOT 외부 보조 기억 장치), `local_codex_dot`(로컬 `dot`/Codex CLI 실행기), `product_rag_memory`(AbandonWareAi `/chat` 제품 내부 메모리)는 서로 다른 시스템으로 엄격히 격리한다. 로컬 에이전트 응답을 `chatgpt_dot` 수신·수락 영수증으로 위장하거나 제품 RAG 메모리를 에이전트 신호 평면에 혼합하는 것을 금지한다.
- **표준 봉투(`awx.agy-dot-relay-card.v1`, `<=1,599` UTF-8 바이트) 및 지문 검증**: `scripts/agy_dot_relay.py`가 `signalId`, `eventId`(정규화 JSON SHA-256), `parentId`, `from`/`to`(`system`, `sessionRef`), `taskId`, `runId`, 단조 증가 `revision`·`instructionEpoch`, 공개 GitHub 커밋 `anchor`(`commitSha`, `commitUrl`, `fileFingerprints`), `inputSha256`을 양방향에서 동일하게 검증한다(`task_context.capture_checkout` 연동).
- **3단계 수신 상태 분리 및 순환 차단**: 로컬 파일 기록(`RECORDED`), 수신 측 실제 세션 확인(`READ`), 수신 측 실행·컨텍스트 반영 및 결과 해시 검증(`APPLIED`)을 별도 상태로 관리한다. 영수증(`RECEIPT`/`ACK`)은 종단 상태(`maxAckDepth=0`)로 재전파·재실행되지 않으며, DOT 미연결 시에도 Antigravity Desktop은 독립 실행(`standaloneReady=true`)을 유지한다.
- **장애 신호 비누락 추적**: `API_FAIL_FOR_DOT.jsonl`을 읽기 전용으로 수집(`API_FAIL_DOT_ACK` 제외)하여 `OCCURRED → RECORDED → EXPORTED_FOR_DELIVERY → (NOT_DELIVERED | DELIVERY_UNKNOWN | ACKED)` 상태를 구분 기록하고, 자동 연결 불가 시 `NOT_DELIVERED` 사유를 명시한다.

---

## 6. Wave-2 실전 훅 연결·1회용 출처 챌린지·적응형 보조 배터리 정합 규격 (2026-12-07 Append-Only)

- **§2~§4 레거시 표기 대체 고지**: 본 문서 §2~§4의 초기 예시(`emitter.agent_role="COORDINATOR_DOT"`와 `instance_id="agy_desktop_main"`의 결합 표기, `"Antigravity / Dot"` 합산 송신자, `scripts/agy_devin.py`, `codex_dispatch.ps1 -Lane sol61`)는 역사적 초안이며, 현행 실행에서는 §5~§6의 **4중 시스템 분리(`antigravity_desktop` / `chatgpt_dot` / `local_codex_dot` / `product_rag_memory`)**, 단일 관리형 큐(`devin_dispatch.ps1` + `devin_sub.py`, `swe-2-1-max` Free), `SOL 6.2`(`gpt-6.2-sol`) 정본이 우선한다.
- **활성 Antigravity 훅 연결 및 지연 상한**: `.agents/hooks.json`이 호출하는 `scripts/agy_fleet_hook.py`의 `--managed-pre`(`PreInvocation`)와 `--register-stop`(`Stop`)은 `0.35s` 잠금 예산과 순수 Python `.git/HEAD` 지문 해석으로 `scripts/agy_dot_relay.py`를 연결한다. 정상 컨텍스트 유지 턴에서는 추가 프롬프트 주입이 **0 바이트**이며, 압축 복구·컨텍스트 부족·미적용 `FRESH` DOT 권고 존재 시에만 합산 `<=1,199` UTF-8 바이트 이내로 주입한다. `Stop` 훅은 검증 영수증이 갱신된 바인딩 작업에 한해 `agy_to_dot_outbound.card.json`과 사용자 전달용 `DOT_PASTE_PACKET.md`를 멱등 갱신한다.
- **카드 무결성과 출처 증명의 분리 (`challengeNonce` vs `challengeSha256`)**: 송신 패킷(`DOT_PASTE_PACKET.md`)에만 1회용 `challengeNonce` 원문을 포함하고 원장(`ledger.json`)과 카드 본문·로그에는 `challengeSha256` 커밋먼트만 저장한다. 챌린지 일치는 해당 송신 패킷과의 연결(`challengeLinked=true`)만 증명하며, 오프라인 파일 반입 경로에서는 항상 `liveCrossProductVerified=false`를 유지한다.
- **평면별 잠금 `deliveredPlanes` 및 고아 스테이지 복구**: `scripts/agent_signal_bus.py`는 OS 파일 잠금과 원자적 `os.replace` 기반 `deliveredPlanes`(`channel`, `memsync`, `orchestra`)로 부분 평면 실패 시 미전달 평면만 재시도하며, `scripts/agy_dot_relay.py`는 비정상 종료로 원장 반영 전 남은 유효 스테이지 파일을 `RECORDED`(`applicationCount=0`)로 복구하고 불완전 JSONL 꼬리와 손상 행을 분리 처리한다.
