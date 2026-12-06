# D19 통합 패치 관리 — 단일 쓰기 소유권·호환성·공통 검증기 영수증
- 실행 주체: `agy` 메인 오케스트레이터 통합 수행 (`d19-integration-guard` 대기 슬롯 인수)
- 스코프 리스: `port-engine-v2-20261205-40cd7f57` 하 단일 쓰기 소유권 유지, 병렬 Devin 워커 격리 디렉터리만 기록(충돌 0건)
- 사전 이미지 보존: `var/port-engine-poc/v2/preimages/preimage_manifest.json`
- 호환성 보존: `lookup_port_owner` 기본 v1 8키 계약 유지, `main/java/**`·`application-meta-display.yml`·`safe_service_port_ctl.py`·`configs/orchestration-zones.yaml` 무수정
- `common_verifier.py` 판정 (`var/port-engine-poc/v2/common_verifier_v2_receipt.json`):
  - `verdict=VERIFIED_PENDING_APPROVAL`, `verified=True`, `testCount=200`, `failures=0`, `skipped=0`, `digestMatches=True` (22/22 핀 파일 일치).
