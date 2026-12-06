# d01 — Antigravity native CHECKPOINT · truncated_fields 메커니즘 실측

## 결론 (3줄 이내)

1. 네이티브 CHECKPOINT는 고정 512K가 아니라 **502,456~554,520 prompt tokens(중앙값 517,100.5)**에서 발생했고, 직후 첫 planner는 중앙값 **42,853 uncached input tokens / cache 0(34/38)**으로 재시작했다.
2. `truncated_fields`는 compact log용 손실 압축이다: 모든 CHECKPOINT(38/38)에서 content 중간을 제거해 전체 요약의 평균 **11.12%**만 compact에 남겼고, 핵심 상태 필드(Task Overview/Key Findings/Active Context)는 compact 기준 **0%** 보였다.
3. 압축 직후 10 planner turn에서 positional tool error는 **0.71%→2.03%**, read_file error는 **0.31%→2.50%**, exact repeat-read는 **2.19%→4.69%**로 상승했으나 이는 상관관계이며 인과 증명은 아니다.

## 범위·방법

- 기존 캠페인 사실은 재사용했다. 431개 demo-1 세션, 64개 120분+ 세션, 후반 반복 호출 증가와 훅 오염은 `docs/ops/agy-context-opt-20261206/CAMPAIGN.md:12-24`를 재계산 없이 인용했다. 공용 인프라·훅 분석은 `docs/ops/agy5-parallel-20261206/REPORT.md:98-110`과 `docs/ops/agy5-parallel-20261206/workers/d10-hook-overhead-multi-session.md:31-65`을 참조만 했다.
- 표본은 brief 예시 4개(`02d25d8c`, `77e5a203`, `f0fad638`, `a6d0d77b`)에 캠페인命名 세션 중 긴 순서 6개(`7a57c20d`, `eadcff57`, `660301b1`, `0eba3ae0`, `bb605b65`, `642ed5cd`)를 더한 10개다. 전체 640 brain 재스캔은 하지 않았다.
- wall-clock span은 중앙값 5.898h, 범위 1.459~9.574h다. `f0fad638`은 brief 명시 예시이지만 1.459h로 다른 9개(2.729h 이상)보다 짧다: `var/agy-context-opt-20261206/d01-agy-checkpoint-mechanics/summary.json:12299-12313`.
- `transcript.jsonl`과 `transcript_full.jsonl`은 10/10 세션에서 raw line 수가 같았다. 분석은 full transcript의 tool args를 사용하고 compact transcript는 truncation 검증에만 사용했다. positional outcome은 기존 분석기와 같은 “planner 선언 뒤 연속 MODEL/GENERIC step” 규칙이다: `scripts/agy_desktop_session_patterns.py:230-244`, `scripts/agy_desktop_session_patterns.py:310-321`.
- 비교 창은 CHECKPOINT 전후 가장 가까운 **10개 PLANNER_RESPONSE**다. error는 `ERROR/(DONE+ERROR)`이며 RUNNING/MISSING은 분모에서 제외했다. 반복 read는 exact arguments와 normalized path를 분리했다.
- raw prompt/tool output은 복사하지 않았고 집계·line anchor·heading만 남겼다. 분석 명령: `python -B var/agy-context-opt-20261206/d01-agy-checkpoint-mechanics/analyze_checkpoints.py` -> exit 0.

## 1. CHECKPOINT 토큰 메커니즘

| 지표 | 실측 |
|---|---:|
| CHECKPOINT 수 / 세션 | 38 / 10 |
| `# Resuming from a compaction`, `source=SYSTEM`, `status=DONE` | 38/38, 38/38, 38/38 |
| CHECKPOINT prompt total (`input+cache`) | min 502,456 · p50 517,100.5 · mean 520,655.4 · max 554,520 |
| 500K~530K 구간 | 32/38 |
| CHECKPOINT output tokens | p50 10,100.5 · max 14,943 |
| cache_read=0인 CHECKPOINT 생성 | 7/38 |
| 첫 post planner input | min 10,050 · p50 42,853 · max 48,277 |
| 첫 post planner cache_read=0 | 34/38 |
| 둘째 post planner cache_read | p50 42,942.5 |

근거: `var/agy-context-opt-20261206/d01-agy-checkpoint-mechanics/summary.json:12315-12366`. 예시로 `02d25d8c`는 line 361에서 `input=9,705`, `cache_read=511,575`, `output=9,555`였고 바로 다음 planner line 362는 `input=42,932`, `cache_read=0`이었다: `C:/Users/nninn/.gemini/antigravity/brain/02d25d8c-feee-4bba-8860-371230d08d38/.system_generated/logs/transcript.jsonl:361`, `:362`.

해석: 발생대는 대략 512K이 맞지만 hard threshold는 아니다. 캐시가 꽉 찬 경우(`cache_read` 50만+)와 cache miss로 전체가 uncached인 경우(최대 `input=554,520`, `cache=0`)가 섞여 있다. 압축 후 첫 planner는 대부분 cache 0의 큰 uncached call이고, 둘째 planner에서 다시 약 43K cache_read가 생긴다. 이는 “요약을 새 prefix로 재주입한다”는 관측과 일치하지만 호스트 내부 prompt 조립 로그가 없으므로 정확한 prompt 구성 증명은 아니다.

10-turn 평균 prompt tokens/turn은 pre p50 **488,576.85**에서 post p50 **72,475.55**로 내려갔다. 대신 uncached input/turn은 pre p50 7,527.95에서 post p50 9,669.2로 올랐다: `var/agy-context-opt-20261206/d01-agy-checkpoint-mechanics/summary.json:12368-12401`.

## 2. truncated_fields 메커니즘

- 10개 세션에서 truncated row는 **4,274**개였다. type 분포는 GENERIC 3,447, PLANNER_RESPONSE 513, SYSTEM_MESSAGE 260, CHECKPOINT 38, USER_INPUT 16이다. field 분포는 `content` 3,780, `tool_calls` 480, `thinking` 19다: `var/agy-context-opt-20261206/d01-agy-checkpoint-mechanics/summary.json:12477-12491`.
- 모든 `content` truncation **3,780/3,780**에서 exact UTF-8 prefix/suffix split이 `transcript_full.jsonl`과 일치했다. prefix는 2,048B가 3,679/3,780, suffix는 2,048B가 3,687/3,780이고 2,046~2,047B는 UTF-8 문자 경계 조정이다: `summary.json:12492-12499`.
- 형식은 `첫 2KiB + \n<truncated N bytes>\n + 끝 2KiB`다. `N`은 `full_bytes - retained_prefix - retained_suffix`와 3,780/3,780 일치했다.
- CHECKPOINT content는 전부 truncated였다(38/38). full mean **37,382.3B**인데 compact mean **4,120.2B**만 남고 omitted mean은 **33,287.1B**, retained source ratio는 mean **11.12%**(범위 9.43~16.99%)다: `summary.json:12502-12553`.
- 예시 앵커: `02d25d8c` CHECKPOINT compact/full은 `C:/Users/nninn/.gemini/antigravity/brain/02d25d8c-feee-4bba-8860-371230d08d38/.system_generated/logs/transcript.jsonl:361` vs `transcript_full.jsonl:361`. nested `tool_calls` truncation 예시는 `transcript.jsonl:214`다.
- `tool_calls`/`thinking`은 nested string 안에도 `<truncated N bytes>`가 들어간다. compact는 nested 문자열을 재직렬화·escape하므로 content처럼 byte-exact 복원 검증을 일반화하지 않았다. 따라서 nested에 대해서는 row/field 수만 보고한다.

## 3. 요약 prose에 보존·상실되는 필드

full summary 기준으로는 모든 CHECKPOINT가 `User Requests`, `Task Overview`, `Key Findings`, `Active Context`, `Commitments & Constraints`, `Next Steps`, `Conversation Logs`를 포함했다(38/38). 그러나 세부 스키마는 두 계열로 갈렸다:

- ledger형: `Done`, `Files Already Read`, `Code Map` 포함 — 22/38
- progress형: `Progress`, `Errors & Fixes` 포함 — 16/38
- 8개 structured core(`Task Overview/Done/Files/Code Map/Key Findings/Active Context/Commitments/Next Steps`)가 모두 있는 경우는 22/38뿐이다: `summary.json:12554-12709`.

compact transcript 관점에서는 중간이 물리적으로 삭제되므로 다음과 같이 사라진다:

| 필드 | full 존재 | compact 가시성 |
|---|---:|---|
| User Requests | 38/38 | 모두 partial, mean 20.7% |
| Task Overview | 38/38 | **38/38 lost (0%)** |
| Key Findings | 38/38 | **38/38 lost (0%)** |
| Active Context | 38/38 | **38/38 lost (0%)** |
| Commitments & Constraints | 38/38 | fully 15, partial 1, lost 22; mean 40.33% |
| Next Steps | 38/38 | partial 36, lost 2; mean 17.05% |
| Conversation Logs | 38/38 | fully 38/38(단, 실제 대화 로그가 아니라 transcript_full 사용 지침 꼬리표) |

이 차이가 중요하다: **compact log에서 잃어버리는 것**과 **모델에 실제 주입되는 full compaction summary**는 다르다. post planner의 큰 uncached input은 full summary 재주입과 정합적이지만, 호스트 prompt dump가 없으므로 모델 가시성은 직접 증명하지 못했다. 최소한 로그 감사/재개 도구가 compact만 읽으면 Task Overview·증거·Code Map 중심부를 놓친다는 뜻이다.

## 4. 압축 후 repeat-read / error 변화

| pooled 지표(전후 10 planner turns, 38 checkpoints) | pre | post | 변화 |
|---|---:|---:|---:|
| all-tool error `ERROR/(DONE+ERROR)` | 6/849 = 0.7067% | 21/1,036 = 2.0270% | +1.3203pp, 2.87배 |
| read_file error | 1/320 = 0.3125% | 16/639 = 2.5039% | +2.1914pp, 8.01배 |
| exact repeat-read | 7/320 = 2.1875% | 30/639 = 4.6948% | +2.5073pp, 2.15배 |
| path repeat-read | 212/320 = 66.25% | 517/639 = 80.9077% | +14.6577pp |
| post read가 직전 pre10 exact repetition | — | 4/639 = 0.626% | exact 재읽기는 드묾 |
| post read가 직전 pre10 path repetition | — | 166/639 = 25.978% | path-level 재접근은 흔함 |

근거: `summary.json:12403-12476`. 개별 상승 사례로 `0eba3ae0` line 2276은 all-tool error 0%→15.79%, `eadcff57` line 398은 exact repeat-read 0%→10%, `7a57c20d` line 368은 path repeat-read 77.78%→88.89%였다: `C:/Users/nninn/.gemini/antigravity/brain/0eba3ae0-196b-4d23-8c47-0c5e838b20e7/.system_generated/logs/transcript.jsonl:2276`, `C:/Users/nninn/.gemini/antigravity/brain/eadcff57-b189-4d17-9e87-f5c4da6f0f6e/.system_generated/logs/transcript.jsonl:398`, `C:/Users/nninn/.gemini/antigravity/brain/7a57c20d-9cbf-42bd-88f0-3586c8a3e752/.system_generated/logs/transcript.jsonl:368`.

주의: post의 exact/path repetition은 압축 요약 자체가 “확인 전에는 다시 읽어라”는 지시를 포함하기 때문에 일부는 의도된 재검증이다. path repeat는 같은 파일의 다른 line range도 포함하므로 exact보다 상한 성격이 강하다. error 상승은 작업 난도·외부 상태·훅 오염과 혼재하며 압축 단독 인과로 해석하면 안 된다.

## 권고

1. **checkpoint-aware reader는 transcript_full을 우선 사용**해야 한다. compact만으로 감사하면 Task Overview/Key Findings/Active Context가 0% 보이므로, `truncated_fields`를 본 line만 full에서 selective hydrate해야 한다.
2. **외부 Anchor-Delta-Tombstone 카드**를 훅/MCP가 제공해야 한다. full summary는 Task Overview 등을 포함하지만, checkpoint마다 ledger형/progress형 스키마가 갈리므로 machine-readable snapshot SHA와 최신 instructionEpoch를 별도로 고정하는 편이 안전하다.
3. **post-compaction 첫 10 turn을 계측 구간으로 고정**하라. cache reset 후 첫 uncached spike(중앙값 42,853 tokens)와 error/repeat-read 상승이 이 구간에 집중된다.
4. 후속 구현은 summary schema를 강제하기보다 **필수 필드 presence 및 hydration 실패율**을 KPI로 둬야 한다. ledger/progress 두 포맷이 공존하므로 canonical parser는 markdown heading과 numbered bold 둘 다 지원해야 한다.

## Acceptance mapping

1. `var/agy-context-opt-20261206/d01-agy-checkpoint-mechanics/summary.json` with per-checkpoint pre/post token & error metrics — PASS (`summary.json:915-12298`, aggregate `summary.json:12299-12709`; 생성 명령 exit 0).
2. Korean report (conclusion<=3 lines, evidence, recommendation) — PASS: 이 파일.

## 한계 / NOT_RUN

- 전체 640 brain 재스캔 NOT_RUN(brief가 금지한 범위; 대신 brief+campaign named 10개만 정밀 분석).
- Gradle/server/provider/live API NOT_RUN(읽기 전용 분석 범위).
- prompt 조립 내부 로그 NOT_AVAILABLE: 토큰 필드로 cache reset과 summary 재주입을 추론했지만 모델이 실제로 본 byte 단위 prompt는 증명하지 못했다.
- positional outcome은 RUNNING 후속 DONE이 비연속이면 unresolved로 남는 proxy다. pre RUNNING 61, post RUNNING 39, positional MISSING은 0이었다: `summary.json:12428-12433`.
