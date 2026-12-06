# D06 WP5-5 Root Containment & Link Bypass Guard Audit

Run: `devin-sub/20261205-231811-devin-06-wp5-5-root-containment-66e702`  
Date: 2026-12-05 UTC  
Target: `scripts/runtime_launcher_classify.py` (read-only audit; product source unchanged)

## Verdict

PASS for the scoped audit harness. The current implementation rejects all executed escape attempts with `UNKNOWN` / exit 2, while valid `g2-runtime` receipts are receipt-verified. No main runtime port was touched and no real process was started or signaled.

Important interpretation: a valid `candidate` receipt is a successful receipt verification but intentionally classifies as `SECOND_INSTANCE` / exit 3, not `MAIN_LAUNCHER` / exit 0. This is the classifier's documented role split at `scripts/runtime_launcher_classify.py:397-404`.

## Acceptance evidence

| Acceptance | Result | Evidence |
|---|---:|---|
| Isolated Windows junction/symlink/prefix test script + JSON results in `var/port-engine-poc/v2/d06-wp5-5-path-guard/` | PASS | Harness: `var/port-engine-poc/v2/d06-wp5-5-path-guard/wp5_5_path_guard_harness.py:313-521`; JSON: `var/port-engine-poc/v2/d06-wp5-5-path-guard/results.json:1-37`; command `python -B var/port-engine-poc/v2/d06-wp5-5-path-guard/wp5_5_path_guard_harness.py` -> exit 0 (`data/agent-handoff/devin-sub/20261205-231811-devin-06-wp5-5-root-containment-66e702/harness-run.log`) |
| All escape attempts return `UNKNOWN` (exit 2) while valid g2-runtime main/dev/candidate receipts pass | PASS | Summary `15/15` pass, `12/12` escapes `UNKNOWN` exit 2, `3/3` valid receipts pass: `var/port-engine-poc/v2/d06-wp5-5-path-guard/results.json:351-360`; valid rows: `results.json:40-110`; escape rows: `results.json:111-349` |
| Report in `docs/ops/port-engine-redesign-20261205/v2/workers/d06-wp5-5-path-guard.md` | PASS | This file |

Additional focused regression: `python -B scripts/test_port_engine_redesign_v2.py TestPortEngineRedesignWave2.test_wp5_5_reparse_junction_and_sibling_escape_rejected` -> exit 0 (`data/agent-handoff/devin-sub/20261205-231811-devin-06-wp5-5-root-containment-66e702/focused-unit.log`).

## Implementation audit

1. **Component containment, not string-prefix containment.** `_norm_parts()` normalizes components with `os.path.normcase` (`scripts/runtime_launcher_classify.py:107-109`). `_resolve_non_reparse_under_root()` compares normalized component tuples before accepting a candidate (`scripts/runtime_launcher_classify.py:136-140`) and repeats the containment check after final resolution (`scripts/runtime_launcher_classify.py:157-159`). This defeats the sibling-prefix shape `src-evil` vs `src`; the harness confirms `escape.sibling-prefix-absolute` -> `UNKNOWN` exit 2 (`results.json:111-128`).

2. **Unsafe Windows path syntax is rejected before trust is granted.** Empty/NUL, UNC/device-namespace prefixes, drive-relative `C:foo`, alternate-data-stream colons, and `..` segments are rejected in `_has_unsafe_path_syntax()` (`scripts/runtime_launcher_classify.py:111-126`). Harness rows for receipt `..`, command-token `..`, drive-relative, UNC, and ADS all produced `UNKNOWN` exit 2 (`results.json:129-218`).

3. **Junction/reparse traversal is checked per path segment.** The guard tests symlink mode or `FILE_ATTRIBUTE_REPARSE_POINT` (`scripts/runtime_launcher_classify.py:100-104`), walks every intermediate component with `os.lstat()` before final resolution (`scripts/runtime_launcher_classify.py:141-150`), then verifies the final object type and containment (`scripts/runtime_launcher_classify.py:151-164`). Actual unprivileged Windows junctions replacing `run`, `g2-runtime`, and `runs` were created in the isolated fixture; each attack classified as `UNKNOWN` exit 2 (`results.json:219-284`).

4. **Receipts themselves are inside the trust boundary.** The runtime root must be a non-reparse directory (`scripts/runtime_launcher_classify.py:197-208`); `run/g2-runtime`, `runs`, each `<role>.json`, and the receipt-declared argfile are all resolved through the same non-reparse contained path helper (`scripts/runtime_launcher_classify.py:209-240`). Receipt bytes and argfile bytes are size-bounded and checked for pre/post read metadata stability (`scripts/runtime_launcher_classify.py:167-185`).

5. **Failure direction is closed.** If receipt verification fails for a Java `@argfile` holder, classification is explicitly `UNKNOWN` exit 2 (`scripts/runtime_launcher_classify.py:393-408`). Verified `main`/`dev` become `MAIN_LAUNCHER` exit 0, while verified `candidate` becomes `SECOND_INSTANCE` exit 3 (`scripts/runtime_launcher_classify.py:394-405`).

## Harness execution summary

- Platform/Python: `win32`, Python `3.11.15` (`results.json:8-9`).
- Isolation: synthetic process table only; zero real processes started, zero signals, zero main ports touched (`results.json:10-17`).
- Source integrity: `scripts/runtime_launcher_classify.py` SHA-256 before and after both `e2ea509f58503967d84eae786b689b3f6f8d095d73964f9b0fbe8cc12fdd8c75` (`results.json:4-7`).
- Fixture cleanup: `fixturesRemoved: true` (`results.json:14-16`).
- Actual directory junction creation was available and used (`results.json:18-23`).
- File symlink creation was not available in this unprivileged session (`winerror=1314`); therefore final-file symlink cases were executed as targeted `lstat` symlink/reparse-attribute simulations, not as real symlink object creation (`results.json:24-27`, `results.json:285-328`).

## Test matrix

| Group | Cases | Observed |
|---|---:|---|
| Valid controls | 3 | `main` -> `MAIN_LAUNCHER` exit 0; `dev` -> `MAIN_LAUNCHER` exit 0; `candidate` -> receipt-verified `SECOND_INSTANCE` exit 3 (`results.json:40-110`) |
| Relative/prefix/parser escapes | 6 | sibling absolute prefix, receipt `..`, command `..`, drive-relative, UNC, ADS -> all `UNKNOWN` exit 2 (`results.json:111-218`) |
| Actual Windows junction escapes | 3 | junction at `run`, `g2-runtime`, `runs` -> all `UNKNOWN` exit 2 (`results.json:219-284`) |
| Symlink/reparse attribute escapes | 3 | argfile symlink attributes, receipt symlink attributes, intermediate `runs` reparse bit -> all `UNKNOWN` exit 2 (`results.json:285-349`) |

## Residual audit notes

1. **TOCTOU is reduced, not eliminated.** `_read_bounded_stable_bytes()` checks `lstat` before and after reading (`scripts/runtime_launcher_classify.py:167-185`), but validation and the read still use path-based operations and do not pin every parent directory handle. A hostile same-size/same-mtime replacement during a narrow race is outside the proven guarantee. This lane did not patch source because the write boundary allows only this report and PoC artifacts.
2. **Actual file symlink creation remains NOT_RUN on this host** because Windows returned `winerror=1314`; no privilege or policy bypass was attempted. The symlink branch was still exercised through direct `lstat` attribute simulation, and actual junctions did exercise real Windows reparse-point traversal rejection.
3. **Unquoted whitespace-bearing @argfile tokens are not a supported positive form** because the token regex accepts quoted tokens or non-whitespace tokens (`scripts/runtime_launcher_classify.py:80`). That failure direction is safe (`UNKNOWN`), but a future launcher emitting unquoted paths with spaces would not validate.

## Scope boundary

Changed only the assigned worker report, `var/port-engine-poc/v2/d06-wp5-5-path-guard/`, and this lane's `data/agent-handoff/devin-sub/20261205-231811-devin-06-wp5-5-root-containment-66e702/` result files. No product/script source edit, no git write, no secret read, no 18180-18182/caddy interaction.
