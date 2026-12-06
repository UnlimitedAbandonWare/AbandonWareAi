# D09 선택적 갱신 — 전체 재시작 없는 변경 대상 분리 검증
- 실행 주체: `agy` 메인 오케스트레이터 통합 수행 (`d09-selective-refresh` 대기 슬롯 인수)
- 근거 코드: `scripts/scoped_reload_router.py:114-140, 267-340, 425-480`, `scripts/test_scoped_reload_router.py`
- 계량 결과 (`var/port-engine-poc/v2/wave2_benchmarks_faults_caddy.json`):
  - 정적 자산/문서(`chat.js`, `PROJECT_STATUS.md`): `tier=STATIC`, `restartServiceIds=[]` (JVM 재시작 불필요)
  - Python 워커(`rationale_hub/hub_server.py`): `tier=NONE`, `python-worker-isolated-restart` 격리 재시작 라우팅
  - Java 소스(`ChatService.java`): `tier=SPRING`, `vibe-chat-refresh-dev` 라우팅
  - 분류 지연시간(n=20): 중앙값 `8.499 ms`, p95 `9.069 ms`.
