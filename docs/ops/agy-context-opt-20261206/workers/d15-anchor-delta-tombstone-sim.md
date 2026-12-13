# d15 — raw/prose/pointer/Anchor-Delta-Tombstone 3시간 시뮬레이션

## 결론 (3줄 이내)

1. 40개 시드 기준 **Anchor-Delta-Tombstone(D)**은 raw transcript 누적(A)보다 평균 누적 prompt를 **60.18%** 줄이면서도 최종 weighted fidelity **0.9951**, directive-chain 보존 **1.0**, 첫 중간 override 보존 **100%**, verified receipt 보존 **98.83%**, stale override 노출 **0턴**을 유지했다.
2. lossy prose(B)와 pointer-only RESUME.md(C)도 prompt를 각각 **58.63%/58.75%** 줄였지만 최종 fidelity는 **0.7611/0.8604**, 첫 override 보존률은 **72.5%/85%**에 그쳤다. 특히 B는 stale override 노출이 평균 **26.1턴**이었다.
3. raw transcript(A)는 모델상 byte 가용성은 완전하지만 평균 누적 prompt **99.50M tokens**, 최종 context **624K tokens**, 500K 초과 **64.2턴**, machine tombstone 부재로 superseded directive 무격리 **205턴**이었다. 즉 이 비교에서 D의 핵심 이득은 추가 byte 절감보다 **상태 무결성·override epoch·증거 격리**다.

## 범위·방법

- 캠페인 고정 사실만 재사용했다. 431개 장기 세션, 35개 180분+ 세션, late-session 반복 호출 증가와 RC-5/RC-6은 `docs/ops/agy-context-opt-20261206/CAMPAIGN.md:12-25`다. 전체 640 brain 재스캔은 하지 않았다.
- 본 작업은 synthetic decision simulation이다. live provider 측정, Gradle, 서버 재시작, 외부 API, secret read는 없다. 경계는 `var/agy-context-opt-20261206/d15-anchor-delta-tombstone-sim/summary.json:722-727`에 명시했다.
- 시나리오는 **180분/300 planner turns/3 wave/wave당 Devin worker 20 slots**다. wave 시작은 turn `0,100,200`, 중간 사용자 override는 turn `95,205`, 압축은 B/C/D 모두 turn `100,200`에서 발생한다: `var/agy-context-opt-20261206/d15-anchor-delta-tombstone-sim/summary.json:1032-1058`, 스크립트 상수는 `var/agy-context-opt-20261206/d15-anchor-delta-tombstone-sim/simulate_anchor_delta_tombstone.py:25-32`.
- worker telemetry는 기존 25-agent 3시간 benchmark의 raw 60초 polling을 20 worker로 선형 환산하고 bytes/4 상한 토큰 proxy를 사용했다. benchmark 원본은 `var/agy-context-opt-20261206/benchmark_results.json:166-175`, 변환 한계는 `summary.json:1049`다.
- 생성된 평균 시나리오는 turn당 **1,980.34 tokens**, 총 **594,102 tokens** 누적, 그중 worker telemetry **204,235 tokens**, worker completion **60건/실행**이다: `summary.json:734-748`.

## 모델화한 네 전략

| 전략 | compaction projection | canonical state/복구 가정 | 핵심 위험 |
|---|---:|---|---|
| A raw transcript | 없음 | compaction 없이 모든 byte가 남는다고 가정 | prompt/cache 압력, machine tombstone/quarantine 부재 |
| B lossy prose | 10,000 tokens | acceptance/receipt/tombstone 일부만 남고 pointerless recovery가 낮음 | 핵심 필드 손실, stale override |
| C pointer-only RESUME.md | 750 tokens + 2회 compaction hydration 합계 평균 17.3K tokens | raw transcript pointer로 복구하지만 unstructured search 비용·실패가 있음 | hydration 비용, exact evidence/lease/tombstone 누락 |
| D Anchor-Delta-Tombstone | 600 tokens + 2회 compaction hydration 합계 평균 3.34K tokens | `<=2,400B` wire card + hash-bound immutable snapshot/ledger | snapshot/CAS 구현 오류만 남음 |

전략별 확률 가정은 `summary.json:1059-1188`에 전수 기록했다. 이 값은 새 실측이 아니라 다음 검증 사실을 보수적으로 결합한 synthetic prior다: compact transcript의 핵심 섹션 0% 가시성 `docs/ops/agy-context-opt-20261206/workers/d01-agy-checkpoint-mechanics.md:55-67`, compressed handoff acceptance 정확 생존 69.9%와 full SHA-256 생존 83.0% `docs/ops/agy-context-opt-20261206/workers/d11-devin-rebalancer-compaction-fidelity.md:27-37`, wire+snapshot 권고 `docs/ops/agy-context-opt-20261206/workers/d05-codex-agy-continuity-bridge.md:57-73`.

캐시 모델은 평소 prior context의 95%를 cache-read, 5%+신규 토큰을 uncached로 보고, override/표본 cache cliff와 압축 직후 첫 turn은 full uncached miss로 처리했다: `summary.json:1035`. 이 단순화는 non-checkpoint cliff가 uncached input을 집중시킨다는 실측(`docs/ops/agy-context-opt-20261206/workers/d12-prompt-cache-trajectory-analysis.md:35-47`)과 compaction reset 비용 실측(`같은 파일:78-94`)을 반영하기 위한 것이다.

## 정량 결과 (40 seeds 평균)

| 전략 | 누적 prompt tokens | uncached input tokens | 최종 context | 500K+ turns | 최종 weighted fidelity | directive chain | 첫 override 보존 | receipt 보존 | stale override 노출 | superseded 무격리 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A raw | **99,499,974** | **7,363,787** | **624,102** | **64.2** | **1.0000** | 1.000 | 100% | 100% | 0.0 | **205** |
| B prose | 41,163,333 | 3,453,403 | 231,686 | 0 | **0.7611** | 0.825 | **72.5%** | 73.71% | **26.1** | **205** |
| C pointer | 41,039,333 | 3,444,054 | 231,436 | 0 | **0.8604** | 0.950 | **85.0%** | 77.71% | 0.6 | **205** |
| D ADT | **39,625,212** | **3,334,904** | **224,119** | 0 | **0.9951** | **1.000** | **100%** | **98.83%** | **0.0** | **0** |

근거 라인: A `summary.json:25-38`, `:53-72`, `:141-160`; B `summary.json:185-198`, `:227-234`, `:287-320`; C `summary.json:345-358`, `:387-400`, `:447-480`; D `summary.json:505-518`, `:547-560`, `:607-640`.

A 대비 비교는 다음과 같다.

| 비교 | prompt 절감 | uncached 절감 | fidelity 차이 | stale override Δ | superseded 무격리 Δ |
|---|---:|---:|---:|---:|---:|
| B vs A | 58.63% | 53.10% | -23.89pp | +26.1턴 | 0 |
| C vs A | 58.75% | 53.23% | -13.96pp | +0.6턴 | 0 |
| D vs A | **60.18%** | **54.71%** | **-0.49pp** | **0** | **-205턴** |

근거: `summary.json:644-665`.

## 해석

### 1. raw transcript는 “정보 보존”이 아니라 “비용과 무격리의 최대치”다

이 모델에서 A는 byte를 잃지 않으므로 fidelity가 1.0이다. 그럼에도 운영상 채택 근거가 되지 못한다. 평균 context가 331.7K tokens까지 커지고 최종 624.1K tokens이며, 500K 이상 구간이 평균 64.2턴이다: `summary.json:53-58`, `:83-95`, `:141-146`. 더 중요한 것은 사용자 override 이후에도 superseded directive를 machine-readable tombstone으로 격리하지 못해 205턴 전부 무격리로 남는다는 점이다: `summary.json:148-154`. 이는 RC-6의 instructionEpoch/stale-fact quarantine 공백과 같은 문제다: `docs/ops/agy-context-opt-20261206/CAMPAIGN.md:25`.

### 2. lossy prose는 byte 절감과 상태 손실을 맞바꾼다

B는 prompt를 58.63% 줄이지만 fidelity가 0.7611로 떨어지고 tombstone 보존은 63.75%, verified receipt 보존은 73.71%다: `summary.json:227-234`, `:294-320`. 최종 기준으로 첫 override는 27.5% 실행에서 보존되지 않았고, 최악 실행에서는 stale override 노출이 104턴이었다: `summary.json:234`, `:287-293`. 이는 네이티브 compact가 핵심 섹션을 잃는다는 d01 실측과 방향이 같다.

### 3. pointer-only RESUME.md는 작은 카드 효과가 있지만 canonical state가 아니다

C는 fidelity 0.8604와 첫 override 보존 85%로 B보다 낫지만, 이는 평균 **17,257 hydration tokens**를 추가로 읽는 대가다: `summary.json:387-400`. 또한 in-context weighted fidelity는 0.6059에 불과하다: `summary.json:380-386`. 즉 카드는 작아도 worker receipt, exact hash, ownership, tombstone을 필요 시점에 raw transcript에서 다시 찾아야 한다. d05가 말한 “작은 wire만으로는 부족하고 hash-bound snapshot이 필요하다”는 결론과 일치한다: `docs/ops/agy-context-opt-20261206/workers/d05-codex-agy-continuity-bridge.md:57-73`.

### 4. D의 byte 절감은 C보다 약간 클 뿐이지만 무결성 차이가 크다

D의 누적 prompt는 C보다 약 141만 tokens 더 적다. 그러나 결정적 차이는 byte가 아니라 상태 구조다. D는 directive chain 1.0, tombstone retention 1.0, verified receipt retention 0.9883, stale override 0턴, superseded 무격리 0턴이다: `summary.json:519-524`, `:591-640`. 이는 `<=2,400B` card/`<=899B` reanchor/`<=1,199B` delta pulse 상한을 가진 구현 상수와 같은 방향이다: `scripts/agy_context_sentinel.py:64-69`.

### 5. 민감도 결과

- B의 survival prior를 ±15pp 바꾸면 fidelity는 **0.670~0.860**, stale override는 **38.7~13.3턴**로 크게 흔들린다. 즉 prose 계열은 입력 품질 가정에 민감하다.
- C의 hydration 성공률을 ×0.75/×1.15로 바꾸면 fidelity는 **0.802/0.901**, stale override는 **5.7/0.2턴**이다. pointer-only는 검색·복구 품질이 곧 품질이다.
- D의 hydration 성공률을 ×0.92로 낮춰도 fidelity **0.978**을 유지하고, 완전 복구 가정에서는 **1.0**이다. structured snapshot의 여유가 크다.

민감도 표는 `summary.json:750-1030`이다.

## 권고

1. **P0 — canonical state는 lossy prose나 pointer-only 카드에 두지 않는다.** 대화 안에는 `<=1.6~2.4KB` wire card만 두고, 목표/non-goal/acceptance/epoch/receipt/tombstone/ownership은 hash-bound immutable snapshot에 둔다.
2. **P0 — mid-run override는 새 instructionEpoch와 tombstone 쌍으로만 승계한다.** raw transcript에 override가 존재한다는 사실을 machine quarantine으로 착각하면 안 된다.
3. **P0 — worker DONE/PASS와 verified receipt를 분리한다.** D 모델의 receipt 보존 이득은 exact hash/evidence pointer가 structured ledger에 있을 때만 성립한다.
4. **P1 — post-compaction 첫 10턴 KPI를 고정한다.** hydration failure, exact repeat-read, read_file error, stale override 노출을 측정한다. 실측 필요성은 d01이 보고한 post-compaction error/repeat 증가에서 온다: `docs/ops/agy-context-opt-20261206/workers/d01-agy-checkpoint-mechanics.md:69-89`.
5. **P1 — delta gatekeeper와 compaction을 분리 평가한다.** 본 시뮬레이션은 compaction 형식만 비교했고 25-agent benchmark의 delta suppression 추가 효과를 D에 합산하지 않았다: `summary.json:722-727`. 별도 개선으로 결합하되 공정한 대조를 유지해야 한다.

## Acceptance mapping

1. `var/agy-context-opt-20261206/d15-anchor-delta-tombstone-sim/summary.json + simulation script` — PASS. 스크립트 `simulate_anchor_delta_tombstone.py:1-738`, 실행 명령 `python -B var\agy-context-opt-20261206\d15-anchor-delta-tombstone-sim\simulate_anchor_delta_tombstone.py` -> **exit 0**, validation `allPassed=true`는 `summary.json:1189-1218`다.
2. `docs/ops/agy-context-opt-20261206/workers/d15-anchor-delta-tombstone-sim.md Korean report` — PASS. 본 파일.

## NOT_RUN / 한계

- live provider/tokenizer/요금 측정 NOT_RUN. bytes/4 환산과 cache 모델은 비교용 proxy다.
- Gradle/test suite/server restart/browser/external API NOT_RUN(분석·시뮬레이션 brief).
- 실제 3시간 신규 코호트 NOT_RUN. 본 결과는 설계 비교 시뮬레이션이며 배포 후 live Early-vs-Late KPI를 대체하지 않는다.
- delta-pulse gatekeeper의 byte 억제 효과는 worker telemetry calibration에만 사용했고 D의 추가 절감으로 합산하지 않았다.
- retention/hydration 확률은 synthetic prior다. 근거 문서와 방향은 일치하지만 provider가 실제로 같은 확률로 잊는다는 뜻이 아니다.
