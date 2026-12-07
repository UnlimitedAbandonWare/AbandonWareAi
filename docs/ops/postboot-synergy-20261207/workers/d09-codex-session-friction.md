# d09 — Codex session friction / safe-search CLI 분석

## 결론 (3줄)
1. raw `rg` 마찰의 핵심은 no-match exit 1 자체보다 PowerShell pipeline/semicolon 형태를 telemetry가 거의 인식하지 못하고, 인수 오류 exit 2도 exit 1로 붕괴해 섞이는 것이다.
2. `codex_safe_search.py`는 이미 no-match를 exit 0으로 정규화하지만, `codex_triage_cli.py`에는 `files` passthrough가 없고 positional path/ports 숫자 shorthand가 없어 실사용 진입 마찰이 남아 있다.
3. 측정 표본에서 세 target script 호출/언급은 0건이므로, 최소 패치 후 라우팅 예시와 한 번의 재측정으로 채택률을 확인하는 운영 변경이 필요하다.

## 검증된 근거

### 1) 계량 스냅샷과 coverage
- 브리프 baseline은 737 calls / 90 failed=12.21%, `rg` 57/310 failed, MCP 2 calls다. 활성 rolling log라 이번 run에서 byte-identical 재현은 하지 않았다.
- 공식 bounded summary 실행 `python -B scripts\codex_session_friction.py --days 3 --tool-summary --max-files 24 --json-out ...`는 exit 0이었다. coverage는 eligible 617 / selected 24 / opened 24 / 21,275,562 bytes / tail-cut 14다(`var/postboot-synergy-20261207/workers/d09-codex-session-friction/friction-tool-summary.json:1`, coverage 대조용 구조화 필드는 `tool-friction-detail.json:422-429`).
- 같은 창의 구조화 상세 스냅샷은 702 commands / 96 failed=13.68%, `rg` 268 calls / 58 failed=21.64%, MCP 7 calls / 0 failed다(`tool-friction-detail.json:2-9`, `:71-105`). rolling 활성 세션 때문에 공식 snapshot의 676/100과 정확히 같지 않다.
- `rg` 실패 58건은 전부 exit 1이고 class는 other 44, io-missing 6, secret-guard 4, permission-denied 3, shell-parse 1이다(`tool-friction-detail.json:106-115`).

### 2) Positive — 이미 작동하는 것
- `codex_safe_search.py`는 문서화대로 rg exit 1 zero-match를 exit 0으로 매핑한다(`scripts/codex_safe_search.py:8-18`, `:243-247`). probe `positive_triage_zero_match_search`는 exit 0/count 0/`rgExit:1`이었다(`cli-usability-probes.json:5-18`).
- `files`/`slice` 구현과 출력 상한·secret exclusion이 존재한다(`scripts/codex_safe_search.py:39-75`, `:342-413`). focused tests는 safe_search 32/32, triage 31/31 PASS였다(`test-safe-search.stderr.txt:8-11`, `test-triage.stderr.txt:8-11`).
- explicit `ports who-owns 18180`는 exit 0이었다(`cli-usability-probes.json:87-96`).

### 3) Negative — telemetry/채택 문제
- strict recognizer는 `rg` 268건 중 2건만 인식하고 266건을 unrecognized로 봤다. faithfulExit은 0이고, empty exit1 15건 중 plain-search neutralization은 0건이다(`tool-friction-detail.json:94-116`).
- 실제 호출은 pipeline-heavy하다: 전체 262/268, 실패 57/58에 pipe가 있고 실패 30/58에는 semicolon도 있다(`tool-friction-detail.json:166-184`). 현재 `_readonly_pipeline_head`는 제한된 consumer만 허용하고 scriptblock/문자 조합을 보수적으로 거부한다(`scripts/codex_session_friction.py:265-287`, `:315-316`).
- neutralization은 `is_plain_rg_search`를 통과한 exit1 empty만 실패에서 제외한다(`scripts/codex_session_friction.py:988-1000`). 따라서 현재 측정은 no-match noise를 과대 집계할 수 있다.
- 상세 표본에서 `codex_session_friction.py`, `codex_safe_search.py`, `codex_triage_cli.py` 호출과 textual mention 모두 0건이다(`tool-friction-detail.json:416-421`).

### 4) Counterexample — 재현된 CLI 사용성 결함
- `python -B scripts\codex_triage_cli.py files ...`는 exit 2, `unknown command: files`다. 그러나 `codex_safe_search.py`에는 `files`가 있다(`cli-usability-probes.json:21-47`; `scripts/codex_triage_cli.py:497-506`, `scripts/codex_safe_search.py:342-370`).
- `codex_safe_search.py files scripts`는 positional path를 받지 못해 exit 2다(`cli-usability-probes.json:66-75`; parser는 `scripts/codex_safe_search.py:452-458`).
- `search --pattern <pat> scripts`는 `scripts`를 path가 아니라 무시된 positional pattern으로 놓고 repo root를 검색한다. probe는 intended `scripts` 범위면 0건이어야 할 패턴을 docs/CAMPAIGN.md에서 1건 찾았다(`cli-usability-probes.json:98-112`; resolution/parser `scripts/codex_safe_search.py:254-260`, `:431-434`).
- `ports 18180`는 exit 2 unknown action, `ports who-owns 18180`는 exit 0이다(`cli-usability-probes.json:77-96`; dispatch `scripts/codex_triage_cli.py:220-232`).
- PowerShell child probe에서 invalid rg flag는 implicit 형태 exit 1, explicit `exit $LASTEXITCODE` 형태 exit 2였다. no-match pipeline은 둘 다 exit 1이다(`powershell-exit-probes.json:5-30`). 코드 주석도 bare pwsh가 rg exit>=2를 1로 붕괴한다고 명시한다(`scripts/codex_session_friction.py:303-305`).

## 최소 패치 권고

| 우선 | 파일 | 최소 변경 | 검증 |
| --- | --- | --- | --- |
| P0 | `scripts/codex_triage_cli.py`, `scripts/test_codex_triage_cli.py` | usage와 dispatcher에 `files`를 추가해 기존 generic safe_search passthrough로 연결 (`scripts/codex_triage_cli.py:190-193`, `:497-506`) | `triage files --path scripts --pattern codex_safe_search.py --json` exit 0/count>=1 + 신규 test |
| P0 | `scripts/codex_safe_search.py`, `scripts/test_codex_safe_search.py` | `files` optional positional path 추가. `search --pattern X <one-positional>`은 디렉터리면 path로 해석하고 아니면 exit 2 명시 진단; root silent fallback 금지 (`scripts/codex_safe_search.py:254-260`, `:431-458`) | `files scripts` exit 0; 위 probe는 count 0 또는 명시적 usage error여야 하고 root 검색 count 1이면 FAIL |
| P0 | `scripts/codex_triage_cli.py`, `scripts/test_codex_triage_cli.py` | `ports <1..65535>`를 `who-owns <port>`로 rewrite (`scripts/codex_triage_cli.py:220-232`) | `ports 18180`와 `ports who-owns 18180` 동일 결과; `ports bogus-action`은 child spawn 없이 exit 2 |
| P1 | `scripts/codex_session_friction.py` | `_rg_search` pipeline 인식 확장: read-only consumer head는 ordinary parameter/scriptblock을 허용하되 write-like verb는 downstream 어디든 거부. empty exit1은 no unrelated/mutating trailing statement일 때만 neutral/unverified로 분리 (`scripts/codex_session_friction.py:265-326`, `:988-1000`) | frozen fixture: `rg|Select-Object` no-match는 failed가 아니라 rgNoMatch/unverified 증가; `Out-File`/`Set-Content`/추가 mutating statement는 실패 유지 |
| P1 | `scripts/codex_session_friction.py` | `ARGS_ERROR_RE`에 `unrecognized flag`, `unexpected argument`, `cannot be used with`, `requires a value` 추가 (`scripts/codex_session_friction.py:115-116`) | `rg: unrecognized flag` fixture가 exit1로 붕괴해도 usage-error로 분류; empty no-match는 usage-error 아님 |
| P2 | `scripts/codex_safe_search.py` | search/files 출력을 root-relative로 줄이는 방안을 exclusion glob 회귀 검사 후 선택 적용 (`scripts/codex_safe_search.py:176-240`, `:268-293`) | 출력 토큰 감소 + 기존 exclusion/cap/zero-match/JSON tests green; regress면 보류 |

## 운영 권고
1. P0 적용 후 `demo1-safe-search-triage` 예시와 agent-facing cheatsheet를 `triage search/files/ports` 중심으로 갱신한다. 현재 target invocation/mention 0건(`tool-friction-detail.json:419-421`)이므로 문서만 보고 채택을 가정하지 않는다.
2. raw `rg`가 불가피하면 단일 simple command로 쓰고, no-match 판정은 wrapper 또는 empty-output evidence가 있을 때만 한다. implicit PowerShell exit1을 인수 오류/무일치 어느 한쪽으로 단정하지 않는다(`powershell-exit-probes.json:5-30`).
3. 구현 후 한 번만 bounded audit를 재실행해 `recognizedSearch`, `rgNoMatch`, `rg` failure rate, usage-error share를 비교한다(`scripts/codex_session_friction.py:1975-2031`).

## NOT_RUN / 경계
- source patch: NOT_RUN — 이번 brief는 analysis/evidence mode이고 세 script는 허용 수정 경로 밖이다.
- Gradle/build/server/Caddy restart: NOT_RUN — brief가 금지했다.
- paid/network/provider API: NOT_RUN.
- raw session prompt/command/output 재출력: NOT_RUN — 구조화된 count와 label만 사용했다.
- secrets/`.env`/`auth.json` read 0, git write 0, product source diff 0.
