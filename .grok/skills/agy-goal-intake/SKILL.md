---
name: agy-goal-intake
description: Use when Grok receives an exact implementation directive, a Notebook/SMB handoff, or a user ask needing a canonical goal contract — freezes roots, demotes incoming evidence, classifies one lane, and emits intake evidence before any delegation.
---

# agy-goal-intake (Grok CLI canonical goal intake)

## Core invariant

Freeze these values before planning, delegation, or mutation:

```text
originEvidenceRoot=Y:\            # null for a C-rooted / repo-relative directive
canonicalExecutionRoot=C:\AbandonWare\demo-1\demo-1\src
readRoot=<repo>
writeRoot=<repo>
finalProofRoot=<repo>
yEvidenceAuthority=supporting_only
fallbackWriteRoot=null
sourceOwner=desktop
```

`Y:\` can identify a handoff origin only. It is never a source-write,
active-source, fallback, or final-proof root. Notebook claims, matching bytes,
and SMB reachability remain supporting evidence. For a C-rooted directive with
no Notebook origin record `originEvidenceRoot=null`; do not invent Y-origin
evidence.

## Scope

Use this thin intake for an exact implementation directive, a Notebook/SMB
directive with Y/C or source-ownership ambiguity, or a user ask that must become
a canonical goal contract. It selects roots, demotes incoming evidence,
classifies one lane, and emits intake evidence. It does not mutate application
source, create a new lease/CAS/PatchDrop/rollback protocol, or invent a new
verification framework.

Grok coordinates; implementation goes to an authorized worker lane. For the
Grok-session → Devin-brief transport use `python -B scripts/grok_agy_intake.py
--once` (dry-run first, `--live` to publish; it classifies, dedupes, splits
file-disjoint sub-briefs and stamps `owner: grok`). For delegation of an
authorized edit, prefer the managed lane: validate a file-disjoint plan with
`agy_fleet_validate` (or `python -B scripts/devin_fleet_orchestrate.py validate
--plan plan.json --auto-route`), launch/track with `agy_fleet_launch` and
`agy_fleet_pulse`, and inspect exact receipts through the `devin_sub` MCP or
`agy_fleet_evidence`. A pinned `.fleet-progress.json` uses
`devin-fleet-progress/v1` continuation rather than a duplicate launch. The older
`python -B scripts/grok_devin_fleet.py launch ...` path is only a compatibility
fallback when the managed lane is unavailable.

## Authorized directive continuation

An exact directive for implementation — including one delivered by an
automation the user enabled — starts the existing patch workflow. The user's
implementation authorization persists: do not finish with only a plan, receipt,
or a generic re-approval request. The registered goal is the implementation
outcome, never "read file X". Analysis-only / dry-run / do-not-apply requests
stay read-only. An `autoExecuteRequested` string without a proven authorized
producer is not permission.

1. Read the exact selected packet; preserve its target set, verification,
   budget, prohibited surfaces. An ambiguous packet holds only itself — never
   pick a different historical packet by timestamp.
2. Prove the literal C root is live: it exists, Git resolves to the same local
   non-UNC path (for a contract excluding Git, canonical path + root markers via
   `scripts/agent_preflight.py` stand in), and the closest `AGENTS.md` is
   reread. Otherwise `HOLD c-canonical-unavailable`; never fall back to Y or
   infer another checkout. Reconfirm touched targets' active Gradle sourceSets.
3. Run C-rooted collision intake: PatchDrop inventory, active leases
   (`python -B scripts/agent_scope_lease.py who`), target preimages, real
   index/ref state (skipped when the contract excludes Git), ports only when
   runtime proof requires them. Preserve unrelated changes.
4. Select exactly one primary lane:

   - `read_only`: diagnosis or `evidence_needed` — no lease, no journal, no build.
   - `artifact_only`: prompt, skill, or Markdown artifact; no source lease.
     An executable target (validator/test under `scripts/`) keeps the work
     ledger's executable-target lease.
   - `application_source`: active Java/resources behavior — delegated to a
     worker with the owner/lease/preimage/protected-setting/factual checks the
     repo's source-edit guard enforces.
   - `patchdrop_consumer`: a complete top-level bundle controls ownership.

5. Reuse valid existing fixes: before replaying a completed directive consult
   its original path/hash, bound final report, completion receipts and cleanup
   journal; if requirements and proof are unchanged and sufficient, report
   already-complete. A stale marker never overrides changed bytes or broken
   proof. If the source is correct but verification is missing, resume that
   proof without replaying the patch. One directive in flight; preserve
   unrelated work.
6. If a source gate blocks mutation, record the concrete blocker and the next
   single proof, continue independent authorized work, and do not retry the
   unchanged blocker. Never remove an unknown lock, change global Git trust, or
   use Y as the fallback write root.
7. Report `sourcePatchCompletion` as `verified`, `not_reproduced`, or
   `evidence_needed`, separately from each required proof and
   `desktopFinalProof`, with actual commands and results. A receipt, a
   dispatched message, a mock response, or an ACK is not source/final proof.
   `COMPLETE` requires fresh C-root proof for every required changed surface;
   prompt or skill validation alone cannot complete an application-source
   request.

## Declared stages only

When the incoming directive declares stages: Stage 2 requires Stage 1 GREEN and
release, independent RED, fresh preflight and a newly acquired lease — never
carry Stage 1 ownership or evidence into Stage 2. No remaining causal candidate
yields `no_additional_candidate` without a write.

## Intake evidence (emit once per directive)

`originEvidenceRoot`, `canonicalRoot=live|HOLD`, `lane=<one>`,
`targets=<declared set>`, `leases=<collisions|none>`,
`nextProof=<single next step>` → result ledger +
`C:\Users\nninn\Downloads\GROK_DOT_CHANNEL.md` one line.
