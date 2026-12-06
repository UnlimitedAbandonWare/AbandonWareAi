# D10 Spring 생명주기 — 정상 종료 및 20초 Graceful Drain 검증
- 실행 주체: `agy` 메인 오케스트레이터 통합 수행 (`d10-spring-lifecycle` 대기 슬롯 인수)
- 근거 코드 및 패치:
  - `main/resources/application-meta-display.yml`: `server.shutdown: graceful`, `timeout-per-shutdown-phase: 20s` 무수정 보존
  - `run/g2-runtime/launch.ps1:310-322`: `spawn.py` 기반 독립 콘솔 프로세스 그룹 생성 -> `CTRL_BREAK_EVENT` 호출 셸 비전파 확인
  - `run/g2-runtime/manage.py`: `stop_dev(graceful=True)`, `refresh_dev(..., graceful=True)`, `ensure_dev(restart=True)` 전 경로 `graceful=True`(`CTRL_BREAK` 신호 후 드레인 대기) 적용
- 실측 검증: `vibe_chat_refresh.py build --test ChatWorkflowFinalVerificationReleaseGateTest`(282 tests PASS) 실행 시 기존 DEV `18190` 정상 드레인 종료 및 신규 릴리스 `boot-d6b2e7434eaeb86e078e`(`PID 43600`, `HTTP 200 UP`) 무결 전환, MAIN `18180`(`PID 30908`) 무접촉 유지.
