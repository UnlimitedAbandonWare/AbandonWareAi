# D15 도구 조합성 — 기존 14개 도구 호출 관계 및 계약 정합성 최적화
- 실행 주체: `agy` 메인 오케스트레이터 통합 수행 (`d15-tool-composability` 대기 슬롯 인수) + `SOL-01` 후보 G.2 반영
- 핵심 연결 개선:
  1. `AgentPortLease` <-> `MultiAgentSandboxAllocator`: 잠금 순서(`allocations.lock` -> `alloc.lock`)를 `acquire`/`release`/`status` 전 경로로 일원화하고 원자적 `port-index.json`으로 포트 단위 손상 격리 공유
  2. `AgentPortLease.issue_launch_receipt` <-> `register_bound` <-> `run/g2-runtime/*.json`: 루트 고정(`os.lstat` 비리파스) 영수증 체인 결합
  3. `post_boot_recover.py` -> `run/g2-runtime/manage.py` -> `dev-manual-stop.json`: 부팅 복구·주기 감시·수동 중지의 단일 상태머신 결합
  4. `scoped_reload_router.py` -> `python_worker_ctl.py` / `vibe_chat_refresh.py` -> `build_freshness_probe.py`: 변경 범위별 최소 재시작 파이프라인 확립(새 프레임워크·데몬 0개 추가).
