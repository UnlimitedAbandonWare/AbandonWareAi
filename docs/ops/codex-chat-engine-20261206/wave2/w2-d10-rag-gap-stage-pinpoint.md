# W2-D10 — RAG Gap First-Broken-Stage Pinpoint & Bounded Recovery

Date: 2026-12-06 · Base: `d325a1e2d00e7c45226ed7c455a543ad4feda6a7` · Mode: read-only product audit; writes are limited to this report and `var/codex-chat-poc/wave2/w2-d10-rag-gap-stage-pinpoint/findings.json`.

Machine-readable matrix: `var/codex-chat-poc/wave2/w2-d10-rag-gap-stage-pinpoint/findings.json`.

## Executive verdict / 요약 판정

EN: `AnswerExecutionTrace` already reserves `rag.lineage.firstBrokenStage` and `rag.lineage.recoveryAction`, and the active working tree now has a partial controller implementation plus UI consumption. It is not yet the requested six-stage contract: the classifier cannot emit `RETRIEVAL` or `PROMPT_RENDER`, promotion loss is excluded from `silentDrop`, several new labels are rejected by the public trace allowlist, and terminal freeze/release boundaries are still conflated. Recovery remains a collection of local escapes rather than one stage-directed, run-global single pass.

KR: `AnswerExecutionTrace`에는 이미 `rag.lineage.firstBrokenStage`와 `rag.lineage.recoveryAction`이 예약되어 있고, 활성 작업트리에는 부분적인 컨트롤러 구현과 UI 소비가 들어와 있다. 그러나 아직 요구된 6단계 계약이 아니다. 분류기는 `RETRIEVAL`/`PROMPT_RENDER`를 낼 수 없고, promotion 손실이 `silentDrop`에서 빠져 있으며, 새 라벨 여러 개가 공개 트레이스 허용 목록에서 거부되고, 최종 freeze/release 경계가 아직 뒤섞인다. 복구도 단계 지향적인 실행 전역 단일 패스가 아니라 여러 지역적 예외 경로의 모음이다.

Observed postimage hashes: `ChatWorkflow.java` `F467CED7…150DC1` (modified 10:05:31), `ChatApiController.java` `8B4067D8…03ACC0E` (10:05:31), `AnswerExecutionTrace.java` `3FD42787…920D20`, `chat-progress-view.js` `4C342273…FB1968` (10:08:21). These are working-tree postimages on top of the pinned base, not a claim that the clean base already contained them.

## Existing funnel evidence / 현재 단계 근거

1. Intentional zero retrieval is explicit: direct-answer/session-recall/greeting gates and explicit no-search disable web/RAG before retrieval (`main/java/com/example/lms/service/ChatWorkflow.java:2417-2430`). These turns must not become lineage failures.
2. Retrieval produces `fused`/`topDocs`; the first public count is written only after vector merging as `rag.lineage.retrievedCount` (`ChatWorkflow.java:3092-3302`, `main/java/com/example/lms/service/ChatInitialEvidencePipeline.java:43-84`). Lane outcomes are later reconstructed from `webSearch.resultState`, `webSearch.failureClass`, and vector execution rows (`ChatWorkflow.java:10673-10726`).
3. Pre-prompt filtering includes official-scope filtering, zero-network reuse of the original `fused` pool, interaction quarantine, relation expansion, dedupe and compression (`ChatWorkflow.java:3417-3545`). The detailed official filter writes integrity counters, but non-`post_compression`/`relation_followup` stage names collapse to `pre_compression` (`ChatWorkflow.java:12835-12942`).
4. Promotion converts web/vector/local candidates to citable metadata with anchor, coverage, evidence and citation gates (`main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:332-580`) and writes promotion counts/reasons (`RagEvidenceAttributionService.java:972-995`). Caller failure empties citations; citable-alias recovery may replace them (`ChatWorkflow.java:3697-3786`).
5. Prompt rendering separates background retrieval from public citation permission; only the `CITABLE EVIDENCE METADATA` block grants public markers (`main/java/com/example/lms/prompt/StandardPromptBuilder.java:229-247`, `271-304`, `581-630`). Prompt counts are mirrored before `PromptBuilder.build` (`ChatWorkflow.java:3977-4116`).
6. Verification/release can retain, filter or clear citations through subset, official-citation, unsupported/blank-answer, release-policy and claim-binding rules (`ChatWorkflow.java:5816-6180`, `6301-6369`). `visibleEvidenceMetadata` is the workflow output boundary (`ChatWorkflow.java:6301-6303`).
7. The controller freeze withdraws evidence for a missing/held/mismatched body or non-persistable encoding (`main/java/com/example/lms/api/ChatApiController.java:7125-7138`), then computes terminal lineage in `capturePublicAnswerTrace` (`ChatApiController.java:7141-7247`).

## Current implementation audit / 현재 구현 감사

### Positive state / positive 확인

- `AnswerExecutionTrace.FACTS` already allowlists `rag.lineage.firstBrokenStage`, `rag.lineage.recoveryAction`, and `rag.lineage.unattributedCombinedSubset` (`main/java/com/example/lms/dto/AnswerExecutionTrace.java:266-270`).
- The observed controller copies recovery fields, calculates `promotionGap`, writes `graphDeliveredCount`, and emits `firstBrokenStage` (`ChatApiController.java:7145-7151`, `7170-7176`, `7189-7222`).
- Verified supported-subset handling now has three explicit outcomes: retain explicit subset citations, retain a single-source citation, or withhold an unattributed combined subset (`ChatWorkflow.java:6163-6180`).
- The browser progress view already displays first broken stage and recovery action when present (`main/resources/static/js/chat-progress-view.js:836-856`).

### F1 HIGH — Six-stage taxonomy is not implemented / 6단계 분류 미완성

The nested controller classifier can emit only `PUBLIC_FREEZE`, `VERIFICATION_RELEASE`, `PRE_PROMPT_FILTER`, `PROMOTION`, or `NONE`. It never evaluates retrieval lane failure when `retrievedCount=0`, never evaluates prompt render counts, and maps `lineageMismatch`, graph loss and every final gap to `VERIFICATION_RELEASE` (`ChatApiController.java:7160-7176`, `7189-7193`). This does not satisfy the requested `(RETRIEVAL, PRE_PROMPT_FILTER, PROMOTION, PROMPT_RENDER, VERIFICATION_RELEASE, PUBLIC_FREEZE)` contract.

### F2 HIGH — Promotion loss is invisible to `silentDrop` / promotion 손실이 무음 누락 판정에서 누락

`promotionGap` is computed, but `silentDrop` is still only `promptGap || finalGap || graphEvidenceDropped || lineageMismatch` (`ChatApiController.java:7174-7188`). Therefore a total promotion failure can avoid `LINEAGE_INCOMPLETE`, the `PARTIAL_WITH_RESIDUAL_FAILURE` downgrade, and a meaningful terminal verdict.

### F3 HIGH — New labels are dropped by the public trace sanitizer / 새 라벨이 공개 트레이스 정제에서 제거됨

The controller can emit `WITHHELD_UNATTRIBUTED_SUBSET`, `prompt_evidence_not_promoted`, and `combined_subset_unattributed_withheld` (`ChatApiController.java:7197-7205`), but the legal lineage label sets allow neither that status/verdict nor those drop reasons (`AnswerExecutionTrace.java:145-152`). Since dynamic labels are strict (`AnswerExecutionTrace.java:865-868`), SSE/persistence loses the exact diagnosis.

### F4 HIGH — `promptCitableCount` can fabricate promotion success / 부풀려진 fallback

The classifier uses `prompt.citableEvidenceCount` with a promotion-count fallback (`ChatApiController.java:7170-7171`), but the public write falls back to `promptEvidenceCount` (`ChatApiController.java:7214`). Missing promotion telemetry can therefore make every prompt input look promoted. Exact zero/missing telemetry must stay distinct.

### F5 HIGH — Freeze and release boundaries are still conflated / freeze-release 경계 혼합

`policyWithheld` suppresses all upstream gap predicates and `evidenceWithdrawn` immediately selects `PUBLIC_FREEZE` (`ChatApiController.java:7172-7176`, `7189-7193`), so an earlier promotion or release break is masked. In addition, empty final evidence rewrites `DELIVERED_TO_ANSWER` to `PROMOTED_WITHHELD_AT_RELEASE` (`ChatApiController.java:7226-7229`), destroying the distinction needed to decide whether the break happened in workflow release or controller freeze.

### F6 MEDIUM — Recovery is not globally single-pass / 복구가 전역 단일 패스가 아님

Existing local recovery mechanisms include needle second-pass search, original-pool reuse, lite web→hybrid escalation, citable-alias search, draft-gap regeneration, verifier-gap search and detour cheap retry (`ChatWorkflow.java:3130-3255`, `3419-3439`, `3766-3777`, `4937-4944`, `6711-6855`, `9746-9754`, `9801-9805`, `9851-9907`, `10877-11034`). Each is locally bounded, but no run-global token proves that exactly one stage-directed action ran or that `rag.dynamic.searchCalls` increased by at most one.

### F7 MEDIUM — Graph delivery can be a false positive / GraphRAG 전달 오탐

`graphLaneDelivered` becomes true whenever `relationReasoning.status=graph_prepared` and any final citation exists (`ChatApiController.java:7179-7184`). That is not proof of a graph/KG marker in final evidence and can hide a real graph drop.

## Designed stage contract / 설계된 단계 계약

`rag.lineage.firstBrokenStage` means the first ordered hard boundary where required evidence became unavailable or unprovable. It is a lineage diagnosis, not automatically a defect: intentional policy holds still need `dropReason`, `finalAnswer.releaseReason`, and `recoveryAction` for intent. Omit the field when no hard break is proven; do not use a synthetic stage for intentional non-retrieval or confirmed-empty retrieval. Once written, keep the original trigger immutable even if recovery succeeds.

| Order | Stage | Hard-break predicate | First recovery preference |
|---:|---|---|---|
| 1 | `RETRIEVAL` | Retrieval was expected, but a required lane is missing/failed/exhausted/rejected, or raw evidence existed while post-retrieval count is zero. Confirmed empty is not broken. | Reuse another requested lane; otherwise at most one targeted lane-repair query or known-locator fetch when non-terminal and policy allows. |
| 2 | `PRE_PROMPT_FILTER` | `retrievedCount > 0`, but official/scope/quarantine/dedupe/compression/locator filtering removes all required prompt candidates. | Zero-network reuse of original `fused` pool, locator repair, or compression rollback; direct hydration of an already seen URL before any new query. |
| 3 | `PROMOTION` | Prompt candidates exist, but exact promoted citable count is zero or promotion failed/is unavailable under a required-evidence contract. | Repromote existing candidates; only a proven alias/official/release-note anchor may consume the single targeted network query. |
| 4 | `PROMPT_RENDER` | Promoted evidence exists, but citable metadata or required citation-bearing snippets are absent from the rendered prompt. | Rebuild prompt from existing citable evidence; never search the network. |
| 5 | `VERIFICATION_RELEASE` | Evidence survived rendering/promotion, but verification, claim binding, unsupported-subset or release policy removes all workflow-visible citations. | Rebind/reverify already admitted evidence, retain explicit verified subset citations, or emit an honest hold. Do not merge late unattributed evidence. |
| 6 | `PUBLIC_FREEZE` | Workflow-visible evidence exists, but final public evidence is empty or identity-invalid because the body is missing/held/mismatched/not persistable, or final markers are outside the promoted set. | Repair persistence/semantic consistency or fail closed. No network search after freeze. |

## Bounded single-pass recovery contract / 제한된 단일 패스 복구 계약

1. **Run-global token.** One answer turn may admit exactly one recovery action. The first action consumes the token; needle, lite escalation, alias, draft-gap, verifier-gap and detour paths must all check it.
2. **Zero-network first.** Prefer original-pool reuse, locator repair, repromotion, prompt rebuild, citation rebinding, or freeze repair before any network action.
3. **Network shape.** If a network action is unavoidable, it is either direct hydration of an already observed locator or one targeted query derived from the original query plus proven entity/alias/official-host anchors. Bounds: one query, `webTopK <= 4`, `enableSelfAsk=false`, `enableAnalyze=false`, maximum 2,500 ms and normal answer reserve. `retrievePublicGap` already has this primitive shape (`ChatWorkflow.java:9934-9945`) but needs the global admission token.
4. **No retry/policy fence.** No retry after 401/403/429/quota/rate-limit/provider-terminal failure; no network recovery after cancellation, explicit no-search, private/constrained query, high-risk/sensitive scope, attachment-bound scope, interaction containment, or plan/privacy prohibition.
5. **Commit/rollback.** Commit only if the same stage gate and all downstream gates pass. Otherwise restore pre-recovery lineage facts, following the existing alias repromotion rollback pattern (`ChatWorkflow.java:11017-11024`).
6. **Post-verification fence.** After verification starts, never merge late unattributed evidence silently; rebind/reverify existing evidence or withhold it. This preserves the metadata-incomplete guard in `deriveEvidenceReleaseState` (`ChatWorkflow.java:10606-10670`).
7. **Wire values.** Keep the existing legacy actions `retained_verified_subset_citations`, `retained_single_source_subset_citation`, and `withheld_combined_unattributed`; add stable actions such as `reuse_original_pool_committed`, `targeted_single_query_committed`, `repromote_existing_committed`, `prompt_rebuild_committed`, `verification_rebind_committed`, `verification_hold_unrecovered`, `freeze_repair_committed`, `freeze_fail_closed`, `skipped_policy`, and `skipped_confirmed_empty`.

## Required focused tests / 필요한 집중 검증

1. Provider failure with retrieval expected → `RETRIEVAL`; confirmed empty → no first broken stage and no retry.
2. `retrieved>0, prompt=0` → `PRE_PROMPT_FILTER`, with zero-network original-pool recovery before any network action.
3. `prompt>0, promoted=0` → `PROMOTION`, `silentDrop=true`, and public labels survive `AnswerExecutionTrace` encoding.
4. `promoted>0, renderedCitable=0` → `PROMPT_RENDER` and zero additional search calls.
5. Verification/claim-binding removal → `VERIFICATION_RELEASE`; combined unattributed subset uses the legacy or mapped recovery action.
6. Positive workflow-visible evidence but empty/mismatched controller freeze → `PUBLIC_FREEZE`; marker mismatch is also `PUBLIC_FREEZE`/`LINEAGE_MISMATCH`.
7. Whole-turn budget assertion: successful or failed recovery keeps `rag.dynamic.searchCalls` delta ≤ 1 and no needle+alias+draft+detour overlap occurs.
8. SSE, sync and owner restore expose identical `firstBrokenStage`/`recoveryAction` inside the existing 8 KiB trace budget.

## Reuse note / 재사용 메모

This wave-2 pinpoint extends, does not duplicate, the Wave 1 lineage map in `docs/ops/codex-chat-engine-20261206/workers/d06-rag-graphrag-evidence-lineage.md:5-57` and the campaign evidence-quality goals in `docs/ops/codex-chat-engine-20261206/FINAL_CAMPAIGN_REPORT.md:39-41`, `123-134`.
