## 1. finding
task_received=SELFASK-TRIAD-C6308ED5

**Yes. Conditional Self-Ask already has an axis-count control under PromptPose, and `ER` already maps to `alias_synonym` and `RELAXED`.** The smallest Java change is to carry the existing count through the weighted planner path. The current planner selects all three axes when weights are present and clamps the unweighted path to at least one axis. The operational gates can already skip Self-Ask entirely.

For the wider integration, preserve the existing owners. Use the Java Jev runtime for structured judgment and pre-dispatch USD admission, retain the Python developer-tool ledger under its own policy, and use the FailurePattern JSONL producer as the input to one alert consumer. Treat OpenAI access, credit-backed spend, and verified free-token eligibility as distinct evidence. The sampled sources give no reason to add JavaScript policy.

Task `homepage-synergy-jev-selfask-20261207` · role `selfask_aliaser` · read-only packet paths plus direct callers and writers · original owner/session/message/run/sourceID unknown.

## 2. evidence

Working-tree source sampled beginning `2026-12-07T03:25:31Z`, HEAD `8d8b2c8f91f3`. The observations below come from line-numbered source reads.

| Area | Observed lineage |
|---|---|
| **Self-Ask** | `main/java/com/example/lms/prompt/pose/PromptPoseApplicationAspect.java:103` writes `expand.selfAsk.count` and derives `selfask.enabled` from count > 0. `main/java/com/example/lms/service/rag/SelfAskPlanner.java:172` returns `3` for nonempty weights and otherwise floors the count at `1`. The same planner maps ER to `alias_synonym` and `RELAXED` at `:559` and `:567`. `main/java/com/example/lms/service/rag/SelfAskWebSearchRetriever.java:992` passes weights, while `main/java/com/example/lms/service/rag/orchestrator/UnifiedRagOrchestrator.java:684` calls the unweighted overload. `main/java/com/example/lms/service/rag/handler/JevRetrievalGateHandler.java:164` can set `enableSelfAsk=false`, which `main/java/com/example/lms/service/rag/handler/OrchestrationGate.java:32` honors alongside other vetoes. |
| **Jev judgment and USD** | `main/java/com/example/lms/assist/JevEvaluationRuntime.java:442` requires schema validity and a configured threshold and suppresses acceptance in shadow mode. `main/java/com/example/lms/assist/JevChoiceAdvisor.java:52` calls the probability raw and uncalibrated. The Java runtime’s UTC call counter is JVM-local and reset on restart (`main/java/com/example/lms/assist/JevEvaluationRuntime.java:31`). The Python gate reads KST ledger totals before sending (`scripts/apikit/jev_ledger.py:210`), and its provider appends after sending (`scripts/apikit/providers/jev.py:74`, `:108`). A separate Java USD control already exists under `RoutingInvocation.reservedUsd`, with a synchronized per-run cap (`main/java/com/example/lms/routing/RoutingInvocation.java:99`, `:133`). These controls leave atomic, restart-safe USD admission unproven. |
| **OpenAI access and billing** | `main/java/com/example/lms/llm/OpenAiModelSelectionPolicy.java:27` controls remote model selection using key usability or an explicit setting. `scripts/apikit/providers/openai.py:1` calls `/v1/models` a free *check* and treats `/v1/responses` as the paid step. Neither establishes account-specific credit balance or free-token eligibility. |
| **FailurePattern alerting** | `main/java/ai/abandonware/nova/orch/failpattern/FailurePatternKind.java:8` defines **seven** kinds. The orchestrator writes events at `main/java/ai/abandonware/nova/orch/failpattern/FailurePatternOrchestrator.java:119`. The Python scanner normalizes selected events and hashes provider, name, reason, status, and minute at `scripts/dot_api_fail_reporter.py:128` and `:147`. The reason can include message text, so wording changes can split deduplication. The reporter’s `:10` docstring names a direct Java DOT writer, but the sampled writer at `main/java/ai/abandonware/nova/orch/failpattern/FailurePatternJsonlWriter.java:34` appends JSONL, and a bounded Java symbol search found no `appendApiFailDotFeed`. |

## 3. uncertainty

The weighted planner branch proves how it selects axes once called. The upstream skip gates can still produce zero axes, so the source read does not establish a product-wide zero-axis regression. The developer ledger also has a historical cutoff at `scripts/apikit/jev_ledger.py:47`, enforced at `:225`; current developer-tool admission is unverified. The canonical list of 13 failure types, Telegram delivery and replay behavior, and official account-specific OpenAI billing evidence remain gaps. Runtime, provider, and Telegram checks were `NOT_RUN`. The requested handoff reference was deleted in the working tree, so I used its tracked HEAD version.

## 4. recommended next check

The read-only PowerShell source assertion passed with exit `0` and returned `weighted_selects_3=True`, `pose_floor_1=True`, and `er_alias_relaxed=True`. `Get-FileHash -Algorithm SHA256` bound that check to planner source `C39FD8C91E95285F2BFE55BEF8F5B2C85D847B03AA0E0627A4684B9F59C32C83`.

Run one offline fake-router planner test with the same weighted ER-first request and explicit counts `0`, `1`, `2`, and `3`. Expect zero dispatches at `0`, ER alone at `1`, and exactly the top two or three axes for the remaining cases. This distinguishes an upstream skip from a planner that honors the count. Behavioral test `NOT_RUN`.

stance: SUPPORT  
evidence_tier: T2
