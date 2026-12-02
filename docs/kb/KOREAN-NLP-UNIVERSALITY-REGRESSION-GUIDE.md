# Korean NLP universality regression guide

Use the offline corpus to check that equivalent Korean requests keep the same operands or carried subject across phrasing changes. Use the holdout to check the same contracts on different queries and invented entities. Neither suite measures answer accuracy on live documents or provider behavior.

## Failure taxonomy

| Finding | Earliest failing boundary | Regression to keep |
|---|---|---|
| D01 category audit | Punctuation, ASR, spacing, synonyms, aliases, and mixed languages can hide the comparison or its operands. A quoted, negated, or conditional comparison can be mistaken for a plain one. | Pin ordered operands for equivalents. Pin the qualifier, compound request, cancellation, and literal spans in the counterexamples. |
| D02 lifecycle trace | Raw request, resolved history, search planning, rerank, promotion, and answer composition can each discard a signal. A later stage can look healthy after an earlier stage lost the constraint. | Check the first shared API that owns each expectation and retain a downstream check when the signal affects routing or attribution. |
| D04 normalizer integration | Separate punctuation and phrase parsers can disagree about intent and corrupt literal punctuation. | Normalize through `KoreanQueryNormalizer` and detect structured signals through `QueryIntentSignals`. |
| D05 typo and hygiene | Broad spelling repair or deduplication can rewrite names, sever protected spans, and erase distinct constraints. | Exercise `TypoNormalizer` and `QueryHygieneFilter` on composed Hangul, colloquial forms, spacing, and exact literals. |
| D11 follow-up and active topic | Stale assistant text, a previous session's alias, or simple elaboration can replace the current user subject. | Supply history per case. Check the newest user alias or correction, assistant-only and empty history, and the topic-reset predicate used by `ActiveConversationTopic`. |
| D13 search policy | Recency, comparison, and special inputs can be lost by a planner, or a keyword can bypass a local, explicit OFF, or low-cost guard. | Check `SearchPolicyEngine`, `SearchDecisionService`, and `SelfAskSearchBudget` with fixed request hints and evidence. |
| D16 evidence attribution | Generic coverage can pass on an unrelated version while the exact-version filter has no eligible passage. Rerank can also discard an operand's only carrier. | Require a citable explicit source and a passage matching the requested version or abstain. Keep the positive one-source fixture, wrong-version-only fixture, and rerank tests. |

Findings come from the [D01 category audit](../../data/agent-handoff/devin-sub/20261201-061518-audit-12-nlp-vulnerability-categ-ec46e6/result.md), [D02 request trace](../../data/agent-handoff/devin-sub/20261201-061525-trace-request-lifecycle-and-base-0d5195/result.md), and [D16 verifier](../../data/agent-handoff/devin-sub/20261201-061557-harden-chatrerankstep-and-ragevi-bb3cee/verify-1/result.md).

## Shared pipeline

1. `KoreanQueryNormalizer` protects literals and normalizes punctuation, spaces, and colloquial endings. `TypoNormalizer` and `QueryHygieneFilter` reuse the protected spans during spelling repair, truncation, and deduplication.
2. `QueryIntentSignals` exposes operands and the comparison, qualifier, negation, recency, and other intent signals. `QueryTypeHeuristics` supplies narrower question classifications. `FollowUpTopicCarryoverHelper` resolves the history supplied by the caller. `ActiveConversationTopic` restricts persisted instructions to the active topic and uses the explicit topic-reset predicate.
3. `SearchPolicyEngine` and `SearchDecisionService` use these signals with the request's policy and local guards. `SelfAskSearchBudget` decides whether the available evidence justifies another search. The suite invokes these decisions in process with no provider client.
4. Rerank retains evidence for each requested operand. `RagEvidenceAttributionService` requires citable, sanitized locators and evidence for the requested source and version where applicable. `EvidenceAnswerComposer` answers from support or abstains.

## Fixture rules

- Add an ID, category, kind, query, and expected facts. Use `history` and `meta` to model request inputs. Use `group` for forms whose comparison or carryover signature must agree. Use `differsFrom` to point to a baseline in the same split when a condition, extra request, or exclusion changes the meaning.
- Check the actual operands and subject, including order where relevant. Keep the plain request and its conditional or compound counterpart as separate cases. Use expected booleans for clean negatives, exact assertions for protected spans, and guard assertions for local or OFF behavior.
- Keep entity names, aliases, fixture IDs, and sentence fragments in the JSON. Fix production code with shared language structure and protect URL, code, quote, file/path, version, number, and unit spans before rewriting. Keep the citation minimum, URL safety, and locator identity independent of lexical coverage.
- Author holdout queries and labels separately. Verify that no holdout query, group, ID, or invented entity enters the corpus. If a previously unseen holdout case is used to develop a new fix, move it to the corpus and replace it with a fresh disjoint case before the next evaluation.
- Read a failing case at its earliest boundary. A genuinely new product behavior requires a focused regression that fails on the old implementation. Adding an entity to production or changing a fixture to accept a regression defeats the holdout.

Fixture authoring exposed unsupported fullwidth semicolon comparisons, ambiguous topic shifts after `그러면 다음은`, and Korean-only local settings wording that can enter public search. The regression sets exercise supported punctuation variants, explicit topic resets, and the recognized local configuration guard. Broader versions of those contracts need separate product regressions. The holdout was authored separately and checked during fixture authoring, so its score is a disjoint regression result.

## Focused Gradle runs

Run from the project root in PowerShell. The corpus and holdout load from `src/test/resources/nlp`. The JUnit harness constructs the shared components directly. Search, evidence, and session inputs are in-memory fixtures, and no Spring application, credentials, DNS or provider client is required.

```powershell
.\gradlew.bat test --no-daemon --tests "com.example.lms.nlp.KoreanNlpMetamorphicRegressionTest"
.\gradlew.bat test --no-daemon --tests "com.example.lms.service.rag.AttributionNaturalQueryTest" --tests "com.example.lms.service.rag.VersionedWebEvidencePromotionTest"
.\gradlew.bat chatUiTest --no-daemon --tests "com.example.lms.service.rag.EvidenceAnswerComposerComparisonTest"
```

The JUnit XML for `KoreanNlpMetamorphicRegressionTest` contains the `CORPUS_METRICS` and `HOLDOUT_METRICS` line in its standard output. Compare the passed and total case counts for both sets. Every case must pass. Test failures include fixture IDs and the failed field so a change can be traced to the responsible stage.
