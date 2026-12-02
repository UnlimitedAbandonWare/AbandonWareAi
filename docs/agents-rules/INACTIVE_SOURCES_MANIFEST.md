# INACTIVE_SOURCES_MANIFEST — stale .bak & inactive source-set archive ledger

> Owner task: `devin-fleet8-20261121-174733-w6-inactive_sources_archiver` (Fleet 8 / Worker 6, 2026-11-21); 재검증 `devin-fleet8-20261121-213336-w6-inactive_sources_archiver`.
> Tool: `scripts/_archive_stale_bak.py` — move-not-delete, 100% rollback via `.archive/MANIFEST-*.jsonl`.

## 목적 (why)
- 에이전트가 `rg -g '*.bak*'` 같은 글롭 필터 검색을 할 때 `.bak*` 파일이 ignore 규칙 위로 화이트리스트되어(리치 가능 디렉터리 한정) 다시 표면화 → 오탐·토큰 팽창.
- `.gitignore`의 `*.bak`, `*.bak-*`, `*.bak_*`, `*.bak.*`(lines 350-353)는 기본 `rg --files`에서는 숨겨 주지만 `-g`/`--iglob` whitelist 검색과 `--no-ignore`(--no-ignore 기준 전체 4,690개)에서는 무력하다.
- 해결: 삭제 대신 **`.archive/`**(선행-dot 디렉터리)로 이동 — dot-dir는 rg 기본 탐색에서 항상 건너뛰어지므로 어떤 글롭 검색에도 표면화되지 않고, `.archive/.gitignore`(`*`,`.*`)로 git 상태도 깨끗하게 유지한다. 롤백 경로 100% 보존.

## 아카이브 대상 (scope)
| 그룹 | 기준 | 측정 수(2026-11-21) |
|---|---|---|
| stale backup 파일 | basename `\.(bak\|orig)([-_.].*)?$`, rg `-g '*.bak*'` 리치 집합 | **31개** |
| 비활성 소스셋 | `app/src/main/java_clean/` | 디렉터리 1개(파일은 `.gitkeep`뿐, 빈 하위 디렉터리 `com/service/trace` 3개 — 본체는 이미 `app/quarantine/java_clean_legacy/`로 격리됨) |

측정은 `scripts/_archive_stale_bak.py --dry-run`(discovery = `rg -g whitelist`)이 매 실행 시 재계산한다. 브리프의 "22개"는 과거 스냅숏 수치이며, 17:47 런 실측 38개 → 21:38 런 실측 **31개**(`scripts/*.bak` 7개가 `.archive/uaw-debt-20261121/` 측에서 이미 이동되어 후보 집합에서 자연 소멸 — 충돌 없음).

## 제외 (deny list — 절대 이동하지 않음)
- `.secrets/`, `config/secrets/`, `.env*`, `shared.env*`, `auth.json` — 비밀물, 접근 자체 금지.
- 모든 선행-dot 디렉터리(`.git`, `.agents`, `.codex`, `.devin`, `.githooks` …) — rg가 이미 보지 않으므로 오탐 원인 아님.
- `data/`(에이전트 증거·원장), `bin/`·`build/`·`out/`·`target/`(재생성 산출물), `scratch/`·`candidate-artifacts/`·`run/`·`logs/`·`backups/`·`var/rag-launcher/`·`_patch_artifacts/`·`docs/agent/`·`legacy-quarantine/`·`__archive__/`·`.archive/`(재귀 방지)·`node_modules/`·`__pycache__/`·`.gradle/`·`.next/`·`gradle-user-home/`.
- `chat.js` 계열은 절대 금지 목록(대상 집합에도 없음).

## 동작 (mechanics)
- `--dry-run`(기본, 인자 없이도 동일): 계획만 출력, 파일 미변경, exit 0(`PASS`).
- `--apply`: `src → .archive/<repo-relative-src>`로 `shutil.move`, 목적지가 있으면 SKIP. 완료 후 `.archive/MANIFEST-<ts>.jsonl` + `.archive/.gitignore` + `.archive/.ignore` 기록.
- `--rollback [MANIFEST]`: 매니페스트 역순 복원(미지정 시 최신 매니페스트).
- `--list`: 후보 경로만 출력.

## 잔여 권고 (advisory, 이번 레인에서 미이동)
- `app/quarantine/java_clean_legacy/` — java_clean 본체(76 tracked files). `app/quarantine/`가 gitignore되어 plain rg에서 이미 비가시. 이동 시 git 추적 파일 대량 삭제가 되므로 본 워커 범위(`수정 허용` 2파일) 밖 — 후속 브리프 대상.
- `project/src/main/java/` — AGENTS.md 선언상 inactive/reference이나 브리프 대상 아님.
- `data/` 하위 `.bak` 1,000+개 — 에이전트 증거·핸드오프 원장. 무결성 위해 영구 제외.

## 검증 기록
- 실행: `python -B scripts/_archive_stale_bak.py --dry-run` → PASS (exit 0).
- 증거: `data/agent-handoff/devin-fleet8-20261121-174733-w6-inactive_sources_archiver/` (green.log = dry-run 출력, 38개 계획).
- 재검증(21:38 런): 동일 명령 → PASS (exit 0), 계획 31개로 재계산. 증거 `data/agent-handoff/devin-fleet8-20261121-213336-w6-inactive_sources_archiver/` (green.log).
- 본 실행은 dry-run 인수만 수행(수정 허용 2파일 경계 준수). 실제 이동은 `--apply` 승인 후속 실행.
