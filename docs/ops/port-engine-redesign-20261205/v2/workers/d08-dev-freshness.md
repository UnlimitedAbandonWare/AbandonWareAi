# D08 DEV 최신성 — STALE_BUILD_ID 원인 규명 및 신규 빌드 검증
- 실행 주체: `agy` 메인 오케스트레이터 통합 수행 (`d08-dev-freshness` 대기 슬롯 인수)
- 규명된 근본 원인 2건:
  1. `scripts/vibe_chat_refresh.py:34-37` 기본 테스트 중 기존 더티 워크트리의 `FinalVerifierRuntimeContractTest.java:1500,1543` NPE 2건(376/378 통과, 2 실패)으로 자동 DEV 갱신이 중단되어 `boot-b5b492363ae46ec13060`(`2026-12-04T21:25:29Z`)에 머물렀음 (`var/chat-vibe-refresh/restart-verify-vibe-chat-0d294670f354/gradle.log:35-41`). 빌드 실패 시 실행 중인 `18190`을 내리지 않는 데이터 보호 가드 정상 작동 확인.
  2. `scripts/build_freshness_probe.py:263-265`가 기본 `build/libs/src111_merge15.jar` 존재 시 분할 출력(`build/<buildHostId>/libs/*.jar`) 자동 탐색을 생략함 -> `--build-dir build/restart-verify-vibe-chat-a60d6d703ac2 --artifact-kind jar --check-live-info` 지정으로 해소.
- 검증 결과 (`var/port-engine-poc/v2/dev_18190_e2e_verify.json`):
  - `verdict`: `FRESH` (`exitCode=0`, `freshnessPassed=True`)
  - `artifactBuildId == liveJvmBuildId`: `34c9f5ee-dirty-20261206-002300` (`liveJvmPid=43600`).
