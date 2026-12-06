# B-1 등록 Antigravity 세션 집계 분석

실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0

## 결론

- 최근 7일 등록 73개·적격 65개 중 최신 24개 꼬리 표본에서 장기 세션 오염은 반복 `SYSTEM_SDK` 주입과 DONE 뒤 무변경 `read_file` 재호출로 확인된다.
- 재사용 후보는 edit/write→run verify, 독립 read/verify 2-8개 배치, 40-50분·약 74 planner turn wave 재고정이다. 9+ 배치와 주기 효과는 인과 미검증이다.
- analyzer의 `max_calls_in_turn=156`은 파일별 최대값 합산 버그(실제 최대 10)이고 `observedTurnsPerUserStep=263.2`는 tail-cut 편향으로 그대로 사용하면 안 된다.

## 수집 범위와 방법

- 실행: `python -B scripts\json_safe_run.py --json-out data\agent-handoff\devin-sub\20261206-200515-group-b-1-analyze-registered-ant-e662ac\agy-aggregate-7d.json --require-json -- python -B scripts\agy_desktop_session_patterns.py --days 7 --max-files 24 --max-bytes-per-file 1048576` → exit 0. 보조 단일 패스 스크립트 → exit 0. `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:11-14`
- 표본: 등록 73, 적격 65, 선택·읽기 24, 읽기 오류 0, 총 18,153,804바이트, 꼬리 절단 14개 파일. 미등록 최근 transcript 상한 53은 내용 미점검이다. `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:19-32`, `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:188-195`
- 원시 프롬프트·명령·경로·메시지는 출력하지 않고 세션은 해시 앞 10자만 사용했다. `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:3-9`

## 장기 세션 오염 모드

1. **반복 훅·배너 주입.** `SYSTEM_MESSAGE` 1,394건·1,732,332바이트는 읽은 바이트의 9.54%였다. 단일 패스의 source 분해에서는 `SYSTEM_SDK` 907건 중 814건이 같은 세션 꼬리 안 exact duplicate였고 duplicate bytes는 513,342였다. `yield/handoff` 패턴 365건 중 354건(226,973바이트), fleet banner 116건 중 90건(56,651바이트)이 duplicate였다. `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:31-34`, `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:196-205`, `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:419-450`
2. **무변경 재읽기.** early→late 동일 인수 반복률은 0.79%→3.89%(4.9241배), ERROR/turn은 1.23%→2.00%(1.626배)다. 이 비율은 후반 `seen` 누적 편향이 있어 단독 증거로 쓰지 않는다. 강한 보강 증거는 `read_file` 반복 43건 중 42건이 직전 DONE 뒤였고 그중 41건은 같은 경로의 intervening edit/write가 없었다는 점이다. 압축 경계를 넘은 read 반복은 10건이다. `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:196-211`, `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:380-410`, `scripts/agy_desktop_session_patterns.py:354-365`, `docs/ops/exp-absorb-uaw-20261206/sol/sol-02-report.md:32`
3. **압축 후 압력은 줄지만 품질 회복은 불확실.** cache share는 97.15%, cache/usage-row 중앙값은 비-post 블록 356,154에서 post-compaction 블록 171,244로 낮아졌다. 그러나 ERROR/turn 중앙값은 1.09%→1.41%, multi-tool share 중앙값은 55.41%→43.69%였다. post 블록이 더 길고 어려운 작업일 수 있어 인과 판정은 보류한다. `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:132-145`, `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:520-542`

## 효과적인 commander cycle 관측

- planner turn 2,632 중 multi-tool turn은 1,220(46.35%)다. 실제 batch 크기는 p50 2, p90 4, p99 7, 최대 10이다. 4-8개 배치는 matched 호출 기준 ERROR 1.05%, RUNNING 5.33%였고, 단일 호출은 ERROR 0.52%, RUNNING 9.39%였다. 9+는 3턴뿐이라 판단 보류다. `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:147-150`, `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:238-290`
- 다중 배치에서 `read_file+run_command` 600회, `edit_file+run_command` 174회가 나타났다. `run_command` 재실행 12건은 모두 intervening mutation이 있어 edit/write→verify 순환으로 분리한다. `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:295-316`, `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:399-417`
- 작업 블록 중앙값은 74 planner turns·46.9분, p90은 109 turns·77.15분이다. 기존 40분 drift milestone 및 ≤1.6KB wave card와 가까우므로, 40분/75 turns 중 먼저 도달하는 경계에서 목표·검증·격리를 재고정하는 설계가 표본과 맞다. `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:470-518`, `scripts/agy_continuous_engine.py:55-56`, `scripts/agy_continuous_engine.py:1683-1716`

## 패치·설계 findings

1. **analyzer max 병합 버그 수정.** primary `max_calls_in_turn=156`은 파일별 최대값 합 156과 같고 실제 단일 턴 최대는 10이다. `merge_counts`가 `max_calls_in_turn` 등 `max_` 계열을 합산하지 않게 하거나 aggregate에서 재계산하고, 파일별 최대 7·9 fixture에서 9를 기대하는 회귀 테스트를 추가한다. `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:147-150`, `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:238-247`, `scripts/agy_desktop_session_patterns.py:313-318`, `scripts/session_evidence_cache.py:61-69`
2. **tail 편향 필드 격리.** 절단 14개 파일 중 13개는 `user_steps=0`이고 planner turns 2,246/2,632가 절단 파일에 있다. `tailCutBiasPresent=true`이면 `observedTurnsPerUserStep`을 null/quality-gated로 출력한다. `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:588-595`, `scripts/agy_desktop_session_patterns.py:438-444`
3. **hook count 분리.** analyzer의 101건은 orchestrator 의도가 꼬리 안 USER_INPUT에서 보일 때만 세는 하한이다. `yieldPatternCount`와 semantic contradiction count를 분리하고, semantic 판정은 head의 첫 USER_INPUT 또는 sentinel instruction epoch로 보강한다. `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:34`, `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:440-445`, `scripts/agy_desktop_session_patterns.py:273-283`
4. **반복 지시 byte budget.** forced yield 분기는 invocation 상한만 있고 session once dedupe를 거치지 않는다. 프롬프트 해시+세션+instruction epoch 기준 지속 dedupe와 총 주입 바이트 예산을 두고, compaction 후에는 sentinel의 ≤899B re-anchor 한 번만 허용한다. `scripts/agy_fleet_hook.py:252-275`, `scripts/agy_fleet_hook.py:359-370`, `scripts/agy_context_sentinel.py:862-870`, `scripts/agy_context_sentinel.py:958-965`
5. **mutation-aware read receipt.** normalized path+line range+postimage/fstat digest로 read receipt를 memoize하고 edit/write로만 무효화한다. compaction card에는 내용이 아니라 digest와 검증 상태만 싣는다. `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:380-417`, `scripts/agy_continuous_engine.py:1677-1730`
6. **지휘 강도 게이트 유지.** narrow scope는 direct-local, 일반 다중 파일은 slim-wave, full 5 SOL+20 Devin은 multi-domain/high-parallelism 조건에서만 연다. 2-8 batching은 수락 비교 전까지 실험 가드와 함께 적용한다. `scripts/agy_context_sentinel.py:1180-1219`, `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:248-290`

## 재사용 경험 vs 격리

| 분류 | 패턴 | 이유 |
|---|---|---|
| 재사용 | edit/write 후 `run_command` verify | DONE 후 동일 명령 반복 12건은 모두 mutation이 있었다. `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:399-417` |
| 재사용 | 독립 read+verify 중심 2-8개 batch | 4-8개 배치 running 5.33%, error 1.05%. 인과 검증은 별도다. `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:248-290` |
| 재사용 | ≤1.6KB wave card와 ≤899B re-anchor | 관측 블록 중앙 46.9분이 기존 40분 경계와 가깝다. `scripts/agy_continuous_engine.py:1683-1716`, `scripts/agy_context_sentinel.py:862-870` |
| 격리 | yield/handoff·fleet banner exact duplicate | 365건 중 354건, 116건 중 90건이 duplicate다. `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:419-450` |
| 격리 | DONE 뒤 mutation 없는 identical read | 42건 중 41건. 영수증 소실/중복 읽기로 본다. `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:389-410` |
| 격리 | `max_calls_in_turn=156`, `observedTurnsPerUserStep=263.2`의 무검증 사용 | 전자는 합산 버그, 후자는 tail-cut 편향이다. `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:238-247`, `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:588-595` |
| 격리 | `RUNNING`을 최종 실패로 처리 | 스캔 시점 미완료 관측이다. `scripts/agy_desktop_session_patterns.py:240-244` |

## NOT_RUN

- **NOT_RUN** 제품 `/chat` 전이 효과, 브라우저 수락, Gradle, 서버 재시작, 유료/실제 provider 호출 — 읽기 전용 분석 범위다.
- **NOT_RUN** 배치 상한 8 또는 40-50분 주기의 인과 효과 A/B — 현재 수치는 관측 상관이다.
- **NOT_RUN** 미등록 최근 transcript 내용 점검 — 상한 53만 계산했고 `projectRelevantUnregistered`는 `unknown-not-inspected`다.
- **NOT_RUN** analyzer/hook 패치 구현과 회귀 테스트 — 허용 경로가 보고서와 `summary.json`으로 제한된다.

세부 수치·anchors·재사용/격리 목록은 `var/exp-absorb-uaw-20261206/workers/d05-agy-session-patterns/summary.json`에 있다.
