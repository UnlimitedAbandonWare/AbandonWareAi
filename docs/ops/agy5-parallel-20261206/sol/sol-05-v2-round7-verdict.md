[CODEX SOL 6.2 RESUME SUCCESS] Thread: 01a2485d-8e80-79e1-8de1-89327dac61be Session: C:\AbandonWare\demo-1\demo-1\src\data\agent-handoff\agy-codex\20261206-143131-exec-resume-vkc5d31o

--- Output ---
- **격리 코드·반례 검증 판정 — `ACCEPT_ISOLATED_V2`.** 6차의 두 반례가 모두 닫혔습니다. 예약 만료 직후에도 **A 16 + B 0**이었고, `output.md` 해시·원본 JSON 바이트 해시·결과 JSON 누락은 모두 `REVERIFY_REQUIRED`였습니다. [좌석 재조회](/C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_supervisor_helper.py:1588) · [결과 해시 검증](/C:/AbandonWare/demo-1/demo-1/src/scripts/orch/trace_reuse_index.py:183)
- **운영 기본값 전환 판정 — `HOLD_DEFAULT_OFF_PENDING_LIVE_CANARY`.** 로컬 dispatcher는 `canonical_ramp`, 유효 한도 **2**, 공정 배분 플래그 **OFF**였습니다. 공급자 정상 상태의 3·4·5세션 카나리는 `NOT_RUN`입니다. S2 오프라인에서 대기 p90은 **88.70–98.66% 감소**했고 완료시간은 **5.19–10.57% 증가**해 허용치 `+0.5%`를 넘겼습니다. [한도 판정](/C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_supervisor_helper.py:625) · [기본값](/C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_supervisor_helper.py:1057) · [벤치마크](/C:/AbandonWare/demo-1/demo-1/src/var/agy5-parallel-poc/v2/abc_benchmark_results.json:49)

| 검증 항목 | 판정 | 7차 독립 결과 |
|---|---|---|
| **R3-1 · 외부 점유** | **PASS** | 외부 실행 15, 자기 미시작 5, `own_running=None`에서 `PENDING`·`DISPATCHING` 각각 **신규 등록 0건**. [점유 계산](/C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_supervisor_helper.py:1541) |
| **R3-2 · 유령 점유** | **PASS** | 사망 PID는 10초 후, 사라진 피어는 예약 만료 뒤 50초에 각각 **16석 반환**. [원장 정리](/C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_supervisor_helper.py:1560) |
| **R3-3 · 등록 상한** | **PASS** | 실제 `submit()`에 메모리 I/O를 연결해 재현했습니다. A를 15석으로 본 오래된 스냅샷을 넘겨도 **45.001초와 60초**에 락 안에서 16석을 읽어 B 등록을 **0건**으로 제한했습니다. 파일이 없는 모의 경로도 B **0건**이었고, A가 실제로 한 건을 끝내면 B가 즉시 **1건**을 등록했습니다. 기존 TTL 시나리오는 **8+8=16**이었습니다. [락과 재조회](/C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_supervisor_helper.py:1538) · [만료 경계 테스트](/C:/AbandonWare/demo-1/demo-1/src/scripts/test_v2_trace_and_synergy.py:763) |
| **R3-4 · 라이브 카나리** | **NOT_RUN** | 공급자 정상 상태에서 3·4·5세션의 실제 시작, 완료, 독립 수락 PASS/h는 미측정입니다. [운영 카나리 조건](/C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy5-parallel-20261206/REPORT.md:193) |
| **V2-Trace · 직접 재사용** | **PASS** | 정규 결과 JSON 해시는 `DIRECT_REUSE`였습니다. 무관한 64자리 해시, `output.md` 해시, 원본 JSON 바이트 해시, 결과 JSON 누락·파손은 모두 `REVERIFY_REQUIRED`였습니다. 대소문자·리터럴 내부 공백 변경과 필수 필드가 빠진 구형 행은 `CONDITIONAL_REUSE`였고 가드 **8/8**의 테스트 참조가 해석됐습니다. [정규 해시 비교](/C:/AbandonWare/demo-1/demo-1/src/scripts/orch/trace_reuse_index.py:168) · [구형 행 분류](/C:/AbandonWare/demo-1/demo-1/src/scripts/orch/trace_reuse_index.py:381) |
| **V2-Orphan / Hook / Coord** | **RESIDUAL** | d01 원래 ID 회수, 등록 **19**, 등록 보류 **0**을 재확인했습니다. 원본 영수증은 `DELIVERY_UNKNOWN`, `tries=0`입니다. Hook·Coord 해시는 영수증과 일치했고, coordinator의 조회 오류 시 잠금 폴백은 남아 있습니다. [d01 회수](/C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/devin-fleet/agy-ff4a9d80307275ef760a2380.fleet-progress.json:51) · [원본 영수증](/C:/Users/nninn/grokbot-tools/devin-sub/runs/20261206-073706-analyze-how-antigravity-desktop-14b183/sub-run.json:18) · [조회 폴백](/C:/AbandonWare/demo-1/demo-1/src/scripts/central_exec_coordinator.py:1088) |

**무결성.** 저장된 `228 passed / exit 0` 영수증의 SHA-256 **16/16**이 인덱스를 포함한 현재 파일과 일치했습니다. 영수증보다 먼저 갱신된 인덱스의 고유 행 **32/32**에 문맥·결과 파일 해시가 있었고, 확인한 모의 행 표식은 **0개**였습니다. 읽기 전용 테스트 **36개**를 독립 재실행해 통과했습니다. 전체 pytest 재실행은 `NOT_RUN`입니다. 기존 fair-share 테스트 30개 본문과 외부 편집 `refresh_strategy=bool(ok)`를 포함한 10줄은 preimage와 일치했습니다. 파일 수정, 공급자 호출, 비밀값 출력은 없었습니다. [테스트 영수증](/C:/AbandonWare/demo-1/demo-1/src/var/agy5-parallel-poc/v2/pytest_v2.json:15) · [외부 편집](/C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_supervisor_helper.py:769)

LOOP_CHECKS: 4/6
