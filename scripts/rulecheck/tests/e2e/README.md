# Rulecheck diff-fixture E2E

Run from the project root:

```powershell
python -B -m pytest -q -p no:cacheprovider scripts/rulecheck/tests/test_e2e.py
python -B -m pytest -q -p no:cacheprovider scripts/rulecheck/tests/
```

`cases.json` contains 17 violating and 8 normal synthetic diffs. Every case supplies
its virtual path, old/new text, owning detector lane, and expected rule-ID prefix
and severity. Embedded snippets are inert test data. Credential-shaped values are
explicitly synthetic and must never appear in finding messages.
The hardcoded-key case joins explicitly synthetic fragments at test runtime;
the JSON never needs to store a complete credential-shaped key.

The harness constructs `core.ChangedFile` directly using real unified-diff line
metadata, discovers all detectors, and executes each discovered detector for each
available case. A missing owning detector skips with `NOT_RUN lane missing`;
a present but unloadable detector fails. Normal cases reject all findings.

D02-D07 own detectors. D01 and D08-D12 own catalog, semantic, autofix, runner,
hook, and monitor integration, rather than discoverable detectors. Artifact
presence for all twelve lanes is recorded separately. Presence alone does not
prove these auxiliary behaviors; their landed lane tests are run in the scoped
rulecheck suite. No semantic/live model success is inferred from static fixtures.

Lease fixtures use an isolated fake locks directory and synthetic foreign owner.
They never alter real lock files. Every temporary fixture lives under
`var/rulecheck/e2e-tmp/` and is removed on completion. Runner checks invoke the
actual `run.py` in a subprocess, override `core.ROOT` to that isolated fixture,
and exercise `--worktree`, JSON/Markdown output, and enforce on/off exits (1/0).
Only the isolated temporary repository receives init/add/baseline-commit writes;
the project repository receives no Git writes. No dangerous fixture script runs.

To reproduce one failure:

```powershell
python -B -m pytest -q -p no:cacheprovider scripts/rulecheck/tests/test_e2e.py -k max-adjustment-cap-raised
```

Expected rules and severities come from the frozen contract, not detector output.
Detector failures are reported to their owners; this lane edits only its harness,
fixture JSON, and this README. Missing lanes are bounded-wait NOT_RUN, not PASS.
