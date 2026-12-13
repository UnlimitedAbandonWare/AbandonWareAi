# D05 — notebook and evaluation/ensemble branch inspection

Inspection date: 2026-12-13 KST. Mode: read-only Git inspection only; no product/script edits, no secrets, no builds or tests executed.

## Verdict

1. The four `agent/notebook/*` branches have **no unmerged content** in current `HEAD`.
2. `codex/evaluation-integrity-baseline` is **materially present** in current `HEAD`: no file from its branch diff is absent; core evaluation/integrity classes and tests are either byte-identical or evolved.
3. `codex/runtime-ensemble-observability-20260803`, `codex/stuff3-atomic-verify`, and `codex/s7-postprocess-integration` all point to the same tip `08653a4208ba45c8fa0bfd34e32c905d1ddd268a`. Most ensemble/postprocess fixes are present or superseded in `HEAD`.
4. One definite unmerged behavioral delta remains: the branch's bounded stochastic pill mapping (`0.85/0.80`, `0.90/0.82`, `1.10/0.85`, `1.10/0.95`) is not in `HEAD`; `HEAD` still pins the older `0.20/0.30`, `0.55/0.60`, `1.10/0.85`, `1.40/0.95` mapping. Runtime impact is narrowed by current creative/three-role routing, so this is a source/test restoration candidate, not a verified live-user defect.
5. Three branch test files absent from `HEAD` are **not accidentally unmerged**. They existed in `HEAD` history and were deliberately deleted on 2026-12-01 in commits documented as verified dead-legacy cleanup. They should not be resurrected wholesale; any needed coverage should be rewritten against current behavior.
6. The `KAKAO_PUSH` scope addition is obsolete as a restoration candidate because the active `HEAD` tree no longer contains the Kakao push tool or any `kakao.push` reference under `main/java` or `src/test/java`.

## Branch topology evidence

Current `HEAD` is `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76` on `codex/owned-runtime-browser-restart` (`python -B scripts/codex_git_inspect.py head-rev --json -> exit 0`). The brief base commit verifies to the same SHA (`git rev-parse --verify 7491f893ca8cbe4bb1ef1809d7820bb7f715ab76 -> exit 0`).

| Ref | Tip | Relation to HEAD | Evidence |
|---|---|---|---|
| `agent/notebook/autoconsume-consumer` | `b6ec55d147f7ea4b5296e095b6f052811e1da42a` | ancestor of HEAD; `HEAD..branch` empty | `merge-base --is-ancestor -> exit 0`; `rev-list --left-right --count HEAD...branch` = `893	0` |
| `agent/notebook/desktop-tooling-auto-intake` | same | ancestor of HEAD; no unmerged commits | same command batch -> exit 0 |
| `agent/notebook/dynamic-rag-robust-evolution` | same | ancestor of HEAD; no unmerged commits | same command batch -> exit 0 |
| `agent/notebook/stochastic-tool-lab` | same | ancestor of HEAD; no unmerged commits | same command batch -> exit 0 |
| `codex/evaluation-integrity-baseline` | `8e87554ebf7099ab12613722bb691d1bdf9c7983` | not ancestor; one branch-side commit | merge-base `bb7710e9422be6affb513c889b8c5f8bb38840b8`; count = `900	1` |
| `codex/runtime-ensemble-observability-20260803` | `08653a4208ba45c8fa0bfd34e32c905d1ddd268a` | not ancestor; nine branch-side commits | count = `900	9` |
| `codex/stuff3-atomic-verify` | same tip | same topology | count = `900	9` |
| `codex/s7-postprocess-integration` | same tip | same topology | count = `900	9` |

Branch-side commit sequence for the shared ensemble tip (`git log --reverse HEAD..codex/runtime-ensemble-observability-20260803 -> exit 0`):

1. `8e87554e fix: pin evaluation integrity source closure`
2. `61dfc948 test: pin ensemble postprocess call contracts`
3. `dd50310a test: complete ensemble postprocess cardinality contracts`
4. `d5ed4878 test: scope reference sampling cardinality`
5. `567205db test: pin dual reference sampling call chain`
6. `cdc9afea feat: add cohesive ensemble postprocess units`
7. `e0baa694 fix: narrow ensemble postprocess transplant scope`
8. `ade8963d fix: make final answer ownership deterministic`
9. `08653a42 docs: record task 3 compile comparison`

`git cherry HEAD <branch>` marks all nine as `+` (no identical patch-id in HEAD), but patch-id is only a weak signal here because HEAD contains later cherry-picked/evolved versions. Blob and content comparison were therefore used instead.

## Content comparison

Normalized blob comparison command batch exited 0.

| Branch diff | Exact same in HEAD | Same ignoring trailing whitespace | Diverged/evolved | Missing in HEAD |
|---|---:|---:|---:|---:|
| evaluation baseline, 47 files | 25 | 11 | 11 | 0 |
| shared ensemble tip, 77 files | 30 | 11 | 32 | 4 |

The four missing paths in the shared ensemble comparison are `.superpowers/sdd/task-3-report.md` plus three tests discussed below. No product source file is absent from HEAD.

Examples of present/evolved branch content:

- Baseline evaluation/integrity implementations are byte-identical in HEAD for `DualHypothesisEvidenceScorer.java`, `EnsembleEvidenceMatrix.java`, `EvaluationIntegrityPostProcessor.java`, `InteractionEvidencePolicy.java`, the counter-evidence tool implementations, and their added tests (25 exact matches in the baseline comparison).
- `HEAD:main/java/com/example/lms/service/postprocess/FinalAnswerPostProcessor.java:379-410` retains the branch's memory-deny policy (`write_disabled`, `verification_outcome_unknown`, `verification_not_accepted`, policy/creative/fallback/weak denies, sanitizer fallback), while `HEAD:main/java/com/example/lms/service/postprocess/FinalAnswerPostProcessor.java:47-102` is a larger evolved postprocess boundary with answer-contract and citation handling.
- `HEAD:main/java/com/example/lms/prompt/StandardPromptBuilder.java:125-133` contains the branch's `noStructuredEvidence` prompt-boundary guard; `HEAD:main/java/com/example/lms/prompt/StandardPromptBuilder.java:482-490` contains escaped candidate markers and the untrusted-hypothesis header.
- `HEAD:main/java/com/example/lms/ensemble/EnsembleFinalAnswerService.java:84-95` routes refinement through three-role, legacy creative, or dual-hypothesis sampling; `HEAD:main/java/com/example/lms/ensemble/EnsembleJudgeService.java:190-263` retains hypothesis-set validation, judge bounded settings, structural validation, and fail-closed behavior with later observability additions.
- `HEAD:main/java/com/example/lms/trace/TraceContext.java` is not missing the branch budget feature; it evolved from raw `deadlineNanos` to the immutable `TimeBudget` API (`git diff codex/evaluation-integrity-baseline HEAD -- main/java/com/example/lms/trace/TraceContext.java -> exit 0`).
- `HEAD:main/java/com/example/lms/service/rag/graph/BrainStateChatWorkflowAspect.java` is a later design: it no longer uses the branch's post-return capture guard, but capture is explicitly finalized/approved through `captureFinalized` and `memoryApproved` (`main/java/com/example/lms/service/rag/graph/BrainStateChatWorkflowAspect.java:61-75`).

## Definite unmerged behavioral delta: stochastic pill mapping

Branch evidence:

- `codex/runtime-ensemble-observability-20260803:main/java/com/example/lms/ensemble/StochasticParamSampler.java:55-58` maps compositions to `0.85/0.80` for caffeine 3, `0.90/0.82` for caffeine 2, `1.10/0.85` for caffeine 1, and `1.10/0.95` for caffeine 0.
- `codex/runtime-ensemble-observability-20260803:src/test/java/com/example/lms/ensemble/StochasticParamSamplerTest.java:50-53` pins exactly those values.
- The change originated in `cdc9afea feat: add cohesive ensemble postprocess units` (`git log <base>..<branch> -S"0.85d, 0.80d" -- main/java/com/example/lms/ensemble/StochasticParamSampler.java -> exit 0`).

HEAD evidence:

- `HEAD:main/java/com/example/lms/ensemble/StochasticParamSampler.java:240-243` still returns `0.20/0.30`, `0.55/0.60`, `1.10/0.85`, `1.40/0.95`.
- `HEAD:src/test/java/com/example/lms/ensemble/StochasticParamSamplerTest.java:171-174` explicitly expects the old values.
- `HEAD:main/java/com/example/lms/ensemble/DiverseSamplingOrchestrator.java:491-505` clamps stochastic output to `temperature 0.85..1.10` and `topP 0.80..0.95`. With the old mapping, both caffeine 3 and caffeine 2 collapse to `0.85/0.80` after clamping; the branch intended caffeine 2 to remain distinct at `0.90/0.82`.

Impact boundary:

- `HEAD:main/java/com/example/lms/ensemble/DiverseSamplingOrchestrator.java:378-384` still exposes legacy triad sampling as the public default `sample(...)` contract, and `HEAD:main/java/com/example/lms/ensemble/EnsembleFinalAnswerService.java:88-91` can select that legacy path for the creative-triad branch.
- However, `HEAD:main/java/com/example/lms/ensemble/DiverseSamplingOrchestrator.java:490-505` can bypass the stochastic draw when a creative profile is present, and the alternative three-role/dual lanes do not use this draw. Therefore the delta is definitely absent in source/tests, but live reachability and priority need a focused current-runtime test before restoration.

## Absent tests are documented dead-legacy deletions, not unmerged omissions

The three missing test files and their HEAD-history deletion evidence:

| Branch test absent in HEAD | HEAD deletion commit | Evidence |
|---|---|---|
| `src/test/java/com/example/lms/ensemble/EnsembleComponentWiringContextTest.java` | `d5cbcb0f` | commit message: verified intentional deletion classified as `DEAD_LEGACY_CODE`; isolated compileJava/compileTestJava PASS and live reference scan 0 active callers; 98-line deletion (`git show d5cbcb0f -- <path> -> exit 0`) |
| `src/test/java/com/example/lms/service/ChatWorkflowPostOrchestrationPromptBoundaryTest.java` | `9fb86264` | same dead-legacy verification message; 324-line deletion (`git show 9fb86264 -- <path> -> exit 0`) |
| `src/test/java/com/example/lms/service/postprocess/FinalAnswerPostprocessIntegrityContractTest.java` | `80d301be` | same dead-legacy verification message; 216-line deletion (`git show 80d301be -- <path> -> exit 0`) |

Independent adverse evidence also exists for the contract test: `data/agent-queue/codex-quality-q1.md:23` records that `FinalAnswerPostprocessIntegrityContractTest:59` used an absent factory anchor and that the source probe reproduced mismatch with valid constructor ordering (`actual508 FAILED1`).

Current HEAD has broader behavioral coverage elsewhere, for example `src/test/java/com/example/lms/service/ChatWorkflowFinalVerificationReleaseGateTest.java` and `src/test/java/com/example/lms/service/FinalVerifierRuntimeContractTest.java`, but there is no one-to-one replacement for every brittle source-text assertion in the deleted files. Recommendation: do not restore those files as-is; if coverage is desired, write focused current-behavior tests for the specific gap.

## Obsolete or non-restoration candidate

`codex/evaluation-integrity-baseline:main/java/com/abandonware/ai/agent/tool/ToolScope.java:17` adds `KAKAO_PUSH("kakao.push")`. In the branch, `KakaoPushTool` references it. In current HEAD, `git grep -n "KAKAO_PUSH\|kakao\.push" HEAD -- main/java src/test/java` exits 1 with no matches. Because the active Kakao push tool path is absent/retired in HEAD, the missing enum value is obsolete unless a separate Kakao-tool restoration is approved.

## Final classification

- `agent/notebook/*`: **nothing missing**.
- Evaluation integrity baseline: **no missing file or test detected**; content is present or evolved.
- Shared ensemble/postprocess branches: **one source/test delta missing** — stochastic pill mapping cardinality. Confirm current reachability, then either restore the branch mapping and test expectations or record an explicit superseding decision.
- Deleted legacy tests: **absent intentionally**; do not treat as unmerged restoration candidates without a fresh behavioral coverage gap.
