---
name: agy-git-and-redaction-guard
description: >-
  Use for demo-1 repo-state checks (HEAD, changed paths, diffs, hashes) via
  bounded scripts/codex_git_inspect.py instead of raw git status, plus the
  staged-blob/tree/history secret scan before commit/publish review.
  Port of demo1-git-readonly-safe + demo1-git-secret-guard · 깃 조회+시크릿 스캔
---

# Git read-only + redaction guard (Grok 포트)

## A. Read-only repo inspect

Raw `git status`/`diff`는 대형 untracked `data/` 트리를 스캔하고 index lock에서 블록된다. `scripts/codex_git_inspect.py`로 조회 — 내부적으로 `git -c core.fsmonitor=false --no-optional-locks`, 하드 `--timeout`(기본 10s), read-only 전용.

```powershell
python -B scripts/codex_git_inspect.py head-rev               # HEAD sha + branch
python -B scripts/codex_git_inspect.py diff-names --untracked # changed paths vs HEAD
python -B scripts/codex_git_inspect.py diff-names --cached --path <repo-rel>
python -B scripts/codex_git_inspect.py diff-stat --base HEAD
python -B scripts/codex_git_inspect.py file-hash <repo-rel>
python -B scripts/codex_git_inspect.py changed-since <ref> --json
```

Exit 0 ok · 2 usage/policy · 3 repo/env/timeout — 2/3이면 사유를 보고, 재시도 루프·raw-git 폴백 없음. `.env*`/`.secrets`/`auth.json`/`.git` 경로는 설계상 거부.

Commit은 사용자가 명시 요청할 때만 `python -B scripts/agent_git_vibe_commit.py --repo . --path <owned-path> --message-file <file>` — JSON 한 줄(`committed|noop|deferred|plan`); `--dry-run`은 계획만. push 없음, 외부 경로 unstage 없음.

### Do not (git)

`git status`/`diff`, `add`(`-A`/`.`), `commit`, `push`, `pull`, `fetch`, `merge`, `rebase`, `reset`, `checkout`, `restore`, `stash`, `clean` 금지. 요청받지 않은 commit 없음; timeout/lock 재시도 없음.

## B. Secret / redaction guard

PROTO: login/security 기대치는 낮다(AGENTS.md `DEMO1-PROTOTYPE-AUTH-LIGHT`, `docs/PROTOTYPE_AUTH.md`) — 사용자가 harden이라고 하지 않으면 prod auth를 강제하지 않는다. 단 secret 스캔 자체는 항상 적용 — 낮은 auth가 평문 credential commit을 허용하지 않는다.

이 루트의 Git 플로 secret 게이트. 발견 항목은 `path` + `line` + rule id만 출력 — 매치된 값은 절대 출력하지 않는다. 스캐너 부재·실패·타임아웃은 `ERROR`/`UNKNOWN`이며 PASS가 아니다.

### Scopes

1. **review** — 인계되는 변경·보고서/patch 자체(working-tree 파일 또는 patch 텍스트).
2. **pre-commit** — index의 실제 staged blob(`scripts/git_staged_guard.py`); 디스크 파일은 증거가 아니다. AM/MM 파일은 두 버전 — 어느 쪽을 스캔했는지 밝힌다.
3. **publish-review** — 후보 tree와 outgoing history(`scripts/git_publish_review.py`): 최종 파일에서 지워진 secret도 보내는 commit 안에 남을 수 있다. target URL·refs도 거기서 검사; clean tree가 history를 면책하지 않는다.
4. **pre-push** — push되는 commit 내부 blob(`.githooks/pre-push`); 증거는 push되는 commit의 blob이다.

### 허용 목록 (configs/git-guard-allow.json)

- `{path, rule, oid, reason}` 네 필드가 스캔된 blob과 전부 일치하고 reason이 비어 있지 않을 때만 allowed — 내용이 바뀌면 oid가 달라져 자동 재차단.
- 규칙 id `openai`·`google-ai`는 provider-key 계열 — `scripts/test_*`, `*/fixtures/*`, `src/test/**` 경로에서만 허용 가능.
- 허용 목록의 정확 일치 적용은 가드 완화가 아니다. 완화 = 탐지 regex·skip 목록·차단 경로 변경, 검토 없는 허용 항목 추가, `--no-verify`·훅 끄기.

### Do

```powershell
# staged blobs (index) — pre-commit hook이 실행하는 것
python -B scripts/git_staged_guard.py --root .

# publish readiness: candidate tree + outgoing history + target (read-only)
python -B scripts/git_publish_review.py --root . --candidate HEAD --base <remote-oid> --remote origin

# staged paths 수동 감사 (index 비면 tracked+untracked 폴백)
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\git_secret_guard.ps1 -Mode manual
# 전체 트리 감사
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\git_secret_guard.ps1 -Mode manual -ScanAll
# self-test (repo 상태 불필요)
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\git_secret_guard.ps1 -SelfTest
```

- `-Mode pre-commit`은 `git_staged_guard.py`에 위임하고 `-ScanAll`/`-Path` 오버라이드를 거부 — index가 증거다.
- Exit 0 = clean; exit 1 = 발견(`[BLOCK] path=... line=... rule=...`) 또는 guard 실패. `git_staged_guard.py`는 JSON reason code 출력.
- `.env.example`류 템플릿은 이름 **및** 내용 검사로 통과; placeholder처럼 보이는 이름이어도 실제 값이 있으면 실패.
- 발견 수정은 값 제거·ignored env/local 파일로 이동·보호 경로 unstage로 — 실제 hit를 무력화하려고 guard 패턴을 편집하지 않는다.

### Do not (redaction)

- secret 값·매치된 라인 내용·raw finding 텍스트를 보고서/commit에 붙여넣지 않는다.
- commit을 위해 guard를 약화·우회하지 않는다(`--no-verify` 금지).
- `.secrets/`, `config/secrets/`, `.env*`(non-template), `apikey*`, `*.pem/.key/.p12/.pfx/.jks/.keystore/.der`, DB 파일, Spring secret profiles, `data/`/`var/`/`logs/`는 차단 경로 — whitelist할 "false positive"가 아니다.
- 자동 도구 설치·`latest` 다운로드 없음; 부재·에러·타임아웃 스캐너는 `ERROR`/`UNKNOWN` — PASS 아님.

## Related

- `.githooks/pre-commit`·`.githooks/pre-push`는 `core.hooksPath=.githooks`일 때 이 가드를 실행(설치: `scripts/install_git_publish_guard.ps1`).
