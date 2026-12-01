# Stateless Codex runner

Usage: `python -B proc-toolkit/re-got/runners/codex/run_codex.py --spec spec.json`
A positional `spec.json` is also accepted; exactly one spec must be supplied.
Spec fields and result.json keys follow `_contract/CONTRACT.md`.
Paths inside the spec resolve relative to its directory; use absolute paths for handoffs.
Required fields: id, runner="codex", brief OR brief_path, workdir, timeout_s,
dry_run (boolean), out_dir. cap is accepted (Codex has no Devin cap check).
Optional model/effort must equal gpt-6.1-sol/ultra; other values are blocked.

Artifacts in out_dir: result.json, result.md (<=30 lines), brief.txt, final.txt,
command.json, and last_message.txt if a child produces it.
The command uses the newest bundled LOCALAPPDATA/OpenAI/Codex/bin/*/codex.exe,
exec --json -o last_message.txt -m gpt-6.1-sol -c model_reasoning_effort="ultra",
-C workdir --ephemeral -, with final.txt supplied on stdin.
dry_run writes the prehooked prompt and command and never starts a child.
Exit codes: 0 ok/dry_run; 2 child failed/blocked; 3 timeout; 1 internal/input I/O.
Missing spec/file or malformed JSON exits 1; readable invalid spec fields are blocked.
Without a readable out_dir, the canonical result JSON is emitted on stdout only.
401/403/429 and permission diagnostics are blocked/permission, with no retries.
Timeout returns without killing the child; it may continue until it exits itself.
There are no sessions, retries, process-control operations, or model fallbacks.

Reused: CONTRACT.md; shared prehook.py through importlib and its CLI main(argv).
When absent, an idempotent minimal prehook is included locally; it also reuses
var/codex-opt-20261024/dispatch-preamble/PREAMBLE.txt when present.
An existing but broken shared prehook fails closed; it is never bypassed.
The shared proc-toolkit schema targets different keys and is not reused.
Raw child stdout is discarded; stderr is inspected privately and never published.

Test hook: --codex-bin accepts an executable path or a JSON argv prefix, e.g.
`--codex-bin '["python", "-c", "import time; time.sleep(2)"]'` (shell quoting varies).
Tests use only dry-runs or synthetic Python children; no model/API calls.
Run: `python -B -m unittest discover -s proc-toolkit/re-got/runners/codex/tests -p "test_*.py"`
Verification: 25 tests passed; tests/unittest.log records the acceptance run.
Goal tracking: NOT_RUN; this headless thread rejects goal tools (persistent thread required).
BLOCKED: none
