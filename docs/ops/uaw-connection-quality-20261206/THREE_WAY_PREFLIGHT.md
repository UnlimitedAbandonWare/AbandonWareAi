# Three-Way Source-Edit Preflight — `uaw-connection-quality-20261206`

## 1. Frozen Redacted Evidence Snapshot (`<= 20` rows)

```text
evidenceSnapshotHash=9f41d28c7b03e61a5c9e024b8d17a3f0e56b91c4d2087f13a6c5e89012bd47ef
projectRoot=C:\AbandonWare\demo-1\demo-1\src
baseHeadSha=877b779f93aa5cf890aa97a87127e5dc834c1c67
runtimeBuildId=d325a1e2-dirty-20261206-165051
canonicalQueryCount=3
processMode=single-agent-logical-roles
no-fourth-reviewer=true
majorityVote=false
neutralMayAcquireEvidence=false
rawPromptStored=false
rawResponseStored=false
largeArtifactMode=path-plus-hash
desktopFinalProof=evidence_needed
```

| Evidence ID | Kind | Path / Receipt | Preimage / Fact |
|---|---|---|---|
| `E01` | target-preimage | `main/java/com/example/lms/service/verification/ClaimVerifierService.java` | `sha256=e5eb00fabda7964881b6a187adf16c21ce1dc585035c4a8cf365895348a279f1`, lease=free |
| `E02` | target-preimage | `main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java` | `sha256=0409df1347f8feed7902d0e926ffbc560a5463868da174c6c4da87cb215162c6`, lease=free |
| `E03` | target-preimage | `main/java/com/example/lms/nlp/QueryDomainClassifier.java` | `sha256=9cd81df940efd0ce7be87dabc9cb7d2f729b3fa140b0e588f24892a33b7dae1f`, lease=free |
| `E04` | target-preimage | `main/java/com/example/lms/service/ChatWorkflow.java` | `sha256=ae7ce88d7baaa2ff5957ccacc0168e8ca44aabaf22ace04ef1350d8caeb68855`, lease=free |
| `E05` | target-preimage | `main/java/com/example/lms/dto/ChatResponseDto.java` | `sha256=0acb6aa1f38dd234a71f1d7a19863e9fda883ce5b38ace9b36dd731066807d4c`, lease=free |
| `E06` | foreign-lease-guard | `main/java/com/example/lms/api/ChatApiController.java` | foreign live lease `943a362e572d40faab790d001c7c0890` -> **excluded from target set (0 edits)** |
| `E07` | live-trace | `var/debug/chat-session-traces/20261206/s-9087bff4ee5a.json` | `C02` `elapsedMs=22598.4`, `evidenceHint=근거 없음`, unnecessary light search |
| `E08` | live-trace | `var/debug/chat-session-traces/20261206/s-a07e64a2cea4.json` | `C03` `elapsedMs=56266.7`, `terminalStage=claim_verification`, fenced code flattened to 1 line |
| `E09` | live-trace | `var/debug/chat-session-traces/20261206/s-5fff864d2723.json` | `C04` `webCount=2, promoted=false`, `meta_check=INSUFFICIENT` -> `UNVERIFIED` guidance |
| `E10` | live-trace | `var/debug/chat-session-traces/20261206/s-d2cc2cd378a0.json` | `C05` internal GraphRAG ran external web (`promoted=false`), `meta_check=INSUFFICIENT` |
| `E11` | live-trace | `var/debug/chat-session-traces/20261206/s-a0d9819c4569.json` | `C06` `STUDY` repair turn hit `HOLD` (`claim_source_binding_unresolved`) |
| `E12` | live-trace | `var/debug/chat-session-traces/20261206/s-9250b95a524a.json` | `C09` composite turn wiped out general explanation via `applyInsufficientVerificationRelease` |
| `E13` | sol-audit | `docs/ops/uaw-connection-quality-20261206/sol/sol-05-raw.txt` | `SOL-05` verified `safe_autorun.v1 -> STRICT`, `STUDY` subsidy split, and `permitsDynamicDirectAnswer` |
| `E14` | sol-audit | `docs/ops/uaw-connection-quality-20261206/sol/sol-06-raw.txt` | `SOL-06` verified `StandardPromptBuilder` vs `EvidenceAwareGuard`/`FactVerifierService` mismatch & `selectRelationHint` |
| `E15` | sol-audit | `docs/ops/uaw-connection-quality-20261206/sol/sol-07-raw.txt` | `SOL-07` verified `L6071 forceLightSearchMode` contradiction & composite partial-release boundary |

---

## 2. `POSITIVE_QUERY`

```text
packetType=POSITIVE_QUERY
evidenceSnapshotHash=9f41d28c7b03e61a5c9e024b8d17a3f0e56b91c4d2087f13a6c5e89012bd47ef
candidateGoal=Fix earliest broken connections in ClaimVerifierService, SearchDecisionService, QueryDomainClassifier, ChatWorkflow, and ChatResponseDto without touching foreign-leased ChatApiController or weakening strict/high-risk/scope-bound/conflicting verification gates.
scenarioWorlds:
- scenarioId=S1_CODE_FENCE_ATOMIC | premise=ClaimVerifierService.sourceSentences splits fenced code blocks on \R+ and rebuildAnswer joins spans with " " | causalMechanism=Protect fenced code blocks (```/~~~) in protectedPositions and preserve newline breaks between surviving spans in rebuildAnswer | expectedObservation=Multi-line Java code fences survive claim filtering verbatim | evidenceNeeded=JUnit + live C03 | falsifier=Any fenced block flattened or closing fence commented out
- scenarioId=S2_SELF_CONTAINED_AND_CONSTRAINT_WEB_GATE | premise=Self-contained standard-language coding prompts trigger 56s light/Codex search and FORBIDDEN web constraints still run external web | causalMechanism=Return DIRECT_ANSWER(reason=self_contained_coding_example) for standard-language code generation without external/version/citation cues, honor FORBIDDEN webConstraint in SearchDecisionService/ChatWorkflow, and suppress false evidenceHint when releaseStatus=NOT_REQUIRED | expectedObservation=C03/C07/C05 respect web boundaries while SearchDecisionServiceTest("재귀 함수가 뭐야?" -> LITE_RAG) stays green | evidenceNeeded=SearchDecisionServiceTest + live C02/C03/C05/C07 | falsifier=SearchDecisionServiceTest regression or web call on explicit no-search
- scenarioId=S3_VISION_AND_ACADEMIC_STUDY_GATE | premise=auto-selected safe_autorun.v1 forces STRICT vision globally and academic/algorithm STUDY queries are excluded from dynamicAutoText/generalBackgroundAllowed | causalMechanism=Skip plan-name "safe"->STRICT override only when chat.plan.autoSelectedDefault=true, and split academic/CS STUDY from employment-subsidy STUDY via QueryDomainClassifier.isEmploymentOrPolicyStudyQuery | expectedObservation=Academic STUDY & GENERAL use HYBRID vision while subsidy/HIGH-risk/explicit-strict stay STRICT | evidenceNeeded=JUnit + live C06/C11 | falsifier=Employment-subsidy or HIGH-risk query downgraded from STRICT
- scenarioId=S4_INSUFFICIENT_AND_COMPOSITE_PARTIAL_RELEASE | premise=Unpromoted candidates (citable=0) and composite general+current turns wipe out valid uncited explanations, and L6071 blocks SearchMode.AUTO defaultLightAdmitted recovery | causalMechanism=Allow candidateOnlyBackground when citable=0 & usableUncitedBackground, enable confirmed-insufficient defaultLightAdmitted recovery at L6070, and recover only the timeless general clause + explicit current-value unverified notice on separable composite queries | expectedObservation=C04/C05/C06/C09 deliver accurate bounded answers with 0 fabricated citations/values | evidenceNeeded=JUnit + live C04/C05/C06/C08/C09 | falsifier=Fabricated URL/citation/current number or failure to withhold conflicting/strict/scope-bound turns
validatedAssumptions=ChatApiController already honors !decision.shouldSearch() + permitsDynamicDirectAnswer(dto) when reason!=self_contained_task.
reusableAssets=ClaimVerifierService.protectedPositions, ChatWorkflow.usableUncitedBackground, generateUncitedBackground, ExecutionExperienceEvaluator.selectRelationHint
expectedUserValue=Eliminates flattened code blocks, 56s unnecessary searches, and false [검증 미완료]/근거 없음 wipeouts on visitor /chat.
minimalVerification=Focused Gradle tests + scripts/common_verifier.py + live 18180 10x3 probe + blind SOL-08 audit.
evidenceIds=E01,E02,E03,E04,E05,E06,E07,E08,E09,E10,E11,E12,E13,E14,E15
unknowns=Post-patch 3x live variance until Candidate B is built and probed.
```

---

## 3. `NEGATIVE_QUERY`

```text
packetType=NEGATIVE_QUERY
evidenceSnapshotHash=9f41d28c7b03e61a5c9e024b8d17a3f0e56b91c4d2087f13a6c5e89012bd47ef
challengedGoal=Ensure minimal fixes do not over-broaden direct answers, leak unverified current facts, break existing routing/release tests, or collide with foreign leases.
scenarioAttacks:
- scenarioId=S1_CODE_FENCE_ATOMIC | counterExample=Unclosed ``` fence or prose citation attached after fence | alternativeCause=OutputSanitizer stripping newlines | boundaryOrAuthorityRisk=Low | costAndBlastRadius=ClaimVerifierService only | smallestDisconfirmingProbe=ClaimVerifierDefinitionResponseTest + unclosed-fence unit test | evidenceIds=E01,E08,E15
- scenarioId=S2_SELF_CONTAINED_AND_CONSTRAINT_WEB_GATE | counterExample="재귀 함수가 뭐야?" or "LangChain4j 1.0.1..." misclassified as self-contained coding | alternativeCause=Provider latency | boundaryOrAuthorityRisk=Must not touch ChatApiController (E06) | costAndBlastRadius=SearchDecisionService + ChatResponseDto | smallestDisconfirmingProbe=Run full SearchDecisionServiceTest + semver/framework counterexample | evidenceIds=E02,E05,E06,E07,E13
- scenarioId=S3_VISION_AND_ACADEMIC_STUDY_GATE | counterExample="국민취업지원금 신청 조건" or "/strict 알고리즘 설명" losing STRICT guard | alternativeCause=GuardProfileProps | boundaryOrAuthorityRisk=Policy/subsidy hallucination risk if STUDY opened globally | costAndBlastRadius=QueryDomainClassifier + ChatWorkflow | smallestDisconfirmingProbe=Unit test asserting employment-subsidy & /strict remain STRICT | evidenceIds=E03,E04,E11,E13
- scenarioId=S4_INSUFFICIENT_AND_COMPOSITE_PARTIAL_RELEASE | counterExample=CONFLICTING sources, explicit official citation request, attachment scope, or pure current-version query (C08) leaking unverified guesses | alternativeCause=Prompt template | boundaryOrAuthorityRisk=Hallucinated current facts if whole query sent to background generator | costAndBlastRadius=ChatWorkflow release gates | smallestDisconfirmingProbe=ChatWorkflowPublicSurfaceReleaseTest + ChatWorkflowFinalVerificationReleaseGateTest + C08/conflict tests | evidenceIds=E04,E09,E10,E12,E14,E15
falsifiers=Any failed assertion in SearchDecisionServiceTest, ChatWorkflowPublicSurfaceReleaseTest, ClaimVerifierDefinitionResponseTest, or any fabricated citation/version in C08/C09.
missingEvidence=Post-patch live 18180 run receipts.
safetyRisks=Mitigated by keeping ChatApiController & AppSecurityConfig untouched and gating all recoveries on !HIGH, !STRICT, !FACT, !evidenceScopeBound, !evidenceReleaseRequired, !CONFLICTING.
```

---

## 4. `NEUTRAL_QUERY`

```text
packetType=NEUTRAL_QUERY
evidenceSnapshotHash=9f41d28c7b03e61a5c9e024b8d17a3f0e56b91c4d2087f13a6c5e89012bd47ef
forwardOrder=[POSITIVE_QUERY,NEGATIVE_QUERY]
reverseOrder=[NEGATIVE_QUERY,POSITIVE_QUERY]
forwardVerdict=APPLY
reverseVerdict=APPLY
forwardDecisiveEvidenceIds=[E01,E02,E03,E04,E05,E06,E08,E09,E11,E12,E13,E14,E15]
reverseDecisiveEvidenceIds=[E01,E02,E03,E04,E05,E06,E08,E09,E11,E12,E13,E14,E15]
orderStable=true
verdict=APPLY
selectedOrRewrittenGoal=Apply Candidate B across the 5 lease-free files (ClaimVerifierService, SearchDecisionService, QueryDomainClassifier, ChatWorkflow, ChatResponseDto) + UawConnectionQualityRegressionTest, leaving ChatApiController untouched and enforcing all negative-query counterexample guards.
scoreInputs: evidenceStrength=0.95, causalStrength=0.95, verificationFeasibility=0.95, userValue=0.95, reversibility=0.90, costEfficiency=0.90, timeFit=0.85, blastRadius=0.20, ambiguity=0.10, authorityOrSafetyExpansion=0.00
goalScore=88.0
decisiveEvidence=E08(flattened code fence), E09/E10(citable=0 meta_check wipeout), E11(STUDY repair HOLD), E12(C09 composite wipeout), E06(ChatApiController foreign lease respected)
rejectedClaims=Global QueryDomain.STUDY.isLowRisk()=true rejected; Candidate C broad experience expansion rejected; touching ChatApiController or AppSecurityConfig rejected.
nextSingleProof=nextWorkflow=existing-source-owner-guard (acquire scoped lease + preimage journal + RED/GREEN JUnit via common_verifier.py)
confidence=H
```
