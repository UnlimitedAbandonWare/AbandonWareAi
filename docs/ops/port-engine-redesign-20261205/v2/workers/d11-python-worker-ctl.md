# D11 Python 실행 제어 — 워커 독립 탈착 및 단일비행 잠금 개선
- 실행 주체: `agy` 메인 오케스트레이터 통합 수행 (`d11-python-worker-ctl` 대기 슬롯 인수)
- 패치 및 근거 코드 (`scripts/python_worker_ctl.py`):
  1. `PROTECTED_PORTS` 확장: `18182`(Netty), `18191-18192`(DEV mgmt/Netty), `19950-19952`(Candidate), `25080-25083`(Preview) 추가 보호
  2. 사전 입력 검증(`_validate_start_inputs`): `restart_worker`에서 기존 워커를 중지하기 **전**에 신규 실행 명령 검증(`not-python-command` 시 기존 워커 무중단 유지)
  3. 포트별 바이트 범위 단일비행 잠금(`port_operation_lock`): 동시 `restart_worker` 폭주 시 정확히 1개만 성공하고 형제 포트 워커는 무접촉 유지
- 검증: `scripts/test_port_engine_redesign_v2.py::test_python_worker_ctl_18182_protected_prevalidation_and_concurrent_restart_lock` 및 `scripts/test_python_worker_ctl.py` 전수 PASS.
