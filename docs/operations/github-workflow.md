# GitHub publication workflow

The Windows checkout owns application source and the local development environment. GitHub `main` is the reviewed public distribution. Keep the Gradle layout and Windows operator entrypoints in their current locations while their call sites depend on them. Review reusable agent tools individually. Keep machine profiles, sessions, task receipts, caches and generated artifacts outside the public candidate.

## Review a change

Open an issue or use an existing task ID. Record the purpose, agent and owned paths, starting commit, reproduction, affected behavior, checks and remaining risks. Attach that record to the PR or the existing local task journal. Use explicit evidence for each transition.

| State | Required evidence |
| --- | --- |
| Planned → In progress | Task ID, pinned base, owner and file scope |
| In progress → Verification | Exact change list, reproduction and relevant checks |
| Verification → Review requested | Independent result and remaining limitations |
| Review requested → Approval pending | Exact candidate, one parent, reviewed tree and selected blobs |
| Approval pending → Ready to publish | User approval of the exact candidate for the intended GitHub branch |
| Ready to publish → Published | The remote branch was read back at the approved SHA |
| Any state → Held | Specific blocking check, retained candidate state and next check |

Do not attach command output containing credentials, session data, private prompts or personal paths to a public issue. Git history and the PR provide the durable record. Local journal receipts preserve agent coordination and diagnostics.

## Windows launcher

Double-click `Git-Ship-Main.bat` to see local branch and tracking SHA, staged and unstaged changes, rename pairs when Git recognizes them, path classes and held changes. The menu refreshes GitHub `main`, prepares explicitly selected files, compares candidates, accepts an exact approval phrase, resumes a paused run and shows local publication receipts. `--status --online` shows a fresh remote observation without opening the menu. Redirected input runs the status view.

```powershell
.\Git-Ship-Main.bat --status --online
.\Git-Ship-Main.bat --prepare issue-123 --take docs/example.md
.\Git-Ship-Main.bat --review-candidate CANDIDATE_SHA --base BASE_SHA
.\Git-Ship-Main.bat --compare-candidate CANDIDATE_SHA --base BASE_SHA
```

Repeat `--take` for each approved review input. Prepare captures regular text files as exact bytes in a separate Git index and uses current GitHub `main` as the only parent. It protects staged and owned paths and rejects ignored files, local-only scopes and suspected secrets. An unrelated staged file or lease does not stop a disjoint selection. The tool writes a dedicated candidate ref and a receipt under `var/git-ship-main/` if full review passes. The receipt records the path and blob IDs, draft subject, base and candidate SHA. It also records a held result when preparation reaches review and the guard blocks it.

The automatic path accepts explicit additions and edits. Deletions, moves, agent instructions, permission changes, workflow changes, environment templates and binary assets require separate scope review. A current tracked file can still be a removal candidate even when `.gitignore` matches it. A public deletion must be a change against the public branch, with local usage and caller checks completed before approval.

Inspect the actual candidate before approval. The candidate review covers the final tree and the added commit. Exact, already-reviewed inherited allowances may apply to unchanged baseline blobs. Any finding in selected content, unapproved baseline finding, or incomplete scan holds publication. Known chat export filenames are excluded. Selected blobs are also checked for recognized exports and explicitly labeled personal identifiers when preparing, resuming or publishing a candidate. The text comparison withholds the patch if a prior blob contains a recognized private format or exceeds the inspection limit. Review the commit's author identity and private content outside the patterns the tool recognizes.

```powershell
.\Git-Ship-Main.bat --publish-candidate CANDIDATE_SHA --base BASE_SHA --approve CANDIDATE_SHA
.\Git-Ship-Main.bat --verify-candidate CANDIDATE_SHA
.\Git-Ship-Main.bat --resume-candidate CANDIDATE_SHA --base BASE_SHA
.\Git-Ship-Main.bat --history
```

Type `PUBLISH` followed by a space and the full candidate SHA in the menu, or use `--publish-candidate` with `--approve`, to approve publication. The tool requires the repository's active pre-push guard, an approved GitHub destination and an unchanged remote base. It uses a normal fast-forward push of that one commit and checks the remote SHA afterward. The published receipt binds the base, candidate and observed remote SHA. When GitHub requires a PR, follow the existing reviewed PR procedure for the same candidate.

After an interrupted push, resume with the same candidate and base. If GitHub already reports the candidate SHA, resume records that observation. If GitHub remains at the reviewed base, resume rechecks the candidate and returns it to approval pending. For a moved base, prepare a new candidate. The validated transport uses the HTTPS `origin` and Git's credential helper. Authentication, access and rate-limit failures require investigation before another attempt. Receipt history shows recorded local observations. Use a live check when you need the current remote value.

For an isolated preview or the existing connector-based publication procedure, start from the same public base and carry the exact file list and reviewed commit through the handoff. [Connector publication and recovery](../kb/github-publication-schedule.md)
