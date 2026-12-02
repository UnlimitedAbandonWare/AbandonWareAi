# re-got errnorm

Offline normalization using Python 3.11 stdlib only; no process or API access.

## Usage
`python -B proc-toolkit/re-got/errnorm/normalize.py --in error.txt --out result.json`
`--in` accepts a JSON object, JSON string, or plain-text file; `.json` selects JSON parsing.
Text decoding supports UTF-8/BOM, PowerShell UTF-16/BOM, and Korean Windows CP949.
Import `normalize(text_or_dict)` from `normalize.py` for the same operation in-process.
Output has exactly `error_class`, `message`, `pid`, `port`, `uid`.
PID and port are integers or null; port range is 0..65535; UID is a string or null.
Valid structured identifiers override extracted identifiers; input objects stay unchanged.
Unknown text, malformed JSON/records, and invalid identifiers map to `schema`.
Credential assignments and authorization tokens in messages are redacted.
Credential paths (`.env*`, `.secrets`, `auth.json`) are refused without reading them.

## Rules
| Class | Examples |
|---|---|
| permission | WinError 5, PermissionError, AccessDeniedException, HTTP 401/403/429, 액세스가 거부되었습니다 |
| crash | fatal/segmentation errors, JVM exceptions, nonzero exits, HTTP 5xx except 504 |
| zombie | dead/orphan/defunct processes, address already in use, 좀비 프로세스 |
| timeout | deadlines, TimeoutException, HTTP 408/504, 시간이 초과 |
| schema | malformed data, missing files/commands, other HTTP 4xx, 찾을 수 없습니다 |
Permission takes precedence; other specific matches use crash > zombie > timeout > schema.
Traceback/unhandled-exception wording is a crash fallback after specific causes.

## Exit codes and verification
0 = normalized result written, including detected errors and malformed input.
1 = input/path/output I/O failure; 2 = invalid CLI arguments (argparse).
CONTRACT.md has no errnorm-specific exit table; shared handled=0/internal=1 conventions apply.
`python -B -m unittest discover -s proc-toolkit/re-got/errnorm/tests -p "test_*.py"`
Verified: 86 tests PASS, including 53 message samples across all five classes; see tests/verification.log.
Reused: five classes, priority/no-retry policy, and raw_errors.json example messages/shapes.
Shared schema.py was consulted; no cross-lane module or runtime dependency is required.
The named re-backtrack-got-sol61 skill draft was absent at intake; CONTRACT.md is the SSOT.
Goal tracking tools are unavailable in this headless session (persistent thread required).
BLOCKED: none
