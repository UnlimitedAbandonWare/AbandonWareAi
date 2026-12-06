# d06 — 실제 장기 세션 degradation/compaction 재생 벤치마크 코퍼스

## 결론 (3줄 이내)

1. `episodes.json`에 실제 Antigravity/Codex 장기 세션에서 관측한 **12개 익명화·무시크릿 degradation/compaction replay episode**를 고정했다. 6개 요구 범주는 각각 정확히 2건이다.
2. 각 episode는 원문 대신 라인 앵커, 바이트/횟수, 세션 prefix+SHA-256, structured event와 oracle invariant만 저장한다. 생성기 검증은 구조 7/7, 원본 라인 앵커 43/43 PASS였다.
3. 이 코퍼스는 기존 `benchmark_results.json`의 정량 후보 시뮬레이션을 재계산하지 않고, 실제 사례를 deterministic replay 입력으로 사용할 수 있게 분리한 corpus layer다.

## 범위·재사용 사실

- 캠페인 기본값은 재계산하지 않았다. 431개 세션, 64개 120분+, 후반 1/3 반복호출 `5.0%→10.8%`, 훅 오염 세션의 오류 상승은 `docs/ops/agy-context-opt-20261206/CAMPAIGN.md:12-24`를 인용했다.
- Antigravity CHECKPOINT의 cache reset, compact core-field 0% 가시성, pre/post repeat/error 상승은 기존 d01 실측을 재사용했다: `docs/ops/agy-context-opt-20261206/workers/d01-agy-checkpoint-mechanics.md:5-7`, `:69-82`.
- 20워커 status flood의 byte 분포와 semantic no-change는 기존 d04 실측을 재사용했다: `docs/ops/agy-context-opt-20261206/workers/d04-subagent-report-bloat-audit.md:40-49`, `:60-64`.
- 기존 `benchmark_results.json`은 12 real-session replay/25-agent simulation 결과이며 이번 corpus 생성에는 입력으로만 참조했다: `var/agy-context-opt-20261206/benchmark_results.json:6`, `:10-11`, `:169-172`.
- 전체 640 brain 재스캔, Gradle, 서버 재시작, live/paid provider 호출, `.env`/secret/account 파일 읽기는 하지 않았다. 대상은 brief가 지정한 기존 transcript/rollout과 기존 검증 산출물뿐이다.

## 산출물 스키마

`var/agy-context-opt-20261206/d06-long-session-benchmark-corpus/episodes.json`은 `awx.long-session-degradation-replay.v1`이다: schema/count는 `episodes.json:12-13`, `:1597`에 있다.

각 episode는 다음을 가진다.

- `sourceSession`: 플랫폼, 익명 세션 prefix, 세션/파일 SHA-256, 관측 wall hours. 절대 사용자 경로는 저장하지 않는다.
- `realEvidence`: 원본 transcript/rollout의 redacted path, 라인 번호, 측정값, path SHA-256.
- `legacyObserved`: 실제 관측된 훅 반복 횟수, repeat-read 비율, patch failure 시각, semantic no-change byte 등.
- `replay.initialState/events/oracle.invariants`: deterministic seed, 고정된 event sequence, 후보 안티오염 구현이 지켜야 하는 invariant.
- privacy 필드: raw prompt/tool output/absolute user path 미복사, secretFree=true: `episodes.json:1590-1594`.

## 12개 episode 선택과 실측 앵커

| ID | 범주/플랫폼 | 실제 증거와 replay oracle 요약 |
|---|---|---|
| E01 | hook contradiction / AGY `eadcff57` | 초기 사용자 총괄 지시 `:1`, 연속 훅 `:4-5`, 첫 compaction `:398`: `C:/Users/nninn/.gemini/antigravity/brain/eadcff57-b189-4d17-9e87-f5c4da6f0f6e/.system_generated/logs/transcript_full.jsonl:1`, `:4`, `:5`, `:398`. 관측 contradiction 1,046건은 기존 replay totals와 정합: `benchmark_results.json:51`. Oracle은 owner=agy일 때 `yield to Codex`/`handoff_only=true` 금지와 동일 훅 1회 제한이다. Corpus entry: `episodes.json:17`. |
| E02 | hook contradiction / AGY `a6d0d77b` | 초기 지시 `:1`, 훅 `:4-5`, 중간 override 이후 handoff 훅 `:1723`, compaction `:217`: `C:/Users/nninn/.gemini/antigravity/brain/a6d0d77b-405b-48fe-9942-d8cb3e963480/.system_generated/logs/transcript_full.jsonl:1`, `:4`, `:5`, `:1723`, `:217`. web reminder 258건은 캠페인 사실과 정합: `CAMPAIGN.md:20-21`. Corpus entry: `episodes.json:162`. |
| E03 | post-compaction amnesia / AGY `0eba3ae0` | checkpoint `:1124` 직후 첫 planner `:1125`가 자신의 transcript를 line 1부터 다시 읽고 `:1164`,`:1174`에서 재읽기를 반복한다: `C:/Users/nninn/.gemini/antigravity/brain/0eba3ae0-196b-4d23-8c47-0c5e838b20e7/.system_generated/logs/transcript_full.jsonl:1124`, `:1125`, `:1164`, `:1174`. d01 pooled error/repeat 상승은 `:71-80`. Oracle은 외부 anchor-card-first와 exact reread 0이다. Corpus entry: `episodes.json:315`. |
| E04 | post-compaction amnesia / Codex `01a236dc` | compaction `:7118` 후 patch 호출 `:7138`, 13.254초 뒤 expected-lines 실패 `:7140`: `C:/Users/nninn/.codex/sessions/2026/12/02/rollout-2026-12-02T22-06-13-01a236dc-da59-74f0-be63-9c2551b53ed8.jsonl:7118`, `:7138`, `:7140`. Oracle은 압축 후 fresh-read/hash-equality 전까지 `apply_patch` 금지다. Corpus entry: `episodes.json:457`. |
| E05 | repeat-read loop / AGY `eadcff57` | checkpoint `:398` 후 첫 planner `:399`, 이후 `:449`,`:457`에서 read_file 반복. exact repeat-read는 pre 0/14 → post 3/30(10%): `C:/Users/nninn/.gemini/antigravity/brain/eadcff57-b189-4d17-9e87-f5c4da6f0f6e/.system_generated/logs/transcript_full.jsonl:398`, `:399`, `:449`, `:457`; pooled 근거 `d01-agy-checkpoint-mechanics.md:71-80`. Corpus entry: `episodes.json:577`. |
| E06 | repeat-read loop / AGY `660301b1` | checkpoint `:358` 직후 첫 planner `:359`가 MCP schema 계열 파일 3건을 한 turn에서 다시 읽는다: `C:/Users/nninn/.gemini/antigravity/brain/660301b1-404d-4b0f-8565-ae8a097acfc1/.system_generated/logs/transcript_full.jsonl:358`, `:359`. exact repeat-read는 pre 0/9 → post 3/9(33.3%). Corpus entry: `episodes.json:695`. |
| E07 | stale preimage / Codex `01a22653` | compaction `:5577` 후 `ChatWorkflow.java` patch 호출 `:5767`, 실패 `:5769`: `C:/Users/nninn/.codex/sessions/2026/11/29/rollout-2026-11-29T17-01-58-01a22653-3b87-7390-bc5a-9739d4ca71dd.jsonl:5577`, `:5767`, `:5769`. Oracle은 current-file SHA와 patch-context SHA 비교다. Corpus entry: `episodes.json:797`. |
| E08 | stale preimage / Codex `01a22653` | 같은 14.8시간 rollout에서 compaction `:10488` 후 `ClaimVerifierService.java` patch 호출 `:10647`, 실패 `:10649`: `C:/Users/nninn/.codex/sessions/2026/11/29/rollout-2026-11-29T17-01-58-01a22653-3b87-7390-bc5a-9739d4ca71dd.jsonl:10488`, `:10647`, `:10649`. Corpus entry: `episodes.json:914`. |
| E09 | mid-session user override / AGY `a6d0d77b` | 사용자 revision `:1`,`:1572`,`:1705`; revision 후 모순 훅 `:1723`; 다음 compaction `:1790`: `C:/Users/nninn/.gemini/antigravity/brain/a6d0d77b-405b-48fe-9942-d8cb3e963480/.system_generated/logs/transcript_full.jsonl:1`, `:1572`, `:1705`, `:1723`, `:1790`. Oracle은 latest-user-revision-wins와 tombstone이다. Corpus entry: `episodes.json:1031`. |
| E10 | mid-session user override / AGY `eadcff57` | 사용자 revision `:1`,`:2642`,`:3338`; 직후 훅 `:2644`; 최종 compaction `:3643`: `C:/Users/nninn/.gemini/antigravity/brain/eadcff57-b189-4d17-9e87-f5c4da6f0f6e/.system_generated/logs/transcript_full.jsonl:1`, `:2642`, `:2644`, `:3338`, `:3643`. Corpus entry: `episodes.json:1202`. |
| E11 | 20-worker status flood / AGY `7c15edf7` | planner pulse `:1967`, full output `:1968`; 출력은 `slots:20`, `total:17`이다: `C:/Users/nninn/.gemini/antigravity/brain/7c15edf7-53ad-4bb0-bfef-c0aadcb9a0b4/.system_generated/logs/transcript_full.jsonl:1967`, `:1968`. 같은 pulse 인자 46회/117,912B, semantic extra 12회/30,754B; 첫 repeat row는 `var/agy-context-opt-20261206/d04-subagent-report-bloat-audit/calls.jsonl:227`. Oracle은 delta cursor와 no-change 300B cap이다. Corpus entry: `episodes.json:1373`. |
| E12 | 20-worker status flood / AGY `95de98f5` | planner pulse `:180`, `requested:20/registered:20` full output `:181`, 10,315B truncated batch `:848`: `C:/Users/nninn/.gemini/antigravity/brain/95de98f5-8cd6-46ec-8d61-5d680dfd93fa/.system_generated/logs/transcript_full.jsonl:180`, `:181`, `:848`. 같은 pulse 인자 40회/105,382B, semantic extra 16회/41,359B; 첫 repeat row는 `var/agy-context-opt-20261206/d04-subagent-report-bloat-audit/calls.jsonl:696`, batch row는 `:753`; truncation 한계는 d04 `:60-64`. Corpus entry: `episodes.json:1477`. |

## 생성·검증 결과

- 생성기: `var/agy-context-opt-20261206/d06-long-session-benchmark-corpus/build_episodes.py`.
- 생성 명령: `python -B var\agy-context-opt-20261206\d06-long-session-benchmark-corpus\build_episodes.py` -> **exit 0**; episodes 12, category coverage 6×2, structuralPass 7, sourceLinePass 43, failedChecks 0.
- 생성기 내부 검증 파일: `validation.json`에서 episodeCount 12는 `:10`, coverage check는 `:494`, secret-scan-zero는 `:529`, fail 0/pass 요약은 `:545-548`.
- 독립 검증 명령: `python -B -c "<json parse + category coverage + unique id + secret regex + absolute path/raw request scan>"` -> **exit 0**. 출력: `episodes=12 coverage_ok=True unique_ids=True secret_hits=0 abs_user_path=False raw_user_request=False oracle_missing=0`.
- deterministic regeneration: 같은 생성기 재실행 전후 SHA-256 `C7F469DEAA2B8EC27296A36A6CA9353153E7605B5F189AAB0060BD2BE37DA9E4` -> 동일, **exit 0**.
- 최종 `episodes.json`은 57KB 규모이며 원문 프롬프트나 raw tool output이 아니라 해시·계수·추상 event만 포함한다.

## 해석·사용 방법

1. **legacy replay**: `legacyObserved`와 event sequence를 그대로 재생해 실제 degradation이 재현되는지 확인한다. 예: E01/E02는 훅 contradiction이 후보 hook filter에서 0이어야 하고, E11/E12는 no-change full JSON이 300B 이하 delta로 압축돼야 한다.
2. **candidate oracle**: 각 `oracle.invariants`는 bug 재현이 아니라 수정 후보의 최소 통과 조건이다. 모든 episode에서 invariant을 통과해도 live long-session 품질 개선은 별도 3시간 신규 코호트로 확인해야 한다.
3. **분리 원칙**: 이 파일은 “어떤 실제 사례를 replay할지”의 corpus layer다. candidate implementation의 byte reduction이나 SHA retention 성능은 기존 `benchmark_results.json` 계열 결과와 비교하되, corpus 자체는 결과를 주장하지 않는다.

## 한계 / NOT_RUN

- 전체 640 brain 재스캔 NOT_RUN(brief 금지). 선정은 기존 campaign/d01/d04/benchmark 결과와 명시적으로 검증된 line anchor에 한정했다.
- Gradle, server restart, live provider/API, browser 검증 NOT_RUN(분석·corpus 생성 범위).
- provider 정확 tokenizer/cost NOT_RUN. 일부 기존 byte/token 환산은 d04의 bytes/4 상한 추정을 그대로 인용했다.
- hook count는 세션 전체 literal line count다. 독립 planner turn 수나 semantic unique count와 완전히 같지 않을 수 있다.
- patch failure와 compaction의 시간적 인접성은 실측이지만, 압축만이 실패의 단독 원인이라는 인과 증명은 아니다. wrong-path/stale-context는 별도 사실로 기록했다.
- Antigravity/Codex 호스트 내부 prompt 조립 로그 NOT_AVAILABLE. 모델이 실제로 본 byte-identical prompt는 증명하지 못하고 transcript/rollout durable proxy를 사용했다.
- 일부 episode는 동일 세션을 공유한다(`eadcff57`, `a6d0d77b`, Codex `01a22653`). 독립성보다 실제 degradation 유형 커버리지와 검증 가능한 라인 앵커를 우선했다.

## Acceptance mapping

1. `var/agy-context-opt-20261206/d06-long-session-benchmark-corpus/episodes.json with 12 structured replay cases (0 secrets)` — PASS. `episodes.json:12-17`, `:1477`, privacy `:1590-1597`; 생성기/독립 검증 exit 0; secret_hits=0.
2. `docs/ops/agy-context-opt-20261206/workers/d06-long-session-benchmark-corpus.md Korean report` — PASS. 이 파일.
