## Change

- User-visible behavior and reason for the change
- Owning source path and scope
- Rollback or disable path, when applicable

## Local verification

- PR head SHA
- Rulecheck result and evidence link
- Focused check, exit code, and artifact SHA-256
- For `/chat` changes, affected scenario and baseline/result on `127.0.0.1:18180` or a clearly labeled mock

Use `UAW.txt` (`[uaw:strategy-selection]` and `[uaw:current-source-map]` §8) when recording a strategy change. Keep credentials, private prompts, and raw traces out of the PR.

## Greptile second review

- State: `NOT_RUN` / `SKIPPED_DOCS_ONLY` / `PENDING` / `UNAVAILABLE` / `REVIEWED`
- For `REVIEWED`, record the Greptile review or check URL, verified App identity, reviewed head SHA, observed conclusion, and disposition of actionable findings.

Do not request a review for docs-only changes. For the pilot, a maintainer may request one manual Base review after confirming the App has access to this repository, approved credits are available, automatic recharge is off, and the effective tier and add-ons will not raise the cost. A new head SHA makes the previous review stale. Local rulecheck remains required for source changes regardless of the remote state. A skipped, missing, stale, or failed check does not establish a successful second review.
