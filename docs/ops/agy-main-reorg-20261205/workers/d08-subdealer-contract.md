# Antigravity and Codex handoff contract

Antigravity Main Engine coordinates the wave plan in the user-operated Antigravity client. Codex Desktop can take an authorized, leased slice or return a user-directed hotfix during an active wave. Both clients use the same task identity and the existing manual Orchestra continuation. The user opens the brief in the receiving client. The sender releases its write scope before the receiver starts writing, and a return gives the engine evidence to inspect.

The [handoff schema](../../../../data/agent-handoff/agy-main-reorg-20261205/workers/d08-subdealer-contract.json) caps each compact JSON payload at **1,599 UTF-8 bytes**. Count the full payload, including whitespace and escapes. Keep the existing signal envelope and referenced receipts outside that count. Send the task ID, pinned HEAD, owned paths, raw-byte SHA-256 preimages and postimages, verification receipt reference, issue IDs, and the next acceptance check ID. Resolve the check ID to its command and expected result in the local task record. Keep transcripts, patches, raw logs, and credentials out of the packet. If it exceeds the limit, move details to the existing receipt or split independent work into authorized child tasks. Hold an indivisible slice that still exceeds the limit.

## Send, return, and resume

1. Register the authorized slice in the existing journal and Orchestra signal. A `request` can travel either way. It carries current preimages, an empty postimage map, and a null receipt. A `return` follows the immediate parent in the same `signalStore` and carries complete postimages and any observed receipt. A `hotfix` travels from Codex to Antigravity and links to the affected task or registered hotfix checkpoint. Reuse the original task and native run IDs in the local records. [Manual development handoff](../../../agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md#manual-development-handoff)
2. Verify signal lineage, repository, branch, HEAD, scope and live hashes before acting. Preimages come from the live worktree, so they capture previously dirty files. Both maps use the exact canonical owned path set when a return or hotfix is submitted. A null hash represents proven absence. A read error is an unknown state. Reject path aliases and overlapping ownership before any write.
3. Under the affected scope's exclusion, reconcile the whole slice. Compare the accepted baseline to the declared preimages and the current worktree to the submitted postimages. Independently resolve and hash the local verification receipt. Require a matching observed PASS, task, lineage, base, full scope and postimages, and the acceptance inputs and checks being credited. Missing coverage leaves the corresponding acceptance open even when all files match. A repeated receipt is a no-op while the live postimages still match.

## Absorb a user-directed Codex hotfix during a wave

| Event | Affected work | Healthy disjoint work |
| --- | --- | --- |
| Codex starts a hotfix for path `A` | Fence tasks that write `A` or depend on its pending contents. Record the current bytes as the hotfix preimage. Hold a previously prepared Antigravity patch for `A`. | Keep running and admitting work whose paths and required inputs are proven disjoint. |
| Codex returns a postimage for `A` with a pending receipt | Keep the new bytes in place. Record observed drift without promoting the verified baseline. Hold stale patch apply, rollback, and acceptance for `A`. | Keep current ownership, run IDs, and valid receipts. |
| Codex releases the scope and a matching receipt becomes verified | Recheck the live postimage and receipt under scoped exclusion. Record the delta and update the baseline and affected preimages together, leaving the file in place. Discard stale candidates, replan remaining work against the new bytes, and rerun checks whose inputs changed. | Continue without restarting the wave. Keep acceptance evidence whose inputs still match. |
| Another edit changes `A` after verification | Hold the affected slice and preserve the newer bytes. Reconcile against the original owner and obtain fresh evidence. A prior PASS confers no right to restore its corresponding file. | Continue wherever disjointness remains proven. |

Before apply or rollback, hold the same exclusive scope through a fresh preimage check and the write. Rollback uses the transaction's recorded apply-time postimage as its expected current hash. A failed comparison parks the affected atomic slice before any write. If inventory is incomplete, preserve existing fences and hold any proposed write whose exclusion is unproven. If the user edited without a coordinated lease, reconcile the drift and establish an exclusive write window before attempting an edit. A changed HEAD requires a reviewed baseline refresh for affected work and fresh proof before reusing disjoint evidence.

The current campaign engine collects shared lease fences, observes drift, and matches verified Codex queue tickets to live file hashes. It can update its observed baseline before verification. Use the receipt and reconciliation rules above when crediting a verified handoff. The schema is an operator contract. The engine's `absorb-codex` path currently requires a readable file and a string postimage to match a ticket. A creation or deletion that the bridge cannot reconcile stays open pending separate verification. [Existing engine implementation](../../../../scripts/agy_continuous_engine.py#L921)

## Example packets

These are illustrative values for one existing file. The request goes from Antigravity to Codex. The hotfix reports the resulting delta to Antigravity. `verify-d08-42` resolves to the local receipt, and `recheck-affected` resolves to the next acceptance check.

```json
{"v":1,"kind":"request","from":"agy","to":"codex","taskId":"hotfix-42","baseCommit":"10c49d72fd2f97d4b49db69bac68a1a276ace27d","ownedPaths":["scripts/sample.py"],"preimages":{"scripts/sample.py":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},"postimages":{},"verificationReceipt":null,"openIssues":[],"nextAcceptance":"recheck-affected"}
```

```json
{"v":1,"kind":"hotfix","from":"codex","to":"agy","taskId":"hotfix-42","baseCommit":"10c49d72fd2f97d4b49db69bac68a1a276ace27d","ownedPaths":["scripts/sample.py"],"preimages":{"scripts/sample.py":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},"postimages":{"scripts/sample.py":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"},"verificationReceipt":{"id":"verify-d08-42","sha256":"cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc","result":"PASS"},"openIssues":[],"nextAcceptance":"recheck-affected"}
```
