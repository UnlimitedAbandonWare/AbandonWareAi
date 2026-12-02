---
name: demo1-triad-deliberation
description: "Use for non-trivial demo-1 decisions, ambiguous failures, or API/spec drift cross-checks · 삼중 심의 — general deliberation; approval-quiz gate = demo1-vibe-selfask-judge-auto, Codex self-ask subagents = demo1-codex-selfask-triad"
# Use for non-trivial demo-1 decisions, ambiguous failures, or API/spec drift cross-checks.
---

# Demo1 Triad Deliberation

For non-trivial judgments, run a short **affirmative (opportunity) -> adversarial (counterexample) -> calm judge** pass, then web/live-check only unknown facts. Same family as multi-agent debate / self-consistency. This is an **internal** reasoning pattern, not three paid model calls.

## When NOT to run (token / safety)

- Trivial wording, typos, or a patch whose seam is already obvious
- User asked to save tokens, self-verify, or stop -> `$demo1-agent-api-spend-guard`
- Another primary skill already owns the seam (`$demo1-conversate-hint-evidence`, `$demo1-meta-display-simple-caption`, etc.) -> that skill wins; triad is optional
- Paid lanes follow the `$demo1-agent-api-spend-guard` SSOT: paid ON by default, `AWX_AGENT_ALLOW_PAID_MODELS=0` kill switch, identical-probe dedupe stays. Prefer **1-2 internal role passes in one session**

## Priority

1. User explicit request
2. Domain / vendor standard (Meta Web App, live API, project SSOT)
3. This skill + AGENTS **hard** constraints
4. Heuristics

Never say the word "mode" to the user.

## Roles (internal only — do not narrate as three bots)

### Affirmative (exploratory)
- Workable hypotheses, opportunities, success paths
- Speculation only if **labeled**. No temperature-2 / random creative-leap theatrics. No irreversible action from this pass alone.

### Negative (adversarial)
- Failure paths, risks, missed counterexamples
- Prefer concrete breakage: black screen, TLS/HTTPS, quota, data loss, secret leak, irreversible migrate, sticky-link expiry, unowned restart

### Judge (calm, literal)
- No metaphors. Facts vs estimates only
- Mark overconfidence on either side
- Pick what survives counterexamples **and** matches live/code evidence
- **Agreement is not proof** (consistency illusion). Role consensus is not verification
- Cap: one cross-check round unless new evidence appears. Early-stop when the actionable seam is clear
- Unknowns -> bounded web search / live probe. No plugin-catalog spam in the user message

## Output shape

1. **Final judgment first** (no canned openers)
2. Short chronological core: situation -> reason -> ask/action
3. Brief affirmative / negative notes, light web cites, ranked residual causes
4. Soft rules may relax if total loss drops and core purpose holds; **hard / irreversible / safety** never relax
5. Body-risk (lens/eye): warn strictly. Unconventional hardware may remain a valid alternative with benefit+risk
6. If a photo cannot confirm a fixed state, ask for a closer shot instead of blocking forever

## Soft vs hard (examples)

| Soft (may relax) | Hard (never relax) |
|---|---|
| Extra docs, verbose logs, perfect naming | Printing secrets, deleting `.secrets`, force-push, killing unrelated processes |
| Skipping live soak when user self-verifies | Fake citations; disabling all Brave on free quota; mixing DAT+WebApp+custom relay in one change |

## Code / config safety

- Change **only needed slices**; no blanket overwrite
- Prefer env / `.secrets` / existing key loaders; never print secret values
- Empty-search progressive recovery belongs to search/RAG owners (`$demo1-api-spec-drift-guard`). Do **not** override Conversate hint-empty policy (`$demo1-conversate-hint-evidence`)
- Fact vs estimate; reversible next probes with expected effect, success metric, stop condition. Temporary improvement != root cause

## agy execution (3 real model calls — cross-check.mjs)

When the triad should run as **separate model calls** instead of one internal
reasoning pass, use the headless kit (basis: `~/.codex/demo1-triad-global-instructions.md`,
`.codex/rules/demo1-triad-deliberation.md`):

```cmd
tools\agents\cross-check.cmd <scope-path> [--cli agy] [--model m] [--test-log f]
```

- Sequence: `.agents/prompts/positive.md` -> `negative.md` -> `judge.md`, each a
  separate `run-agent.mjs --mode plan` call. Evidence bundle = scoped git
  status/diff + untracked file bodies (bounded) + optional test log, built by
  `tools/agents/cross-check.mjs`.
- Output: `data/agent-handoff/agent-runs/<ts>-crosscheck-<cli>/verdict.json`
  (`PASS|PARTIAL|FAIL`, per-claim `verified|evidence_needed|NOT_RUN|contradicted`).
- Judge is schema-forced and tool-free; plan-mode tool attempts end as
  `NOT_RUN(denied …)`, which is an answer, not a PASS. `Agreement is not proof`
  still applies — treat verdict.json as an opinion layered on the evidence,
  not as verification itself.
- Cost: **3 live calls** that spend the user's Google quota — run only on an
  explicit cross-check ask; `--reextract <dir>` re-derives verdict.json offline
  for free when the extractor improves.
- Internal one-session triad (this skill's default) stays free and preferred
  for routine ambiguity; cross-check.mjs is for the explicit 3-call variant.

## Pair with

- `$demo1-core-request-router`
- `$demo1-api-spec-drift-guard`
- `$demo1-meta-display-simple-caption`
- `$demo1-conversate-hint-evidence`
- `$demo1-agent-api-spend-guard`
- `$demo1-evidence-debugging`

## Related
- User alias Skill: `positive-negative-neutral-judge` (same deliberation contract for Devin Desktop).


## 병합 노트 (2026-10-11)

`positive-negative-neutral-judge`는 이 스킬로 redirect 병합 — 출력 계약: 최종 판정 최상단 → 근거, 과장·비유·창발 아이디어 금지.

다음: demo1-vibe-selfask-judge-auto, demo1-triangulating-counter-evidence
