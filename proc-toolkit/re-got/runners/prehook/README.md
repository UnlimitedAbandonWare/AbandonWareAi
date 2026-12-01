# re-got prehook

Stdlib-only forced preamble for stateless Codex and Devin runners.

Usage from the repository root:
```text
python -B proc-toolkit/re-got/runners/prehook/prehook.py --in brief.txt --out final.txt --runner codex
python -B proc-toolkit/re-got/runners/prehook/prehook.py --in brief.txt --out final.txt --runner devin
```
Module API: `apply(text, runner) -> str` (runner is `codex` or `devin`).
Import `prehook` from this directory or load the file with `importlib`.
Both interfaces report only `re-got prehook: redacted_lines=N` to stderr.
Whole secret-like lines become `[REDACTED]`; N counts lines, not matches.
No secret values or brief content are printed. Stdout is empty.
The contract defines no prehook stdout JSON schema; final.txt contains text.
CLI exits: 0 success, 1 input/output or internal error, 2 invalid arguments.
These CLI codes are local conventions where CONTRACT.md is silent.
The injected runner contract specifies exits 0/2/3/1 and all result.json keys.
Repeated application is stable; switching runner replaces the managed block.
The marker is `## re-got prehook`; its closing line is reserved for this tool.
Reused read-only: `var/codex-opt-20261024/dispatch-preamble/PREAMBLE.txt`,
resolved from the repository root, independently of the current directory.
Missing PREAMBLE.txt uses built-in safeguards; other read failures fail closed.
Secret-looking dispatch lines are redacted and included in N.
Paths containing .env*, .secrets, or auth.json are rejected before file access.
No dependency on other lanes; no model, network, process, or Git operations.
The named draft skill was absent; `_contract/CONTRACT.md` supplies the interface.
Test command:
```text
python -B -m unittest discover -s proc-toolkit/re-got/runners/prehook/tests -p "test_*.py"
```
Goal tracking: unavailable (headless thread has no persistent goal store).
BLOCKED: none
