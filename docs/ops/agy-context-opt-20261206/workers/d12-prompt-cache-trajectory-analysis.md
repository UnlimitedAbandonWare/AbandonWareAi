# d12 — top-level input/cache/output token trajectory · cache cliff 원인 분석

## 결론 (3줄 이내)

1. 최근 30개·9,356 planner turns에서 `cacheShareOverInputPlusCache`는 평균 **0.9468**, 0.9 이상 비율 **92.77%**였고, checkpoint/첫 reset turn을 제외하면 평균 **0.9564**/93.78%로 2~3시간 구간에서도 높게 유지됐다.
2. 그러나 **206개 cache-share cliff(2.20개/100 turns)**가 비용을 집중시켰다. 특히 non-checkpoint 145개 cliff turn의 uncached input 합계는 **45,221,603 tokens**로 전체 planner input **99,237,884 tokens의 45.57%**였다.
3. native CHECKPOINT는 cliff의 29.6%(61/206)를 정확히 설명하고 compaction 자체는 prompt-volume 기준 유리하지만, 나머지 cliff는 system/hook burst·중복 hook·user input boundary·5분+ idle gap과 강하게 연관됐다. large tool output batch 단독은 원인 후보가 아니다.

## 범위·방법

- 캠페인 기준 사실은 재사용했다. 431개 demo-1 세션·64개 120분+ 세션 및 후반 반복/훅 오염은 `docs/ops/agy-context-opt-20261206/CAMPAIGN.md`와 `docs/ops/agy5-parallel-20261206/workers/d10-hook-overhead-multi-session.md`를 참조만 했고, 640개 brain 전체 재스캔은 하지 않았다.
- 표본 선택은 transcript mtime 최신순으로 최대 90개를 검사해 `PLANNER_RESPONSE source=MODEL`·유효 token telemetry 100개 이상인 첫 30개다. 52개 후보(133,020,609 bytes)를 스캔해 30개를 선택했고 22개는 100턴 미만으로 제외했다: `var/agy-context-opt-20261206/d12-prompt-cache-trajectory-analysis/summary.json:13-53`.
- `input_tokens`는 이 telemetry에서 uncached portion으로 해석했고 cache share는 `cache_read_tokens/(input_tokens+cache_read_tokens)`다. share cliff는 직전 share>=0.5에서 상대 70% 초과 하락, cache-read cliff는 직전 cache_read>=1000에서 상대 70% 초과 하락이다. CHECKPOINT 외 원인은 물리적으로 사이에 있는 row와의 “연관”이지 인과 증명이 아니다: `summary.json:4-11`.
- 원문 prompt/tool output은 복사하지 않았다. 분석 명령 `python -B var/agy-context-opt-20261206/d12-prompt-cache-trajectory-analysis/analyze_prompt_cache.py` -> exit 0, 생성 검증은 `validation.json:1-9`다. window/cost addendum은 같은 snapshot의 `turns.jsonl`, `cliff_events.jsonl`, `checkpoint_events.jsonl`만 재집계했고 transcript를 다시 스캔하지 않았다.

## 1. token trajectory와 2~3시간 cache-share 안정성

| 30개 세션 pooled planner turns | 실측 |
|---|---:|
| planner turns | 9,356 |
| input/cache/output 합계 | 99,237,884 / 2,562,871,531 / 11,428,768 tokens |
| prompt total(`input+cache`) 합계 / cache share | 2,662,109,415 / 0.962722 |
| input per turn | p50 3,588.5 · mean 10,606.9 · max 510,607 |
| cache_read per turn | p50 275,302.5 · mean 273,928.1 · max 714,814 |
| output per turn | p50 642 · mean 1,221.5 · max 27,869 |

근거: `summary.json:629-699`. CHECKPOINT generation까지 포함한 top-level 합계는 input 101,298,189, cache 2,596,977,043, output 12,129,802이며 checkpoint generation output만 701,034다: `summary.json:689-699`.

전체 turn cache share는 p50 0.9856, mean 0.9468, 0.9 이상 92.77%였다. 세션 첫 planner와 checkpoint 직후 reset turn 100개를 제외하면 mean 0.9564, 0.9 이상 93.78%로 올라간다. 세션별 평균 cache share 중앙값은 0.9493이다: `summary.json:700-743`.

2~3시간 cohort(12 sessions)에서는 reset 포함 기준 hour 2~3의 turn mean이 0.9630, 0.9 이상 96.54%, zero-cache 1.54%였다: `summary.json:1128-1206`. 첫 turn과 checkpoint-reset turn을 제외한 snapshot 재집계에서는 first2h mean **0.9561**/0.9+ 93.02%, hour2to3 mean **0.9704**/0.9+ **97.29%**, zero-cache **0.775%**였다: `var/agy-context-opt-20261206/d12-prompt-cache-trajectory-analysis/window_reset_addendum.json:5-53`.

해석: 캐시는 2~3시간에 걸쳐 서서히 붕괴하기보다, 평소에는 0.95+를 유지하다가 드문 event에서 0으로 떨어지는 구조다. 따라서 평균 안정성과 cliff 비용을 분리해 봐야 한다.

## 2. cache cliff 빈도·형태·비용 집중

| cliff 지표 | 실측 |
|---|---:|
| share cliff / cache-read cliff | 206 / 213 |
| share cliff 빈도 | 2.2018개/100 planner turns |
| checkpoint 설명 / non-checkpoint | 61(29.61%) / 145(70.39%) |
| cliff turn cache_read=0 | 202/206 |
| cliff turn uncached input | 합계 47,841,081 · mean 232,238 · p50 240,959.5 · max 510,607 |
| non-checkpoint cliff uncached input | 합계 45,221,603 · mean 311,873 · p50 327,198 · max 510,607 |
| non-checkpoint cliff input / 전체 planner input | **45.5689%** |

근거: `summary.json:1308-1344`, `var/agy-context-opt-20261206/d12-prompt-cache-trajectory-analysis/cost_addendum.json:6-35`, `cost_addendum.json:66-95`. 여기서 uncached input은 cliff turn에 실제 관측된 uncached prompt token이지 counterfactual 추가 과금액은 아니다: `cost_addendum.json:4-5`.

대표 live anchors:

- CHECKPOINT reset: `02d25d8c` line 361은 CHECKPOINT `input=9,705 cache=511,575 out=9,555`, 바로 다음 planner line 362는 `input=42,932 cache=0`이다: `C:/Users/nninn/.gemini/antigravity/brain/02d25d8c-feee-4bba-8860-371230d08d38/.system_generated/logs/transcript_full.jsonl:361`, `:362`.
- hook burst 후 full miss: `6c84d92e` line 576은 `input=2,187 cache=485,511`인데 line 577~581 SYSTEM_MESSAGE 5개 후 line 582는 `input=490,741 cache=0`이다: `C:/Users/nninn/.gemini/antigravity/brain/6c84d92e-7234-41a3-bcc7-611b6db1eca0/.system_generated/logs/transcript_full.jsonl:576`, `:577`, `:578`, `:579`, `:580`, `:581`, `:582`.
- 같은 패턴: `660301b1` line 924 `input=2,516 cache=498,862` → line 925~929 SYSTEM_MESSAGE 5개 → line 930 `input=502,785 cache=0`: `C:/Users/nninn/.gemini/antigravity/brain/660301b1-404d-4b0f-8565-ae8a097acfc1/.system_generated/logs/transcript_full.jsonl:924`, `:925`, `:926`, `:927`, `:928`, `:929`, `:930`.
- user boundary+idle: `77e5a203` line 647 `input=1,074 cache=494,757` → line 648 USER_INPUT, line 649~652 SYSTEM_MESSAGE → line 653 `input=303,613 cache=0`: `C:/Users/nninn/.gemini/antigravity/brain/77e5a203-e6fb-406c-8eb1-dd5a1d658ae6/.system_generated/logs/transcript_full.jsonl:647`, `:648`, `:649`, `:650`, `:651`, `:652`, `:653`. 이 transition gap은 248.55분이었다: `summary.json:2445-2490`.

## 3. 어떤 event가 cliff와 연관됐나

primary event count는 system/hook burst 99, native checkpoint 61, large uncached rewrite/large previous output 35, user input boundary 8, large tool output batch 2, long idle-only 1이다. tag 기준으로는 large uncached prefix rewrite 202, system/hook burst 132, role/handoff hook 122, duplicate system message 115, full cache miss 82가 나타났다: `summary.json:1313-1332`. `large_prompt_full_cache_miss`는 원인이 아니라 cliff의 phenotype이므로 독립 원인으로 해석하지 않는다.

| feature | 있을 때 cliff rate | 없을 때 | 배율 | 해석 |
|---|---:|---:|---:|---|
| native checkpoint | 61/70 = 87.14% | 145/9,256 = 1.57% | 55.6배 | 정확한 reset event |
| user input boundary | 9/18 = 50.0% | 197/9,308 = 2.12% | 23.6배 | n이 작아 과대추정 가능 |
| duplicate system message | 115/2,331 = 4.93% | 91/6,995 = 1.30% | 3.79배 | hook/prefix 재작성 후보 |
| large previous output | 38/524 = 7.25% | 168/8,802 = 1.91% | 3.80배 | 출력 직후 prompt 재구성 후보 |
| role/handoff hook | 122/3,120 = 3.91% | 84/6,206 = 1.35% | 2.89배 | hook 연관 |
| system/hook burst | 132/3,986 = 3.31% | 74/5,340 = 1.39% | 2.39배 | burst 연관 |
| large tool output batch | 15/925 = 1.62% | 191/8,401 = 2.27% | 0.71배 | 단독 원인 아님 |

근거: `summary.json:1376-1448`.

시간 gap은 가장 강한 비체크포인트 축이다. checkpoint transition을 제외해도 `<1m` 0.305%, `1~5m` 6.56%, `5~15m` 41.94%, `15~30m` 50%, `>=30m` 62.5%였다: `summary.json:1450-1481`. 이는 provider/host prompt-cache TTL이 약 5분 전후일 가능성과 정합적이지만, 직접 TTL 문서/로그를 확인하지 않았으므로 상관관계로만 둔다.

크기만으로는 설명이 약하다. non-checkpoint transition의 cliff rate는 `<100k` 1.08%, `100~300k` 1.25%, `300~450k` 1.95%, `450~520k` 2.16%로 크기 증가와 함께 약간 오르지만 `>=520k` 69개에서는 0%였다: `summary.json:1482-1513`. 반면 role/handoff hook은 같은 크기대에서 일관되게 높았다: 100~300k 2.49% vs 0.68%, 300~450k 4.04% vs 0.76%, 450~520k 4.74% vs 0.82%다: `summary.json:1556-1597`. 다만 5분+ 장기 gap에서는 hook 유무와 무관하게 둘 다 cliff rate가 높아 TTL/만료 효과가 우세해 보인다: `summary.json:1514-1555`.

예시의 SYSTEM_MESSAGE 내용 분류도 hook 가설을 지지한다. `6c84d92e` line 577~581은 role/handoff hook 3개·중복 hash row 2개였고, `660301b1` line 925~929도 role/handoff hook 2개·중복 hash row 2개였다: `summary.json:2491-2572`.

## 4. compaction vs prompt-cache trade-off

| CHECKPOINT 지표 | 실측 |
|---|---:|
| events / sessions | 70 / 30 |
| checkpoint prompt total | p50 516,183 · mean 516,654.5 · range 491,170~538,364 |
| checkpoint output | p50 9,432.5 · mean 10,014.8 · max 17,123 |
| post1 input / cache zero | p50 42,011.5 / 90% |
| cache share >=0.8 / >=0.9 복귀 | p50 2 turns / 3 turns |
| pre10 mean prompt per turn | p50 492,174.85 |
| post10 mean prompt per turn | p50 72,412.7 |
| paired reduction | p50 **417,565.05 tokens/turn** |
| one-time cost proxy | checkpoint output + post1 input 중앙값 **51,444 tokens** |

근거: `summary.json:3244-3418`, output spike는 `summary.json:3420-3450`. checkpoint generation output+post1 input을 모두 합산한 snapshot 재집계도 중앙값 51,413.5, mean 49,745.3으로 일치한다: `cost_addendum.json:272-297`.

해석: prompt-volume만 보면 compaction은 1 turn분 절감(중앙값 약 417K)이 one-time 비용(약 51K)보다 훨씬 커서 즉시 유리하다. 게다가 post2부터 cache가 빠르게 재가열된다. 그러나 이 계산은 cached token과 uncached token의 실제 요금·지연 차이를 모델링하지 않았고, d01이 보고한 post-compaction error/repeat-read 증가 같은 품질 비용도 포함하지 않는다. 반대로 비체크포인트 cliff는 compaction의 의도된 축소 없이 수십만 token이 uncached로 다시 들어가므로 훨씬 나쁜 failure mode다. 실제 non-checkpoint cliff 145개의 uncached input 합계 45.22M은 checkpoint-reset 61개의 2.62M보다 17배 이상 크다: `cost_addendum.json:36-65`, `cost_addendum.json:66-95`.

## 권고

1. **system/hook 메시지를 model-visible prefix에서 분리하거나 append-only stable form으로 고정**하라. role/handoff hook과 중복 SYSTEM_MESSAGE가 큰 prompt에서 full cache miss와 반복적으로 동행했다. 특히 동일 hash 중복 주입은 제거 대상이다.
2. **5분+ idle를 별도 계측하라.** 장기 gap에서 cliff rate가 급증하므로, TTL이 확인되면 장기 pause 전에 compaction할지 여부를 “예상 남은 turn 수 × 417K 절감”과 “51K one-time + 품질 비용”으로 비교하는 정책 실험을 설계할 수 있다. 지금은 TTL 미확인이므로 fake keep-alive를 권하지 않는다.
3. **user input boundary는 별도 세션/명시적 compaction 후보로 취급**하라. n=18로 작지만 50% cliff rate였다. 사용자가 방향을 바꾸는 시점에 기존 cache prefix를 억지로 유지하기보다 checkpoint-aware reset을 선택하는 편이 나을 수 있다.
4. **large tool output batch 축소를 cache 절약책으로 우선하지 마라.** 이 feature는 cliff rate가 오히려 낮았다(0.71배). output truncation은 품질·토큰 목적이 따로 있어야 하고 cache cliff 대응의 첫 lever가 아니다.
5. **checkpoint 자체는 적극적으로 억제하지 말고 비체크포인트 full-cache-miss를 줄이는 데 우선순위를 둬라.** checkpoint는 정확한 reset이지만 prompt volume을 크게 줄이고 cache도 2~3 turn 내 재가열된다. 가장 비싼 것은 예고 없는 300~500K uncached 재전송이다.

## Acceptance mapping

1. `var/agy-context-opt-20261206/d12-prompt-cache-trajectory-analysis/summary.json` with token & cache cliff statistics — PASS (`summary.json:629-746`, `summary.json:1308-1601`, `summary.json:3244-3450`; 생성 명령 exit 0; `validation.json:1-9`).
2. `docs/ops/agy-context-opt-20261206/workers/d12-prompt-cache-trajectory-analysis.md` Korean report — PASS: 이 파일.

## 한계 / NOT_RUN

- 전체 640 brain 재스캔 NOT_RUN(brief가 캠페인 baseline 재사용을 지시). 최신순 52개 후보만 스캔했다.
- Gradle/server restart/provider/live API NOT_RUN(읽기 전용 분석 범위).
- provider prompt-cache TTL과 실제 요금 모델 NOT_AVAILABLE: gap 상관은 TTL 가설을 지지하지만 증명하지 않는다.
- hook/user/tool event와 cliff의 관계는 row 순서 기반 상관이다. host의 실제 prompt serialization이 없어 hook이 prefix를 어떻게 재작성하는지 byte 단위로 증명하지 못했다.
- live transcript는 계속 append될 수 있다. 본 수치는 `summary.json` 생성 시각 2026-12-06T09:42:27Z snapshot 기준이다: `summary.json:1-3`.
