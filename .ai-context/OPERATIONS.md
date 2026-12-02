# Shared context operations

## Source and publication

- The checkout may be ahead of GitHub. Use the branch probe for local topology and an exact remote ref lookup for publication state.
- Activate the existing Git hook directory with the project's approved hook setup. The post-commit hook refreshes a local, per-worktree cache in Git's private `awx-context` directory. If an installation already has a local post-commit script, merge the context invocation into that script and preserve its existing actions.
- Run `python -B scripts/git_shared_context.py local --branch codex/owned-runtime-browser-restart`. Use the validation branch argument in that worktree. The receipt records local and focused tests NOT_RUN.
- GitHub Actions is configured for the two explicit source branches. Once the approved workflow is on the default branch, its schedule reconciles the work branch at minute 17 every eight hours. The scheduled and push runs for the same branch share a concurrency group and resolve the current remote tip when they start. GitHub can delay or drop a scheduled run. The next successful run covers the gap.
- A validated context ref uses `ai-context/<source branch>`. Each publication atomically advances INDEX, LATEST, DELTA, SOURCE_MAP and CHECKPOINT from the previous context commit. Large maps and deltas use size-bounded shards with path ranges and hashes. Use the exact output commit link for review or handoff. The checkpoint records the analyzed source SHA, the validator SHA and the preceding context commit.
- Prepare an unpublished candidate on the observed GitHub source with `python -B scripts/git_shared_context.py prepare --output <local-review.json>`. This reads the exact remote tip, requires its local Git object, and emits reviewed-format candidates without network writes. A prepared snapshot records focused and product tests as NOT_RUN.
- To approve the first publication, a maintainer reviews the prepared snapshot and its exact source SHA. Register that full SHA in GitHub Actions repository variable `AWX_CONTEXT_WORK_SEED_SHA` for the work branch or `AWX_CONTEXT_VALIDATION_SEED_SHA` for the validation branch. The two approvals are independent. The Actions repository secret `AWX_PUBLISH_APPROVED` must separately authorize publication for the job. Keep these inputs in repository settings.
- A run can create the metadata-only root when the registered SHA matches both the live source and the checked-out validator. If the branch advances before bootstrap, review and register the new SHA. After the root is observed, the seed variable can be cleared. Later publications continue to require the existing publication approval and both repository push guards.
- The validation branch should descend from the live work-branch SHA and contain only scoped changes. Before adopting on the shared work branch, follow its release authority and verify the outgoing commit range.

## Repair and limits

- Compare the two remote refs after a failed or skipped run. Run summaries record the event SHA and observed source ref under `sourceCommit`, with a separate publication result and the verified context commit when available. A push run or its rerun uses the event commit as the validator and resolves the current source tip. For first publication, run the workflow for the exact approved source SHA. Manual workflow dispatch and scheduled runs require the workflow on the default branch. Keep stale context marked until a successful run.
- A rewound, rebased or unavailable previous source commit triggers a fresh source index. Deletions and renames appear as net deletion/addition pairs. The delta covers final tree state. Read commit history for changes that were reverted inside the interval.
- Scope is recorded as counts. Source maps contain safe committed paths, blob identifiers, symbol names and line numbers, import hints and Spring mapping line numbers. The delta lists added and removed declarations, changed Python AST fingerprints, and up to ten Java/Python importer candidates per changed path. Importer candidates use names and are a starting point for verification. Check same-package references, runtime wiring, Java and JavaScript body changes and configuration semantics with scoped source and tests. The generator omits source literals, raw sessions, logs and configuration values.
- A failed focused suite, corrupted checkpoint or competing publication causes the job to fail before replacing a valid ref. Examine the Actions receipt first. For a corrupted generated ref, an authorized maintainer can publish a new commit from a clean checkpoint through the same branch contract. Preserve the history for audit.
- If the source advanced exactly during publication, the checkpoint remains pinned to the analyzed SHA and the run fails with a stale publication receipt. Reconcile the latest source SHA on the next run.
- Routine refresh has zero model, web-search and Devin calls. Bring one focused reviewer for ambiguous design changes or gaps in test evidence. Avoid hydrating a skill catalog in a new ChatGPT web session.

## Validation and measurement

Run `python -B -m unittest discover -s scripts -p test_git_shared_context.py -v`. Before publication, the focused suite verifies the context generator at the validator SHA. Product tests have their own checkpoint field and need separate evidence.

Compare both restoration paths at the same source SHA with the same question. Record source files and reads, UTF-8 bytes, characters and estimated tokens, observed timing and verified answers. Keep actual web token counters, remote tool calls and billing unknown when the account cannot expose them. The generation checkpoint records elapsed milliseconds, source files parsed, scope and the source-map hash.

For the reproducible baseline proxy, refresh with the desired source branch and `--output <snapshot.json>`, then run `python -B scripts/benchmark_git_shared_context.py <snapshot.json> --branch <branch>`. Keep benchmark outputs with the corresponding acceptance receipt.

## Codex return path

1. Resolve the current branch and compare it to the incoming source SHA. For differences, inspect the touched paths, owning rules and existing verification evidence before deciding whether the requested change still applies.
2. Record the scoped change and observed tests using the established work checkpoint and reviewed commit path. Add a durable fact to MEMORY or a failed approach to LESSONS only when it will help a later task. Keep a source SHA, evidence path and test state with each record. Route unresolved decisions and unverified claims through the task checkpoint.
3. Use the hook receipt to confirm local awareness. Check the GitHub source SHA and the separate context commit before sending an exact-link handoff back to Pro.

| Work | Load first | Load on demand |
| --- | --- | --- |
| Git topology and read-only comparison | `demo1-git-readonly-safe` | Commit ownership and publish checks when a write is requested |
| Authorized commit or publication | `demo1-conditional-auto-commit` | `demo1-git-secret-guard` for the publish boundary |
| Managed Devin run admission, exact-ID recovery and review | `demo1-swe21-sol-orchestrator` | `demo1-devin-offload-orchestrator` for a new execution packet |
| Usage and context analysis | `session-evidence-analysis` | `demo1-session-friction-audit` for detailed failure attribution |

For a resumed task, keep the owning skill path and its source revision alongside the verified checkpoint. Reopen the skill if its revision or the task's scope changed. Route broader task types through the existing project skill router.
