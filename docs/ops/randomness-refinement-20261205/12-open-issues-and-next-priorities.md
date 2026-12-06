# 12. 미해결 문제(부분 완료 구분) 및 후속 개선 우선순위

## 1. 완료 vs 부분 완료 명확 구분
- **완료 (실제 구현·실행·검증 완료)**:
  - Phase 0 기준선·리스·활성 세션 스냅샷 고정 (`10c49d72fd2f`)
  - Phase 1 Codex 세션(1,854+9개)·백업·Git(896커밋) 비파괴 역추적 및 6대 인과 사슬 규명(2026-09-01~09-27 원본 JSONL `확인 불가` 명확 분리)
  - Phase 2~4 `scripts/randomness_refinement/` 3단계 정제·시너지·10상태 회전·충돌 펜스·5축 라우팅·4단계 출처 권위도·전제 검증·8단계 파이프라인 검증기 구현 및 `pytest` 통과
  - Phase 5 오프라인 24표본 12대 지표 전후 비교 실측 및 SOL 6.2 5기 + Devin 20기 함대 매니페스트 바인딩·Orchestra 인계
- **부분 완료 (`PARTIAL` — `fixed_core` 보호 규칙 및 활성 타 에이전트 리스 존중으로 SOL/Codex 통합 웨이브에 인계된 항목)**:
  1. **P0 (`SOL #4` + `SOL #5` 게이트)**: `main/java/com/example/lms/service/routing/RouterPolicy.java:127` `if (s.maxTokens() >= tokensThreshold)` 단독 승격 제거 및 `QueryComplexityGate` 연동(`probe_front_router_consistency.py` exit 0 전환) — 현재 `agy-4faccf35` 및 선행 플릿 Java 감사 중이므로 격리 워크트리(`D:\auto\공사`)에서 패치 후 `chat_patch_verify_cycle.py --target main` 반영 필요.
  2. **P0 (`SOL #3` + `SOL #5` `fixed_core` 게이트)**: `scripts/central_exec_coordinator.py:218,461` (`fixed_core` 잠금 대상)에서 `pid=null` 클레임의 `worker -> fleet_run_lookup` 활성 조회 보강 및 `runId` 충돌 펜스 본체 반영.
  3. **P1 (`SOL #2` + `Devin #05~#08`)**: `HybridRetriever.java:121` `@Qualifier("noopCrossEncoderReranker")` 핫픽스 정리 및 4중 Java 루트 패키지(`com.abandonware.ai`, `com.acme.aicore`) 중복 검색/리랭커 어댑터 단계적 통합(Spring 동적 빈 스캔 확인 후).
  4. **P1 (`Devin #17` + 중앙 배포 사이클)**: `scripts/chat_model_picker_behavior_tests.cjs:1036` 구형 `alwaysSearchNaverBraveToggle` 테스트 드리프트 정합화 및 라이브 `18180` `/actuator/health` 404 원인 확인 후 무중단 승격 검증.
