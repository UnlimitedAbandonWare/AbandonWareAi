# W2-D09 — RAG Supported-Subset Citation Preservation Audit

Date: 2026-12-06  
Mode: static read-only audit/specification; no product source edited; Gradle NOT_RUN because the dispatch write boundary does not allow build outputs.  
Machine-readable findings: `var/codex-chat-poc/wave2/w2-d09-rag-subset-citation-recovery/findings.json`.

## 결론 / Executive verdict

**현재 트리의 부분 복구 로직은 아직 안전한 인용 보존 계약을 만족하지 못합니다.** `verification_supported_subset`의 explicit-citation 회복 가지는 구조적으로 도달 불가능하고, single-source 추론은 claim-source 증명으로 부족하며, `verification_cited_supported_subset`는 whole-body equality 때문에 유효한 인용까지 한 번에 버릴 수 있습니다.

**English:** The current tree contains a partial recovery attempt, but it is not yet a sound safe-retention contract. Citations may be retained only when the final rendered claim spans were verified against the exact promoted passages, or when they are deterministic verbatim quotations from one admitted source. A combined-evidence partial verdict alone must never restore citations.

Wave-1 context is reused, not duplicated: promotion/release lineage is summarized in `docs/ops/codex-chat-engine-20261206/workers/d06-rag-graphrag-evidence-lineage.md:14-18`, exact drop points in `:28-42`, and the metadata/body-citation distinction in `:50-51`.

## Audited flow / 감사한 흐름

1. Promotion builds WEB/VECTOR/LOCAL_DOC candidates, applies coverage/citation gates, and promotes only filtered candidates with citable locators (`RagEvidenceAttributionService.java:332-345`, `:400-533`, `:555-570`).
2. Promotion metadata proves locator authority, not claim support. Public URLs are sanitized (`RagEvidenceAttributionService.java:1827-1889`), while promoted evidence requires a citable locator (`RagEvidenceAttributionService.java:243-267`).
3. ChatWorkflow builds `verifierWebSources` only for unambiguous marker/url pairs and stores the exact excerpt included in verifier evidence (`ChatWorkflow.java:8201-8248`, `:8270-8279`, `:8286-8305`).
4. If exact ordinary citations are not accepted, the legacy partial path strips promoted WEB citations before release (`ChatWorkflow.java:5835-5839`). The release gate then accepts `verification_supported_subset` only for an unattributed body (`ChatWorkflow.java:12499-12507`, `:12592-12602`).
5. A safer exact lane already exists: `verifyOrdinaryWebSubset` reaches `verifyOrdinaryAttributedSubset`, whose `ORDINARY_REBINDING` mode judges each claim against its own exact cited passage (`FactVerifierService.java:453-463`, `:3037-3064`; `ClaimVerifierService.java:190-194`, `:587-600`).
6. The controller now classifies an explicit unattributed combined subset as `WITHHELD_UNATTRIBUTED_SUBSET` instead of `FINAL_EVIDENCE_GAP` (`ChatApiController.java:7172-7210`).

## Confirmed findings / 확인된 findings

### D09-F1 — HIGH: explicit-citation recovery is unreachable on the legacy subset path

`detachVerifiedSubsetWebCitations` removes exact citations before the gate (`ChatWorkflow.java:5835-5839`, `:12578-12590`). `hasUnattributedVerifiedSubsetBody` rejects evidence markers, markdown links, reference definitions, and raw HTTP URLs (`ChatWorkflow.java:12592-12602`). Nevertheless the later recovery branch searches the already unattributed `out` for inline citations (`ChatWorkflow.java:6163-6170`). Therefore `retained_verified_subset_citations` cannot occur for the intended `verification_supported_subset` path.

### D09-F2 — HIGH: single-source inference is not a sufficient proof

The fallback keeps metadata when `currentCitable.size()==1` and `topDocs+vectorDocs==1` (`ChatWorkflow.java:6171-6174`). That is not the verifier admission set: verifier evidence can include local documents and memory (`ChatWorkflow.java:8183-8191`), while source admission has separate ambiguity and excerpt rules (`ChatWorkflow.java:8201-8248`, `:8286-8305`). The branch also does not require a visible inline citation or per-span verdict. It can suppress the final gap without proving claim-local support.

### D09-F3 — HIGH: exact cited-subset retention is still brittle and all-or-nothing

The exact lane first filters inline marker/url pairs (`ChatWorkflow.java:5851-5853`) and releases `verification_cited_supported_subset` (`ChatWorkflow.java:5875-5879`). After postprocessing, however, retention requires the entire rendered body to equal the pre-release body or its whole-body sanitizer rendering (`ChatWorkflow.java:6267-6274`, `:8160-8180`). `FinalAnswerPostProcessor` can remove or inert unbound citation syntax (`FinalAnswerPostProcessor.java:72-75`, `:224-265`). One unrelated cleanup can therefore wipe every otherwise valid citation and downgrade the answer to `verification_insufficient`.

### D09-F4 — MEDIUM: positive lineage does not prove visible claim-bound citations

The controller final-gap check is count-based, and `hasUnlinkedFinalEvidence` compares final markers to promoted markers (`ChatApiController.java:7172-7210`, `:7250-7270`). It does not prove exact in-body markdown, locator equality, or claim-level support. Wave-1 already warned that rendered metadata and body citation use require separate checks (`d06-rag-graphrag-evidence-lineage.md:50-51`).

### D09-F5 — MEDIUM: promotion is necessary, not sufficient

Promotion gate success and URL sanitation are admission authority only (`RagEvidenceAttributionService.java:555-570`, `:1827-1889`). Safe retention additionally requires exact passage binding and a positive per-span verification verdict, or a deterministic verbatim quotation path. Simply stopping `citableEvidence = List.of()` would be unsafe.

## Safe citation-retention specification / 안전한 인용 보존 계약

1. **Admissible evidence:** WEB only; no attachment; unique `W[1-9][0-9]{0,3}` marker; nonblank sanitized public source; exact marker/url pair unambiguously present in `verifierWebSources`; compressed/ambiguous passages are ineligible unless exact retained-passage identity is proven.
2. **Admissible claim spans:** use the verifier-produced supported subset, not the original draft. Every retained factual span must carry exact inline `[marker](promotedSource)` citations. Bare markers, reference links, HTML, images, fenced code, unbound URLs, or citation-only lines are ineligible.
3. **Verification requirement:** use `verifyOrdinaryWebSubset`/`verifyOrdinaryAttributedSubset` or an equivalent exact per-span verifier. Require known outcome, no release block, and an accepted retained subset. Do not promote `verification_supported_subset` to a cited release by after-the-fact marker inspection.
4. **Combined partials:** if exact verification is unavailable, keep the answer uncited and classify it as `WITHHELD_UNATTRIBUTED_SUBSET`; do not call it a silent retrieval drop and do not fabricate citations.
5. **Postprocess comparison:** replace whole-body equality with span-level compatibility. Allow only deterministic non-semantic cleanup: whitespace normalization, sanitizer diagnostic removal, and removal/inerting of unbound citation syntax that leaves factual text unchanged.
6. **Semantic fence:** numbers, entities, negation, dates, quantities, qualifiers, ordering, and citation destinations must be unchanged. A new or altered rendered span gets no citation; if the exact-subset release requires whole-subset integrity, fail closed.
7. **Retention intersection:** retain only final rendered exact inline citations that intersect promoted metadata by both marker and normalized locator. Do not retain metadata for a marker absent from the rendered body except in a documented single-source verbatim quotation whose UI explicitly renders the source.
8. **Release consistency:** use `verification_cited_supported_subset` only when at least one citation survives all checks. Keep one consistent evidence snapshot in visible metadata and release-decision evidence.
9. **Telemetry:** record retained/dropped marker hashes and counts, drop reasons, pre/post postprocess citation counts, comparison mode, and `recoveryAction=retained_exact_subset_citations` or `withheld_combined_unattributed`.
10. **Terminal lineage:** distinguish metadata-only positive evidence from exact in-body claim-bound citations before awarding a fully verified lineage verdict.

## Implementation seams / 구현 seam

- `ChatWorkflow.java:5835-5853`: choose exact-attributed verification before detach; never detach citations already verified per span.
- `ChatWorkflow.java:5875-5879`: carry the retained evidence snapshot in the cited-subset release.
- `ChatWorkflow.java:6163-6180`: replace unreachable explicit recovery and count-only single-source inference with precomputed exact-retention results.
- `ChatWorkflow.java:6267-6274` and `:8160-8180`: replace whole-body equality with span-level compatibility and partial retention/drop receipts.
- `FactVerifierService.java:2498-2511` and `:3037-3064`: reuse the existing exact-citation verifier rather than adding a parallel judge.
- `RagEvidenceAttributionService.java:555-570`, `:1827-1889`: keep promotion/sanitation as admission authority; do not move claim-support proof into promotion.

## Required regression tests / 필요한 회귀 테스트

1. Exact cited subset survives sanitizer-only diagnostic removal and final public evidence remains positive.
2. One unbound extra citation cleaned by postprocessing does not wipe unrelated valid exactly verified citations.
3. Combined multi-source partial without exact verification remains uncited and becomes `WITHHELD_UNATTRIBUTED_SUBSET`, not `FINAL_EVIDENCE_GAP`.
4. Single promoted source plus memory/local verifier context is not retained by count-only inference.
5. Marker/url mismatch, duplicate marker, ambiguous same-locator passages, altered fact, or new postprocess sentence yields no retained citation.
6. Controller lineage distinguishes metadata-only evidence from exact in-body claim-bound citations.

Existing partial coverage inspected read-only: `ChatWorkflowFinalVerificationReleaseGateTest.java:93-104` covers sanitizer-only exact retention; `:502-524` covers legacy detach/strict behavior; `FactVerifierFollowUpRecoveryTest.java:530-592` covers helper behavior in recovery cases. These tests do not cover the span-level postprocess compatibility contract above.
