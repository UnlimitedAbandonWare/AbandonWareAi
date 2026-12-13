---
name: demo1-safe-search-triage
description: "Use when an agent needs one bounded CLI for repo search/slice, test-command sieving, port inspection, and non-interactive .bat runs · 안전 검색/트리아지 통합 CLI"
---

# demo1-safe-search-triage

## Why
Raw `rg`/PowerShell/`.bat` 호출은 cp949 파싱 오류, `pause` 행, 100KB+ stdout
토큰 폭발을 만든다. `scripts/codex_triage_cli.py` 하나가 기존 가드 도구 4개를
감싸 출력 상한·시크릿 차단·타임아웃을 강제한다.

## Do
Project root: `C:\AbandonWare\demo-1\demo-1\src` (스크립트가 자기 위치로 해석).

```powershell
python -B scripts/codex_triage_cli.py search --pattern <re> --path docs --max-lines 40
python -B scripts/codex_triage_cli.py slice --file scripts/codex_triage_cli.py --start 1 --end 40
python -B scripts/codex_triage_cli.py sieve --log-dir var/vibe-runs -- <test/build command>
python -B scripts/codex_triage_cli.py sieve --dry-run -- <command>   # 계획만, 실행 안 함
python -B scripts/codex_triage_cli.py ports                          # LISTEN 포트 목록
python -B scripts/codex_triage_cli.py ports who-owns 18180           # 포트 소유주
python -B scripts/codex_triage_cli.py bat verify --dry-run           # BAT 계획만
python -B scripts/codex_triage_cli.py bat <alias|file.bat> --json    # non-interactive 실행
python -B scripts/codex_triage_cli.py spring plan --paths <p1,p2> --json        # 변경 범위 기반 빌드 필요성·재사용 판정
python -B scripts/codex_triage_cli.py spring freshness --artifact-kind jar --json --warn-only  # JAR/클래스 분리 판정
python -B scripts/codex_triage_cli.py spring port-owner --port <N> --json       # 리스+소유주 통합 조회(commandLine 마스킹)
python -B scripts/codex_triage_cli.py spring diagnose --log-file <log> --json   # 실패 원인 분류·선택적 복구
python -B scripts/codex_triage_cli.py spring cycle-dry-run --paths <p1> --port <N> --json  # 단일 읽기 전용 통합 드라이런
```

- `search`/`slice` → `codex_safe_search.py`에 통과(build·var·`.env*`·auth.json 자동 제외,
  rg exit 1 = exit 0, `--json` 지원).
- `sieve` → `vibe_test_sieve.py`에 통과(첫 에러 라인 우선, 전체 로그 `var/vibe-runs/`,
  exit code 보존, timeout=124).
- `ports` → `agent_port_lease.py owner-of --port <N> --json` + `agent_proc_inspect.py`로 리스 보호(`protectedByLease`) 여부를 확인한다(`who-owns|tree|doctor|loops|deadpid`).
- `bat` → `dot_bat_run.py`(anti-pause env, alias recipe, `--dedupe-window-sec`, 실패 시 `failureClass` 힌트).
- `spring` → `plan | freshness | port-owner | diagnose | cycle-dry-run` 통합 진입점(`freshnessPassed` 확인 필수; `--warn-only` exit 0을 신선도 PASS로 간주하지 않음).
- 빌드/기동 실패 분류 → `python -B scripts/build_error_mitigator.py --diagnose --json`으로 재시도 가능 여부(`retryable`/`maxRetries`)를 먼저 판정해 맹목 재시도를 막는다.
- triage 소유 플래그: `--max-lines`(ports/bat stdout 상한, 기본 200, 하드 2000),
  `--outer-timeout`(자식 감시 초, 기본 120/900). `bat`의 `--timeout`·`--dry-run`·`--json`은
  delegate로 그대로 전달.

## Don't
- 중단 세션 인수 시 과거 세션·복구·백업 폴더에는 재귀 본문 검색을 실행하지 않는다. 지정한 실행 ID의 메타데이터와 공개 가능한 소스·영수증의 구조화 필드만 확인한다. 인증 파일, 원본 대화·도구 로그, 링크 대상은 제외하며 차단된 검색을 원시 rg 등으로 우회하지 않는다.
- `.env*`·auth.json·`.secrets`·`*.pem`·`*.key`·`id_*` 내용은 slice/search이 자체 차단한다.
  우회 시도 금지.
- `bat`로 Start-RAG/Close-RAG 계열을 실행하는 것은 상위 브리프 권한이 있을 때만;
  읽기 전용 작업은 `--dry-run`까지만.
- 무제한 출력 금지: 하드 상한 lines=2000 / bytes=256KB(delegate 규칙).
- 401/403/429는 재시도 없이 그 호출 중단. exit code를 임의로 0으로 바꾸지 않는다.

## Related
- 엔진: `scripts/codex_safe_search.py`, `scripts/vibe_test_sieve.py`,
  `scripts/agent_proc_inspect.py`, `scripts/dot_bat_run.py`
- 테스트: `scripts/test_codex_triage_cli.py`
- 스킬 검사: `python -B scripts/antigravity_skill_doctor.py --scope workspace --json`
