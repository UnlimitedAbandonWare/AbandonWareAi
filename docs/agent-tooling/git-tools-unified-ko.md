# Git 도구 단일 진입점

확인일: 2026-10-11. 적용 환경: Python 3.11, Windows PowerShell, GitHub CLI 2.102.0.

에이전트의 Git 작업은 `python -B scripts/git_ship_easy.py <명령>`에서 시작한다.
각 명령은 기존 도구에 위임하며 stdout에는 JSON 한 줄, stderr에는 짧은 요약을 출력한다.
입력을 기다리지 않는다. `--root`, `--git-exe`는 명령 앞이나 뒤에 지정할 수 있다.

| 명령 | 예시 | 실제 담당 도구 / 효과 |
|---|---|---|
| status | `python -B scripts/git_ship_easy.py status` | git_ship.py; branch/HEAD/stage/lock 조회 |
| snapshot | `python -B scripts/git_ship_easy.py snapshot list` | agent_git_snapshot.py; 기존 스냅샷 조회 |
| guard | `python -B scripts/git_ship_easy.py guard` | git_staged_guard.py의 stage·secret 검사 + git_optional_lock_scan.py |
| doctor | `python -B scripts/git_ship_easy.py doctor --owned-path scripts/example.py` | git_doctor.py; 로컬 진단 |
| explain | `python -B scripts/git_ship_easy.py explain scan.json` | git_guard_explain.py; 기존 scan JSON 설명과 MD 보고서 생성 |
| commit-window | `python -B scripts/git_ship_easy.py commit-window plan` | git_commit_window.py; 계획 파일 생성. 기본은 status, lock도 조회만 |
| ship | `python -B scripts/git_ship_easy.py ship --path scripts/example.py --message-file message.txt` | agent_git_vibe_commit.py; 소유 경로 로컬 커밋 계획만 출력 |
| pr | `python -B scripts/git_ship_easy.py pr list --limit 20` | gh pr list; 기본 open PR |
| ci | `python -B scripts/git_ship_easy.py ci list --commit <40자리-SHA>` | gh run list; 지정한 커밋의 실행 기록 |

PR 상세는 `pr view <번호>`, CI 상세는 `ci view <run-id>`로 조회한다.
`--repo OWNER/REPO`를 생략하면 현재 root의 GitHub origin을 사용한다.
지원 origin 형식은 HTTPS, `git@github.com:OWNER/REPO`, `ssh://git@github.com/OWNER/REPO`다.
다른 호스트나 인증정보가 포함된 URL은 자동으로 처리하지 않는다.
`--limit`은 1..100이며 `--state`, `--branch`, `--commit`, `--limit`는 list 전용이다.
view에는 이러한 필터를 함께 지정할 수 없다. CI 조회 성공은 CI 작업의 성공을 뜻하지 않는다.
반환된 `headSha`, `status`, `conclusion`을 확인한다. main 브랜치를 자동으로 가정하지 않는다.

`snapshot take --task-id <작업> --agent <이름> --path <소유파일>`은 기존 도구의 안전 검사를 거쳐
격리된 index와 Git object/ref를 생성한다. 단순 조회와 구분해서 사용한다. diff에는 task-id가 필요하다.
원래 스냅샷 도구의 restore/prune은 새 진입점에 노출하지 않는다.

`ship`은 기본 dry-run이다. 사람이 별도로 승인한 로컬 커밋에만 `--apply`를 붙인다.
커밋 메시지 파일의 Reason/Verify/Constraint 형식과 소유 경로·stage·secret 가드는 기존 구현이 검사한다.
새 ship 명령에는 push, pull, merge, release 경로가 없다. 이번 구현 검증은 실제 저장소에서 커밋하지 않는다.

gh 미설치 상태는 `GH_NOT_INSTALLED`, 미로그인은 `NEEDS_LOGIN`이며 종료 코드는 3이다.
사용자 범위 설치: `winget install --id GitHub.cli --exact --scope user`.
설치 직후에는 새 PowerShell을 열어 PATH를 반영한다. 로그인은 사용자가 직접 `gh auth login`으로 수행한다.
wrapper는 인증 상태만 확인하며 로그인·토큰 출력·인증 파일 읽기를 수행하지 않는다.
HTTP 401/403/429, 연결 실패, timeout은 이유 코드를 반환하고 재시도하지 않는다.
gh auth 검사는 `--json` 없이 실행한다. 공식 문서상 JSON 모드는 인증 오류에도 exit 0을 반환할 수 있다.

guard는 검사 실패·확인 불가·unprotected 발견을 OK로 표시하지 않는다.
기존 저장소의 optional-lock 문제도 `guard-not-clear`로 보이므로 각 check의 data를 확인한다.
전체 guard의 실패와 새 코드의 회귀 테스트 실패를 구분한다.

기존 BAT 메뉴, `--auto`, `--plan-only`, `--menu` 및 각 helper 직접 호출은 그대로 남아 있다.
하위 명령과 `--auto`/`--plan-only`/`--menu`를 섞으면 실행 전에 거부한다.
새 기능은 하위 명령을 지정할 때만 사용되며 기존 메뉴 진입은 변경하지 않는다.

공식 근거: [gh 인증 상태](https://cli.github.com/manual/gh_auth_status),
[PR list](https://cli.github.com/manual/gh_pr_list), [PR view](https://cli.github.com/manual/gh_pr_view),
[run list](https://cli.github.com/manual/gh_run_list), [run view](https://cli.github.com/manual/gh_run_view).
