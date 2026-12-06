# D14 재부팅 복구 — 오래된 PID·리스·실행 상태 복원 및 Windows Job 경계 검증
- 실행 주체: `agy` 메인 오케스트레이터 통합 수행 (`d14-reboot-recovery` 대기 슬롯 인수)
- 검증 항목:
  1. `AgentPortLease.reap_stale()` 부트 틱(`bootTicks`) 불일치·죽은 PID 수거, `cleanup_pending` 영구 보존, 손상 파일 및 외부 점유 포트 격리(`scripts/test_port_engine_redesign_wp5.py:278-339` PASS)
  2. `MultiAgentSandboxAllocator.inspect_lease_store()` 7상태 분류로 미수거 만료 리스 및 모순 상태(`stopped` + `pid!=None`) 재할당 차단(`D04` 7/7 PASS)
  3. 실측 Windows Job Object 경계 검증: 일시적 도구 셸(`KILL_ON_JOB_CLOSE`) 종료 이후에도 Windows 예약 작업 `AWX-G2-Dev-Recovery`(`manage.py ensure-dev`)가 독립 세션에서 `last-good-dev`(`boot-d6b2e7434eaeb86e078e`)를 `PID 43600`으로 영속 복원함을 라이브 확인(`run/g2-runtime/dev.json`).
