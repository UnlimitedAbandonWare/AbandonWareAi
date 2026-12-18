# Worktree Deletion and Dirty-Tree Triage — 2026-12-16

Status: canonical synthesis of d-ses-3, d-doc-1, and d-doc-4 read-only audits; no file was deleted, moved, restored, staged, or otherwise git-mutated by this synthesis.
Snapshot discipline: the numeric dirty-tree classification below is the upstream final snapshot at HEAD `d928d7c8b7e1504107a17eae169e597d9b8ae9e8`, captured 2026-12-16T04:40:54Z. Evidence: `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:5-7`.

## 1. Executive triage

1. The raw dirty-tree count is misleading: most `M` entries are normalized-content-identical stat/EOL noise, while the real live editing set is the smaller protected set of **51 real content/type diffs**. Evidence: `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:13`, `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:58-73`.
2. The mass deletion count is real: **2,093 tracked files are physically absent**. This is not an EOL artifact. Evidence: `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:14`, `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:79-81`, `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:88-95`.
3. The deletion population splits into (a) plausible but incomplete consolidation of `.agents`, docs, and dated tools, and (b) high-risk owner-decision sets: `src/test` 773, `configs` 15, and `main` 23. Evidence: `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:33-45`, `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:88-95`; `data/agent-handoff/devin-sub/20261216-131957-d-doc-1-root-rules-skills-5e4c2a/result.md:17-26`, `data/agent-handoff/devin-sub/20261216-131957-d-doc-1-root-rules-skills-5e4c2a/result.md:74`; `data/agent-handoff/devin-sub/20261216-132019-d-doc-4-agents-rules-index-240a1f/result.md:11-13`, `data/agent-handoff/devin-sub/20261216-132019-d-doc-4-agents-rules-index-240a1f/result.md:61-133`.
4. Of the **202 untracked** entries, 166 are build/run residue-like, while the remainder includes active authoring that must be protected. Evidence: `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:15`, `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:47-56`.
5. Validators and indexes are currently inconsistent with some deletions: the agent-context validator fails solely because `docs/tri-agent-context` is missing, and stale rule/skill indexes still point at deleted files. Evidence: `data/agent-handoff/devin-sub/20261216-132019-d-doc-4-agents-rules-index-240a1f/result.md:11-13`; `data/agent-handoff/devin-sub/20261216-131957-d-doc-1-root-rules-skills-5e4c2a/result.md:34-37`; `data/agent-handoff/devin-sub/20261216-132019-d-doc-4-agents-rules-index-240a1f/result.md:61-133`.

## 2. Source evidence map

| input | evidence carried forward |
|---|---|
| d-ses-3 dirty-tree snapshot and classification | `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:18-56` |
| d-ses-3 stat/EOL-noise proof | `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:58-73` |
| d-ses-3 deletion-cause assessment | `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:75-96` |
| d-ses-3 active-work protection list | `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:97-127` |
| d-ses-3 repeated-fix clusters | `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:129-145` |
| d-ses-3 strict read-only verification | `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:147-156` |
| d-doc-1 `.agents` consolidation evidence | `data/agent-handoff/devin-sub/20261216-131957-d-doc-1-root-rules-skills-5e4c2a/result.md:17-26`, `data/agent-handoff/devin-sub/20261216-131957-d-doc-1-root-rules-skills-5e4c2a/result.md:74` |
| d-doc-1 stale/broken pointers | `data/agent-handoff/devin-sub/20261216-131957-d-doc-1-root-rules-skills-5e4c2a/result.md:27-46` |
| d-doc-4 validator/checker results | `data/agent-handoff/devin-sub/20261216-132019-d-doc-4-agents-rules-index-240a1f/result.md:7-15` |
| d-doc-4 deleted-target reference catalog | `data/agent-handoff/devin-sub/20261216-132019-d-doc-4-agents-rules-index-240a1f/result.md:61-133` |
| d-doc-4 repair priorities | `data/agent-handoff/devin-sub/20261216-132019-d-doc-4-agents-rules-index-240a1f/result.md:170-172` |

## 3. Final categorized dirty-tree snapshot — 3,929 entries

| category | count | interpretation |
|---|---:|---|
| tracked physical deletions (` D`) | 2,093 | real missing files; not EOL noise |
| status-level modifications with real content/type diff | 51 | active uncommitted work to protect |
| status-level modifications with no content diff (stat-only candidates) | 1,583 | mostly bulk EOL/stat rewrite residue |
| untracked (`??`) | 202 | mostly build/run residue, plus some active authoring |

The four categories sum exactly to 3,929.

Count reconciliation: the brief baseline was 3,891, the first recount saw 3,928, and the final reliable snapshot saw 3,929. The principal tracked counts stayed exact: `M main=1479`, `D src=773`, `D docs=694`, `D tools=297`, `D .agents=286`, `D main=23`, `D configs=15`. Evidence: `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:18-21`.

## 4. `M` entries: stat/EOL noise vs 51 protected real diffs

Direct upstream evidence:

- Final status command: `git -c core.fsmonitor=false --no-optional-locks status --porcelain=v1 -uall` -> exit 0, count 3,929, XY `{ D:2093, M:1634, ??:202 }`. Evidence: `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:62`.
- `git diff --name-only HEAD` / `--numstat HEAD` showed only **51** of the 1,634 status-level `M` paths had real content/type changes. Evidence: `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:63-65`.
- 1,583 were stat-only candidates; by root: `main` 1,472, `docs` 78, `src` 24, `configs` 5, `tools` 3, `.agents` 1. Evidence: `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:65`.
- `core.autocrlf=true` and `.gitattributes` `* text=auto` create conversion pressure; every analyzed stat-only file had cached-size and cached-mtime mismatch. Evidence: `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:67-71`.
- Therefore `M main=1479` means 1,472 stat/EOL-noise plus 7 real live edits, not 1,479 active main-source edits. Evidence: `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:73`.

## 5. The 2,093 real tracked deletions

| area | deleted count | assessment |
|---|---:|---|
| `src/test` | 773 | highest-risk deletion set; active test source tree |
| `docs/` | 694 | documentation/knowledge cleanup candidate, but broad and uncommitted |
| `tools/` | 297 | mostly dated audit/test tooling cleanup candidate, with some utility tools mixed in |
| `.agents/` | 286 | skill/rule consolidation candidate, but index references remain broken |
| `main/` | 23 | active production source root; duplicate/legacy-looking but requires compile/reference adjudication |
| `configs/` | 15 | runtime/ops configuration; protect until explicitly approved |
| `.grok/`, `toss/` | 5 | small miscellaneous deletion residue |

Top deleted second-level areas: `src/test`=773, `.agents/skills`=271, `docs/superpowers`=205, `docs/diagnostics`=143, `tools/display-r1-tester-20261017`=118, `docs/kb`=68, `docs/grokbot-handoff`=37, `docs/agent-archive`=29, `docs/agent-tooling`=28, `docs/wiki`=19, `docs/codex`=18, `main/java`=15, `tools/docopt`=15, `tools/nova-input-mount-audit-20261015`=15, `tools/nova-served-build-audit-20261015`=15, `tools/thinkboost`=13, `tools/toolbelt`=11.

Additional direct evidence: `git diff --summary HEAD` emitted exactly 2,093 `delete mode 100644` lines; the last 40 commits contained additions/modifications but no committed deletion series, so the mass deletion state is uncommitted working-tree state. Evidence: `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:79-81`.

### 5.1 Plausible intentional consolidation — incomplete, not yet clean

Evidence supporting deliberate consolidation:

- 271 of the 286 `.agents` deletions are skill trees; the rest are 9 rules, 3 prompts, and 3 agents files. Evidence: `data/agent-handoff/devin-sub/20261216-131957-d-doc-1-root-rules-skills-5e4c2a/result.md:21`.
- `.agents/skills-intent-index.yaml` moved from 159 referenced skills at HEAD to 53 current references; all 53 current structured references exist, while 111 HEAD references are missing. Evidence: `data/agent-handoff/devin-sub/20261216-131957-d-doc-1-root-rules-skills-5e4c2a/result.md:22`, `data/agent-handoff/devin-sub/20261216-131957-d-doc-1-root-rules-skills-5e4c2a/result.md:74`.
- The workspace now has a coherent 64-skill set with all 64 workspace skills passing the doctor check. Evidence: `data/agent-handoff/devin-sub/20261216-131957-d-doc-1-root-rules-skills-5e4c2a/result.md:11`, `data/agent-handoff/devin-sub/20261216-131957-d-doc-1-root-rules-skills-5e4c2a/result.md:23`.
- Prior audits classified several deleted skill paths as REPLACE or HISTORICAL-NONPATH, supporting a deliberate migration rather than random corruption. Evidence: `data/agent-handoff/devin-sub/20261216-131957-d-doc-1-root-rules-skills-5e4c2a/result.md:24-25`.

Evidence that the consolidation is incomplete or harmful if accepted as-is:

- `.agents/skills/INDEX.md` is stale: 58 quoted `.agents/skills/...` references are missing, including active-looking entries such as `demo1-stepwise-ask-report`, `demo1-triad-deliberation`, and `demo1-vibe-skill-router`. Evidence: `data/agent-handoff/devin-sub/20261216-131957-d-doc-1-root-rules-skills-5e4c2a/result.md:34`.
- Cline rules and one Codex subagent instruction still reference deleted skills. Evidence: `data/agent-handoff/devin-sub/20261216-131957-d-doc-1-root-rules-skills-5e4c2a/result.md:35-36`.
- The intent-index comments still assume the old router skill even though that skill file is missing. Evidence: `data/agent-handoff/devin-sub/20261216-131957-d-doc-1-root-rules-skills-5e4c2a/result.md:37`.
- `.agents/skills/INDEX.md` still marks missing `demo1-stepwise-ask-report` and `agent-session-watchdog` active; a scan found 38 missing `.agents/` source/pairedArtifact references, including 17 active missing skill sources. Evidence: `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:84-86`.
- A consolidation document explicitly warns: “Do not delete physical `SKILL.md` files during metadata cleanup.” Evidence: `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:84`.

### 5.2 Broken validator targets and documentation references

- `python -B scripts/validate_agent_context_docs.py --root .` -> exit 1; sole problem: `catalog directory missing: docs\tri-agent-context`, with `filesChecked=0`, `linksChecked=0`. Evidence: `data/agent-handoff/devin-sub/20261216-132019-d-doc-4-agents-rules-index-240a1f/result.md:11-13`.
- `docs/agents-rules/MAP.md` has 73 unterminated HTML comments, 4 entries without descriptions, 3 concatenated/misfiled descriptions, broken alias targets, and omits 75 existing rule/index files despite claiming completeness. Evidence: `data/agent-handoff/devin-sub/20261216-132019-d-doc-4-agents-rules-index-240a1f/result.md:29-37`.
- The rule/wiki scan found 66 deleted-in-worktree referenced targets across 73 reference rows, plus 83 non-deleted missing target groups. Evidence: `data/agent-handoff/devin-sub/20261216-132019-d-doc-4-agents-rules-index-240a1f/result.md:24-25`, `data/agent-handoff/devin-sub/20261216-132019-d-doc-4-agents-rules-index-240a1f/result.md:61-66`.
- Highest-value repair order from d-doc-4: regenerate or retire `MAP.md`; update/repair the 66 deleted-target references; implement or close the 24 already-adjudicated MERGE duplicates; resolve live cap/policy contradictions. Evidence: `data/agent-handoff/devin-sub/20261216-132019-d-doc-4-agents-rules-index-240a1f/result.md:170-172`.

### 5.3 High-risk deletions requiring explicit owner decision

| deletion set | count | triage verdict | required next decision |
|---|---:|---|---|
| `src/test` | 773 | Highest risk. `src/test/java` remains an active Gradle test source set; selective pruning is not justified by the last-40 commit evidence. Evidence: `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:37`, `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:92`. | Owner must decide restore vs approved test consolidation before any acceptance. |
| `configs` | 15 | Runtime/ops assets, including `configs/application-rag.yml` and Grafana observability JSON. Evidence: `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:42`, `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:95`. | Protect unless an owner explicitly approves removal. |
| `main` | 23 | Active production source root; some samples look duplicate/legacy but require compile/reference adjudication. Evidence: `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:41`, `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:94`. | Compile/reference scan plus owner adjudication. |
| `tools` | 297 | Mixed: dated report/run residue such as `tools/display-r1-tester-20261017` is plausible cleanup, but `tools/toolbelt` is mixed and not blindly safe. Evidence: `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:39`, `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:93`. | Split dated residue from utilities before any decision. |
| `docs` | 694 | Broad documentation/knowledge cleanup candidate, but validator/index breakage shows the cleanup is internally inconsistent. Evidence: `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:38`; `data/agent-handoff/devin-sub/20261216-132019-d-doc-4-agents-rules-index-240a1f/result.md:61-133`. | Repair references/validators before treating as intentional. |
| `.agents` | 286 | Strong evidence of intentional skill consolidation, but stale active indexes and rules still point to deleted implementations. Evidence: `data/agent-handoff/devin-sub/20261216-131957-d-doc-1-root-rules-skills-5e4c2a/result.md:17-26`. | Finish migration or restore missing active references; do not accept blindly. |

## 6. The 51 real content/type diffs: protect active work

The upstream audit established the count of 51 real content/type diffs; the sections below preserve the explicitly named high-priority examples and protection groups. They are evidence-backed examples from the protected set, not a claim that only these files matter.

### 6.1 Production chat/RAG/search work — highest priority

These are real content diffs and overlap heavily with repeated-fix clusters:

- `main/java/com/example/lms/api/ChatApiController.java` +23/-11; touched in 9 of the last 40 commits. Current diff changes public-search admission/fallback behavior and stops prefetch after terminal provider receipt.
- `main/java/com/example/lms/service/rag/WebSearchRetriever.java` +43/-1; touched in 6 of 40. Current diff binds publisher publication times for news requests.
- `main/java/com/example/lms/service/rag/extract/PageContentScraper.java` +32/-2; touched in 2 of 40. Current diff extracts conservative `article:published_time` metadata.
- `src/test/java/com/example/lms/service/rag/extract/PageContentScraperEvidenceBindingTest.java` +63/-0; tests the publisher-date binding behavior.
- `main/java/com/example/lms/service/ActiveConversationTopic.java` +11/-2 and `src/test/java/com/example/lms/service/ActiveConversationTopicTest.java` +27/-0; current diff separates independent definitional questions from prior topic carryover.
- `main/java/ai/abandonware/nova/orch/llm/OpenAiResponsesChatModel.java` +16/-1; OAuth reasoning effort plumbing and TraceStore telemetry.
- `main/resources/static/js/chat.js` +3/-1 (touched in 8 of 40) and `main/resources/templates/chat-ui.html` +1/-1 (touched in 7 of 40); session-switch reset behavior and cache-busting script version.

### 6.2 Agent/orchestration/governance configuration

- `.codex/config.toml`, `.codex/hooks.json`, `.codex/hooks/project_capabilities_hook.ps1` +102/-15, `.codex/hooks/source_edit_triage.py` +34/-4, `.codex/hooks/tool_recovery.py` +18/-0.
- `.codex/agents/assist_*.toml` five files, each +2/-0.
- `.agents/hooks.json` +15/-0, `.agents/skills-intent-index.yaml` +647/-804, `.agents/plugins/demo1-agy-fleet-orchestrator/**`, `.agents/rules/grokbot-session-memory.md`.
- Root/instruction surfaces: `AGENTS.md`, `README.md`, `GEMINI.md`, `Abandon_X.txt`, `UAW.txt`, `.devin/RULES_SSOT.md`, `.rgignore`, `.clinerules/*`, `.agent/workflows/devin-run.md`.

### 6.3 Other active source/test/work areas

- `frontend/src/app/chat/page.js` +146/-45, `frontend/src/lib/bff.js` +1/-0, and untracked `frontend/src/app/chat/lab/lab.css`.
- `rule-breaker/AGENTS.md`, `rule-breaker/integrations/antigravity/rule-breaker.md`, `rule-breaker/integrations/codex/AGENTS.rulebreaker.md`, `rule-breaker/rb.config.json`, `rule-breaker/test/tasks.test.js` +95/-0; also protect untracked `rule-breaker/test/api-env-policy.test.js`, `ecosystem-grounding.test.js`, and `secret-gate-api-compat.test.js`.
- `scripts/chat_mobile_search_settings_contract_tests.cjs` +47/-0, `scripts/orch/dyn/test_capability_telemetry.py` +76/-4, `scripts/test_checkpoint_java_redaction_labels.py` +17/-0, `scripts/test_codex_question_classifier.py` +280/-2, `scripts/test_vibe_chat_main.py` +49/-0.
- `proc-toolkit/pex/_integration/STATUS.md`, `proc-toolkit/pex/ports/ports.py`, `run/g2-runtime/README.md`, `scratch/draft_brief.txt`.
- Untracked project scaffolding under `projects/` should be protected as active authoring even though it is not yet tracked.
- Untracked test files under `src/test/java/com/example/lms/api/` should be protected as active test authoring.

The `rule-breaker/dist.rb-*` and `rule-breaker/runs` untracked files are generated residue rather than source to protect. Do not delete them in this lane; this run is read-only and destructive cleanup is outside scope.

Protection rule: do not overwrite, restore, delete, or “clean up” these paths while reconciling the dirty tree. Generated `rule-breaker/dist.rb-*` and `rule-breaker/runs` residue is not source to protect, but this lane still performs no deletion. Evidence: `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:127`.

## 7. The 202 untracked entries: residue vs active work

| class | count | examples / assessment |
|---|---:|---|
| build/run residue-like | 166 | 138 files under three `rule-breaker/dist.rb-*-20261204-candidate8ab9*` trees, 27 under `rule-breaker/runs`, plus `docs/ops/astra-architecture-20261208/replay.zip` |
| new nested project/worktree-like | 12 | `projects/abandonware-homepage`, `projects/abandonware-llm-rag`, `projects/even-realities-g2`, `projects/meta-ray-ban-display` scaffolding |
| ongoing source/test authoring | 11 | new `scripts/test_*.py`, `rule-breaker/test/*.test.js`, and 3 new `src/test/java/com/example/lms/api/*Test.java` files |
| agent/config authoring | 7 | `.codex/agents/sol62_*.toml`, `.grok/skills/*/SKILL.md`, `.ai-context/PACK.md` |
| docs/evidence artifact | 4 | `docs/ops/uaw-connection-quality-20261206/sol/sol-05/06/07-raw.txt`, `docs/portfolio/citation-history-walkthrough.gif` |
| other untracked | 2 | `frontend/src/app/chat/lab/lab.css`, `state.lock` |

Triage consequence: 166 residue-like files are future cleanup candidates only after owner/lease review; nested project scaffolding, new tests, agent config, docs/evidence, `frontend/src/app/chat/lab/lab.css`, and `state.lock` must not be treated as automatic residue. Evidence: `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:47-56`, `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:120-127`.

## 8. Repeated-fix clusters that raise protection priority

Repeated clusters:

1. Chat/RAG/search backend churn: `main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java` touched in 11/40 commits; `ChatWebRetrievalStep.java` and `ChatApiController.java` in 9/40; `ChatWorkflow.java` and `AnswerExecutionTrace.java` in 8/40; `HybridWebSearchProvider.java`, `WebSearchRetriever.java`, and `RagEvidenceAttributionService.java` in 6/40. As subsystem clusters, `main/java/com/example/lms/service` appears in 17/40 commits, API files in 14/40, and service/rag files in 13/40.
2. Verification-test churn: `src/test/java/com/example/lms` appears in 22/40 commits. Repeated tests include `ChatApiControllerDynamicRoutingTest.java` 7/40, `SearchDecisionServiceTest.java` 7/40, `ChatWebRetrievalStepTest.java` 7/40, and multiple verification/final-release tests 5/40.
3. Chat UI churn: `main/resources/static/js/chat.js` 8/40, `main/resources/templates/chat-ui.html` 7/40, `chat-progress-view.js` 6/40, `chat-settings-bridge.js` 5/40, `chat-trace-ui.js` 5/40; the chat UI cluster spans 11/40 commits.
4. Agent orchestration/tooling churn: `scripts/dot_tool_pick.py` 8/40; `scripts/agy_fleet_mcp.py`, `scripts/agy_fleet_hook.py`, and `scripts/test_agy_fleet_mcp.py` 7/40 each; `scripts/orch/dyn/bridges.py` 6/40. The `scripts/orch/dyn` cluster spans 9/40 commits and the `agy_fleet` cluster 8/40.
5. Skill/rule governance churn: `.agents/skills` appears in 21/40 commits and `docs/agents-rules` in 11/40. `docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md` alone appears in 8/40.
6. Rule-breaker/OAuth churn: `rule-breaker/src/llm/codex-oauth.provider.ts` and `rule-breaker/test/codex-oauth.test.js` each appear in 4/40; the broader rule-breaker core/test cluster spans 7/40 commits.
7. Memory-specific focused commits: `9a4db520 fix(memory)`, `606f0ad7 feat(memory)`, and `d6559ff8 docs(memory)` are visible, but most repeated churn is hidden under generic `chore(mixed): update mixed core files` subjects (15 of the 40 commits), so subsystem frequency is clearer than commit-message frequency.

Operational reading: active uncommitted diffs overlap heavily with repeated-fix clusters in chat/RAG/search, verification tests, chat UI, agent orchestration, skills/rules, and rule-breaker OAuth. That overlap is why the 51 real diffs must be protected before any deletion reconciliation. Evidence: `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:16`, `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:129-145`.

## 9. Recoverability and decision rules

1. **No wholesale restore or delete.** The same dirty tree contains active work, intentional-looking consolidation, broken references, and generated residue. A wholesale operation would either destroy active work or resurrect deprecated/deleted material indiscriminately.
2. **Protect first.** Protect the 51 real content diffs and active untracked authoring before any cleanup decision. Evidence: `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:97-127`.
3. **Owner decision required for high-risk deletions.** `src/test` 773, `configs` 15, and `main` 23 cannot be accepted as cleanup without explicit owner adjudication and compile/reference evidence. Evidence: `data/agent-handoff/devin-sub/20261216-131941-d-ses-3-git-dirty-tree-2d6ceb/result.md:92-95`.
4. **Finish consolidation before validating it.** For `.agents`/docs/tools, repair stale indexes, validator targets, and deleted-target references first; otherwise a supposedly intentional cleanup leaves the repository with broken operating instructions. Evidence: `data/agent-handoff/devin-sub/20261216-131957-d-doc-1-root-rules-skills-5e4c2a/result.md:34-37`; `data/agent-handoff/devin-sub/20261216-132019-d-doc-4-agents-rules-index-240a1f/result.md:61-133`, `data/agent-handoff/devin-sub/20261216-132019-d-doc-4-agents-rules-index-240a1f/result.md:170-172`.
5. **Treat stat-only `M` separately from real diffs.** The 1,583 stat-only candidates are bulk metadata/EOL noise and should not be interpreted as active editing, but any remediation must be a separate owner-approved git-worktree lane. This report performs no git write.
6. **No automatic residue cleanup.** Even obvious generated residue requires owner/lease scope and backup/verification discipline; this synthesis only classifies it.

## 10. Strict read-only basis carried forward

No git write verbs were used. Git invocations were limited to read-only forms: `status`, `diff` (working tree and final `--cached` check), `log`, `show`, `ls-files`, `hash-object` without `-w`, `config --get`, `check-attr`, and `rev-parse`. No `add`, `commit`, `push`, `pull`, `fetch`, `merge`, `rebase`, `reset`, `checkout`, `restore`, `stash`, or `clean` was invoked.

Final read-only checks:

- Initial `python -B scripts/codex_git_inspect.py head-rev -> exit 0` returned `d928d7c8b7e1504107a17eae169e597d9b8ae9e8`.
- Final `git -c core.fsmonitor=false --no-optional-locks rev-parse HEAD -> exit 0` returned the same `d928d7c8b7e1504107a17eae169e597d9b8ae9e8`.
- Final `git -c core.fsmonitor=false --no-optional-locks diff --cached --name-only -> exit 0` produced no staged paths.
- `python -B scripts/codex_git_inspect.py index-lock --json -> exit 0` reported main worktree `locked: false` and aggregate `lockedCount: 0` (the report is unhealthy only because other registered worktree paths are missing; no lock was taken or left by this run).

## 11. Bottom line

The dirty tree is a mixed governance incident, not a simple cleanup backlog: 2,093 physical deletions are real; 1,583 modifications are mostly stat/EOL noise; 51 modifications are active work to protect; and 202 untracked entries split between generated residue and active authoring. The safest canonical triage is to protect active work, require owner decisions for `src/test`/`configs`/`main`, and treat `.agents`/docs/tools consolidation as incomplete until validator and index references are repaired.
