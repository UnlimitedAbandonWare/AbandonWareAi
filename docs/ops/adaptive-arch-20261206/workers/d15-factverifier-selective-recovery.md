# Group D-3: FactVerifierService selective recovery audit

## 결론 (3줄)
1. H3는 **부분 지지**다: exact-citation partial recovery가 이미 있지만, entity/meta/conflict/lexical coverage/final gate가 더 넓게 whole-answer reject 또는 generic HOLD를 만든다.
2. 핵심 결함은 claim verdict가 아니라 scalar `answer/status/releaseBlocked`만 공개 경계에 전달되는 점과, 전문 재작성이 citation을 잃은 flattened context로 재검증되는 점이다.
3. 목표는 CRAG식 원인별 corrective retrieval/repair + selective prediction식 claim 단위 risk-coverage 제어다: 검증된 주장과 인용만 공개하고 미확인 범위를 명시한다.

## 검증 범위와 방법
- 정적 감사 전용. 제품/스크립트 수정 0, Gradle 0, 서버 재시작 0, live API 0, secret/git write 0.
- 입력: `docs/ops/adaptive-arch-20261206/CAMPAIGN.md`, `var/adaptive-arch-20261206/baseline/history_and_session_baseline.json`, 공통 brief 규칙, `docs/ops/adaptive-arch-20261206/sol/sol-04-report.md`.
- 라우팅 명령: `python -B scripts/demo1_vibe_skill_router.py resolve "Group D-3 audit FactVerifierService claim verification correction selective recovery analysis evidence only"` -> exit 0, `intent:null`.
- baseline 재사용: 기간별 `factVerifierCommits`는 2026_05_07=1, 2026_08_10=7, 2026_11=1, 2026_12=5로 확인했다(`python -B - <baseline extraction script>` -> exit 0).
- 기계판독 요약 18건: `var/adaptive-arch-20261206/workers/d15-factverifier-selective-recovery/summary.json`.

## 검증된 핵심 근거

| 질문 | 판정 | 근거 |
|---|---|---|
| partial unsupported claim을 살리는 기존 자산이 있는가 | **있음** | `ClaimVerifierService`는 span별 verdict 후 false span을 제거하고 `unsupportedClaims`, `retainedSupportedSubset`을 반환한다(`ClaimVerifierService.java:223-267`, `310-362`, `843-870`). ordinary/independent attributed subset는 각 claim을 exact cited passage로 판정한다(`ClaimVerifierService.java:180-193`, `579-600`, `750-770`). |
| 그 자산이 universal release 계약인가 | **아니오** | `DetailedVerificationResult`는 answer/status/outcome/accepted/releaseBlocked만 갖고 claim-level 목록이 없다(`FactVerifierService.java:592-600`). `ClaimVerifierService.VerificationResult`도 claimId/evidence key/span metadata가 없다(`ClaimVerifierService.java:102-108`). ChatWorkflow는 scalar status로 분기한다(`ChatWorkflow.java:5806-5817`, `5907-5940`). |
| entity 불일치가 전량 폐기를 만들 수 있는가 | **예** | missing entity 치유가 실패하면 `rejected`와 `정보 없음`을 반환한다(`FactVerifierService.java:740-774`). detached subset recovery는 있지만 조건이 좁다(`FactVerifierService.java:1099-1110`). |
| conflict/mismatch가 독립 주장까지 막을 수 있는가 | **예** | source `CONFLICTING`은 좁은 trusted subset rescue를 놓치면 generic refusal을 반환한다(`FactVerifierService.java:810-822`). meta `CONFLICTING`은 부분 복구 조건이 아니면 즉시 reject한다(`FactVerifierService.java:892-906`). meta `MISMATCH`는 복구 실패 후 `정보 없음`이다(`FactVerifierService.java:931-947`). |
| lexical coverage가 verified subset을 덮을 수 있는가 | **예** | `EvidenceGate` 스스로 lexical retrieval eligibility이지 verified answer support가 아니라고 명시한다(`EvidenceGate.java:87-90`). 그런데 coverage miss 분기는 claim verification 후 `acceptSupportedSubset` 없이 `insufficient/unknown`로 reject한다(`FactVerifierService.java:1174-1210`). 최종 gate는 `insufficient`를 generic evidence_needed HOLD로 바꾼다(`ChatWorkflow.java:12598-12608`, `12655-12659`). |
| 기존 corrective repair가 CRAG 목표와 맞는가 | **부분적으로** | attributed correction은 `PARTIAL` envelope과 exact cited-passage re-check가 있다(`FactVerifierService.java:1548-1553`, `1611-1621`). 반면 `correctiveRegenerate`는 whole draft를 재작성하고 partial mode에서 URL/citation marker를 금지한 뒤 flattened context로 재검증한다(`FactVerifierService.java:2527-2566`, `3179-3220`). |
| selective prediction에 가까운 기존 예시가 있는가 | **있음, 그러나 특수형** | comparison recovery는 검증된 한 대상만 공개하고 다른 대상을 검증하지 못했다는 scope note를 붙인다(`FactVerifierService.java:2819-2904`, `2999-3022`). 일반 개념 설명도 검색 근거 미확인 문구를 명시한다(`ChatWorkflow.java:6047-6074`). |

## 6-way 분류 요약

| 분류 | 메커니즘 | 요약 |
|---|---|---|
| KEEP | budget/trace/fail-closed memory; exact span claim verifier; attributed subset verifier; verifier-unavailable excerpt/technical fallback | 안전 경계와 exact claim-evidence binding은 유지 가치가 크다(`FactVerifierService.java:515-586`, `2647-2679`; `ClaimVerifierService.java:180-193`, `310-362`). |
| REFINE | conflict handling, entity validation, lexical coverage, INSUFFICIENT/final release, comparison partial, attributed correction, uncited concept label, release/citation policy | 좋은 복구 자산이 있으나 narrow lane와 scalar status 때문에 overblocking이 남는다. |
| CONSOLIDATE | boolean overload/specialized lanes; whole-answer FactStatusClassifier | `verifyDetailed` boolean 누적과 ChatWorkflow lane 선택이 정책을 파편화한다(`FactVerifierService.java:340-505`; `ChatWorkflow.java:5749-5803`). |
| DECOUPLE | whole-question meta verdict와 claim support; verification evidence와 publication result | meta는 routing/coverage 신호로 남기고 최종 공개는 claim verdict 기반으로 분리한다(`FactVerifierService.java:216-226`, `592-600`). |
| REPLACE | `correctiveRegenerate` whole-draft rewrite | 이미 검증된 span을 다시 쓰고 citation을 잃을 수 있으므로 failed-claim targeted repair로 교체한다(`FactVerifierService.java:3179-3220`). |
| RETIRE_CANDIDATE | legacy broad `CORRECTION_TEMPLATE` path | exact/attributed repair가 local/attachment/uncited low-risk case를 흡수하면 퇴역 후보다(`FactVerifierService.java:235-266`, `1347-1408`). |

## Corrective RAG / Selective Prediction과의 설계 비교

외부 개념 참조는 설계 렌즈로만 사용했다: CRAG은 retrieval evaluator가 Correct/Incorrect/Ambiguous를 구분하고 문서分解·재구성 또는 web corrective action을 고른다(`https://arxiv.org/abs/2401.15884`). Selective prediction은 불확실하면 기권하되 coverage를 최대한 유지하는 risk-coverage trade-off다(`https://arxiv.org/abs/1705.08500`).

| 항 | 현재 설계 | 목표 설계 |
|---|---|---|
| 판정 단위 | question/context 전체 meta verdict와 whole-draft PASS/CORRECTED/INSUFFICIENT가 먼저 분기한다. | 원자 claim + 요구사항 단위. meta/coverage는 corrective routing 신호일 뿐 최종 support verdict가 아니다. |
| corrective action | 전문 재작성 또는 특수 lane의 attributed regeneration. | 실패 원인별 1회 조치: citation rebind, 승인 원문 hydration, targeted retrieval, failed span rewrite. 검증된 span은 freeze. |
| partial release | 특수 ordinary/official/comparison lane에만 있고 final gate가 scalar status로 재차 withhold한다. | dependency-safe supported claim maximal subset을 exact citation과 함께 공개한다. |
| uncertainty | 일부 scope note/background label만 있다. | 모든 partial answer에 `확인된 범위`와 `확인하지 못한 범위/충돌 범위`를 구조적으로 표시한다. |
| abstention | generic `정보 없음`, `evidence_needed`, conflict refusal로 수렴하는 경로가 있다. | core requirement를 하나도 안전히 답하지 못할 때만 구체 사유로 기권한다. 고위험/STRICT/official scope는 기존 whole-answer HOLD 유지. |
| 측정 | terminalStage/status 중심. | citation recall/precision, supported-claim coverage, over-blocking rate, repair success rate, unverified assertion rate를 claim 단위로 집계한다. |

## 구현 설계안

1. `ClaimVerdict` 추가: `claimId`, 원자 text, requiredness, supportStatus(`SUPPORTED|UNSUPPORTED|CONFLICTING|UNKNOWN`), exact evidence key/passage span, dependency key, riskBand, reasonCode.
2. `VerificationReport`와 `ReleasePlan` 분리: verifier는 evidence/claim verdict만 반환하고, ChatWorkflow의 release composer가 publishClaims·withheldRequirements·uncertaintyStatements·citations·memoryWriteAllowed를 조립한다.
3. 복구 상한: claim당 교정 생성 최대 1회 + 변경 span 재판정 최대 1회. 401/403/429와 budget exhaustion은 같은 요청에서 재시도 0. 이미 검증된 span은 입력으로만 쓰고 수정하지 않는다.
4. 독립성 규칙: 기존 `INDEPENDENT_ATTRIBUTED_SUBSET`처럼 조건·부정·버전·비교 기준·지시어가 생략되면 보류한다. ranking/comparison/sequence는 다른 subject fact에 의존하면 함께 보류한다.
5. 공개 문구: 지지된 본문 뒤에 짧은 불확실성 블록을 둔다. 예: “확인하지 못한 범위: B의 최신 가격, A-B 비교 근거”. 미확인 주장을 사실처럼 재서술하지 않는다.

## NOT_RUN
- Gradle compile/test: **NOT_RUN** — analysis/evidence mode에서 금지.
- 서버 재시작, live `/chat`, browser probe: **NOT_RUN**.
- 실제 provider API 호출: **NOT_RUN**.
- `.env`/`.secrets`/`auth.json` 읽기: **NOT_RUN**.
- git write: **NOT_RUN**.
- live turn에서 overblocking 재현: **NOT_RUN**. 위 판정은 정적 file:line 근거와 기존 테스트 계약에 한정한다.
