# d07-wp5-5 CLI Redaction Guard

Status: PARTIAL — survey and synthetic corpus completed; `mask()` preserves benign numeric flags, but two `-D*pass*` synthetic cases remain unmasked. Product/script source edits are outside this worker's write boundary.

## Evidence policy

No real secret values were opened, printed, or copied. The scanner writes counts, file:line references, key names, value lengths, and value classes only; secret-material filenames are skipped without opening (`var/port-engine-poc/v2/d07-wp5-5-redaction-guard/cli_auth_pattern_survey.json:8`). All mask inputs use unique synthetic dummy values from `var/port-engine-poc/v2/d07-wp5-5-redaction-guard/synthetic_corpus.json`.

## CLI auth/flag survey

Command run from project root:

`python -B var\port-engine-poc\v2\d07-wp5-5-redaction-guard\scan_cli_auth_patterns.py` -> exit 0

Coverage and limits (`cli_auth_pattern_survey.json:14-21`):

- 89,235 candidate files under `scripts/` and `run/`.
- 15,611 text files scanned.
- 1,936 secret-named files skipped without opening.
- 591 files over 5 MiB skipped; 71,097 unsupported/binary files skipped; 0 read errors.
- The counts below are regex-shaped occurrences for triage, not proof that each occurrence is a live credential.

Observed pattern counts (`cli_auth_pattern_survey.json:23-91`, `:92-103`, `:426-433`, `:566-573`):

| pattern family | count | notes |
|---|---:|---|
| `--token <value>` / `--token=<value>` | 3 | all in script/config context |
| `--api-key <value>` / `--api-key=<value>` | 2 | all in script/config context |
| `-D*pass*=<value>` | 0 | no strict command-token-shaped occurrence found in scanned text |
| `Bearer <value>` | 155 | 146 script/config, 1 documentation, 8 runtime-artifact |
| `Basic <value>` | 16 | all in script/config context |
| URL `user:pass@host` | 22 | all in script/config context |
| benign `--server.port` numeric refs | 38 | reference census only |
| benign `--token-budget` numeric refs | 2 | reference census only |

Representative redacted references, not raw lines:

- `scripts/test_port_engine_redesign_wp5.py:493` — existing synthetic `--api-key`, `--token`, and Bearer mask coverage (`cli_auth_pattern_survey.json:32-47`, `:67-83`).
- `scripts/tests/test_post_boot_03_health.py:602` — token-like command fragment redaction test (`cli_auth_pattern_survey.json:41-55`).
- `scripts/agent_eye/process_tree.py:440` — `--api-key` redaction self-test (`cli_auth_pattern_survey.json:76-83`).
- `scripts/chat_rag_golden_browser_tests.js:15` and `scripts/codex_work_checkpoint.py:114` — URL userinfo fixtures (`cli_auth_pattern_survey.json:566-754`).

## `runtime_launcher_classify.mask()` implementation points

- Redaction regexes are defined in `scripts/runtime_launcher_classify.py:35-64`.
- `mask()` applies URL-userinfo, header, auth-scheme, CLI-flag, key/value, and raw-token substitutions in `scripts/runtime_launcher_classify.py:284-293`.
- Masked command excerpts are emitted for chain and foreign-launcher diagnostics at `scripts/runtime_launcher_classify.py:363` and `scripts/runtime_launcher_classify.py:381`.
- Existing WP5 coverage checks quoted `--api-key`, `--token`, and Bearer values in `scripts/test_port_engine_redesign_wp5.py:491-496`; it does not cover `-Ddbpasswd` or bare `-Dpass`.

Focused existing test run:

`python -B scripts\test_port_engine_redesign_wp5.py` -> exit 0

## Synthetic mask corpus result

Command run from project root:

`python -B var\port-engine-poc\v2\d07-wp5-5-redaction-guard\test_mask_corpus.py` -> exit 4

JSON summary (`var/port-engine-poc/v2/d07-wp5-5-redaction-guard/mask_test_results.json:6-12`):

- 22 total cases; 20 passed; 2 failed.
- 2 leak-or-unmasked cases.
- 0 benign-corruption cases.

Failures:

1. `java-d-passwd`: the synthetic value in `-Ddbpasswd=<synthetic>` is still present in `masked_output` (`mask_test_results.json:81-94`).
2. `java-d-pass-short-edge`: the synthetic value in `-Dpass=<synthetic>` is still present in `masked_output` (`mask_test_results.json:97-110`).

Benign preservation evidence:

- `--server.port=18180` and `--token-budget=250` are byte-for-byte preserved in the equals-form control (`mask_test_results.json:282-292`).
- `--server.port 18180` and `--token-budget 250` are byte-for-byte preserved in the space-form control (`mask_test_results.json:295-305`).

Root-cause reading, not patched here: `_KV_SECRET_ASSIGN_RE` requires optional key prefix segments to end in `.` / `_` / `-` before the secret word and does not include bare `pass` as a secret word (`scripts/runtime_launcher_classify.py:54-61`). That explains why separated `boot.passphrase` is masked (`mask_test_results.json:113-123`) while concatenated `dbpasswd` and bare `pass` are not.

## Acceptance verdict

1. PASS — synthetic corpus and JSON outputs exist in `var/port-engine-poc/v2/d07-wp5-5-redaction-guard/` (`synthetic_corpus.json`, `mask_test_results.json`, `cli_auth_pattern_survey.json`).
2. FAIL — two synthetic `-D*pass*` values remain in masked output (`mask_test_results.json:81-110`). Benign numeric/flag args are preserved with zero observed corruption (`mask_test_results.json:282-305`).
3. PASS — this report is `docs/ops/port-engine-redesign-20261205/v2/workers/d07-wp5-5-redaction-guard.md`.

## Integration handoff

The Main Orchestrator integration lane owns any edit to `scripts/runtime_launcher_classify.py`. Recommended minimal direction: extend key/value secret-key recognition for `-D` properties containing concatenated `pass` forms such as `dbpasswd` and the bare key `pass`, while retaining the existing explicit exclusion for `token-budget` and preserving `--server.port` behavior. Re-run this worker's corpus after the integration patch; expected green command exit is 0.
