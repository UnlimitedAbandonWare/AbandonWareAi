# d04 — 하위 에이전트 반환 페이로드의 부모 컨텍스트 팽창 실측

## 결론 (3줄 이내)

1. 12개 fleet-commanding Antigravity 세션에서 대상 하위 호출 **1,567회**가 부모 trajectory에 **결과 4,117,027B + 호출 wire 502,210B = 직접 유입 4,619,237B**(bytes/4 상한 추정 **1,154,809토큰**)를 남겼고, 훅 SYSTEM_MESSAGE 균등 배분까지 포함하면 **4,799,708B**였다.
2. 최대 팽창원은 상태 폴링 반복이다: `agy_fleet_pulse`가 **843회 / 결과 2,361,457B(전체의 57.4%)**를 차지하고 same-argument 반복은 **97.59%**, `devin_sub_status`도 **78.36%**였다. 타임스탬프·cycle을 제거한 semantic no-change 재전송만 합계 **688,782B**였다.
3. 미검증 `DONE/PASS` 노출은 **85회 / 276,898B**였다. `devin_sub_result` 11회, `devin_sub_results_batch` 33회, `devin_sub_status` 30회, `agy_fleet_evidence` 6회, `agy_codex_sol` 텍스트 5회가 부모 다음 planner turn으로 유입됐다.

## 범위·방법

- 캠페인 고정 사실과 기존 검증 보고서는 재계산하지 않고 재사용했다: `docs/ops/agy-context-opt-20261206/CAMPAIGN.md:10-24`, `docs/ops/agy5-parallel-20261206/workers/d09-mcp-tool-surface-latency.md:37-89`, `docs/ops/agy5-parallel-20261206/workers/d10-hook-overhead-multi-session.md:31-65`.
- 전체 640 brain 재스캔은 하지 않았다. 기존 Antigravity FTS 색인에서 5개 대상 용어가 있는 **69개 대화**를 찾고, 실제 대상 호출이 있는 **55개** 중 결과 바이트 상위 12개를 선택했다: `var/agy-context-opt-20261206/d04-subagent-report-bloat-audit/summary.json:6-28`.
- 선택된 12세션: `7c15edf7`, `99ad8b46`, `660301b1`, `95de98f5`, `02d25d8c`, `ecd4d7bf`, `9a3e18aa`, `60b990b9`, `c54b7e1d`, `7a57c20d`, `32af7240`, `1e7bb7e1`. 세션별 직접 유입은 203,819~742,832B다: `summary.json:1696-2026`.
- 측정은 `transcript_full.jsonl`의 `PLANNER_RESPONSE tool_calls`와 바로 뒤 positional `GENERIC` 출력 행을 결합했다. 이 positional 규칙은 기존 분석기와 같다: `scripts/agy_desktop_session_patterns.py:230-244`, `scripts/agy_desktop_session_patterns.py:310-321`.
- `visibleResultBytes`는 transcript의 GENERIC 출력 UTF-8 바이트, `directContextBytes`는 직렬화된 호출 wire + 결과 바이트다. 정의와 한계는 `summary.json:29-39`에 고정했다.
- planner `input_tokens/cache_read_tokens/output_tokens`는 transcript 실측 telemetry다. 그러나 결과물만의 정확한 provider tokenizer가 로컬에 없으므로 결과/직접유입 토큰은 명시적으로 **bytes/4 상한 추정**으로만 표기한다. 다음 planner의 `input_tokens`는 결과+훅+직전 assistant call이 섞인 상한이다.
- 원문 프롬프트·tool output은 산출물에 복사하지 않았다. `calls.jsonl`에는 크기·해시·경로·line anchor만 있다.

## 1. 도구별 byte/token 분포

| tool | calls | 결과 bytes 합계 | 결과 p50 / p90 / max | 직접 유입 bytes 합계 | 직접유입 bytes/4 추정 합계 | 다음 planner input mean(상한) | 미검증 leak calls / bytes |
|---|---:|---:|---:|---:|---:|---:|---:|
| `agy_fleet_pulse` | 843 | **2,361,457** | 2,562 / 4,474.2 / 7,368 | **2,543,353** | **635,838.25** | 5,574.227 | 0 / 0 |
| `devin_sub_status` | 401 | **947,503** | 1,715 / 4,353 / 9,315 | **1,033,526** | **258,381.5** | 5,595.280 | **30 / 93,472** |
| `agy_codex_sol` | 143 | 306,432 | 1,387 / 3,742.6 / 10,317 | 477,764 | 119,441 | 4,670.420 | 5 / 17,167 |
| `devin_sub_results_batch` | 116 | 300,240 | 1,629.5 / 6,107.5 / 10,315 | 342,991 | 85,747.75 | 7,459.888 | **33 / 94,070** |
| `devin_sub_result` | 19 | 76,589 | 4,051 / 7,440.6 / 8,737 | 79,946 | 19,986.5 | 7,318.632 | **11 / 52,164** |
| `agy_fleet_evidence_batch` | 22 | 79,099 | 2,033.5 / 8,945.1 / 9,955 | 91,618 | 22,904.5 | 5,621.636 | 0 / 0 |
| `agy_fleet_evidence` | 23 | 45,707 | 1,804 / 3,753.4 / 4,094 | 50,039 | 12,509.75 | 6,204.217 | **6 / 20,025** |

근거: 전체 합계 `summary.json:402-425`, 도구별 분포 `summary.json:426-1707`.

해석:
- 부모 컨텍스트를 키우는 주된 형태는 한 번의 거대 응답보다 **작은 1.7~4.5KB 응답의 반복 누적**이다. `agy_fleet_pulse` 단일 최댓값은 7,368B에 불과하지만 843회 누적으로 전체 직접 유입의 55.1%를 만든다.
- `devin_sub_result`는 호출 수가 19회뿐이지만 평균 4,031B로 크고, `summary_only=False` 또는 장문 `result_md`를 포함한 batch가 p90 6,107.5B까지 커진다.
- `agy_codex_sol`은 `exec` 49회, `exec-resume` 39회, `status` 9회, `help` 2회, 미분류 44회다. compound `run_command` 출력과 프롬프트가 섞이므로 직접유입 p90이 6,705B로 결과 p90보다 크다: `summary.json:427-607`.

## 2. 최대 payload bloat source

### 2.1 반복 폴링이 가장 크다

- same-argument group 안에 들어간 호출은 전체 **1,221/1,567회**, 결과 **3,216,000B / 4,117,027B = 78.115%**다: `summary.json:2761-2771`.
- `agy_fleet_pulse`는 same-argument 비율 **97.59%**(808/843회, 2,304,544B)다: `summary.json:2711-2723`.
- `devin_sub_status`는 same-argument 비율 **78.359%**(342/401회, 742,455B)다: `summary.json:2747-2759`.
- 타임스탬프/cycle/heartbeat 계열 키를 제거한 semantic no-change extra는 전체 **345회 / 688,782B**, 그중 `devin_sub_status` **183회 / 347,776B**, `agy_fleet_pulse` **134회 / 297,967B**다: `summary.json:2711-2771`.
- 예: `7c15edf7`의 같은 `agy_fleet_pulse` 인자 58회 중 semantic repeat extra 12회/30,754B가 planner line 1760~2501에 걸쳐 있고, 첫 extra 출력은 `C:/Users/nninn/.gemini/antigravity/brain/7c15edf7-53ad-4bb0-bfef-c0aadcb9a0b4/.system_generated/logs/transcript_full.jsonl:1968`다. `95de98f5`의 같은 pulse 40회 중 extra 16회/41,359B는 `.../95de98f5-8cd6-46ec-8d61-5d680dfd93fa/.system_generated/logs/transcript_full.jsonl:181`부터 나타난다.

이는 “같은 질문의 전체 상태 JSON”을 반복해 넣는 구조다. live 코드는 progress report를 `_progress_digest`로 줄이지만 `detailedCounts`, `supervisor`, `devinRecoveryState` 등을 그대로 유지한다: `scripts/agy_fleet_mcp.py:468-479`. commander cursor와 sentinel delta 경로는 이미 있지만 일반 pulse는 여전히 전체 digest를 반환한다: `scripts/agy_fleet_mcp.py:503-540`.

### 2.2 payload 내부 필드 비대화

상위 필드(중첩 합산 아님, canonical JSON byte 기준):

- `agy_fleet_pulse`: `supervisor` **567,707B**, `attentionItems` **558,670B**, `detailedCounts` **165,192B**, `manifest` **66,539B**. `attentionItems[].run_id`만 2,345회/131,433B다: `summary.json:2307-2394`.
- `devin_sub_status`: `runs` **349,505B**, `runs[].billing` **114,616B**, 단일 `billing` **40,292B**, `brief` **35,809B**, `approvalObservation` **33,641B**다: `summary.json:2531-2673`.
- `devin_sub_results_batch`: `results[].result_md` **236,987B**, `results[].billing` **50,774B**, `results[].acceptance` **47,101B**다: `summary.json:2496-2530`.
- 단일 `devin_sub_result`: `result_md` **33,900B**, `result_json` **22,989B**다. `devin_sub_results_batch`는 기본 `summary_only=True`지만 `False`이면 result_md를 넣는다고 계약에 명시돼 있다: `C:/Users/nninn/grokbot-tools/devin-sub/devin_sub_mcp.py:326-350`.
- `agy_fleet_evidence`: `receipts` **9,535B**와 `trace` **9,484B**가 비슷하게 크다. evidence는 원래 `<2.4KB` redacted packet을 표방하지만 live 구현은 `trace`와 `atif`를 붙인다: `scripts/agy_fleet_mcp.py:592-651`, `summary.json:2028-2306`.

### 2.3 truncation은 비용을 없애지 못한다

- host truncation notice가 있는 출력은 6회, tool 내부 `truncated:true`는 42회였다: `summary.json:402-425`.
- 예: `95de98f5`의 `devin_sub_results_batch` 출력은 10,315B로 host truncation notice를 포함하며 transcript line 848에 남았다: `C:/Users/nninn/.gemini/antigravity/brain/95de98f5-8cd6-46ec-8d61-5d680dfd93fa/.system_generated/logs/transcript_full.jsonl:848`.
- 따라서 truncation은 정보 손실은 줄이지만 부모 컨텍스트 비용을 0으로 만들지는 않는다. 미리 compact cursor/summary-only로 안 들어오게 해야 한다.

## 3. 미검증 `DONE/PASS` leak

정의: structured 출력에서 worker/inner `DONE/PASS`가 있는데 outer `accepted=true`가 아니거나 `verification.verificationStatus`가 unverified이거나, terminal `DONE`인데 acceptance가 없거나, unstructured text가 receipt/evidence 없이 `DONE/PASS`를 말하는 경우다. `acceptanceStatus=PASS`만으로는 독립 수락으로 보지 않았다. 실제 `devin_sub.summary()`는 worker result의 PASS뿐 아니라 terminal DONE, verifier row, pending approval 부재까지 요구해 `accepted`를 계산한다: `C:/Users/nninn/grokbot-tools/devin-sub/devin_sub.py:3337-3359`.

| 분류 | calls / bytes | 해석 |
|---|---:|---|
| `devin_sub_results_batch` | **33 / 94,070B** | batch row 내부 worker DONE/PASS 또는 acceptance PASS가 outer accepted 없이 유입 |
| `devin_sub_status` | **30 / 93,472B** | terminal `DONE`이지만 accepted 아님 |
| `devin_sub_result` | **11 / 52,164B** | `result_json.status=DONE`이지만 outer accepted 아님 |
| `agy_fleet_evidence` | **6 / 20,025B** | packet `status=DONE`인데 `verificationStatus=unverified` |
| `agy_codex_sol` | **5 / 17,167B** | unstructured SOL 출력의 receipt-less DONE/PASS |
| 합계 | **85 / 276,898B** | `summary.json:402-425`, `summary.json:3804-4487` |

직접 앵커:
- `02d25d8c` 단일 result 8,737B: `C:/Users/nninn/.gemini/antigravity/brain/02d25d8c-feee-4bba-8860-371230d08d38/.system_generated/logs/transcript_full.jsonl:689`.
- `660301b1` 단일 result 7,335B: `C:/Users/nninn/.gemini/antigravity/brain/660301b1-404d-4b0f-8565-ae8a097acfc1/.system_generated/logs/transcript_full.jsonl:1607`.
- `60b990b9` evidence packet은 `status=DONE`과 `verificationStatus=unverified`가 같은 payload에 있었다: `C:/Users/nninn/.gemini/antigravity/brain/60b990b9-4716-4c6d-a9b5-e04b8021a4c8/.system_generated/logs/transcript_full.jsonl:626`.
- leak 직후 다음 planner가 claim term을 포함한 호출은 `agy_fleet_pulse` 146회, `devin_sub_status` 66회, `devin_sub_results_batch` 42회였으나 이것은 동일 turn 내 인과가 아니라 단순 후속 노출 관측이다: `summary.json:426-1707`.

## 4. 권고

1. **patch — pulse/status는 delta-cursor를 기본으로 한다.** 이미 있는 commander cursor/sentinel 경로(`scripts/agy_fleet_mcp.py:533-540`)를 일반 fleet 감시에도 확장하고, semantic no-change이면 100~300B의 `NO_CHANGE`만 반환한다. 최소한 `supervisor` heartbeat/cycle, `manifest/plan` 절대경로, 변하지 않는 `billing`은 cursor snapshot 밖으로 뺀다.
2. **patch — 결과 조회는 계층화한다.** 부모 planner에는 `state/accepted/acceptanceStatus/unrepairedFailures/nextAction`만 먼저 넣고, `result_md`, 전체 `acceptance[].check/evidence`, `trace`, `atif`, `brief`는 exact ID로 별도 조회한다. 특히 batch는 `summary_only=False`를 부모 기본 경로에서 금지한다.
3. **patch — claim quarantine를 wire 단계에서 한다.** `accepted=true` 또는 verifier receipt가 없는 `DONE/PASS`는 부모용 표현에서 `WORKER_CLAIM_UNVERIFIED`로 재표기하고 원문 status는 digest에서 제외한다. `verificationStatus=unverified`인 evidence packet은 완료 신호가 아니라 격리 신호로 집계해야 한다.
4. **keep — batch와 exact-ID 원칙은 유지한다.** 20건 batch가 단일 호출 반복보다 효율적인 방향이라는 기존 d09 판단은 유지하되, batch 내부 필드를 더 줄이는 쪽이어야 한다: `docs/ops/agy5-parallel-20261206/workers/d09-mcp-tool-surface-latency.md:83-89`.
5. **needs-evidence — provider 정확 토큰 tokenizer/cost는 측정하지 못했다.** 본 측정은 transcript byte와 planner token telemetry 기반이며 bytes/4는 비교용 상한 추정이다.

## Acceptance mapping

1. `var/agy-context-opt-20261206/d04-subagent-report-bloat-audit/summary.json` with byte/call distributions by tool — PASS. 생성 명령 `python -B var/agy-context-opt-20261206/d04-subagent-report-bloat-audit/analyze_bloat.py` -> exit 0; 분포는 `summary.json:426-1707`.
2. Korean report — PASS: 이 파일.

## NOT_RUN / 한계

- Gradle/server restart/provider/live API NOT_RUN(분석 전용 범위).
- 전체 640 brain dir 재스캔 NOT_RUN(brief가 금지). FTS 후보 69개만 사용했다.
- provider tokenizer NOT_AVAILABLE: 결과 byte와 transcript token telemetry는 실측이지만 bytes/4 환산은 추정이다.
- host 내부 prompt 조립 로그 NOT_AVAILABLE: GENERIC 출력이 매번 모델 입력에 byte-identical하게 들어가는지는 증명하지 못했다. 따라서 visible bytes는 durable proxy로 보고한다.
- `secretishHits` 106은 path/작업명/보안 단어를 포함할 수 있는 count-only heuristic이며 값은 읽거나 저장하지 않았다.
