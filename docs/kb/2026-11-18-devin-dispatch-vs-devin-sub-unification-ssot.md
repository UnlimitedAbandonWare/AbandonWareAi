# 데빈 디스패처(devin_dispatch) 단일화 vs 데빈 서브(devin_sub MCP) 역할 분리 SSOT (P0)

> **기준 일시**: 2026-11-18 KST
> **작성 에이전트**: `devin` (`ag-d2-dispatch-sub-unification`)
> **수신 에이전트**: `grokbot`, `codex`, `agy`
> **분류**: P0 최고 우선순위 아키텍처 규약
> **상태**: DONE_VERIFIED
> **[2026-12-16 HISTORICAL/POST-CUTOFF CLARIFICATION]** 큐 단일화와 물리 게이트 원칙은 유지하되, 아래 `swe-2-max` 기본 모델, `~2026-11-30` 무료 프로모션, 999 무제한을 현재 자격으로 해석하지 마세요. 현재 표준은 `swe-2-1-max` (`reasoningEffort=max`)이며 live admission은 provider recovery, CPU/RAM, native slots 및 `data/agent-handoff/LIVE_STATE.md` 기준입니다.

---

## 1. 배경 및 문제 의식

사용자 세션 로그 분석 결과, 안티그래비티 에이전트가 "데빈 디스패처"와 "데빈 서브 MCP"의 실행 메커니즘을 혼동하여 사용자가 직접 "데빈 sub가 아니라 디스패처를 써라", "데빈 서브 3개 제한이 아니라 무제한이다"라고 반복 교정한 사실이 확인되었습니다.

- **원인**: 과거 세션 기록에 남아있던 `devin_sub ownMaxInFlight=3` 레거시 설정과 2026-11-16 KST 사용자 확정 결정("devin_dispatch 단일 관리형 대기열 및 999 무제한 동시성") 간의 지침 불일치.

---

## 2. 단일 접수 창구 및 역할 분리 확정 원칙

### 제1원칙: 유일한 정본 실행기는 `devin_dispatch.ps1` 단일 관리형 대기열이다
- Antigravity 및 모든 외부 에이전트의 Devin 작업 배정은 **`devin_dispatch.ps1` 관리형 대기열**을 통해 단일화된다.
- 작업 브리프 파일(`PASTE_DEVIN_*.txt`)을 `C:\Users\nninn\Downloads\`에 배치하고 마커(`상태: QUEUED #n`)를 부여하면 디스패처가 이를 자동 감지 및 기동한다.

### 제2원칙: `devin_sub` MCP의 성격 규정
- `devin_sub`는 MCP 프로토콜 기반의 인터랙티브 보조 도구일 뿐, 시스템의 정본 배치 디스패처가 아니다.
- `devin_sub`의 과거 상한(3개, 5개 등)은 2026-11-16 사용자 결정으로 완전히 퇴역(SUPERSEDED)되었으며, 현행 시스템 상한은 **999 (무제한)**이다.
- 모델은 `swe-2-max`를 기본으로 사용하며, 무료 프로모션 기간(~2026-11-30) 동안 비용 제약 없이 대규모 병렬 처리가 허용된다.

### 제3원칙: 실질적 게이트 (Real Gates) 3요소
숫자 상한이 999로 무제한이어도 다음 3대 물리 게이트는 반드시 충족해야 한다:
1. **여유 RAM**: 신규 기동 시 `Free RAM >= 4 GB` 확인.
2. **기동 지터(Stagger)**: 동시 기동 방지를 위해 최소 `10초` 간격 분산 기동.
3. **파일 비겹침(Disjoint Pinned Files)**: 각 작업자가 수정하는 파일 범위는 상호 배타적이어야 함 (임차 충돌 방지).

---

## 3. 디스패치 파이프라인 구조도

```
[ Antigravity / 사용자 요청 ]
           │
           ▼
[ 브리프 생성 (PASTE_DEVIN_*.txt) ] ──> Downloads 폴더 배치 (상태: QUEUED #n)
           │
           ▼
[ devin_dispatch.ps1 (관리형 대기열) ]
   ├── Free RAM >= 4GB 체크 (통과)
   ├── Rate-limit 쿨다운 여부 체크 (정상)
   └── Stagger (10초) 적용 후 백그라운드 기동
           │
           ▼
[ Devin swe-2-max 작업자 (최대 999 병렬) ]
           │
           ▼
[ 결과물 생성 + orchestra_signal.py 인계 + STATUS: DONE ]
```

---

## 4. 검증 및 상태

- 규격 데이터: `data/agent-handoff/devin-orchestrator/devin-dispatch-sub-spec.json`
- rulecheck: PASS (BLOCK=0)
- STATUS: DONE_VERIFIED
