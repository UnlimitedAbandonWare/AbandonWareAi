# Devin headless runner

Usage: `python -B proc-toolkit/re-got/runners/devin/run_devin.py --spec spec.json`
Test hooks: `--devin-bin <executable>` and `--count-override <nonnegative integer>`.
Spec keys follow `_contract/CONTRACT.md`: id, runner="devin", brief OR brief_path,
workdir, timeout_s (positive integer), dry_run (boolean), out_dir, cap (default 20).
Relative spec paths resolve against the spec file's directory.
Outputs: out_dir/result.json and result.md (at most 30 lines), brief.txt, final.txt.
The child receives --export out_dir/last_message.json; last_message_path names
that export only if the current child produced/updated it. No conversation parsing.
JSON effort is an empty string because no Devin effort flag is specified.
Exit codes: 0 ok/dry_run; 2 fail/blocked/cap_full; 3 timeout; 1 internal error.
Malformed specs are blocked/schema. Inventory failures block/permission.
Dry runs prepare guarded prompts without launching or querying processes.
--count-override also exercises the cap on dry runs; count >= cap returns 2.
Live execution counts Win32_Process devin.exe roots containing --prompt-file.
Timeout returns promptly and leaves the child running; inspect before resubmitting.
Child output is reduced to permission reason flags, never echoed or logged.
No retries, process stopping, dependency installation, or paid API calls.

Reused: CONTRACT.md; devin_dispatch.ps1 Build-Args accept-edits conventions
(--permission-mode accept-edits --respect-workspace-trust true --model swe-2-max
--prompt-file final.txt --export last_message.json), without -p or resume flags.
The sibling runners/prehook/prehook.py CLI is called in-process when present;
otherwise prehook_fallback.py supplies the same required guards and reuses
var/codex-opt-20261024/dispatch-preamble/PREAMBLE.txt when present.
The shared skill draft was absent at intake; CONTRACT.md is authoritative.

Tests: `python -B -m unittest discover -s proc-toolkit/re-got/runners/devin/tests -p "test_*.py"`
Tests use synthetic children and task-local temporary directories; no model calls.
Live Devin/model execution: NOT_RUN (dry-run-only authorization).
Goal tracking: NOT_RUN (persistent-thread goal tools unavailable in this CLI).
BLOCKED: none
