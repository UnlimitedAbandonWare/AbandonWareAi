실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0
# d20 — 7축 검증 프로토콜·메트릭 계산기

## 1. 결론 3줄
- 7개 사용자 평가축 전부에 대해 입력 계약, 산식, 차단 gate, 측정 tier, 재실행 체크리스트를 `summary.json`에 기계 판독 가능한 형태로 고정했다.
- 현재 값은 검증된 리플레이·하네스·라이브 스모크 스냅샷만 계산했다. 패치 후 3시간+ 인간 코호트, live byte share, 완전 handoff roundtrip, 시간/완료율 효과는 값이 없으므로 0이나 PASS가 아니라 `NOT_RUN`이다.
- 계산기 실행은 exit 0이었지만 축 상태는 7/7 `PARTIAL_MEASURED`, blocking `NOT_RUN` gate 14개다. 이는 프로토콜 미완성이 아니라 라이브 개선 효과를 아직 증명하지 않았다는 뜻이다.

## 2. 산출물과 실행 증거
| 산출물 | 역할 | 증거 |
|---|---|---|
| `var/agy-context-opt-20261206/d20-seven-metric-verification-protocol/summary.json` | 7축 정의, 산식, gate, tier, checklist, 현재 측정 스냅샷 | 축 정의 시작 `summary.json:86`; 7축 범위 `summary.json:88-722`; checklist `summary.json:723-772`; calculator `summary.json:773-788`; 현재 평가 `summary.json:789-946` |
| `metric_calculator.py` | 결측/비수치/0분모를 0으로 바꾸지 않는 계산기 | 공통 결측 처리 `metric_calculator.py:19-134`; 7축 함수 `metric_calculator.py:138-423`; 평가 조립 `metric_calculator.py:437-470` |
| `measurements.current.json` | 이미 검증된 캠페인 값만 담은 현재 입력 | 입력 스키마·axis별 evidence/inputs/declaredNotRun `measurements.current.json:1-211` |
| `evaluation.current.json` | 현재 입력에 대한 계산 결과 | overall/axis gate 상태 `evaluation.current.json:679-760`; strict separation `evaluation.current.json:761-768` |

실행 명령: `python -B var/agy-context-opt-20261206/d20-seven-metric-verification-protocol/metric_calculator.py --input var/agy-context-opt-20261206/d20-seven-metric-verification-protocol/measurements.current.json --output var/agy-context-opt-20261206/d20-seven-metric-verification-protocol/evaluation.current.json` -> exit 0, 출력 `PASS_MEASURED=0 PARTIAL_MEASURED=7 FAIL_MEASURED=0 NOT_RUN=0 blockingNotRunGates=14`.
구조 검증 명령 -> exit 0: `summary_axes=7`, `axisStatusCounts={"FAIL_MEASURED":0,"NOT_RUN":0,"PARTIAL_MEASURED":7,"PASS_MEASURED":0}`.
음성 fixture 검증 -> exit 0: 측정 입력이 없는 빈 axis 집합에서 measured 0개, NOT_RUN 77개, `negative_fixture_zero_invention=True`.

## 3. 측정값과 NOT_RUN을 분리하는 강제 규칙
1. 입력이 없거나 비수치거나 분모가 0이면 measured value를 만들지 않고 해당 metric/gate를 `NOT_RUN`으로 둔다(`metric_calculator.py:19-54`, `metric_calculator.py:80-112`).
2. `NOT_RUN`은 실패가 아니지만 blocking gate에 있으면 청정/개선 주장을 막는다. 리플레이·하네스 성공을 live 코호트 효과로 재표시하지 않는다(`summary.json:739-745`).
3. 모집단 일반화 전에 등록률 95%·끝구간 완전율 90%를 확인하고, full transcript 또는 complete cursor만 Early/Late로 부른다(`sol/sol-02-empirical-forensics.md:24`, `workers/d13-session-endurance-kpi-blindspots.md:85-88`).
4. 시스템 메시지 비중은 JSONL raw line이 아니라 UTF-8 content bytes를 분모로 하고, 오류율은 `ERROR/(DONE+ERROR)`와 귀속률을 함께 본다(`workers/d13-session-endurance-kpi-blindspots.md:88-89`).
5. 세션 pooled aggregate 전에 per-session row를 보존하고, live 효과는 플랫폼·역할·작업·도구 버전·공급자 상태를 맞춘 paired bootstrap으로 판정한다(`sol/sol-02-empirical-forensics.md:32`).
6. 프롬프트·명령 인자·토큰·비밀값은 저장하지 않고 집계 수/바이트/고정 사유 코드만 남긴다(`sol/sol-02-empirical-forensics.md:32`).

## 4. 7축 체크리스트와 현재 측정 스냅샷
### 4.1 컨텍스트 오염 발생 여부 — canonical `summary.json:88-167`
- 필수 입력: 세션/체크포인트 수, before/after hook bytes, 확인된 모순 수, 웹 리마인더 수, before/after content-byte denominator.
- 차단 gate: 확인된 모순 0, 리플레이 hook byte 감소 95% 이상, live system-message byte share 10% 이하·후반 증가 +3%p 이하.
- 현재 측정: 12세션 before `7,726,353B` -> after `55,304B` (`-99.28%`), 모순 `4,668 -> 0`, 웹 리마인더 `721 -> 26` (`benchmark_results.json:5-18`; 해석 표 `REPORT.md:83-91`).
- 현재 판정: `A1-G1 PASS`, `A1-G2 PASS`, `A1-G3 NOT_RUN`. 라이브 content-byte share는 전수 분모가 없으므로 리플레이 값으로 대체하지 않는다.
- 재실행: 패치 후 세션에서 raw JSONL line이 아니라 content bytes로 Early/Late share와 confirmed/unresolved 충돌을 분리해 입력한다.

### 4.2 중요 정보 보존 수준 — canonical `summary.json:168-245`
- 필수 입력: `sha256`, `instructionEpoch`, `runId`, goal, non-goal, acceptance의 exact retention 분자/분모, compact 핵심 섹션 visibility, 카드 최대 바이트/예산.
- 차단 gate: 여섯 critical field retention이 모두 1.0, 카드 실측 최대 바이트가 예산 이하.
- 현재 측정: 네이티브 64-hex SHA-256 보존 `25/49=51.02%`, sentinel 카드 SHA-256 `49/49=100%`, compact 핵심 섹션 가시성 `0/38=0%` (`REPORT.md:85-86`, `benchmark_results.json:15-17`).
- 현재 판정: `A2-G1 NOT_RUN`, `A2-G2 NOT_RUN`. SHA-256·epoch·runId 100% 주장은 있지만 goal/non-goal/acceptance의 49체크포인트 exact census와 카드 최대 바이트 실측은 아직 입력되지 않았다.
- 재실행: 체크포인트별 critical-field exact-match row를 만들고 부분 일치·prefix만 생존·재서술을 전부 불일치로 분류한다.

### 4.3 사용자 지시사항 준수 정확도 — canonical `summary.json:246-340`
- 필수 입력: 독립 검사 수/통과 수, epoch bypass 시도/실패, superseded reinstatement, non-goal violation, scope violation.
- 차단 gate: 독립 검사 100%, epoch bypass 0, tombstone 부활 0, non-goal 위반 0, scope 위반 0.
- 현재 측정: SOL-05 독립 수락 `63/63 PASS`, 잔여 결함 0 (`sol/sol-05-independent-verifier.md:6-16`); epoch 문자열/실수/불리언/동일 ID 우회 0은 캠페인 표에 검증됨(`REPORT.md:87`).
- 현재 판정: `A3-G1 PASS`, `A3-G2 PASS`; `A3-G3/G4/G5 NOT_RUN`. 하네스 우회 0이 live 세션의 tombstone/범위 준수까지 증명하지는 않는다.
- 재실행: 최신 instructionEpoch, supersededTombstones, non-goals, allowed write boundary를 세션 row에 귀속시켜 confirmed 위반만 0/1로 센다.

### 4.4 잘못된 판단·불필요한 재작업 변화 — canonical `summary.json:341-466`
- 필수 입력: baseline/candidate의 Early/Late 반복 호출률과 오류율, invalid verified promotions, rework/hour, paired per-session improvement samples.
- 차단 gate: candidate 반복 드리프트 ratio≤1.25·delta≤2%p, 오류 드리프트 ratio≤1.25·delta≤0.5%p, invalid verified promotion 0, rework 증가 없음(`sol/sol-02-empirical-forensics.md:25-26`).
- 현재 측정: baseline 반복 드리프트 `1.01% -> 3.07%`, ratio 약 `3.04`, delta `+2.06%p` (`REPORT.md:88`); baseline 오류율 입력 `3.38% -> 1.28%`는 ratio 약 `0.379`, delta `-2.10%p`다.
- 현재 판정: invalid verified promotion `0`은 `A4-G3 PASS`지만 post-patch live repeat/error/rework는 `A4-G1/G2/G4 NOT_RUN`. 캠페인도 신규 3시간 코호트 추세를 관측 대기로 명시한다(`REPORT.md:93-94`, `benchmark_results.json:184-188`).
- 재실행: 같은 작업 상태에서의 반복만 numerator로 쓰고, 파일 mutation causal chain이 없는 exact/path repeat는 upper-bound proxy로 라벨한다(`workers/d13-session-endurance-kpi-blindspots.md:93-99`).

### 4.5 에이전트 지휘·작업 인계 정확도 — canonical `summary.json:467-541`
- 필수 입력: acceptance/remaining/hash exact retention 분자·분모, handoff 전체 exact 비율, candidate critical-field census, roundtrip zero-diff 수.
- 차단 gate: candidate critical-field exact rate 1.0, roundtrip zero-diff rate 1.0.
- 현재 측정(기존 병목 진단): acceptance exact `237/339=69.9%`, remaining exact `265/339=78.2%`, valid hash exact `78/94=83.0%`, 모든 acceptance 정확 handoff `118/203=58.1%` (`workers/d11-devin-rebalancer-compaction-fidelity.md:29-35`).
- 현재 판정: `A5-G1/G2 NOT_RUN`. 위 수치는 candidate PASS가 아니라 기존 handoff 손실 baseline이다. `[truncated]`가 있는 handoff에서는 acceptance exact가 24.2%까지 떨어졌다(`workers/d11-devin-rebalancer-compaction-fidelity.md:37`).
- 재실행: run/task identity, goal, 최신 epoch, non-goals, leases, acceptance, postimage SHA-256이 포함된 3-hop roundtrip에서 byte/semantic diff=0을 증명한다.

### 4.6 컨텍스트 사용량·작업 소요시간 — canonical `summary.json:542-659`
- 필수 입력: 폴링 horizon/에이전트 수/bytes, delivered/suppressed pulse, baseline/candidate active seconds·queue wait, cache share·cliff·non-checkpoint uncached input.
- 차단 gate: 15초 전수 폴링 대비 byte 감소 95% 이상, accepted task당 active time 감소, candidate cache cliff 빈도·비용이 baseline 이하.
- 현재 측정: 25 agents/3h full poll `1,388,220B`(15s)·`346,970B`(60s) 대비 sentinel `7,938B`, 감소 `99.43%/97.71%`, 전달 21·억제 699 (`benchmark_results.json:166-175`, `REPORT.md:90`).
- cache baseline: mean share `0.9468`, cliff `206/9,356 turns=2.2018/100 turns`, non-checkpoint cliff uncached input `45,221,603/99,237,884=45.57%` (`workers/d12-prompt-cache-trajectory-analysis.md:5-7`, `workers/d12-prompt-cache-trajectory-analysis.md:29-47`).
- 현재 판정: `A6-G1 PASS`; `A6-G2/G3 NOT_RUN`. byte 절감은 작업 시간 단축이나 provider 비용 절감으로 재표시하지 않는다.
- 재실행: paired cohort에서 accepted task당 active seconds, queue wait p50, cache cliff/100 turns, non-checkpoint uncached input share를 함께 입력한다.

### 4.7 실제 작업 완료율·결과물 품질 — canonical `summary.json:660-722`
- 필수 입력: verifier total/passed/failures/digestMatches, independent checks/pass/residual defects, live terminal tasks total/independently accepted.
- 차단 gate: verifier 100%·0 failed·digestMatches=true, independent acceptance 100%·residual defects 0, live independent acceptance 95% 이상.
- 현재 측정: common verifier `210 passed, 0 failed, digestMatches=true`는 캠페인 표와 SOL-05가 확인한다(`REPORT.md:91`, `sol/sol-05-independent-verifier.md:10-11`); 독립 검증 `63/63 PASS`, 잔여 결함 0 (`sol/sol-05-independent-verifier.md:6-8`).
- 현재 판정: `A7-G1/G2 PASS`, `A7-G3 NOT_RUN`. queued/running/nonterminal Devin worker는 완료로 집계하지 않는다(`REPORT.md:97`, `benchmark_results.json:184-188`).
- 재실행: terminal 상태만 분모에 넣고, self-declared DONE이 아니라 digest와 acceptance evidence가 일치하는 independent acceptance만 numerator로 둔다.

## 5. 공통 재검증 절차
1. base commit, cohort id, 시간창, artifact preimage/postimage hash, evidence tier를 먼저 고정한다.
2. 측정 입력 파일의 모든 denominator와 evidence file:line을 검토한 뒤 계산기를 실행한다.
3. 계산기 exit 0만으로 PASS를 주장하지 않고 overall axis status와 blocking NOT_RUN gate를 읽는다.
4. blocking NOT_RUN이 하나라도 있으면 “프로토콜상 live 효과 미입증”으로 보고한다. FAIL은 실제 측정값이 임계값을 위반했을 때만 사용한다.
5. 신규 live cohort가 생기면 measurements 파일을 새 스냅샷으로 복제하고 baseline 값을 덮어쓰지 않는다.

## 6. 명시적 NOT_RUN(현재 blocking gate 14개)
- `A1-G3`: post-patch live content-byte share/late drift.
- `A2-G1/G2`: goal·non-goal·acceptance 포함 critical-field exact census와 카드 byte budget.
- `A3-G3/G4/G5`: live superseded reinstatement, non-goal violation, scope violation.
- `A4-G1/G2/G4`: post-patch repeat drift, error drift, rework/hour.
- `A5-G1/G2`: candidate critical-field exact census와 roundtrip diff=0.
- `A6-G2/G3`: active-time improvement, candidate cache-cliff 비용.
- `A7-G3`: live terminal-task independent acceptance rate.

## 7. Acceptance mapping
1. `var/agy-context-opt-20261206/d20-seven-metric-verification-protocol/summary.json with 7-axis metric definitions` — PASS. 7축 정의가 정확히 7개이고 순서는 `summary.json:86`부터 `summary.json:88-722`에 있다. JSON parse·axis count·strict separation 검증 exit 0.
2. `docs/ops/agy-context-opt-20261206/workers/d20-seven-metric-verification-protocol.md Korean report` — PASS. 본 문서 `d20-seven-metric-verification-protocol.md:1`부터 한국어 보고서이며 필수 헤더·결론·축별 checklist·NOT_RUN·Acceptance mapping을 포함한다.

## 8. 한계
- 본 작업은 분석/합성 전용이다. `main/java`, `scripts/*.py`, config, `~/.gemini`를 변경하지 않았고 Gradle/서버/유료 live API를 실행하지 않았다.
- `benchmark_results.json`의 honest boundary가 말하는 live 3시간 코호트·Devin worker throughput·전역 훅 적용은 이번 입력에서도 그대로 `NOT_RUN`이다(`benchmark_results.json:177-188`).
- d12 cache 통계는 historical baseline이다. candidate cache 안전성은 post-patch matched cohort가 없으므로 아직 판정하지 않는다.
