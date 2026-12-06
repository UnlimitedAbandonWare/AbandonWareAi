# d03 — CLI entrypoint flag/schema drift 감사

## 결론 (3줄)

1. `subagent_router.py --status` 과거 실패는 현재 수정돼 `--status`/`status`/`health`/`route`가 모두 정상이며, `--status failure`만 계약에 없는 추가 인자로 `exit 2`다.
2. 남은 active drift는 `codex_turn_start_cli.py --help`가 기본 Windows cp949 stdout에서 `UnicodeEncodeError`로 `exit 1`인 점이며, `ctxPack=STALE`는 오탐이 아니라 실제 `AGENTS.md`·repo skill 변경과 일치한다.
3. `agy_codex_sol.py`는 현재 `codex-cli 0.174.0-alpha.17` 도움말·모델 카탈로그와 정합하지만, 모듈 Usage가 `exec-resume`을 빼놓은 low doc drift와 turn-start 테스트의 lowercase `unknown` 불일치가 남아 있다.

## 1. 검증 범위와 방법

- 대상: `scripts/subagent_router.py`, `scripts/codex_turn_start_cli.py`, `scripts/agy_codex_sol.py`
- 캠페인 기준선: `docs/ops/home-hub-synergy-20261206/CAMPAIGN.md:14-15`의 `--status` 실패와 stale `CONTEXT_PACK` 경고를 현재 소스·실행 결과로 재확인했다.
- 실행은 read-only/no-write 표면 점검만 했다. Gradle, 포트 재시작, 실제 `codex exec` 모델 호출은 하지 않았다.
- 머신 판정 근거 전체: `var/home-hub-synergy-20261206/workers/d03-cli-router-trigger-drift/summary.json`

## 2. entrypoint별 판정

| entrypoint | 분류 | 검증된 사실 | 핵심 근거 |
|---|---|---|---|
| `scripts/subagent_router.py` | **PASS_FIXED_NO_ACTIVE_FLAG_DRIFT** | `--status`는 boolean alias, `health`/`status` subcommand는 exit 0, `route`도 exit 0. `--status failure`는 `failure`가 계약상 status 값이 아니라 invalid subcommand 토큰이라 exit 2. 현재 AUTO_TRIGGER는 `health`를 추천한다. | `scripts/subagent_router.py:441-452`, `:464-484`; `scripts/awx_auto_trigger_engine.py:496-500`; `scripts/test_subagent_router.py:134-160` |
| `scripts/codex_turn_start_cli.py` | **ACTIVE_DRIFT_HELP_CP949** | 기본 cp949 환경 `--help`는 exit 1/`UnicodeEncodeError`, UTF-8 환경에서는 exit 0. 원인은 `--uaw-refresh` 도움말의 em dash(U+2014)인데 stdout UTF-8 재설정이 `parse_args` 이후에 있다. | `scripts/codex_turn_start_cli.py:969-976`, `:1039-1060`; 실행 증거 아래 §3 |
| `scripts/agy_codex_sol.py` | **PASS_RUNTIME_COMPATIBLE / LOW_DOC_DRIFT** | `status` exit 0, 현재 Codex `exec`/`exec resume` help가 생성 인자들을 제공, 모델 카탈로그 effort가 `low..ultra`로 일치. 단 module Usage는 `exec-resume`을 누락했다. | `scripts/agy_codex_sol.py:224-275`, `:737-752`, `:1198-1239`; Usage 누락은 `:15-18` 대 `:1229-1239` |

## 3. 실행 증거 요약

| 명령 | exit | 관측 |
|---|---:|---|
| `python -B scripts/subagent_router.py --status` | 0 | `ok=True`, providers `antigravity_cli,devin,grok,junie,rule_breaker,sol` |
| `python -B scripts/subagent_router.py status` | 0 | provider readiness JSON 출력 |
| `python -B scripts/subagent_router.py --status failure` | 2 | `invalid choice: 'failure'` — `--status`는 값이 아니라 boolean flag |
| `python -B scripts/subagent_router.py route --goal "read audit cli drift" --access read-only --task-class read_audit --difficulty low` | 0 | `provider=devin`, `model=swe-2-1-max`, `cooldownNonRetryable=[401,403,429]` |
| `python -B scripts/codex_turn_start_cli.py --help` | 1 | `UnicodeEncodeError: cp949 ... \u2014`, stdout 없음 |
| `PYTHONIOENCODING=utf-8 python -B scripts/codex_turn_start_cli.py --help` | 0 | 정상 usage 출력, stdout 2,261 chars |
| `python -B scripts/codex_turn_start_cli.py --ask "cli audit" --json --skip-memsync` | 0 | `schema=demo1.turn-start.v1`, `ctxPack.check=STALE` |
| `python -B scripts/codex_turn_start_cli.py --hook session-start --no-stdin` | 0 | `hookEventName=SessionStart`, stdout 648B, context 564B |
| `python -B scripts/agy_codex_sol.py status` | 0 | `codex-cli 0.174.0-alpha.17`, `gpt-6.2-sol`, capacity OK |
| `codex.exe exec --help` / `codex.exe exec resume --help` | 0 | `--json`, `-o`, `-p`, `-s`, `-C`, `--ephemeral`, resume positional 존재 |
| `python -B scripts/build_codex_context_pack.py --digest` | 3 | `PACK-DIGEST STALE sources=4` — turn-start의 STALE와 일치 |
| focused pytest 6개 | 0 | `6 passed, 2 subtests passed`; pytest atexit PermissionError noise는 있었으나 exit 0 |

## 4. contextPack staleness 판정

- `codex_turn_start_cli`는 canonical `startup_digest`를 호출해 `FRESH/STALE/MISSING/UNKNOWN`을 정규화한다: `scripts/codex_turn_start_cli.py:446-461`.
- 출력 schema는 `ctxPack.ok/ageMin/kb/check/stale/staleTop`이고, stale일 때 `--refresh-if-stale` 힌트를 만든다: `scripts/codex_turn_start_cli.py:484-493`, `:528-532`. 해당 alias는 실제 builder에 있다: `scripts/build_codex_context_pack.py:834-837`.
- 현재 digest 상세는 `AGENTS.md: d514349da209 != 5c3e7b64ca7f`, `.agents/skills/*/SKILL.md[frontmatter]: d9a04b85dd39 != b043de8f2161`, `pack generation differs`다.
- 팩은 `2026-12-06 15:41:24 +0900` 생성(`data/agent-handoff/toolopt1101-context-pack/CONTEXT_PACK.md:6-18`)이고 `AGENTS.md`는 19:04:28에 수정됐다. 따라서 staleness 자체는 **true positive**이며 schema drift가 아니다.
- refresh는 팩을 다시 쓰므로 이번 허용 경로 밖이라 실행하지 않았다.

## 5. 남은 low drift / NOT_RUN

- **low test schema drift**: production은 `UNKNOWN` 대문자를 반환하는데 `scripts/test_codex_turn_start_cli.py:72-74`는 lowercase `unknown`만 허용한다. 같은 파일 `scripts/test_codex_turn_start_cli.py:351-356`은 uppercase를 기대하므로 latent mismatch다.
- **low doc drift**: `agy_codex_sol.py`의 Usage 예시(`scripts/agy_codex_sol.py:15-18`)는 `exec-resume`을 빼놓았지만 parser는 제공한다(`scripts/agy_codex_sol.py:1229-1239`).
- NOT_RUN: Gradle/full test suite, 18180/port restart, 실제 `codex exec` 모델 호출, subagent 실제 launch, CONTEXT_PACK refresh/write.
