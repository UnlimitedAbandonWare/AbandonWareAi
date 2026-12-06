# Campaign Brief: AbandonWareAi 에이전트 경험 데이터 정제·기능 흡수 및 UAW 아키텍처 고도화

- **Campaign ID**: `agy-exp-uaw-20261206`
- **Commander**: Antigravity Desktop (`executionOwner="agy"`, 4-hour campaign budget)
- **Fleet Manifest**: `data/agent-handoff/devin-fleet/agy-exp-uaw-20261206.fleet-progress.json`
- **Repository / Branch**: `UnlimitedAbandonWare/AbandonWareAi` · `codex/owned-runtime-browser-restart`
- **Directive Reference Commit**: `fec34fa862a0dd3451d91be8acd33d43d9994488`
- **Pinned Live Baseline Commit**: `d325a1e2d00e7c45226ed7c455a543ad4feda6a7` (+456 commits ahead of `fec34fa8`, preserving all peer working-tree deltas)
- **Active Peer Fences (Strictly Off-Limits)**:
  - `agy-ctx-opt-20261206`: `scripts/agy_context_sentinel.py`, `scripts/agy_continuous_engine.py`, `scripts/agy_desktop_session_patterns.py`, `scripts/agy_fleet_hook.py`, `scripts/agy_fleet_mcp.py`, `scripts/agy_fleet_mcp_core.py`, `scripts/agy_websearch_hook.py`, `scripts/awx_auto_trigger_engine.py`, `scripts/devin_sol_evidence_packet.py`, `scripts/orch/dyn/continuity_handoff.py`, `scripts/test_agy_context_sentinel.py`
  - `agy-home-hub-synergy-20261206`: `main/resources/templates/chat-ui.html`, `main/resources/static/js/chat-device-hub.js`, `main/resources/static/css/chat-workspace.css`, `main/resources/static/assets/g2-agent/index.html`, `main/java/com/example/lms/device/DeviceSurfaceGatewayService.java`, `main/java/com/example/lms/service/rag/detector/QueryRiskClassifier.java`, `scripts/subagent_router.py`, `scripts/agent_scope_lease.py`

## 1. 최우선 목표 및 3대 개선 축
단순 컨텍스트 압축·토큰 절약·데이터 삭제가 아닌, Codex Desktop/CLI, Antigravity Desktop/CLI, Devin, GrokBot 및 Git 이력(2026-05~12)에서 **실제 검증으로 성공이 입증된 문제 해결 궤적(Trajectory)과 실패 반례(Counterexample)**를 선별·정제하여 AbandonWareAi 홈페이지(`/chat`)의 실질적 기능 발전과 `UAW.txt` 아키텍처 고도화에 연결한다.

1. **축적된 에이전트 경험의 자산화 (2.1)**:
   - 8단계 구조화(`문제 상황 → 유효 정보 탐색 → 전략/도구 선택 → 중간 결과 확인 → 오류 복구/전략 변경 → 최종 검증 → 재사용 조건 / 비재사용 조건`)로 정제.
   - 성공 경험과 재발 방지용 실패 반례를 엄격 분리하고, 동일 원본에서 파생된 다중 요약본은 단일 증거(Root Provenance Deduplication)로 계산하며, 동적 다요소 가중치(검증 신뢰도·재현성·현재 소스 적합성·빈도 대비 실효성·비용·실패 위험)를 부여한다.
2. **AbandonWareAi 홈페이지(`/chat`) 실질적 기능 개선 (2.2)**:
   - **경험-실행 전략 연결**: 단순 질의(`DIRECT_ANSWER`)에는 경험 조회 오버헤드 0(REM Struggle/Complexity Gate), 복합·관계·비교·복구 필요 질의에서만 검증된 전략/복구 힌트 활용. 현재 사용자 명시 제약 최우선, 내부 경험의 외부 사실 인용 금지 및 공개 노출 차단.
   - **컨텍스트 누적 오염 방어**: 장기 대화에서 사용자 최신 정정(Correction)이 과거 잘못된 가정/오래된 메모리에 덮이는 현상, 이전 실패 센티넬·해결된 과거 오류 혼입, 압축 시 핵심 제약·출처·반례(`REFUTE`) 유실 방지.
   - **도구 선택 및 실행 사이클 최적화**: 저빈도·고가치 도구의 발견성 개선, 중복 호출 차단, 원인별(`empty` vs `401/403/429` vs `timeout` vs `verification_insufficient`) 차별화 복구.
3. **`UAW.txt` 조화로운 재구성 (2.3)**:
   - `Fixed Core / Fluid Adaptive / Experimental Sandbox` 철학과 기존 드리프트·티어 계약(`gptpro_pack_*`, `doc_tier_check.py`)을 완벽 보존하면서, 언제·왜·어떻게 각 메커니즘과 경험 데이터가 상호작용하고 실패 시 어떻게 복구하는지 즉답하는 실용적 아키텍처 지도로 재정비.

## 2. 함대 편성 (SOL 6.2 Thinking ×5 + Devin ×20)
- **SOL-1**: Codex Desktop/CLI 세션·커밋(05~12월) 궤적 분석 및 성공/실패 패턴 추출
- **SOL-2**: Antigravity·Devin·GrokBot 세션 비교, 도구 ROI 및 `/chat` 전이 가능성 분석
- **SOL-3**: 경험 정제 스키마·동적 가중치·컨텍스트 오염 방어·선순환 아키텍처 설계
- **SOL-4**: `/chat` 활성 호출 체인 통합 지점 특정 및 `UAW.txt` 재구성 설계
- **SOL-5**: 독립 반례 분석(Round 1) 및 패치 전후 4-Way 비교·회귀·수락 최종 검증(Round 2, 구현 불참)
- **Devin A(`d01`~`d04`) / B(`d05`~`d08`) / C(`d09`~`d12`) / D(`d13`~`d16`) / E(`d17`~`d20`)**: 파일 비겹침 병렬 탐색·정제·검증.

## 3. 절대 보존 가드레일
- Java 17, 기존 Spring Boot 버전, LangChain4j `1.0.1` 호환성 및 프로퍼티명 유지.
- `git commit/push/add -A/reset/clean` 금지 · `.env/.secrets/auth.json` 열람/전송 금지 · Groq API/DuckDuckGo 복원 금지 · Exa 등 무단 유료 호출 금지 · 401/403/429 무재시도 · Antigravity 계정 보호 · 외래 활성 리스 절대 보존.
