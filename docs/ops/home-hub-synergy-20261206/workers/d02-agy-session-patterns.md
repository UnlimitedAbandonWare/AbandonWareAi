# d02 — Antigravity Desktop 세션 패턴 감사

- **감사 시각**: 2026-12-06 20:19 KST
- **범위**: 최근 7일, 등록된 Antigravity 트랜스크립트 중 최신 24개, 파일당 tail 1 MiB. 원시 프롬프트/출력·네이티브 세션 ID·개인 경로는 복사하지 않았다.
- **실행 근거**: `python -B scripts/agy_desktop_session_patterns.py --days 7 --max-files 24 --max-bytes-per-file 1048576` → exit 0; 보조 집계 `analyze_patterns.py`, `audit_coverage.py` → exit 0.

## 결론 (3줄)

1. 최근 7일 트랜스크립트 118개 중 등록·대상 65개(55.08%)였고, 미등록 53개는 첫 64 KiB 기준 demo-1 루트 앵커가 0개라 관측된 demo-1 커버리지 공백은 낮다.
2. 반복 패턴의 주축은 line-window `read_file` 1,742/1,880(92.66%)과 `python`/`gradlew` 중심 `run_command`이며, 동일 인자 반복은 `read_file` 39회(2.07%)·`run_command` 13회(1.06%)로 제한적이다.
3. `RUNNING`은 실패가 아니라 비동기 장기작업과 tail-cut 관측 경계의 결과로 분류됐다: 미해결 402 = `run_command RUNNING` 374 + `schedule RUNNING` 24 + step 미매칭 4.

## 1. 등록 vs 미등록 트랜스크립트 커버리지

| 구분 | baseline | 현재 재집계 | 판정 |
|---|---:|---:|---|
| 등록 conversation | 57 | 73 | 증가 관측 |
| 최근 7일 eligible | 51 | 65 | 증가 관측 |
| 최근 7일 brain transcript | 109 | 118 | 모집단 증가 |
| 미등록 recent upper bound | 58 | 53 | 감소 관측 |
| registeredRecentShare | 0.4679 | 0.5508 | 46.79% → 55.08% |

- baseline 값은 캠페인 고정 근거(`docs/ops/home-hub-synergy-20261206/CAMPAIGN.md:11`, `var/home-hub-synergy-20261206/baseline/agy_patterns.json:1`)와 현재값(`var/home-hub-synergy-20261206/workers/d02-agy-session-patterns/agy_patterns_current.pretty.json:4-7`, `:173-180`, `:187`)을 분리했다.
- 보조 스캔은 brain UUID dir 650개 중 transcript 보유 646개, 최근 7일 118개, 등록 최근 65개, 미등록 최근 53개, 읽기 실패 0개를 확인했다(`var/home-hub-synergy-20261206/workers/d02-agy-session-patterns/coverage_scan.json:3-14`).
- 미등록 53개에 대해 첫 64 KiB만 읽는 read-only 루트 앵커 스캔에서 demo-1 앵커는 0개였다(`coverage_scan.json:8-14`, `var/home-hub-synergy-20261206/workers/d02-agy-session-patterns/audit_coverage.py:61-71`). 이것은 하한선이며 전체 본문 검사는 NOT_RUN이다.
- 수집기는 등록 marker가 있고 transcript가 cutoff 이후에 수정된 conversation만 eligible로 고른다(`scripts/agy_desktop_session_patterns.py:160-173`). 기본 집계의 `projectRelevantUnregistered`는 여전히 `unknown-not-inspected`이지만(`scripts/agy_desktop_session_patterns.py:423-427`), 이번 보조 스캔이 그 공백을 제한적으로 보완했다.

## 2. 반복되는 read/command 패턴

### `read_file`

- 현재 집계 선언 1,880회, positional status는 done 1,856/error 21이다(`agy_patterns_current.pretty.json:32`, `:58-60`).
- shape scan에서 `StartLine+EndLine+Path` 형태가 1,742회, path-only가 112회였다(`pattern_details.json:4-18`). 즉 대부분은 전체 파일이 아니라 명시적 line-window 읽기다.
- 동일 인자 반복은 현재 집계 기준 39회로 `read_file`의 2.07%다(`agy_patterns_current.pretty.json:97-100`). shape scan의 같은 파일 내 반복 그룹은 25개였다(`pattern_details.json:105-182`).
- 많이 읽힌 repo 대상은 `scripts/devin_fleet_progress.py` 58회, `main/java/com/example/lms/service/ChatWorkflow.java` 41회, `scripts/agent_port_lease.py` 37회, `main/java/com/example/lms/api/ChatApiController.java` 33회다(`pattern_details.json:43-103`).
- 최대 반복 예시는 SOL 검증 문서/산출물 계열이다: `sol-05-counterexample-verifier.md` 6회, `sol-05-report.md` 4회, `sol-5-verdict.json` 4회(`pattern_details.json:105-150`).

### `run_command`

- 현재 집계 선언 1,223회, positional status는 done 848/RUNNING 374/error 0이다(`agy_patterns_current.pretty.json:35`, `:62-65`).
- 동일 인자 반복은 13회(1.06%)로 낮다(`agy_patterns_current.pretty.json:97-100`). command mention은 `python` 963, `Get-ChildItem` 124, `pytest` 61, `gradlew` 54순이다(`agy_patterns_current.pretty.json:101-115`).
- shape scan의 비동기 대기 인자는 10초 673회, 5초 316회, 8초 173회가 주류였다(`pattern_details.json:217-226`).
- 상위 shape는 `python` 204회(done 158/RUNNING 46), `Get-ChildItem` 78회(done 76/RUNNING 2), `agent_scope_lease.py` 60회(done 59/RUNNING 1), `gradlew` 47회(RUNNING 47), `agy_codex_sol.py` 41회(done 11/RUNNING 30)다(`pattern_details.json:227-342`).
- 정확히 같은 command 반복은 8개 그룹뿐이며 최대 5회다(`pattern_details.json:343-385`). 따라서 문제는 “같은 명령의 무한 재실행”보다 장기 비동기 명령의 관측 상태가 더 크다.

### 세션 후반 반복 drift

- early repeat rate 0.0082, late repeat rate 0.0296, ratio 3.6098이다(`agy_patterns_current.pretty.json:191-196`). 전체 반복률은 낮지만 tail 후반에서 반복이 더 잘 관측되므로 캐시/요약 재사용 개선 후보로는 유효하다.

## 3. background task tail-cut 원인 분류

1. **관측 경계(검증됨)**: 수집기는 파일당 마지막 1 MiB만 읽고, 잘린 첫 JSONL 레코드를 버린다(`scripts/agy_desktop_session_patterns.py:324-353`). 현재 24개 중 12개 파일이 cut됐고 12개 boundary record가 버려졌다(`agy_patterns_current.pretty.json:10-12`, `:198-202`).
2. **RUNNING은 실패가 아님(검증됨)**: positional binder는 DONE/ERROR/RUNNING을 별도 outcome으로 기록한다(`scripts/agy_desktop_session_patterns.py:230-245`). 현재 unresolved 402는 `run_command RUNNING` 374 + `schedule RUNNING` 24 + declarations without step 4로 정확히 분해된다(`agy_patterns_current.pretty.json:62-65`, `:83-86`, `:162-171`).
3. **장기 비동기 명령(검증된 shape)**: RUNNING인 `run_command` 374개 중 279개(74.6%)가 `NotificationTimeoutSeconds` 인자를 가진다(`pattern_details.json:390-417`). 특히 `gradlew` 47/47, `run_sol_session.py` 12/12, fleet hook/rebalancer 계열 10/10이 RUNNING이다(`pattern_details.json:260-273`, `:307-312`, `:328-332`).
4. **오류 징후 아님**: `run_command` positional error는 0이다(`agy_patterns_current.pretty.json:62-65`). 따라서 background tail-cut은 명령 실패율이 아니라 장기 실행/알림 대기/관측 tail의 결합으로 분류한다.

## 4. NOT_RUN / 한계

- 미등록 53개 transcript의 전체 본문 검사: **NOT_RUN** — 프라이버시·범위상 첫 64 KiB 루트 앵커 스캔만 수행했다. 따라서 “프로젝트 무관”이 아니라 “head 앵커 미관측”이다.
- Antigravity client 내부 스케줄러 계측/수정: **NOT_RUN** — 본 brief는 읽기 감사다.
- Gradle 빌드, port restart, live 18180 검증: **NOT_RUN** — brief가 명시적으로 금지했다.

## 5. 산출물

- machine summary: `var/home-hub-synergy-20261206/workers/d02-agy-session-patterns/summary.json`
- current aggregate: `var/home-hub-synergy-20261206/workers/d02-agy-session-patterns/agy_patterns_current.pretty.json`
- sanitized pattern detail: `var/home-hub-synergy-20261206/workers/d02-agy-session-patterns/pattern_details.json`
- coverage scan: `var/home-hub-synergy-20261206/workers/d02-agy-session-patterns/coverage_scan.json`
