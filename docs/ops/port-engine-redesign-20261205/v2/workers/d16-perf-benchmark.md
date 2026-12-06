# D16 성능 계량 — 동일 조건 지표 측정 (Candidate G.2)
- 실행 주체: `agy` 메인 오케스트레이터 통합 수행 (`d16-perf-benchmark` 대기 슬롯 인수)
- 원시 영수증: `var/port-engine-poc/v2/wave2_benchmarks_faults_caddy.json`
- 계량 요약:
  - 단일 포트 듀얼스택 배타 바인딩 프로브(n=50): 중앙값 `0.056 ms`, p95 `0.074 ms`, p99 `0.202 ms`
  - 20프로세스 동시 교차 할당 경합(`AgentPortLease`×10 + `MultiAgentSandboxAllocator`×10, 격리 상태 4건 사전 주입): 중복 할당 `0`건, 격리 포트 침범 `0`건(`quarantinedPortsNeverGranted=True`), 인프로세스 중앙값 `166.906 ms`, 20개 전체 완주 `1488.091 ms`
  - 영수증 발급->`register_bound`->세대검증 `health`->핸들 고정 `stop`->`release` 전 주기(n=5): 중앙값 `196.76 ms` (핸들 고정 종료 `103.466 ms`)
  - 선택적 갱신 라우터(n=20): 중앙값 `8.499 ms`.
