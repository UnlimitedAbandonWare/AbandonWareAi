---
name: demo1-rag-strategy-orchestration
description: "Use when designing or patching demo-1 RAG strategies: MoE, Self-Ask, Hypernova · RAG 전략"
---

# Demo1 RAG Strategy Orchestration

## Strategy Rules

- Treat strategy modes as parameterized orchestration over existing components, not new parallel implementations.
- Keep final prompt construction outside strategy modules. Strategy modules prepare `PromptContext` evidence lists; `PromptBuilder.build(ctx)` owns prompt text.
- Preserve session/request propagation through every search, rerank, model, and trace call.
- Keep every high-power mode fail-soft. If a booster fails, return to the regular RAG path with a trace reason.
- Do not widen source roots. Patch `main/java` and `main/resources` unless Gradle evidence proves another active owner.
- Keep Plan DSL changes declarative. Prefer modifying existing `plans/*.yaml` and existing loaders over adding a new Java switchboard.

## Workflow

1. Identify the requested mode: safe, AP1/AP3/AP9, Brave, RuleBreak, FullScale, Hypernova, Side Train, Zero-100, prediction tree, thumbnail, or custom.
2. Read `references/strategy-map.md` to map the concept to concrete files.
3. Locate the current chain entrypoint in the confirmed root sourceSets (`main/java`, `main/resources`); search only the relevant package/files. `:app` is empty, so legacy `app/src/main/java_clean` is reference-only. Read `docs/agents-rules/DEMO1-LOCAL-FIRST-RAG.md` before adopting a parallel GraphHybrid, sampling/mode, or standard-memory change.
4. Change the narrowest owner:
   - Plan shape: `main/resources/plans/*.yaml`
   - Branch generation: existing Self-Ask/query planner classes
   - Search expansion: existing QueryBurst/ExtremeZ handlers
   - Context compression: existing Overdrive/Anchor classes
   - Fusion/rerank: existing RRF, GRANDAS, DPP, Cross-Encoder, calibrator classes
5. Add or update trace keys only with redacted, stable names. Do not log raw query, snippets, keys, or owner tokens.
6. Verify the changed boundary with its focused root test and current source/test hashes. A separate probe or UnifiedRAG test does not prove main `/chat` wiring; use live endpoints only when explicitly authorized. Pending/zero-test output is not PASS.

## Guardrails

- High-recall modes may increase K, branch count, or timeout only under explicit policy and budget gates.
- RuleBreak and FullScale must include audit metadata and user-visible mode notice if results leave normal policy.
- Brave and FullScale should strengthen CitationGate/FinalSigmoid thresholds rather than relaxing final answer safety.
- Hypernova score amplifiers must clamp outputs with existing Bode/tanh/math clamp utilities.

