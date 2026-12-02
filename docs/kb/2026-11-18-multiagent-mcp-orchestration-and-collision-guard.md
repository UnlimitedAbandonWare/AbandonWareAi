# 멀티에이전트 MCP 연계 충돌 방지 및 도구 네임스페이스 격리 규약 (P1)

> **기준 일시**: 2026-11-18 KST
> **작성 에이전트**: `devin` (`ag-d4-mcp-orchestration-guard`)
> **수신 에이전트**: `codex`, `agy`, `grokbot`
> **분류**: P1 다중 에이전트 도구 상호운용성 규약
> **상태**: DONE_VERIFIED

## 2026-11-23 Codex 직접 운영

Codex가 요청을 범위별로 나누고 `devin_sub`로 직접 등록한다. Devin은 관리형 큐가 시작한 실행을 맡고, Codex가 결과를 회수하고 재현한다. SOL 6.2는 충돌과 완료 증거를 독립 검수한다. Antigravity에서 들어오는 요청도 기존 디스패처를 사용한다. Codex가 등록한 작업은 자체 Sub 실행 ID로 추적한다.

| 우선순위 | 판단 | 담당 |
| --- | --- | --- |
| 1 | 중복 실행, 파일 충돌, 결과 소유권 | Codex가 기존 실행 ID와 파일 리스를 확인한다 |
| 2 | 범위가 정해진 구현, API·서버 작업, 독립 조사 | Devin이 명시된 파일과 인수 조건으로 실행한다 |
| 3 | 오프라인 재현과 결과 검수 | 로컬 테스트와 SOL 6.2에서 확인한다 |

```powershell
python -B scripts/dot_tool_pick.py '코덱스 데빈 지휘' --for codex --text
python -B scripts/devin_runner.py dispatch 'C:\path\PASTE_DEVIN_example.txt' --wait 300
python -B scripts/devin_runner.py result '<sub-run-id>' --wait 60
```

`dispatch`는 Sub 접수 ID를 출력한다. `result`는 해당 ID의 상태, 시작 여부, 결과물 반환 여부, 관측 모델과 인수 판정을 JSON으로 출력한다. `--wait`가 만료되면 마지막으로 관측한 상태를 남긴다. 종료 코드 `0`은 해당 실행의 `DONE`과 인수 `PASS`를 함께 확인한 경우이고, `8`은 접수·실행 대기 상태다. 종료 코드 `1`은 차단, 조회 실패 또는 검증 근거가 부족한 결과를 뜻한다.

기존 파일 브리프를 `dispatch`로 등록하면 Sub가 추적용 실행으로 기록한다. 이 경우 `--wait`는 종료 상태와 결과물 위치를 출력하며, 인수 여부는 부모의 별도 검증에서 판단한다. `devin_sub` 구조화 위임은 작업별 인수 조건과 결과를 연결한다. 문맥을 교체할 때는 원래 실행의 상태와 파일 소유권을 먼저 확인하고, 새 브리프에 남은 목표·대상 경로·검증 명령·기존 결과 참조를 담는다.

---

## 1. 2026-11-18 기준 충돌 시나리오

데모-1 환경에서는 Antigravity, Codex (SOL 6.1), Grok Bot, Devin이 동일한 작업 공간에서 상호 연계됩니다.
이 과정에서 MCP 도구(예: `exa-code`, `deepwiki`, `awx-control-tower`, `devin_sub`)가 서로 다른 에이전트에 의해 중복 기동되거나 포트/리소스 경합을 일으킬 수 있습니다.

- **대표적 충돌 유형**:
  1. **동일 MCP 포트 점유 충돌**: 로컬 서버를 바인딩하는 MCP 도구가 프로세스 중복으로 바인드 실패.
  2. **공유 상태 덮어쓰기(Lost Update)**: 두 에이전트가 동일한 인덱스나 핸드오프 JSON을 동시에 수정하여 데이터 파손.
  3. **의도치 않은 상호 재귀 호출**: A 에이전트가 B를 호출하고 B가 다시 A를 트리거하여 무한 루프 형성.

---

## 2. 멀티에이전트 MCP 위생 3대 방어벽

### 방어벽 1: 에이전트별 도구 역할 분담 (Role Isolation)
- **Codex (SOL 6.1)**: 소스 코드 핵심 리팩토링, 디자인 검수, 고난도 아키텍처 결함 판정 전담.
- **Devin (`swe-2-max`)**: 대규모 파일 생성, API 연동, 서버 운용, 문서화 및 정량 진단 전담.
- **Antigravity (agy)**: 요청 분석, 브리프 작성, 오케스트레이션 지휘, 사용자 상태 안내 전담.
- **Grok Bot**: 운영 조율, 채널 헤더 관리, 예외 큐 처리 전담.

### 방어벽 2: 네임스페이스 및 파일 소유권(Lease) 분리
- 각 에이전트는 작업 시작 전 자신의 담당 파일 목록(Pinned Files)을 명시적으로 선언한다.
- 타 에이전트가 수정 중인 파일은 읽기 전용으로만 접근하며, 절대 직접 수정하거나 덮어쓰지 않는다.
- 공유 신호 전달은 `scripts/orchestra_signal.py`의 원자적 파일 잠금(atomic lock) 메커니즘을 통해서만 수행한다.

### 방어벽 3: 재귀 호출 차단 (Depth Guard)
- 에이전트 호출 신호 생성 시 `--parent` 및 `--child` 추적 메타데이터를 포함한다.
- 깊이(Depth)가 2를 초과하는 하위 위임은 시스템에 의해 자동 차단되어 루프를 방지한다.

---

## 3. MCP 연계 충돌 방지 매트릭스

| 에이전트 | 인가된 MCP / 도구 세트 | 금지된 동작 | 충돌 방지 장치 |
|---|---|---|---|
| **Antigravity** | `read_file`, `write_file`, `search_web`, `devin_dispatch` 브리프 생성 | 소스 직접 컴파일/배포, 임의 Git push | 브리프 파일 단방향 발행 |
| **Devin** | `swe-2-max` 전용 작업 하네스, 독립 파일 생성/수정 | 타 워커 할당 파일 수정, 인증 파일 열람 | Pinned File 엄격 격리 |
| **Codex** | SOL 6.1 심판 도구, 테스트 하네스 검증 | 정본 대기열 우회 디스패치 | pc_codex_gate 제어 |
| **Grok Bot** | `chan.py`, `memsync.py`, 채널 모니터링 | 무단 서버 강제 종료 | 18180 FREE 원칙 준수 |

---

## 4. 검증 및 상태

- 스키마 규격: `data/agent-handoff/devin-orchestrator/mcp-orchestration-collision-schema.json`
- rulecheck: PASS (BLOCK=0)
- STATUS: DONE_VERIFIED
