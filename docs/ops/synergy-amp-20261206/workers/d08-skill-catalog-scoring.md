# D08 Skill Catalog & Intent Router Coverage Audit

**Verdict:** analysis complete; no skill, router, index, runtime, or Git state was mutated. The complete machine-readable matrix is [`var/synergy-amp-poc/d08-skill-catalog-scoring/skills_matrix.json`](../../../../var/synergy-amp-poc/d08-skill-catalog-scoring/skills_matrix.json) (`awx.d08-skill-catalog-scoring.v1`). Matrix generation/refresh command: `python -B var/synergy-amp-poc/d08-skill-catalog-scoring/build_skills_matrix.py` -> exit 0.

## Inputs and scope

- Catalog: 58 workspace `.agents/skills/*/SKILL.md` files; all 58 have parseable frontmatter, and none carries `redirect:` or `deprecated:` metadata. `skills_matrix.json:91-115`
- Router index: `.agents/skills-intent-index.yaml`, 111 intents. The file declares itself the SSOT and says the router plus `demo1-vibe-skill-router` read it. `.agents/skills-intent-index.yaml:1-5`, `skills_matrix.json:92-98`
- Router implementation: `scripts/demo1_vibe_skill_router.py`; it resolves one primary plus at most one optional skill, follows redirects, and errors on missing resolved skill folders. `scripts/demo1_vibe_skill_router.py:1-28`
- Tier model: the six SOL-04 disposition tiers at `docs/ops/synergy-amp-20261206/sol/sol-04-synergy-quant-legacy.md:40-45`.
- Diagnostics implementation: absent. The brief path `scripts/skill_diagnostics.py` does not exist; the test-approved `tools/skill_diagnostics.py` and `tools/skill_diagnostics_trace.py` are also absent. `scripts/test_skill_diagnostics.py:28-31`, `skills_matrix.json:269-282`

## Router coverage

53 of 58 skills (91.4%) have some machine-readable router coverage. Coverage is not all equivalent: 46 are ordinarily routed, 3 are explicit-intent-only, 2 are conditional auto-promote guards only, 1 is explicit family-gated direct-call, 1 is family-gated direct-call-only, and 5 are unrouted. `skills_matrix.json:91-115`

| Unrouted skill | Probe result (all `exit 0`) | Recommended route to add later |
|---|---|---|
| `chat-session-recovery` | `primary=null`, `via=none` | `virtual-chat-recovery` -> primary `chat-session-recovery`, optional `virtual-chat-user` |
| `codex-defect-handoff` | `primary=null`, `via=none` | `virtual-chat-defect-handoff` -> primary `codex-defect-handoff`, optional `virtual-chat-user` |
| `conversation-quality-review` | `primary=null`, `via=none` | `conversation-quality-review` -> primary `conversation-quality-review`, optional `virtual-chat-user` |
| `conversation-regression` | `primary=null`, `via=none` | `conversation-regression-gate` -> primary `conversation-regression`, optional `virtual-chat-user` |
| `demo1-browser-quality` | `primary=null`, `via=none` | `browser-quality-benchmark` -> primary `demo1-browser-quality`, optional `demo1-vibe-browser-auth` |

Evidence: per-skill router probes in `skills_matrix.json:4509-4630`. These are recommendations only; this worker did not edit the intent index.

## Six-tier disposition classification

Tier counts: T1=22, T2=13, T3=4, T4=16, T5=3, T6=0. The empty T6 is evidence-based: no installed workspace skill had redirect/deprecated metadata or an in-scope replacement proof. `skills_matrix.json:107-115`

### T1 — 정본 유지 (22)

`agent-scope-lease`, `demo1-codex-plugin-roles`, `demo1-conditional-auto-commit`, `demo1-db-agent-cli`, `demo1-desktop-canonical-goal-intake`, `demo1-devin-directive-loop`, `demo1-devin-offload-orchestrator`, `demo1-devin-source-orchestrator`, `demo1-goal-asset-preservation`, `demo1-goal-complete-stop`, `demo1-output-budget`, `demo1-project-root`, `demo1-session-state-checkpoint`, `demo1-shared-vision-orchestrator`, `demo1-source-edit-three-way-preflight`, `demo1-staged-method`, `demo1-symmetric-vision`, `demo1-test-model-policy`, `demo1-vibe-max-agency`, `demo1-vibe-selfask-judge-auto`, `demo1-work-ledger`, `patchdrop-safe-patch-orchestrator`.

### T2 — 필요 시 연결 (13)

`agy-light-work`, `demo1-codex-oauth-route-assist`, `demo1-cross-subsystem-guard`, `demo1-evidence-debugging`, `demo1-git-readonly-safe`, `demo1-glm-route-guard`, `demo1-long-think-goal-composer`, `demo1-meta-display-webapp`, `demo1-orchestra-synergy`, `demo1-stack-fit-pushback`, `demo1-subsystem-patch-directive`, `demo1-vibe-browser-auth`, `virtual-chat-user`.

### T3 — 호환 유지 (4)

`demo1-agy-directive-writer` (composition/validation adapter), `demo1-macsrc-smb-direct-patch` (hard-gated Y-drive compatibility lane), `demo1-safe-search-triage` (bounded triage facade), `demo1-session-preflight-cockpit` (session-start aggregation facade).

### T4 — 복구·무결성 보호 (16)

`awx-cooperative-verification`, `chat-session-recovery`, `codex-defect-handoff`, `conversation-quality-review`, `conversation-regression`, `demo1-browser-quality`, `demo1-chat-deploy-verify`, `demo1-codex-context-compaction`, `demo1-git-secret-guard`, `demo1-lease-conflict-autoflow`, `demo1-meta-display-verification`, `demo1-safe-cleanup`, `demo1-session-friction-audit`, `rag-evidence-tracer`, `scoped-blocker-recovery`, `session-evidence-analysis`.

### T5 — 교체 검증 후 통합 (3)

`demo1-agy-report-review` overlaps directive-loop REVIEW mode; `demo1-core-request-router` embeds a stale duplicate domain-routing table; `demo1-swe21-sol-orchestrator` overlaps managed Devin fleet orchestration with the offload orchestrator. These are consolidation/boundary-verification candidates, not deletion instructions. `skills_matrix.json:806-886`, `skills_matrix.json:1300-1500`, `skills_matrix.json:3633-3696`

### T6 — 실행 제외·보관 (0)

None. A skill being unrouted is not treated as retired; the five unrouted skills are T4 verification/recovery assets and should be connected or explicitly direct-call documented instead.

## Overlap findings

| Cluster | Members | Finding / boundary |
|---|---|---|
| OC-01 external-agent review | `demo1-agy-directive-writer`, `demo1-agy-report-review`, `demo1-devin-directive-loop` | High overlap in report adjudication. Keep writer as draft/lint/save adapter; make report-review a thin facade or merge it into directive-loop after equivalence proof. `.agents/skills/demo1-devin-directive-loop/SKILL.md:12-18`, `.agents/skills-intent-index.yaml:244-258` |
| OC-02 managed fleet | `demo1-devin-offload-orchestrator`, `demo1-swe21-sol-orchestrator`, `demo1-orchestra-synergy` | Offload and swe21 both touch managed Devin fleet admission/exact IDs. Boundary to verify: offload=new scoped launches, swe21=recovery/SOL/cross-client continuation. `.agents/skills/demo1-swe21-sol-orchestrator/SKILL.md:10-14`, `.agents/skills-intent-index.yaml:1840-1863` |
| OC-03 duplicate domain routing | `demo1-core-request-router` | Its embedded table references 18 unresolved `$demo1-*` skill targets while the YAML index is the declared SSOT. Regenerate/prune the table from the index. `.agents/skills/demo1-core-request-router/SKILL.md:15-24`, `.agents/skills/demo1-core-request-router/SKILL.md:35-37` |
| OC-04 cross-machine patch lanes | `demo1-macsrc-smb-direct-patch`, `patchdrop-safe-patch-orchestrator` | Intentional overlap with explicit collision separation. PatchDrop remains canonical; direct Y-drive remains compatibility/hard-gated. `.agents/skills/demo1-macsrc-smb-direct-patch/SKILL.md:95-97`, `.agents/skills-intent-index.yaml:113-115` |
| OC-05 session continuity/audit | compaction, checkpoint, preflight, friction audit, session evidence | Shared terminology but distinct lifecycle stages; cross-link and measure before considering consolidation. `skills_matrix.json:4702-4722` |

Full machine-readable cluster data: `skills_matrix.json:4631-4723`.

## High-synergy findings

High-scoring pairs from shared router intents plus workspace cross-references: HS-01 `agent-scope-lease`+`demo1-lease-conflict-autoflow` (score 13), HS-02 `demo1-shared-vision-orchestrator`+`demo1-symmetric-vision` (9), HS-05 `demo1-meta-display-verification`+`demo1-meta-display-webapp` (9), HS-04 `demo1-chat-deploy-verify`+`demo1-test-model-policy` (8), HS-03 `demo1-goal-asset-preservation`+`demo1-long-think-goal-composer` (7), HS-07 `demo1-vibe-browser-auth`+`virtual-chat-user` (5), HS-09 `demo1-session-friction-audit`+`session-evidence-analysis` (5). `skills_matrix.json:4724-4954`

The most important chain is HSC-01: `virtual-chat-user` is routed, but its recovery, quality, regression, defect-handoff, and browser-benchmark companions are unrouted. Connecting the five missing routes would create a closed-loop virtual-chat verification pipeline instead of leaving the quality assets invisible to the router. `skills_matrix.json:4955-4979`

## Router and diagnostics findings

1. **RF-01 high:** five installed skills are wholly unrouted (table above). `skills_matrix.json:172-186`
2. **RF-02 medium:** `demo1-vibe-skill-router` is referenced by the index comments and core-request-router but has no workspace skill folder. `.agents/skills-intent-index.yaml:5`, `.agents/skills/demo1-core-request-router/SKILL.md:3`
3. **RF-03 medium:** invariant guards are emitted only when tier1/tier2 promotion fires. Ordinary fallback `demo-1 test build` had no guards; tier1 probe `demo-1 first test fail` emitted `demo1-output-budget` and `demo1-session-state-checkpoint`. `scripts/demo1_vibe_skill_router.py:847-857`, `scripts/demo1_vibe_skill_router.py:913-919`, `skills_matrix.json:196-239`
4. **RF-04 medium:** the three-skill loadout cap drops the optional skill after two guards are inserted; in the tier1 probe `demo1-evidence-debugging` appeared in `loadoutDropped`. `scripts/demo1_vibe_skill_router.py:677-680`, `skills_matrix.json:240-268`
5. **RF-05 high:** diagnostics implementations are missing. `python -B scripts/test_skill_diagnostics.py` -> exit 1, 37 tests ran and 37 failed in `setUp` because `tools/skill_diagnostics_trace.py` is absent. `scripts/test_skill_diagnostics.py:28-31`, `skills_matrix.json:269-282`
6. **RF-06 medium:** intent `agy-directive-writer` routes to `demo1-devin-directive-loop`, not `demo1-agy-directive-writer`; the writer is separately routed only by companion/gptpro brief intents. `.agents/skills-intent-index.yaml:244-258`, `skills_matrix.json:283-290`
7. **RF-07 info:** every skill target in the machine-readable intent index resolves to an existing workspace skill folder; no missing index target was found. `python -B scripts/demo1_vibe_skill_router.py --list-intents` -> exit 0. `skills_matrix.json:291-298`
8. **RF-08 info:** explicit-only, hard-vetoed, direct-call-only, and auto-promote coverage must not be counted as ordinary direct routing. `.agents/skills-intent-index.yaml:19-64`, `.agents/skills-intent-index.yaml:113-115`

There are also 29 unique unresolved `$skill`-style references inside existing SKILL.md files, concentrated in `demo1-core-request-router` (18). They should be restored, annotated as retired references, or removed in a later scoped patch; this audit did not mutate them. `skills_matrix.json:116-170`, `skills_matrix.json:4980-5249`

## Verification

| Command | Result |
|---|---|
| `python -B var/synergy-amp-poc/d08-skill-catalog-scoring/build_skills_matrix.py` | exit 0; wrote complete 58-skill matrix |
| `python -B scripts/demo1_vibe_skill_router.py --list-intents` | exit 0; 111 intents parsed |
| five unrouted semantic probes through `demo1_vibe_skill_router.py resolve` | each exit 0 with `primary=null`, `via=none` |
| `python -B scripts/demo1_vibe_skill_router.py resolve "codex browser agent virtual chat user"` | exit 0; primary `virtual-chat-user` |
| `python -B scripts/test_skill_diagnostics.py` | exit 1; 37 ran / 37 failed because approved diagnostics implementation files are absent |

## Limits and follow-up

- Tier assignment is a disposition audit, not authorization to delete or merge. T5 rows require replacement-equivalence and consumer proof before consolidation.
- No router/index patch was in scope. Recommended unrouted intents are recorded in the matrix for a later owned patch.
- No live server, Gradle build, browser, provider, secret, or Git write was needed or used.
