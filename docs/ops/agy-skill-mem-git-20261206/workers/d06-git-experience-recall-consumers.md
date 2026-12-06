# D06 — AUTO:experience / commit trailer 소비자 감사

## 결론 (3줄)
1. `AUTO:experience`를 구조화해 읽는 생산 소비자는 `grokbot_memory_primer.py`뿐이고, commit trailer는 `codex_git_inspect.py`→`git_experience_recall.py` 계열만 읽는다.
2. 실데이터 4,463개 journal에서 `AUTO:committed` 24건/19저널(closed+verified 13저널/15건)이 있지만 `AUTO:experience`는 0건이고, AUTO 저널은 전부 mtime rank 482 이상이라 primer의 최신 64개 기본 스캔을 통과하지 못한다.
3. 정확한 gap은 이중 단절이다: auto-close가 `--experience-json`을 전달하지 않아 경험 payload를 만들지 않고, primer는 git trailer를 읽지 않으며 AUTO 텍스트 없는 structured `commits`도 무시한다.

## 검증된 소비자 맵

| 대상 | 오늘 읽는 쪽 | 판정 근거 |
|---|---|---|
| `AUTO:experience` | `grokbot_memory_primer.recent_commit_experiences`가 `AUTO:committed`/`AUTO:experience`를 journal에서 직접 읽고 Pattern/Failed-Approach/Follow-Up/Acceptance를 파싱 | `scripts/grokbot_memory_primer.py:183-188`, `:430-431`, `:491-539` |
| `AUTO:experience` | `work_journal.handoff`는 event text 안의 Pattern/Pitfall/Failed-Approach/Follow-Up 줄만 부분 소비 | `scripts/work_journal.py:106-115`, `:765-809`, `:937-939` |
| `AUTO:experience` | `git_experience_recall`은 전용 파서가 없고 `AUTO:committed`, `event.commits`, `commit:` refs만 링크로 본다 | `scripts/git_experience_recall.py:21-23`, `:136-172` |
| commit trailers | `codex_git_inspect.commit_experience`가 `%(trailers:only,unfold)`에서 6개 key를 파싱하고 Task-Id로 journal status/result를 연결 | `scripts/codex_git_inspect.py:55-56`, `:498-506`, `:674-701` |
| commit trailers | `git_experience_recall`이 trailer를 pitfall/reuse/verified로 변환하고 `codex_turn_start_cli`/context-pack/agy MCP가 downstream에서 사용 | `scripts/git_experience_recall.py:79-104`, `scripts/codex_turn_start_cli.py:102-116`, `scripts/build_codex_context_pack.py:223-245`, `scripts/agy_fleet_mcp.py:291-300` |
| commit trailers | `grokbot_memory_primer`와 `work_journal.handoff`는 git trailer를 읽지 않는다 | `scripts/grokbot_memory_primer.py:430-431`, `scripts/work_journal.py:765-809` |

## 실측 (검증됨)

- journal counts-only scan -> exit 0: journal 4,463개, events 17,930개, closed 4,138개, verified result 1,944개. `AUTO:committed` 24건/19저널, closed+verified 13저널/15건, `AUTO:experience` 0건. AUTO 저널 최소 mtime rank은 482이고 19/19가 최신 64 밖이다. `data/agent-handoff/devin-sub/20261206-204653-devin-06-audit-scripts-git-exper-222b6b/evidence-scan.json:50-56`, `:192-221`
- primer live probe -> exit 0: 무선택 `recent_commit_experiences`=0, Tier2 experience=0. exact task_id `git-orch-experience-cycle-2560e39c`는 commit 3개를 반환하지만 pattern/acceptance는 0개이고 모두 `unverified_fingerprint`다. `evidence-scan.json:224-247`
- structured-only 반례: `agy-main-reorg-20261205`는 closed+verified이고 최신 64 안(rank 62)이지만 AUTO 텍스트가 아니라 `event.commits`만 있어 direct primer count=0이다. `evidence-scan.json:225-230`, `scripts/grokbot_memory_primer.py:491-508`
- 최근 100개 commit 표본 -> exit 0: `Task-Id` 82개, Pattern/Failed-Approach/Follow-Up/Agent/Acceptance 각 0개. loadable journal 7개, 그중 closed+verified 6개. `evidence-scan.json:27-49`
- `git_experience_recall` live probe -> exit 0: targeted/unscoped 모두 git source만 반환했고 journal/memsync source는 0개다. `evidence-scan.json:3-26`
- focused pytest -> exit 0: 77 passed, 24 subtests passed. Windows temp cleanup PermissionError는 pytest atexit noise였다. `data/agent-handoff/devin-sub/20261206-204653-devin-06-audit-scripts-git-exper-222b6b/green.log:1-20`

## 정확한 gap과 실행 가능한 수정 방향

1. **P0 scan-window gap**: primer는 exact task_id direct만 예외로 두고 journal 파일을 mtime 최신 64개로 먼저 자른다. completed commit 경험은 오래될수록 전수 평가에서 빠진다. `scripts/grokbot_memory_primer.py:430-453`  
   → AUTO commit/experience 색인을 commit 시점에 갱신하거나 commit SHA/scope 선택자가 최신 윈도우 밖 후보도 찾게 한다. 기본 출력에 scanned/omitted coverage를 표시한다. 전체 journal.json 매번 전독은 피한다.
2. **P0 write-side metadata gap**: `work_journal.commit_advisory`의 orchestrator 명령에는 `--experience-json`이 없고, `record_auto_commit`은 `AUTO:committed`만 만든다. `scripts/work_journal.py:440-445`, `:470-485`, `scripts/git_auto_commit_orchestrator.py:182-188`, `:311`  
   → verified close 시 acceptance/result 기반 최소 payload를 공급하거나 caller 계약에 trailer payload를 추가하고, `journalNoteExperience != ok`를 memory handoff 경고로 표면화한다.
3. **P1 consumer semantic mismatch**: primer는 `event.commits`만 있는 링크를 후보로 만들지 않지만 `work_journal`/`git_experience_recall`은 그것을 commit link로 인정한다. `scripts/grokbot_memory_primer.py:491-508`, `scripts/git_experience_recall.py:148-158`, `scripts/work_journal.py:771-780`  
   → structured-commits-only provenance를 표시하면서 commit 후보로 인정한다.
4. **P1 완료 근거 소실**: `work_journal` handoff는 Agent/Acceptance를 구조화하지 않고, primer 일반 Markdown도 acceptanceClaim/scopeState를 출력하지 않는다. `scripts/work_journal.py:106-115`, `scripts/grokbot_memory_primer.py:650-657`  
   → acceptance/agent 매핑과 짧은 검증 상태 표시를 추가한다.
5. **P2 recall 정합성**: `git_experience_recall`은 `AUTO:experience`를 구조화하지 않아 journal 복제본의 pitfall/reuse를 trailer와 동일한 신호로 쓰지 못한다. `scripts/git_experience_recall.py:136-172`, `:214-235`  
   → AUTO:experience 파서를 공유하거나 journal row를 trailer와 같은 신호로 변환한다.
6. **P2 fallback 안내 불일치**: `grok_memory_recall`은 sessions/briefs만 검색하므로 commit experience fallback이 아니다. `scripts/grok_memory_recall.py:156-181`  
   → 안내를 work_journal/commit experience 조회로 바꾸거나 bounded journal experience 원천을 추가한다.

## positive / limit / counterexample

- **positive**: direct `agent_git_vibe_commit`+명시적 trailer는 fixture에서 `AUTO:committed`와 `AUTO:experience`를 같은 sha에 연결한다. `scripts/test_agent_git_vibe_commit_experience.py:85-117`
- **positive**: primer 자체의 fixture는 exact task_id로 AUTO:experience 필드를 읽고 pin 없으면 `unverified_fingerprint`를 반환한다. `scripts/test_agy_skill_memory_git_cycle.py:118-149`
- **limit**: git trailer 수치는 최근 100개 commit 표본이며 전체 히스토리 census가 아니다. journal scan은 원문을 출력하지 않는 counts-only snapshot이다. `evidence-scan.json:27-49`, `:223`
- **limit**: 75개 Task-Id commit이 loadable journal에 연결되지 않은 원인은 이번 범위에서 분류하지 않았다. `evidence-scan.json:36-48`
- **counterexample**: 최근 100개 commit에는 Task-Id가 82개 있지만 비-Task experience trailer가 0개이므로 trailer “기능 존재”와 “생산 사용”은 다르다. `evidence-scan.json:27-49`
- **counterexample**: `work_journal.COMMIT_NOTE`는 `AUTO:experience committed=<sha>` text에서 sha를 찾지 못하고 `EXPERIENCE_LINE`은 Acceptance를 인식하지 못한다(regex probe exit 0). `scripts/work_journal.py:101-115`

## NOT_RUN

- product/script source edits: NOT_RUN — 분석 전용, write boundary 준수.
- Gradle/server restart/live 18180/유료 API/git write/secret file read: NOT_RUN·0건.
- whole-history git trailer census: NOT_RUN — 최근 100개 bounded 표본만 사용.

상세 JSON: `var/agy-skill-mem-git-20261206/workers/d06-git-experience-recall-consumers/summary.json`
