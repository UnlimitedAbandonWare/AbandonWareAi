# Three-Zone Agent Orchestration & 7-Signal Self-Improvement SSOT

정본 설정: `configs/orchestration-zones.yaml` · 설계 근거: `data/agent-handoff/orch-stabilize-20261127/SOL1_MASTER_DESIGN.md`

## 1. 세 영역 분리 (고정 · 유동 · 실험)

| 영역 | 포함 요소 | 변경 조건 |
|---|---|---|
| **Fixed Core (고정)** | `SessionStart`(`startup\|resume\|compact`)·`UserPromptSubmit`·`Stop` 훅 계약, `task_completion_gate.py`, 단일 비행 exact-ID 회수 및 `401/403/429` 재시도 금지, `swe21_policy.py` 무료·과금 가드, lease/preimage/`safe_edit.py` 보호, 기준선 보존 및 CAS 롤백, 시크릿·Git·타인 리스(`rag-finish-*`) 보호 | 사용자 또는 Sol-1 명시 범위 + scoped lease + `safe_edit.py`(구조화 설정) + Sol-2 검증 통과 시에만 변경 |
| **Fluid Adaptive (유동)** | `dot_tool_pick.py` 도구·스킬 선택, 모델·에이전트 배치, 준비 배치 슬롯(`readyBatchLimit` 1–20, live CPU/RAM 여유 기준), 브리프 프로파일(`compact`/`standard`), `CONTEXT_PACK` 가중치(`contextWeights`), 의존 DAG 스케줄링 | 작업 특성·실제 성과·실시간 여유에 따라 자율 조정(단, 비용·쿨다운·상한·훅·고정 규칙 완화 금지) |
| **Experimental Sandbox (실험)** | `var/selfimprove/` 내 7대 신호 수집·매칭 비교(`measure.py`)·후보 컴파일(`prescribe.py`)·격리 카나리아 및 `memsync.py` 선별 승격/만료·중단 롤백 | 단일 타깃 격리 + 2세션 3건 이상 영수증 + 12쌍 매칭 비교(주지표 10%/5pp 개선, 가드 5% 이내 악화) + Sol-2 카나리아/롤백 통과 시에만 승격 |

## 2. 7대 신호 폐쇄형 자기개선 루프

1. **작업 성공률 및 실제 완료율 (`task_outcome`)**: completion gate 영수증 기반 완료 대 이력 프록시 구분.
2. **Devin 출격·수집·인수율 (`devin_lifecycle`)**: exact ID 기준 requested→launched→collected→accepted 추적, 401/403/429 무재시도.
3. **도구·스킬 ROI 및 리소스 (`tool_skill_roi`)**: 직렬 wait vs 배치 폴링, 재독 바이트, 출력 절단, 지연·CPU·토큰 비용 분리.
4. **반복 오류 및 사용자 정정 (`correction_pattern`)**: 비공개 원문 제외한 정규화 패턴 해시 누적.
5. **컨텍스트 오염·회귀 (`context_regression`)**: 구버전 모델·cap 누수, stale `CONTEXT_PACK`, 중복 문서 읽기 검출.
6. **에이전트 간 협업 시너지 (`handoff_synergy`)**: Sol-1 ↔ Devin 20 ↔ Sol-2 ↔ Codex ↔ Antigravity ↔ Grok 간 중복 작업·대기·인수율.
7. **패치 재사용성 및 순효과 (`patch_effect`)**: preimage/postimage 기준 검증 시간·토큰 포함 순개선과 롤백 검증 여부.

- 일회성 오류·미검증 추측은 영구 규칙·메모리로 승격하지 않으며, 만료·모순 항목은 `memsync.py` supersession으로 자동 정리·복구한다.

## 3. Codex Desktop ↔ Antigravity "Hero Party" 상호보완

- **공유 계층**: `memsync.py` append-only 메모리 투영(`<=8 KiB` 요약·모지바케 격리), 내용 해시 기반 `CONTEXT_PACK.md`, 7대 정규화 신호, `codex_skills_sync.py` 양쪽 37스킬 동등성, `devin-fleet-plan/v1` + `awx.sol-packet.v1` 계약, `scripts/risk_tier_oracle.py` 위험도별(`LOW`/`MEDIUM`/`HIGH`) 동적 가드레일 및 단일 `lease_lifetime` 오라클.
- **역할 특화**: Codex Desktop(`gpt-6.2-sol` + 훅/소스 감독/로컬 하네스) · Antigravity(`agy_fleet` MCP/브라우저/워크플로 오케스트레이션) · Sol 6.2 #1(설계·우선순위·통합) · Sol 6.2 #2(독립 교차검증·회귀·최종 판정) · Devin 20(`swe-2-1-max` 의존 DAG 기반 조사·구현·테스트·정리) · Grok Bot/CLI(트리아지·상태 안내·예약 진단).
