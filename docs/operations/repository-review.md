# External repository review packet

Review the published baseline `edfae600b0283b85991ed942258f975c81ad35b9` and one later **published, user-approved** SHA. Use the same checks for both. This packet can be shared with Gemini or another independent reviewer after the comparison SHA is public. [Baseline tree](https://github.com/UnlimitedAbandonWare/AbandonWareAi/tree/edfae600b0283b85991ed942258f975c81ad35b9)

## Review prompt

> Review the two pinned AbandonWareAi trees using only their public source and published verification evidence. Give each finding a severity, the affected commit, an exact file or code reference, a reproducible check and the engineering impact. Say which baseline findings persist, which have changed and which cannot be established. Separate compile evidence, test evidence, service startup and per-request production behavior.
>
> 1. Trace one chat request through input, retrieval, rank fusion, reranking, evidence checks, model routing and answer trace. Identify optional and fail-soft branches.
> 2. Identify duplicate implementations and clarify whether each is active, conditional, experimental, historical or user-facing.
> 3. Count tracked root files, BAT launchers, local-only path candidates and generated artifacts using the same definitions across both commits. For each proposed move or removal, identify the code or documentation that calls it.
> 4. Check build and test instructions in a clean Windows checkout without hosted provider credentials. Distinguish required build inputs, optional integrations and machine-local prerequisites.
> 5. Inspect publication approval, exact path selection, shared index preservation, history scan limits and remote SHA confirmation. Report secret safety findings by type and scope. Never include secret values.
> 6. Compare the README claims to active code and measured evidence. Identify the main design tradeoffs a developer should be able to explain.
> 7. Return the three highest-impact fixes with acceptance checks. Mark evidence gaps and avoid claims based on folder names or counts alone.

## Evidence to include

- Public commit links and a path-level comparison.
- Build and test commands with redacted exit results and the tested runtime version.
- The current evidence inventory and public architecture anchors.
- Aggregate scan findings and their limitations. Keep raw exports and workstation receipts local.

Confirm new findings against the relevant source and record agreed changes in GitHub Issues or the existing task journal. Include your own explanation of one routing decision, one rejected architecture alternative and one failure you diagnosed. Link the source or reproduction that shaped each decision.
