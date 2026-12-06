# d05 — agent_git_vibe_commit trailer/journal audit

## 결론 (3줄)
1. 기본 preserve 모드는 선택 경로만 isolated candidate index에 add/scan/commit하고 foreign staged entry를 byte-identical하게 보존하는 것이 코드와 fixture 테스트에서 확인됐다.
2. Task-Id/Pattern/Failed-Approach/Follow-Up/Agent/Acceptance trailer 병합·중복 제거·차단 규칙과 committed 시 AUTO:committed/AUTO:experience journal 기록은 실제 fixture commit+journal로 검증됐다.
3. 남은 약점은 strict 모드 deferral의 selected-path staging 부작용, dry-run의 candidate scan 미실행 신호 부재, journal 실패가 commit exit 0을 바꾸지 않는 소프트 실패 계약이다.

## 검증된 근거

### 선택 경로 staging / foreign preservation
- `normalize_paths`는 traversal·절대경로·`.git`·금지 경로를 막고 중복을 제거한다. `scripts/agent_git_vibe_commit.py:74-91`
- `orchestrate`는 repo/window/git/remote gate를 staging 전에 적용한다. `scripts/agent_git_vibe_commit.py:464-480`
- 기본 모드와 untrack 모드는 `gate.commit_selected`로 가고 strict만 shared `git add`를 쓴다. `scripts/agent_git_vibe_commit.py:519-532`
- `commit_selected`는 HEAD/empty tree로 isolated candidate를 만들고 selected entry만 publication index에 반영한다. `scripts/conditional_local_git.py:748-832`
- foreign entry map은 publication 전후와 commit 후에 비교되고 다르면 실패한다. 성공 시 `foreignStagingPreserved=True`, foreign/selected count를 반환한다. `scripts/conditional_local_git.py:833-872`
- fixture는 foreign partial staging/cached diff 유지, foreign missing blob 비차단, scan/hook 실패 시 실제 index·HEAD 보존을 확인했다. `scripts/test_conditional_local_git.py:354-370`, `scripts/test_conditional_local_git.py:403-439`, `scripts/test_agent_git_vibe_commit.py:212-241`
- untrack-ignored는 worktree bytes/mtime을 유지하고 selected deletion만 commit하며 foreign stage를 유지했다. `scripts/test_agent_git_vibe_commit.py:586-619`

### trailer / message
- trailer SSOT는 Task-Id, Failed-Approach, Pattern, Follow-Up, Agent, Acceptance 6개이고 값 상한은 320 UTF-8 bytes다. `scripts/codex_git_inspect.py:55-57`
- Task-Id와 trailer 값은 bounded token/printable 정규화, diff/file-list/secret 차단, key당 8개 제한을 거친다. `scripts/agent_git_vibe_commit.py:151-170`, `scripts/agent_git_vibe_commit.py:230-259`
- 기존 메시지의 같은 key/value는 중복 추가하지 않고 trailer block 유무에 따라 개행을 맞춘다. `scripts/agent_git_vibe_commit.py:262-300`
- trailer가 추가될 때는 임시 메시지 파일만 commit에 쓰고 finally에서 삭제한다. 원본 message-file은 수정하지 않는다. `scripts/agent_git_vibe_commit.py:511-535`
- dry-run trailer 계획, 기존+신규 trailer round-trip, 실제 commit body의 Task-Id/Pattern/Acceptance를 fixture가 확인했다. `scripts/test_agent_git_vibe_commit_experience.py:21-82`, `scripts/test_agent_git_vibe_commit_experience.py:85-117`, `scripts/test_agent_git_vibe_commit.py:446-483`

### AUTO journal write
- committed는 `AUTO:committed=<sha>`, deferred는 `AUTO:deferred=<reason>`를 쓰고 sha가 있으면 `--commit`으로 연결한다. committed이고 경험 summary가 있으면 `AUTO:experience committed=<sha>\n...`도 쓴다. `scripts/agent_git_vibe_commit.py:613-633`
- journal subprocess는 30초 timeout이며 결과는 `ok` 또는 `failed:<exit>` 문자열로 payload에 남는다. `scripts/agent_git_vibe_commit.py:136-148`
- `work_journal.add_note`는 열린 in_progress journal에만 event를 append하고 commit을 commits 배열에 저장한다. `scripts/work_journal.py:295-317`
- 실제 fixture 통합 테스트는 AUTO:committed/AUTO:experience가 같은 sha의 commits 필드를 가지고 handoff의 pattern/follow-up/latestCommit에 연결됨을 확인했다. `scripts/test_agent_git_vibe_commit_experience.py:85-117`

## 실측
- `python -B -m pytest scripts/test_agent_git_vibe_commit.py scripts/test_agent_git_vibe_commit_experience.py ... -k <선택>` -> exit 0, **50 passed / 22 deselected / 4 subtests passed**, 46.93s. pytest atexit의 temp symlink cleanup PermissionError noise는 결과 뒤에 나왔고 exit는 0이었다.
- `python -B -m pytest <foreign-staging 5 tests>` -> exit 0, **5 passed / 3 subtests passed**, 11.46s.
- `python -B -m pytest <untrack-ignored 4 tests>` -> exit 0, **4 passed**, 8.28s.
- 정적 계측 -> exit 0: target 644 lines, `orchestrate` 85 lines, `main` 49 lines, trailer tuple 6개, repeatable 3개, journal_note call site 4개, 값 320B/key당 8개/요약 1200자 제한.
- dry-run 반례 probe -> dry exit 0·outcome=plan·deferred=null·shared secretTotal=0, 실제 실행 exit 2·selected-staged-scan-failed, dummy marker 출력 0, index/HEAD 불변.
- missing journal probe -> commit exit 0·outcome=committed·sha 40자, 그러나 journalNote와 journalNoteExperience가 모두 `failed:2`.

## 한계·반례
1. **dry-run scan 공백**: dry-run은 scan step을 “할 것”이라고만 보여 주고 isolated candidate scan을 실행하지 않는다. 따라서 `deferred=null`은 scan PASS가 아니다. `scripts/agent_git_vibe_commit.py:388-425`, `scripts/conditional_local_git.py:795-820`
2. **strict 부작용**: strict 모드는 foreign staging 때문에 결국 deferral돼도 먼저 shared index에 selected path를 add한다. 기존 테스트도 deferral 후 `owned.txt` staged content를 확인한다. `scripts/agent_git_vibe_commit.py:519-527`, `scripts/test_agent_git_vibe_commit.py:243-255`
3. **journal soft failure**: journal 미개설/쓰기 실패는 `journalNote*=failed:*`로만 보이고 committed outcome과 exit 0은 유지된다. 자동 회수기는 outcome만 보면 기억 연결 실패를 놓친다.
4. **post-commit deferred**: sha가 있는 post-commit 검증 실패는 AUTO:deferred에 sha가 연결되지만 outcome=committed가 아니라 AUTO:experience는 쓰이지 않는다. `scripts/agent_git_vibe_commit.py:545-548`, `scripts/agent_git_vibe_commit.py:613-633`
5. **Acceptance 구조화 한계**: Agent/Acceptance는 commit trailer와 AUTO:experience 원문에는 들어가지만 structured handoff 추출은 Pattern/Failed-Approach/Follow-Up만 본다. `scripts/work_journal.py:106-115`

## 실행 가능한 수정 방향
1. dry-run plan에 `scanExecuted:false`/`scanCoverage:'not-executed'`를 명시하거나, 쓰기 없는 isolated candidate scan 옵션을 추가한다.
2. strict 모드는 foreignStagedPaths가 있으면 add 전에 deferral하거나 isolated exact-set 검증 후 성공 시에만 shared index에 publish하게 바꾸고, deferral 시 index byte 불변 회귀를 추가한다.
3. caller 계약에 `journalNote* != 'ok'`이면 memory handoff PARTIAL이라고 명시하거나 결과에 `journalOk` 집계 필드를 추가한다. commit 자체를 deferred로 바꾸는 것은 post-commit 상태와 충돌하므로 피한다.
4. valid sha를 가진 post-commit deferred의 경험 recovery note 정책을 정하고, 쓰지 않는다면 `AUTO:deferred ... committed=<sha>`만으로 복구해야 함을 문서화한다.

## NOT_RUN
- live canonical repo commit/stage/unstage: NOT_RUN — 분석 전용, git writes 금지.
- Gradle: NOT_RUN — 브리프 명시 금지.
- server restart/live 18180 검증: NOT_RUN — 대상 변경 없음.
- 외부 유료 API 호출: NOT_RUN — 명시 금지.
- secret 파일 열람: NOT_RUN/0건 — 금지 준수.
- `scripts/agent_git_vibe_commit.py` 수정: NOT_RUN — 허용 쓰기 경로 아님.

상세 JSON: `var/agy-skill-mem-git-20261206/workers/d05-vibe-commit-trailer-and-journal/summary.json`
