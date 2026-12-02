---
title: DOT 테스트 루프 시간 계량 (scripts/dotperf/test_loop_timing.py)
verified_at: 2026-11-04
review_by: 2027-02-02
triggers: dotperf, test loop, gradlew, pytest, node --test, wall time, focused test, no-daemon, cold start, 계량화
---

# DOT 테스트 루프 시간 계량 (2026-11-04)

DOT(Codex)가 실제로 실행한 gradle/pytest/node 테스트 명령의 소요·실패율을
`~/.codex/sessions/**/rollout-*.jsonl`의 exec 호출에서 집계했다. 스캐너는
읽기 전용 — `custom_tool_call{name=exec}` 입력의 `exec_command({cmd:...})`를
`;`/개행/` -- `(wrapper)로 분해해 동사가 gradlew/pytest/test_*.py/node --test인
세그먼트만 실행으로 인정한다(grep·ledger·apply_patch 언급은 제외).

## 도구·재현 명령

```
python -B scripts/dotperf/test_loop_timing.py --selftest          # PASS (8 calls -> 6 runs, 5 cmds)
python -B scripts/dotperf/test_loop_timing.py --report --json --out scan.json
python -B data/agent-handoff/devin-dotperf-testloop-622e0455/shape_stats.py   # shape 집계
```

원본 산출: `data/agent-handoff/devin-dotperf-testloop-622e0455/scan.json`,
`shape_stats.py` (init-script 경로·테스트 클래스명을 `<init>`/`<cls>`로 정규화한 shape 표).

## BEFORE 측정값 (rollout 전 기간, 2026-10-12 ~ 11-01)

- exec 호출 957개 중 테스트-루프 실행 **66 세그먼트(64 호출)**:
  gradle 56 / pytest 5 / node --test 5.
- wall 합계: **gradle 780.2s, pytest 37.9s, node-test 41.1s → 859.2s(≈14.3분)**.
- 실패: gradle 7/56 (12.5%), pytest 1/5, node 0/5 → **합계 8/66 (12.1%)**.
- gradle 실행은 **전부 `--no-daemon` 단발** — 단일 focused 실행 중앙 14.2s,
  최하위 ~11s가 JVM+configuration 콜드스타트 바닥.
- 전체 스위트(`gradlew test` 인자 없음) 실행 **0건 관측** — DOT는 이미
  focused만 돌린다. 비용의 주체는 "반복 횟수 × 콜드스타트".
- 동일 명령 재실행 예: `--tests PkiValidationHttpFileServingTest` 동일 4회 = 91.9s.

## 상위 5 단축 후보 (측정 shape, wall 합계 순)

| # | shape (정규화) | runs/fail | wall 합계/중앙 | 단축안 | 예상 단축 |
|---|---|---|---|---|---|
| 1 | `gradlew.bat --no-daemon --console=plain -I <init> ... -P<x>` | 14/2 | 183.2s / 14.2s | warm daemon or 단일 호출 배치 | ~150s |
| 2 | `gradlew.bat --no-daemon -I <init> ... '-P<x>'` (변형) | 7/2 | 92.0s / 11.9s | 同上 | ~75s |
| 3 | `./gradlew.bat test --tests <cls> --no-daemon ...` (PkiValidation) | 4/0 | 91.9s / 23.7s | 동일 재실행 dedup → 1회 | ~68s |
| 4 | `gradlew.bat -I <init> novaGuestTests` | 6/0 | 79.5s / 12.9s | 클래스 합쳐 1회 `--tests` 나열 | ~55s |
| 5 | `gradlew.bat -I <init> novaGuestStagedTests` | 4/0 | 51.9s / 12.6s | 同上 | ~38s |

## AFTER 예상치 (근거 = 측정 바닥값)

| 수단 | 근거 | 예상 |
|---|---|---|
| daemon 재사용(`--no-daemon` 제거·lane 당 데몬) | 콜드스타트 바닥 ~11s × 56회 = ~620s; warm 실행 ≈3-5s/회 추정 | **-400~-500s** |
| 클래스 배치(N회 연속 → 1회 `--tests` 나열) | per-run 고정비 ~11s × (n-1); 상위 3개 init-script family만 ~35회 | **-150~-250s** |
| 동일 명령 dedup | PkiValidation 4→1회 실측 | **-68s** |
| 합계 | 780.2s gradle wall 대비 | **-50%~-80%** (보수 390s~640s 절감) |

## 한계

- rollout jsonl은 2026-11-01 이후 0건 — 11-02 이후 턴은 `logs_2.sqlite`에만
  있고 exec wall time은 이 세분도로 기록되지 않아 미집계(후속 과제).
- multi-cmd exec 호출의 wall은 호출 단위 — 호출 내 여러 세그먼트에 동일 wall이
  귀속되어 약간 과대계수 가능(전체의 ~3% 이내로 추정).
- `apply_patch`·checkpoint·ledger·port-lease 호출의 gradle/test '언급'은
  동사 규칙으로 제외 — 실행 아닌 텍스트는 계측 대상이 아님.
