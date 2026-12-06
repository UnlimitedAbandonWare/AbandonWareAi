# 11. 회귀 테스트 및 독립 검증 결과

## 1. 로컬 실제 실행 검증 영수증
1. **신규 정제·회전·권위도·파이프라인 엔진 단위 및 반례 검증**:
   - 명령: `python -B -m pytest scripts/randomness_refinement/test_engine.py -q`
   - 검증 범위: 역사적 인과 앵커 실재성, 조건부 안전장치 보존, 미측정 항목 삭제 보류, 10-상태 전단사 정규화, `pid=null` TTL 조기 회수 차단, Late-Writer 세대/사전해시 격리, `maxTokens=4096` 단순 인사 승격 차단, `갤럭시 Z 폴드 9` 루머 단정 차단, `PromptBuilder`/GraphRAG 무음 유실 차단, `429` 무재시도, 12지표 비교 벤치마크
2. **기존 자가교정·오케스트레이션·프론트 라우팅 회귀 검증**:
   - `python -B -m unittest discover -s scripts -p test_selfimprove.py`
   - `python -B -m pytest scripts/orch/test_contracts.py scripts/orch/test_execution_mode_eval.py -q`
   - `node scripts/chat_wait_routing_tests.cjs`
   - `python -B scripts/probe_front_router_consistency.py` → 기존 라이브 결함 `RouterPolicy.java:127` (`R-TOKEN-CAP-PROMO`, exit 1) 재현 확인 및 SOL #4/#5 패치 게이트 등록

## 2. 독립 수락 검증 분리 (`SOL #5` & `Devin #17~#20`)
- `agy_fleet_launch(..., auto_sol_fallback=true, max_sol_fallback=4, sol_review_task="d20-integrated-verification-pack")`를 통해 `reserveVerifierSlots=1`로 **SOL #5 독립 검증 슬롯**을 구현자(`SOL #1~#4`, `Devin #01~#16`)와 물리적으로 분리 예약함.
