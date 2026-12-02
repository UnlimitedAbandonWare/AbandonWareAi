# DEMO1-AGY-CONSERVATIVE — agy(Antigravity CLI) 보수 운용 규칙 (T1, 2026-10-18 15:20 KST)

근거: 사용자 2026-10-18 15:13 KST "agy는 성능이 약하다, 문서 검색·도구 사용 특화 → 규칙을 보수적으로".
적용: 사용자가 직접 실행하는 공식 Antigravity 세션에서 demo-1 읽기 전용 조사를 할 때.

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

## 8. 2026-11-28 상시 다중 에이전트 실질 지휘 보완 (T1)
- `scripts/agy_fleet_hook.py`와 `scripts/agy_fleet_mcp.py`는 더 이상 `"End the turn without polling"` 또는 기본 `handoff_only=true`를 강제하지 않는다.
- Antigravity는 `agy_fleet_launch(handoff_only=false)`로 즉시 Wave 1을 출격시키고 60~120초 동적 주기 상태 확인, DAG 후속 웨이브 자동 출격, SOL 6.2 이중 검증(`gpt-6.2-sol` 총괄+독립 심판) 및 `agy_fleet_finalize`까지 연속 지휘한다.
- `handoff_only=true`는 실제 할당량·컨텍스트 압력 시에만 사용하며, 분리 감독자(`devin_fleet_progress.py --take-handoff`)의 살아 있는 `RUNNING` 하트비트 영수증 없이 작업을 종료하지 않는다.
- **역할 경계(C3/C5 합치):** Antigravity는 비변이(non-mutating) 오케스트레이션 인테이크·계획 검증·바인딩·정확한 run ID 기반 배치 60~120초 `pulse/advance` 감독·증거 패키징을 담당하며, 무한 직렬 셸 폴링 루프는 금지한다. 제품 소스 수정과 최종 PASS/FAIL 수락 판정은 SOL 6.2 이중 검증과 Devin 워커가 소유한다.
