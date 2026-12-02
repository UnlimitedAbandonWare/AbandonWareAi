# Git-Ship-Easy.bat 레거시 개량 및 GitHub 자동 동기화 감사·회귀 보고서 (2026-12-02)

## 1. 요약 및 핵심 결론

- **대상:** `Git-Ship-Easy.bat`, `scripts/git_ship_easy.py`, 신규/보완 모듈 6종(`git_ship_env.py`, `git_ship_scope.py`, `git_ship_concurrency.py`, `git_ship_sync.py`, `git_ship_report.py`, `git_ship.py`), `.gitignore`
- **유일 승인 원격 및 작업 브랜치:** `origin` (`https://github.com/UnlimitedAbandonWare/AbandonWareAi`) / `codex/owned-runtime-browser-restart` (`main`/`master` 자동 푸시 금지 유지)
- **근본 원인:**
  1. **GitHub 기본 브랜치(`main`)와 작업 브랜치(`codex/owned-runtime-browser-restart`) 괴리:** GitHub 기본 `main`(`cd4a16eb12a4`, 2026-11-29)은 별도 이력의 스냅샷 브랜치이며 실제 개발·야간 반영은 `codex/owned-runtime-browser-restart`(`57ebb8ffb33f`)에 반영됩니다. `HEAD`(`37f98c9ea543`)와 `origin/codex/owned-runtime-browser-restart`의 루트 트리(`b956b60590d4ee5347fe0da0cec372df15e733d7`)는 일치했으나, `origin/main`과는 4,934건(HEAD 전용) / 1,366건(main 전용) / 912건(공통 수정) 차이가 존재해 GitHub 기본 화면에서는 3개월치 소스가 누락된 것처럼 보였습니다.
  2. **`behind > 0` 영구 차단:** `git_conditional_push.py`의 클린 프로젝션(`commit-chain-1to1`) 특성상 로컬 `HEAD`와 원격 브랜치 커밋 그래프가 `ahead 416 / behind 284`로 분기되는데, 기존 `git_ship_easy.py:1227`은 `behind > 0`이면 무조건 푸시를 거절했습니다.
  3. **대량 삭제 파동 누출(683/2,108건):** 기존 `BULK_DELETE_HOLD = 20`이 단일 말단 폴더만 검사해 전체 2,108건의 삭제 중 683건만 보류하고 1,425건의 삭제를 그대로 커밋 후보에 포함시켰습니다.
  4. **CRLF 전용 stat 오탐(1,660건):** `core.autocrlf=true` 환경에서 정규화 바이트가 동일한 1,660개 파일이 전부 커밋 대상(` M`)으로 잡혔습니다.
  5. **야간 트리아지 및 `.gitignore` 누락:** `git_backlog_triage.py`의 `SCAN_ROOTS`가 `main/java`, `main/resources`, `src/test`, `configs`, `tools` 미추적 신규 파일을 탐색하지 못했고, `.gitignore` 188행(`BUILD_ERROR_*`)이 Windows 대소문자 비구분 환경에서 `scripts/build_error_miner.py`·`tools/build_error_secret_mask.py`를 가렸습니다.
  6. **다중 에이전트 동시성·인덱스·사전점검 공백:** `central_exec_coordinator.py` 활성 claim 및 `portAuth.fenceWriters` 미조회, `agent_scope_lease.py who` 32건 초과 절단(`--all` 누락), 단일 실행 `ShipLock` 부재, 스캔 전 공유 `.git/index` 오염(`10MB` vs 훅 `2MB` 불일치), TOCTOU 무결성 검증 부재, 비대화형 GitHub `receive-pack` 사전 인증 점검 부재, 일시 네트워크 오류 재시도·의미 기반 커밋 메시지·원클릭 무인 실행 부재.

---

## 2. 개량 아키텍처 (원클릭 13단계 파이프라인)

1. **`Git-Ship-Easy.bat`:** `chcp 65001 >nul`, `PYTHONUTF8=1`, `AWX_GIT_EXE` 우선 해석(`F:\git\mingw64\bin\git.exe` → `cmd\git.exe` → `git`), 인수 없이 직접 실행 시 `--one-click` 자동 진입, `--interactive` 수동 메뉴 보존, `AWX_NONINTERACTIVE` pause 가드 유지.
2. **`scripts/git_ship_env.py`:** 로컬 저장소·분리 HEAD·보호 브랜치(`main`/`master`)·진행 중인 merge/rebase/cherry-pick·`.githooks/pre-commit`+`pre-push` 정합성·원격 URL 단일 라인 엄격 검증(`check_environment`) 및 HTTPS/SSH `git-receive-pack` 비대화형 사전 인증 확인(`check_github_auth`, `401/403` 재시도 금지 + 한국어 해결 안내).
3. **`scripts/git_ship_concurrency.py` & `scripts/git_ship.py`:** 교차 프로세스 `ShipLock`(`var/codex-assist-git-ship/ship.lock` + `var/git-autocommit/daily.lock`), `load_unified_ownership()`의 비캐시(`use_cache=False`) `agent_scope_lease` + `central_exec_coordinator` 통합 소유권·`writerFence` 조회(레거시 `git_ship.load_active_lease_paths()`는 `who --json --all --no-cache` CLI 사용), 임시 `GIT_INDEX_FILE` 격리 스캔, 커밋 전후 SHA-256 TOCTOU 감시 및 다른 에이전트 staged 항목 보존·실패 시 `index.lock` 정리 및 기록된 `commitSha` 보존(공유 인덱스 교체 실패 시에도 커밋 SHA 반환).
4. **`scripts/git_ship_scope.py` & `.gitignore`:** 8개 핵심 도메인 분류(`backend-core`, `rag-llm`, `meta-display`, `web-ui`, `scripts-ops`, `test-harness`, `docs-skills`, `build-config`), CRLF 전용 `cat-file --batch` 정규화 필터, 영역(`>15`)·전체(`>30`) 대량 삭제 파동 격리(단건 정상 삭제는 허용), `--directory` 기반 고속 스캔과 핵심 하위 트리 재확장을 결합한 `check_ignored_core_leaks()`, `scripts/build_error_miner.py`·`tools/build_error_secret_mask.py` `.gitignore` 예외 해제, 결정적 의미 커밋 메시지(`Reason`/`Verify`/`Constraint`) 생성.
5. **`scripts/git_ship_sync.py` & `scripts/git_ship_report.py` & `scripts/git_ship_easy.py`:** fetch/push 원격 URL 일치 검증, 직접 Fast-Forward 및 `git_conditional_push.py` 클린 프로젝션 브리지(직접 푸시 후에도 다음 프로젝션 체크포인트 자동 기록, 프로젝션 이후 멱등 재실행 `noop` 보장), 재시도 전 원격 기준선 재검증, `401/403/429`/충돌 무재시도, 일시 전송 장애 지수 백오프 재시도, 로컬 커밋 보존 및 최종 `HEAD` 드리프트 검사, `verify_api=True` 시 생략(skip) 금지, 한국어 8개 항목 보고서(CP949 안전 인코딩 + 다단어 따옴표/Basic 인증 마스킹) 및 공유 원자적 영수증(`var/git-ship-easy/last-ship.json`), `git_ship.py`의 `--no-verify` 우회 경로 제거.

---

## 3. 20-Devin 플릿 + 자동 폴백 + Dual SOL 6.2 정합성 보고

- **플릿 매니페스트:** `data/agent-handoff/devin-fleet/agy-acfbbce73f6a4e07124f1c14.fleet-progress.json`
- **총 20개 작업 정산 (`d01`–`d20` = 12 + 4 + 4 = 20건, 누락 0건):**
  - **Devin 직접 완료 (`PASS`: 12건):** `d01`, `d02`, `d04`, `d05`, `d06`, `d07`, `d08`, `d10`, `d11`, `d12`, `d13`, `d15`
  - **자동 폴백 전환 (`4건` — `d03`은 플릿 내 SOL2 `PASS`, `d09`/`d14`/`d16`은 보완 후 SOL 6.2 #2 교차 검증 대상):**
    - `d03-remote-diverge-audit`: Devin `http_403` → 재시도 없이 즉시 SOL 6.2 폴백 + SOL2 `PASS`
    - `d09-scope-classifier`: Devin `ABNORMAL_EXIT_OR_STALL` → SOL 6.2 폴백(`git_ship_scope.py` + `test_git_ship_scope.py`) → SOL2 `PARTIAL`(읽기 전용 임시폴더 생성 제한으로 7건 셋업 에러, `defects: []`) → 통합 전 실저장소 점검에서 패키지 임포트·`ls-files --directory` 타임아웃을 발견·보완하고 SOL 6.2 #2 **F3**(무시된 핵심 하위 폴더 재확장)까지 반영
    - `d16-env-preflight`: Devin `ABNORMAL_EXIT_OR_STALL` → SOL 6.2 폴백(`git_ship_env.py`) → SOL2 `FAIL`(`_remote_url` 공백·빈 줄 strip 버그) → `_remote_url()` 다중라인/공백 엄격 검증 및 SOL 6.2 #2 **F1**(`core.hooksPath` 공백 및 `rev-parse --git-path` 실경로 동시 검증)까지 반영
    - `d14-concurrency-tests`: Devin `rate_limit_no_replay`(`PROVIDER_LIMIT_OR_COOLDOWN`) → 재시도 없이 SOL 6.2 폴백(`test_git_ship_concurrency.py`) → SOL2 `PARTIAL`(읽기 전용 임시폴더 제한) → 실제 테스트 실행 **10/10 PASS** 및 SOL 6.2 #2 **F2**(`os.replace` 실패 시 `index.lock` 정리 + `commitSha` 보존) 테스트 추가
  - **상위 실패로 자동 `SKIPPED`된 4개 작업 → 전량 직접 통합·검증 완료 (`4/4`):**
    - `d17-env-tests`: `scripts/test_git_ship_env.py`
    - `d18-easy-bat-integration`: SOL 6.2 #1 통합 완료 (`Git-Ship-Easy.bat`, `scripts/git_ship_easy.py`)
    - `d19-e2e-integration-tests`: SOL 6.2 #1 `scripts/test_git_ship_one_click_e2e.py` (**F9** 수동 시드 제거 및 `commit-chain-1to1` 명시 검증 반영)
    - `d20-regression-audit-report`: 본 감사 보고서 (`docs/reports/git-ship-easy-audit-20261202.md`)

- **SOL 6.2 #2 1차–3차 적발 및 4차 보완 완료:**
  - 1차 검증에서 F1–F9 9건, 2차 검증에서 잔여 엣지 케이스(F1 심볼릭 링크 원본 `is_symlink()` 선검사, F2 부분 락 기록 정리 및 임시 폴더 정리 오류 분리, F3 무시된 코어 하위 폴더 전체 확장 및 확장 실패 경고, F6a 원격 URL 스킴·포트 비교, F7 짧은 `Basic` 토큰·이스케이프 따옴표 마스킹, F8 `git_ship.py` 독스트링 정리, F9 보고서 테스트 집계 일치), 3차 검증에서 F2 락 획득 전 `_git_dir` 실패 시 `UnboundLocalError` 방어 및 F6a 명시적 `:0` 포트 구분 누락을 추가 적발하여 모두 코드와 테스트에 반영했습니다.

---

## 4. 회귀 및 보안 테스트 요약

- 최종 보완 후 실행한 단위·통합·E2E 검증(전부 `exit 0`):
  - `python -B scripts/test_git_ship_env.py -v`: **16/16 OK**
  - `python -B scripts/test_git_ship_scope.py -v`: **10/10 OK**
  - `python -B scripts/test_git_ship_concurrency.py -v`: **14/14 OK**
  - `python -B scripts/test_git_ship_sync.py -v`: **11/11 OK** (`test_mismatched_fetch_and_push_urls_and_local_head_drift` 내 명시적 `:0` 포트 subTest 포함)
  - `python -B scripts/test_git_ship_report.py -v`: **12/12 OK**
  - `python -B -m unittest scripts.test_git_ship scripts.test_git_ship_one_click_e2e -v`: **46/46 OK** (`test_git_ship` 28 + `test_git_ship_one_click_e2e` 18)
  - `scripts.test_git_ship_easy`: **57/57 OK** (통합 실행에서 검증)
  - `python -B -m unittest scripts.test_git_tools_cli scripts.test_git_ship_release_main -v`: **50/50 OK** (`test_git_tools_cli` 27 + `test_git_ship_release_main` 23)
  - `scripts/test_git_conditional_push.py`: **8/8 OK**
  - `scripts/test_git_backlog_triage.py`: **4/4 OK**
  - `scripts/test_gitignore_hygiene.py`: **1/1 OK**
  - `scripts/git_secret_guard.ps1 -SelfTest`: **PASS**
- 스캔·배치 검증: 원시 토큰/비밀값 노출 `0`건, `Git-Ship-Easy.bat` ASCII 무결성 및 `AWX_NONINTERACTIVE` pause 가드 계약 통과.
