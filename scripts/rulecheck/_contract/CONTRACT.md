# rulecheck CONTRACT v1 (Grok Bot 2026-11-09 KST, owner: grokbot-rulechk)

Purpose: when any agent (Devin, Codex, Hermes, Grok) edits demo-1 source, detect edits that likely violate
project rules, report them with file:line, and propose/auto-apply deterministic fixes.
This is a COMPLIANCE checker. It never weakens, disables or bypasses any guard, safety policy or approval.

## Layout (scripts/rulecheck/)
| file | lane / owner |
|---|---|
| core.py, _contract/CONTRACT.md | contract (Grok Bot) - read-only for lanes |
| rules_catalog.yaml, catalog.py | D01 catalog |
| detectors/det_java_guards.py | D02 |
| detectors/det_hypernova.py | D03 |
| detectors/det_secrets.py | D04 |
| detectors/det_config.py | D05 |
| detectors/det_scripts.py | D06 |
| detectors/det_lease.py | D07 |
| semantic.py, semantic_config.json | D08 (Hermes/Ollama client) |
| autofix.py | D09 |
| run.py, report.py | D10 (CLI runner + report writer) |
| rulecheck_hook.ps1 (+ .githooks/pre-commit wiring) | D11 |
| hermes/**, hypernova_param_monitor.py | D12 |
| tests/test_<lane>.py | each lane writes only its own test file |

## Types (core.py)
- `Finding(rule_id, severity BLOCK|WARN|INFO, file src-relative '/', line 1-based (0=file), message, fix: Fix|None, source static|semantic)`
- `Fix(kind replace_line|insert_after|delete_line, line, old, new)` - only for deterministic, line-local fixes.
- `ChangedFile(path, old_text|None, new_text|None, added_lines {lineNo:text}, removed_lines [text])`
- Detector module = `detectors/det_<name>.py` exposing `detect(changes: list[ChangedFile]) -> list[Finding]`.
  Auto-discovered by `core.discover_detectors()`; NO registry file to edit. Must be pure (no network, no writes).
- Detectors read rule ids/severity from `catalog.load()` when available, but must still work with built-in
  defaults if `rules_catalog.yaml` is missing (fail-soft).

## Rule id families (D01 writes the full catalog; detectors use these prefixes)
GUARD-* (CitationGate/FinalSigmoidGate/PIISanitizer/DomainWhitelist removal, fail-soft/original-score fallback removal),
NOVA-* (Hypernova: maxAdjustment clamp/guardBand, Math.tanh delta projection, BodeClamp, TWPM p bounds, CVaR lambda),
SECRET-* (hardcoded keys/tokens; message masks value), CONF-* (caps on prod RAG paths, ProviderGuardConfig, RuleBreak token in config),
GIT-* / AGENT-* (git writes outside agent_git_vibe_commit.py, skip-permissions/full-access flags, 401/403/429 retry loops),
LEASE-* (edits to files pinned by another live run/lease/CLAIM).

## Runner (D10) CLI - frozen
`python -B scripts/rulecheck/run.py [--staged | --worktree | --files a b ...] [--semantic] [--fix] [--json OUT] [--md OUT] [--enforce]`
- default output dir `var/rulecheck/<yyyymmdd-HHMMSS>/` (report.json + REPORT.md)
- exit 0 = no BLOCK (or not --enforce), 1 = BLOCK findings with --enforce, 2 = internal error (fail-soft: hooks treat 2 as WARN)
- `--fix` applies only Finding.fix via autofix.py, with backup `<file>.bak-rulecheck-<ts>`, then re-runs detectors.

## Semantic (D08)
OpenAI-compatible chat endpoint, config in semantic_config.json:
`{"endpoint":"http://127.0.0.1:11434/v1","model":"qwen3-coder:30b","timeoutSec":60,"maxCallsPerRun":8}`
model/endpoint overridable by env RULECHECK_SEMANTIC_MODEL / RULECHECK_SEMANTIC_ENDPOINT (model may be swapped after a benchmark).
Endpoint down / non-JSON -> zero findings + one INFO, never BLOCK. Local only; no cloud fallback from rulecheck.

## Common rules for every lane
No git writes; never open .env/.secrets/auth.json/token files; no 401/403/429 retry; stdlib + PyYAML only (already installed);
tests are `python -B -m pytest -q scripts/rulecheck/tests/test_<lane>.py` (or unittest if pytest missing) with RED->GREEN evidence.
