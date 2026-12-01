# Intake & Collision Procedure

Detail split from `SKILL.md` to stay within the 8,192-byte per-file skill budget without losing any contract invariant.

1. Read the declared directive and record its origin by redacted identifier or hash when useful. Treat every Notebook claim as a hypothesis.
2. Prove the literal C root is live: it exists, Git resolves to the same local non-UNC path — for an agent whose contract excludes Git entirely (e.g. the Devin loop), canonical path + root markers via `agent_preflight.py` stand in — and closest `AGENTS.md` is reread. Otherwise `HOLD c-canonical-unavailable`; never fall back to Y or infer another checkout. Reconfirm the touched targets' active Gradle sourceSets against the current build files (not a full survey); when that proof is missing, use `HOLD active-sourceset-uncertain`.
3. Before accepting each Y, C, or relative target, run once for that target:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File `
     .\.agents\skills\demo1-desktop-canonical-goal-intake\scripts\resolve_desktop_directive_target.ps1 `
     -DirectivePath <declared-target>
   ```

   Only `status=PASS` and `reason=match` let a target enter later C-side mutation gates. Resolver output proves routing only and never authorizes a write. Lexical-only output is supporting/evidence-needed.
4. Run C-rooted collision intake: PatchDrop inventory, active leases, target preimages, real index/ref operation state (skipped entirely when the agent's contract excludes Git), and ports only when runtime proof requires them. Preserve unrelated changes.
5. Keep Browser, Computer, and Supabase separate. They are run only when required; Supabase is read-only supporting evidence. A Y-side test, UI response, provider report, or hash cannot certify the C postimage.
6. When an incoming SourceDirective declares stages, read [Declared stages](directive-rebinding-contract.md#two-stage-contract): Stage 2 requires Stage 1 GREEN and release, independent RED, fresh preflight, and a newly acquired lease; never carry Stage 1 ownership or evidence into Stage 2. No remaining causal candidate yields `no_additional_candidate` without a write.
7. Read [the directive rebinding contract](directive-rebinding-contract.md) for target input classification, exact output fields, failure labels, and examples. Emit one precise next proof and no fallback root.
