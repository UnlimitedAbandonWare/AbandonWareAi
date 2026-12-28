---
name: conversation-quality-review
description: 'Evaluate multi-turn AbandonWareAi chat replies across 10 quality dimensions without brittle reference-text matching.'
---

# Conversation Quality Review

Evaluate virtual-user conversation bundles (`scripts/virtual_chat/quality_evaluator.py`) across all 10 dimensions:
1. Question Intent (`intent`)
2. Naturalness (`naturalness`)
3. Context Continuity & Isolation (`context_continuity`)
4. Factual & Numerical Accuracy (`accuracy`)
5. Search Appropriateness (`search_appropriateness`)
6. Evidence Reliability & Citation Survival (`evidence_reliability`)
7. RAG / BM25+Vector Utilization (`rag_utilization`)
8. GraphRAG Utilization (`graphrag_utilization`)
9. Requested vs Observed Model Routing (`model_routing`)
10. Cancel / Error Recovery (`error_recovery`)

## Grading Policy

Reuse the graded bundle. For a search or citation failure follow [the same request trace](../rag-evidence-tracer/SKILL.md). For another reproduced failure send [one defect handoff](../codex-defect-handoff/SKILL.md). Compare a verified PASS with the candidate through [conversation regression](../conversation-regression/SKILL.md). Skip unrelated stages.

Use `awx.virtual-chat-eval.v2` for both arms. Check each requested action against the visible answer. A short acknowledgment can fully answer a greeting. Reject negated results, echoed questions and guidance without the requested substance. Grade justified refusals separately. Verify current-turn binding and observed model.

Count full abstentions over answerable turns and omissions over turns with multiple answerable items. Preserve both release status and reason. Recheck with `python -B scripts/test_virtual_chat_quality_gate.py` after intent, rendering or evidence changes.

- Never require identical wording to a reference model; evaluate meaning, factual accuracy, constraints, and trace grounding.
- Reference answers can themselves be wrong: `referenceComparison` checks objective required facts independently.
- Pair this skill with `demo1-test-model-policy` (`check` for `SILENT_FALLBACK` / `LOCAL_BEFORE_CUTOFF`).
