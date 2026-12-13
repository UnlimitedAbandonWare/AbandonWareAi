# d19 orchestration regression run

실호출 0, 비밀 열람 0, 이번 실행 제품 소스 쓰기 0, Gradle 0, lease 사용 0

## 결론 (3줄)
1. pre-patch focused baseline은 PASS다: live `scripts/` 대상 4개 파일에서 122/122 tests passed, failed 0, errors 0, 총 측정 runtime 107.797초였다.
2. pytest 2개는 모두 exit 0 PASS였지만 Windows pytest atexit 임시 디렉터리 정리 `PermissionError`가 stderr에 남는 비치명적 환경 경고를 확인했다.
3. 권고는 **keep**다: 이 4개 세트를 회귀 기준선으로 유지하되, caller-level peer-occupancy 회귀는 별도 **needs-evidence**로 분리한다.

## 범위와 선택

- 실행 대상: `scripts/test_gongsa_orchestration.py`, `scripts/test_sol62_fallback_executor.py`, `scripts/test_agent_eye_acceptance_12scenarios.py`, `scripts/test_devin_fleet_progress.py` (`var/agy5-parallel-poc/d19-orchestration-regression-run/summary.json:17-23`).
- 제외 대상: `var/debug/winops-20261205/preimage/test_devin_fleet_progress.py`는 archived preimage artifact이므로 live `scripts/` 테스트가 아니다 (`var/agy5-parallel-poc/d19-orchestration-regression-run/summary.json:24-29`).
- 테스트 파일·제품 소스·스크립트 소스는 수정하지 않았고, 실행 증거만 `var/agy5-parallel-poc/d19-orchestration-regression-run/`에 기록했다.
- 첫 harness probe는 child `python`이 pytest 없는 base uv Python으로 resolve되어 실패했으나 집계에서 제외하고, active venv interpreter를 명시해 4개 전체를 다시 실행했다 (`var/agy5-parallel-poc/d19-orchestration-regression-run/summary.json:142-145`).
- pytest stderr log 2개는 cp949 bytes를 UTF-8로 재인코딩해 rulecheck가 읽을 수 있게 했다. 줄 구조와 테스트 내용은 바꾸지 않았다 (`var/agy5-parallel-poc/d19-orchestration-regression-run/summary.json:153-160`).

## 정확한 실행 명령, exit code, test count, runtime

| id | exact command | exit | tests/passed/failed/errors | runtimeSec | evidence |
| --- | --- | ---: | --- | ---: | --- |
| gongsa_orchestration | `C:\Users\nninn\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe -B scripts/test_gongsa_orchestration.py` | 0 | 17/17/0/0 | 36.422 | `var/agy5-parallel-poc/d19-orchestration-regression-run/summary.json:50-67`; `var/agy5-parallel-poc/d19-orchestration-regression-run/gongsa_orchestration.stderr.log:3-5` |
| sol62_fallback_executor | `C:\Users\nninn\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider scripts/test_sol62_fallback_executor.py` | 0 | 37/37/0/0 | 40.969 | `var/agy5-parallel-poc/d19-orchestration-regression-run/summary.json:70-93`; `var/agy5-parallel-poc/d19-orchestration-regression-run/sol62_fallback_executor.stdout.log:2` |
| agent_eye_acceptance_12scenarios | `C:\Users\nninn\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider scripts/test_agent_eye_acceptance_12scenarios.py` | 0 | 18/18/0/0 | 23.796 | `var/agy5-parallel-poc/d19-orchestration-regression-run/summary.json:96-119`; `var/agy5-parallel-poc/d19-orchestration-regression-run/agent_eye_acceptance_12scenarios.stdout.log:2` |
| devin_fleet_progress | `C:\Users\nninn\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe -B scripts/test_devin_fleet_progress.py` | 0 | 50/50/0/0 | 6.610 | `var/agy5-parallel-poc/d19-orchestration-regression-run/summary.json:122-139`; `var/agy5-parallel-poc/d19-orchestration-regression-run/devin_fleet_progress.stderr.log:3-5` |

집계 값은 machine-readable summary에도 동일하게 있다: 전체 PASS, 4 files, 122 tests, 122 passed, 0 failed, 0 errors, 0 skipped, runtime 합계 107.797초 (`var/agy5-parallel-poc/d19-orchestration-regression-run/summary.json:7-16`).

## 비치명 warning

- pytest 두 실행은 PASS였지만 atexit의 `cleanup_numbered_dir`가 `pytest-current`를 정리하다가 WinError 5를 출력했다. 예: `PermissionError`는 `var/agy5-parallel-poc/d19-orchestration-regression-run/agent_eye_acceptance_12scenarios.stderr.log:13`에 있고, 같은 warning이 machine summary에 두 실행 모두 비치명으로 분류돼 있다 (`var/agy5-parallel-poc/d19-orchestration-regression-run/summary.json:86-92`, `var/agy5-parallel-poc/d19-orchestration-regression-run/summary.json:112-118`).
- 이 warning은 exit code나 test count를 바꾸지 않았다. 다만 post-patch 비교 때 stderr-clean 여부를 pass와 분리해서 봐야 한다.

## orchestration coverage 메모

- 캠페인 B1은 fleet caller가 `peer_occupied=0`으로 계산해 global cap을 headroom처럼 쓰는 위험으로 정의돼 있다 (`docs/ops/agy5-parallel-20261206/CAMPAIGN.md:25-32`).
- 현재 테스트는 budget 함수에 `peer_occupied=7`을 직접 넣어 headroom 13과 ramp-up 조정을 확인한다 (`scripts/test_gongsa_orchestration.py:475-483`).
- Agent Eye 테스트는 observed headless Devin 1개로 providerHeadroom 0과 queue-wait 판정을 확인한다 (`scripts/test_agent_eye_acceptance_12scenarios.py:180-207`).
- live tree의 fleet caller는 현재 `peer_occupied`를 계산해 `compute_dynamic_devin_budget`에 전달하고 fair-share 필드도 함께 다룬다 (`scripts/devin_fleet_progress.py:1870-1875`, `scripts/devin_fleet_progress.py:1917-1925`). 따라서 이번 PASS는 “기존 focused tests가 현재 live tree에서 녹색”이라는 뜻이지, B1의 multi-fleet caller race가 완전히 커버됐다는 뜻은 아니다.

## 권고

**keep**: 4개 테스트 세트를 pre-patch regression baseline으로 유지한다. 후속 패치 비교는 동일 명령·동일 interpreter·test count/pass count/runtime/stderr-clean 여부를 그대로 사용한다. caller-level peer-occupancy race는 이 baseline만으로 판정하지 말고 별도 focused multi-fleet 증거를 추가하는 **needs-evidence** 항목으로 분리한다.
