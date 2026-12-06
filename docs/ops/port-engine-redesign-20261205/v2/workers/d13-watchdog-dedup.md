# D13 Watchdog — 중복 감시·재시작 경쟁 제거 및 수동 중지 래치 도입
- 실행 주체: `agy` 메인 오케스트레이터 통합 수행 (`d13-watchdog-dedup` 대기 슬롯 인수) + `SOL-04` 설계 반영
- 패치 및 근거 코드:
  1. `scripts/post_boot_recover.py:1494-1498`: `desktop-dev` 복구 경로를 `run/g2-runtime/manage.py ensure-dev` 단일 정본으로 통일(`Global\awx-g2-runtime-dev` 뮤텍스 공유)
  2. `run/g2-runtime/manage.py`: 영속 수동 중지 래치(`run/g2-runtime/dev-manual-stop.json`, `set_dev_manual_stop` / `dev_manual_stop_active`) 도입 -> 운영자 `stop-dev` 시 `AWX-G2-Dev-Recovery` 자동 부활 차단(`manualStopped=true`), 명시적 `start-dev`/`refresh-dev`/`ensure-dev --restart` 시 해제
- 검증: `scripts/test_port_engine_redesign_v2.py::test_post_boot_desktop_dev_routes_to_manage_ensure_dev_and_manual_stop_latch` 및 `scripts/test_post_boot_recover_hardening.py` PASS.
