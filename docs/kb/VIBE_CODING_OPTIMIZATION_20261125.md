# 바이브 코딩 마찰 최적화 가이드 (2026-11-25)

> **기준 일시**: 2026-11-25 KST
> **근거**: `scripts/codex_friction_diagnoser.py` 7d/3d 실측(아래 표) + 같은 날 cv20 fleet의 vibe 도구 3종.
> **계층**: T4 기록 문서다. 아래 수치는 생성 시점 스냅샷이며, T0(사용자 확정)/T1 규칙과 충돌하면 규칙이 이긴다. 이 문서는 규칙을 바꾸지 않고 관측 → 처방만 연결한다.

## 1. 7d/3d 베이스라인 (diagnoser 실측)

| 창 | 세션 파일 | 완료 명령 | 실패 명령 | 마찰 이벤트 | 잘린 토큰 합 | compaction |
|---|---:|---:|---:|---:|---:|---:|
| 3d | 365 | 18,042 | 2,372 | 3,012 | 16,554,289 (~16.6M) | 41 |
| 7d | 1,541 | 48,098 | 6,245 | 7,624 | 37,922,815 (~37.9M) | 97 |

클래스 상위 (3d → 7d 건수):

| 클래스 | 3d | 7d | 대표 서명(7d 건수) |
|---|---:|---:|---|
| OTHER | 1,274 | 3,209 | `rg: main…` 경로 구문 오류(18x/3d), `rulecheck BLOCK:`(11x/3d) |
| OUTPUT_TRUNCATION | 632 | 1,335 | `truncated output (original token count: <n>)` — 3d만 ~16.6M 토큰 |
| EMPTY_RESULT | 144 | 529 | rg exit 1 — 오류가 아니라 빈 결과 신호 |
| IO_MISSING | 184 | 508 | `rg: main…` os error 2(109x), `rg: build.gradle`(26x), `rg: docs…`(29x) |
| TIMEOUT | 221 | 497 | playwright locator 대기, 장기 명령 미분리 |
| ASSERTION_FAILED | 198 | 477 | Node `AssertionError`, `> Task :test FAILED` |
| PERMISSION_DENIED | 86 | 305 | rg os error 5 — `.pytest_cache`(73x), `docs\agent`(58x), `data\…`(53x) |
| GATE_BLOCKED | 90 | 290 | `firstBlockingRule`, `"reason":` 게이트 JSON |
| LEASE_CONFLICT | 90 | 194 | source_edit_session / agent_scope_lease 충돌 |
| USAGE_ERROR | 28 | 52 | `usage: checkpoint_doctor.py`(10x), `usage: run.py`(rulecheck, 8x) |

## 2. 즉시 처방 테이블 (관측 서명 → 행동)

| 관측 | 처방 |
|---|---|
| `rg: main\… os error 2` | cwd가 repo 루트가 아니다. `Set-Location C:\AbandonWare\demo-1\demo-1\src` 후 재검색. 정본 = 루트 `main/java`·`main/resources` (`src/main`, `app/src/main/java_clean`, `project/src`는 비활성) |
| `rg: build.gradle …` | 이 repo에는 `build.gradle`이 없다. `build.gradle.kts`(루트)와 `app/build.gradle.kts`를 검색한다 |
| `rg … 액세스가 거부 (os error 5)` | 거부 관측 하위 트리를 제외: `rg --glob '!data/**' --glob '!.awx-backups/**' --glob '!var/**' --glob '!.pytest_cache/**'` + repo 루트 기준 경로 |
| `usage: run.py …` | rulecheck 집중 검사 = `python -B scripts/rulecheck/run.py --files <변경 파일>`. `--staged`+`--worktree` 동시 지정은 exit 2 충돌이고 `--files`가 둘을 override한다 |
| `usage: checkpoint_doctor.py` | 액션 인수 정확히 하나 필수: `--run` / `--latest` / `--state` / `--check-launch` / `--request-contract` |
| `truncated output (original token count)` | 출력 차단 우선: 파일 offset/limit, `rg -l`/`--max-count`, 빌드·테스트는 `vibe_test_sieve.py -- <cmd>` 래퍼 |
| `ParserError` | PowerShell `&&`/`||` 금지 → `;` + `if ($LASTEXITCODE -eq 0) { }` |
| rg exit 1, 출력 없음 | EMPTY_RESULT = 결과 없음. 같은 명령 재실행 금지, 대상 존재·범위·식별자부터 확인 |
| `firstBlockingRule` / `"reason":` 게이트 | 우회 금지. reason 코드를 읽고 빠진 선행조건(증거·lease·인수)을 충족한 뒤 재시도 |
| `파일 이름, 디렉터리 이름 … 구문` (os error 123) | 경로 문자열 오류. 따옴표·역슬래시 확인, glob은 `--glob` 인수로·검색 루트는 위치 인수로 분리 |

## 3. 신규 vibe 워크플로 (cv20 fleet, 2026-11-25)

모두 stdlib-only·읽기/래퍼 도구다(새 서버·DB·프레임워크 없음). 스냅샷에 없을 수 있으므로 사용 전 `Test-Path scripts/<name>`으로 존재를 먼저 확인한다.

- `scripts/vibe_preflight.py` — 세션 시작 1-call 콕핏(<500ms). context pack / memsync / leases / journals / LIVE_STATE / 최신 세션 토큰 / (선택 `--check-live`) 18180 헬스를 집계해 세션 시작 4~8회 왕복을 1회로 줄인다.
- `scripts/vibe_test_sieve.py` — 임의 명령 래퍼: `python -B scripts/vibe_test_sieve.py -- <cmd>`. 전체 출력은 `var/vibe-runs/<ts>-<slug>.log`에 UTF-8로 보관하고 콘솔엔 첫 오류 요약(≤40줄)만 출력한다. gradle/python/node 프리셋 자동 감지, exit code 보존, timeout 시 124.
- `scripts/vibe_cockpit.py` — 초읽기 대시보드(≤25줄 또는 `--json`): live-state / codex config / memsync / ctx-pack / leases / devin-queue / dispatch caps / 18180 헬스.
- `scripts/codex_friction_diagnoser.py` — 위 베이스라인의 생산기. `--days N --top N --samples N [--out-json/--out-md]`; `CLASS_FIXES`·`SIGNATURE_HINTS`가 §2 처방을 그대로 담고 있어 매 회 새 측정으로 재생성한다.

## 4. 세션 시작 체크리스트

1. `python -B scripts/vibe_preflight.py`(없으면 `vibe_cockpit.py --json`)로 상태를 한 번에 확인한다.
2. 검색은 repo 루트 cwd + 제외 glob(`!data/**`, `!.awx-backups/**`, `!var/**`, `!.pytest_cache/**`) + `--max-count`/`-l`로 좁힌다.
3. 정본 경로만 쓴다: `build.gradle.kts`, `main/java`, `main/resources`. 비활성 트리(`src/main`, `app/src/main/java_clean`, `project/src`) 검색 금지.
4. 빌드·테스트·장기 명령은 `vibe_test_sieve.py -- <cmd>` 래퍼(있으면) 또는 분리 실행+파일 로그로 돌린다.
5. 쓰기 전 lease/status를 확인하고, 완료 전 `python -B scripts/rulecheck/run.py --files <변경 파일>`을 통과한다.

---

원천 데이터(로컬 전용, 서명·집계만): `data/agent-handoff/codex-vibe-fleet20-20261125/worker-20/diag-3d.json`, `diag-7d.json`, 생성 MD `diag-3d.md`, `diag-7d.md`.
