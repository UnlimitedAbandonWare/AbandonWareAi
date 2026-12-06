# DEMO1-AGY-CONSERVATIVE — agy(Antigravity CLI) 보수 운용 규칙 (T1, 2026-10-18 15:20 KST)

근거: 사용자 2026-10-18 15:13 KST "agy는 성능이 약하다, 문서 검색·도구 사용 특화 → 규칙을 보수적으로".
적용: 사용자가 직접 실행하는 공식 Antigravity 세션에서 명시적 읽기 전용(`plan`/`MEASURE`) 조사를 할 때만 적용하며, 사용자가 맡긴 공식 Antigravity Desktop 직접 작업·Carbon 주력 지휘 세션은 `DEMO1-SWE21-SOL-ORCHESTRATION.md#carbon-primary-commander-correction`을 따른다.

## 1. 실행 경계 (2026-12-01)

- [Google FAQ](https://antigravity.google/docs/faq)의 소비자 플랜 조건에 따라 외부 에이전트, 앱, MCP, 스케줄러에서 Antigravity 하위 프로세스를 실행하지 않는다. Antigravity 계정의 OAuth 자료를 읽거나 재사용하거나 계정을 자동 전환하지 않는다.
- 사용자의 공식 IDE·CLI와 직접 스크립팅·CI는 [헤드리스](https://antigravity.google/docs/cli/headless/) 및 [인증](https://antigravity.google/docs/install) 지침을 따른다.
- 읽기 전용 조사에는 공식 세션의 plan 모드와 좁은 소스 범위를 사용한다. 실패·한도 발생 시 같은 요청을 다시 보내지 않는다.

## 2. agy에게 맡길 일 (이것만)
- 문서 검색·인벤토리(어떤 문서 어디에 무엇이 적혀 있나), rg/grep 결과 정리.
- 숫자·이름·경로 교차 대조(문서 값 vs 설정/코드 상수) — 결과는 MATCH / MISMATCH / UNSURE.
- 도구 실행 결과 요약(이미 있는 로그·리포트·테스트 출력 읽기).
- 공식 문서 웹 검색(출처 URL 표기).

## 3. agy에게 맡기지 않을 일 (Devin/Codex로)
- 코드 정합성 판정, 패치/STAGED 리뷰, 회귀 여부 판정, 설계 결정, 안전성 결론.
- 위 질문이 오면 관련 위치 인벤토리만 쓰고 판정은 `UNSURE (Devin/Codex 판정 필요)`.

## 4. 출력 규칙
- 첫 줄 `VERDICT:`는 사실 요약만. VERIFIED / REGRESSION / SAFE / CONFIRMED 같은 판정어 금지.
- 각 줄은 `FACT: <file:line> "<원문 그대로 인용>"` 또는 `UNSURE: <이유>`. 추측보다 UNSURE.
- 30줄 · 3,000자 이하. 인용은 원문 그대로(번역·요약한 인용 금지).

## 5. 결과 사용
- agy 출력은 **단서(lead)**다. Devin/Codex/Grok Bot이 live tree에서 다시 확인한 것만 근거로 쓴다.
- agy 단독 근거로 VERIFIED·DONE·채널 판정 줄을 쓰지 않는다.

## 6. 관련
- 역할: `docs/agents-rules/DEMO1-AGY-SPECIALIZATION.md`, `.agents/rules/orchestra-agy.md`

## 7. 2026-11-26 Antigravity low-token Devin conductor (T1 cross-reference)
- agy가 conductor로 Devin fleet를 저토큰 조율하는 경로: `.agents/plugins/demo1-agy-fleet-orchestrator/` (plugin.json·mcp_config.json), `scripts/agy_fleet_mcp.py` (stdio MCP `agy_fleet`: turn_cockpit·batch_slice·fleet_validate·fleet_launch·fleet_pulse·fleet_rebalance·fleet_evidence·fleet_finalize), `scripts/devin_fleet_rebalancer.py` (ATIF-aware fleet triage·context compaction·safe replacement).
- 이 경로에도 §1~§5 규칙은 그대로 적용된다: agy는 읽기 전용 plan·사실 정리·단서(evidence packet) 생산까지 하고, 코드 판정·안전 결론·최종 DONE 판정은 Devin/Codex가 한다. agy 단독 근거로 VERIFIED·DONE·채널 판정 줄 금지(§5 동일).

## 8. 2026-12-02 Antigravity 지휘와 Codex 실행 인계 (T1)

- Antigravity는 작업 목표·우선순위·수락조건을 정하고 기존 Orchestra 작업 ID로 인계한다. SOL 6.2는 설계·분해, Codex 통합·큐 운영, 독립 검증을 맡는다. Devin은 승인된 파일 범위에서 가용량에 맞춰 최대 20개 작업을 맡는다.
- Codex 감독기 위임 워크플로우(`handoff_only=true`)로 준비된 계획은 `agy_fleet_launch(handoff_only=true, auto_sol_fallback=true, max_sol_fallback=2)`로 기존 manifest에 한 번 연결한다(Antigravity 직접 소유 `executionOwner="agy"`, `handoff_only=false` 캠페인의 `SOL 6.2 ×5`[검증자 1 예약 포함]·`Devin ≤20` 배정과는 별도 경로). Codex 감독기가 상태 관측, 후속 웨이브, 영수증 회수, 검증을 담당한다. 감독기 시작 요청과 가동은 별도 영수증이다.
- Antigravity는 결정·인수 시점에 `agy_fleet_pulse(manifest_path="commander:<manifest>")`와 SOL의 짧은 반환 신호를 읽는다. SOL이 검증한 결과, 변경 사항, 미해결 항목을 근거로 최종 인수한다. [관리 큐 및 증거 절차](DEMO1-SWE21-SOL-ORCHESTRATION.md#antigravity-commander)

## 9. Codex 지휘하의 Antigravity 지원

- 기존 읽기 전용 조사와 Antigravity 지휘 경로에는 위 절을 적용한다. Codex Desktop이 총괄로 지정된 지원 작업에는 이 절을 적용한다. Codex가 우선순위, 기존 계획과 작업 ID, SOL·Devin 배정, 통합 및 수락을 맡는다. Antigravity는 공식 세션에서 MCP·도구·로컬 서버·실행 환경을 지원한다.
- 범위가 좁고 원래 권한과 리스가 확인된 도구 수정이나 소유 서버의 복구는 직접 수행할 수 있다. 범위가 넓어지면 기존 Orchestra 작업·신호로 현재 근거와 다음 검사를 넘긴다.
- 새 관리형 진행 manifest는 `agy_fleet_launch`에서 `handoff_only`를 생략하면 Codex 소유로 시작한다. 기존 실행 ID와 완료 증거를 재사용하고, 관리 큐의 결과는 정확한 실행 ID 묶음으로 회수한다.
- 기존 사용자 조작 방식과 §1의 계정 경계를 따른다. 사용량 차감과 실제 작업 완료는 공급자와 실행 영수증에서 각각 확인한다.
