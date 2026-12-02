---
name: demo1-domain-router-shadow
description: >-
  Use this when adding or evaluating domain/meta-prompt routing (e.g. Jev domain
  prompts) in demo-1 chat: decide self vs Devin by difficulty, keep routing soft
  and shadow-first, and judge promotion from an offline eval.
---
# Domain router, shadow first

1. **Difficulty gate.** Grok Bot builds only new, reversible assets: the domain prototype YAML, the offline eval script, and golden-set labels. Anything that touches the ChatWorkflow hot path, Spring beans, or live verification goes to a Devin brief through the standard pipeline (brief_new, brief_lint PASS, CopyFromBox, Downloads sha MATCH). If the self part starts looking shoddy, stop and move it into the brief.
2. **Design rules.** Use soft boost, never hard routing. Thresholds: top ≥0.80 with margin ≥0.15 means single domain, 0.50–0.80 means blend, below 0.50 means general. A low evidence score or a domain disagreement marks ANSWER_HEDGED as a candidate only. Embedding failure or a timeout over 300 ms falls back to general without throwing. The Display path is always off. Reuse the existing embedding bean, add no new provider, and keep LangChain4j pinned.
3. **Shadow mode.** Log only ([AWX][domain-router] plus var/domain-router/shadow.jsonl), and keep the answer path byte-identical. Cache centroids and recompute only when the YAML sha changes.
4. **Eval.** Label at least 30 real golden questions by domain. Report accuracy, the share routed to general, and the misroute table in var/domain-router/EVAL.md.
5. **Promotion.** Turn on boost only after shadow has run for at least a few days with accuracy at 85% or above and no cross-domain misroute on the hedge set. Check that ChatWorkflow has no other owner first.
6. **Report.** Give the brief file name, size and sha12, the self-built assets, and the one next step.
