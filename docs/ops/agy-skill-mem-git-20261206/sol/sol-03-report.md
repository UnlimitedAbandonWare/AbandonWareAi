# SOL-3 Report (`agy-skill-mem-git-20261206`)

- Thread ID: `01a24acc-b4ba-79b3-b1b2-3620a95f611b`
- Session Dir: `C:\AbandonWare\demo-1\demo-1\src\data\agent-handoff\agy-codex\20261206-190058-exec-6ictyynb`
- Requested / Observed Model: `gpt-6.2-sol` / `gpt-6.2-sol`
- Effort: `high`
- OK / Elapsed: `True` / `194.31s`

---

**SOL-C 판정**  
브리지 헤더를 제거하면 기존 회귀 검사가 실패합니다. 작은 문자 한도와 최근순 선절단은 필요한 기억을 누락시키고, 체크아웃 허용 목록은 Self-Ask 스킬 경로를 거부합니다.  
Git 지연은 관측됐으나 제시된 38배는 재현하지 못했습니다. 역할 정본은 이미 6.2이며 `SOL61`은 기존 참조가 가리키는 파일명입니다.

| 항목 | 반례와 최소 방어책 |
|---|---|
| **(a) `always_on`** | 빈 입력 `build_rule_content([], [], {}, [])`에서도 헤더가 필수입니다. 메모리에서 `trigger` 한 줄을 제거하자 76행 호출 직후 **77행 assertion**이 실패했습니다. 생성 헤더, 회상 전용 경고, 조회 링크를 유지하고 사건·세션 본문만 기존 색인으로 옮기면 됩니다. Self-Ask 스킬은 별도 `name`·`description` 헤더를 씁니다. [브리지](/C:/AbandonWare/demo-1/demo-1/src/scripts/grok_to_agy_memory_bridge.py:427) · [회귀 검사](/C:/AbandonWare/demo-1/demo-1/src/scripts/test_skill_frontmatter_lint.py:76) · [Self-Ask 스킬](/C:/AbandonWare/demo-1/demo-1/src/.agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md:1) |
| **(b) 콜드 Git** | 현재도 `build_primer()`마다 `git status`를 한 번 실행합니다. 합성 수집기에서 Git 생략 시 중앙값 **0.12ms**, 실제 `status` 포함 시 **193.33ms**였습니다. `FileNotFoundError`와 `PermissionError`에서는 출력이 유지됐고 `gitDirty=null`이었습니다. 새 경험 조회는 기존 `AUTO:committed`·`AUTO:experience` 저널을 제한적으로 읽고, Git 이력 조회는 명시적 요청에서 실행하십시오. [프라이머 Git 호출](/C:/AbandonWare/demo-1/demo-1/src/scripts/grokbot_memory_primer.py:142) · [추가 Git 조회 후보](/C:/AbandonWare/demo-1/demo-1/src/scripts/git_experience_recall.py:69) · [저널 기록](/C:/AbandonWare/demo-1/demo-1/src/scripts/agent_git_vibe_commit.py:617) |
| **(c) `max_chars`** | 활성 리스 4개와 저널 30개를 넣으니 Markdown **120·400자**에서 T3 전체가, **900자**에서 `ASK_ONCE` 가드와 회상 링크가 빠졌습니다. JSON **120자**는 유효하지만 `maxChars`·`truncated`만 남았고, Markdown **1자**는 음수 슬라이스로 한도를 초과했습니다. 필수 행과 조회 위치의 예산을 먼저 확보하고 T2를 줄이십시오. 필수 행도 못 담는 한도에는 들어갈 수 있는 생략 표식을 쓰고 JSON 구조와 기존 assertion을 유지하면 됩니다. [압축·절단](/C:/AbandonWare/demo-1/demo-1/src/scripts/grokbot_memory_primer.py:282) · [기존 900자 검사](/C:/AbandonWare/demo-1/demo-1/src/scripts/test_grokbot_memory_kit.py:86) |
| **(d) 범위 필터** | 최신 무관 항목 3개와 네 번째 `session carryover`를 넣으니 최신 3개를 먼저 자른 검색은 **0건**, 전체 색인에서 `carryover`는 **1건**, 표현이 다른 `handoff quarantine`은 **0건**이었습니다. 같은 작업 ID·경로 일치를 우선하고 전체 허용 후보에 점수를 매긴 뒤 상위 N개를 고르십시오. 일치가 없으면 `scope_matches=0`을 남기고, 허용 범위의 최근 항목이 필요하면 참고 항목으로 표시하십시오. [최근순 선절단](/C:/AbandonWare/demo-1/demo-1/src/scripts/grokbot_memory_primer.py:189) · [키워드 점수 필터](/C:/AbandonWare/demo-1/demo-1/src/scripts/grok_memory_recall.py:156) · [실제 키워드 일치 검사](/C:/AbandonWare/demo-1/demo-1/src/scripts/test_grokbot_memory_kit.py:162) |
| **(e) `.agents/skills`** | `.agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md`를 넘기면 Git 호출 전에 `checkout-path-scope`가 발생합니다. 허용 목록에 `.agents/skills/<slug>/SKILL.md` 형태만 추가하고 기존 비밀 경로 검사, Git 추적 일반 파일 검사, 재분석 지점 차단을 유지하십시오. [정규식](/C:/AbandonWare/demo-1/demo-1/src/scripts/task_context.py:29) · [경로 검증](/C:/AbandonWare/demo-1/demo-1/src/scripts/task_context.py:171) · [추적 파일 검사](/C:/AbandonWare/demo-1/demo-1/src/scripts/task_context.py:234) · [재분석 지점 차단](/C:/AbandonWare/demo-1/demo-1/src/scripts/task_context.py:196) |
| **(f) `6.1 → 6.2`** | 현행 정본 본문에 리터럴 `6.1`은 없어 치환 결과가 동일합니다. 치환을 파일명·참조의 `SOL61 → SOL62`까지 넓히면 기존 링크가 깨지며, 이력 원문까지 적용하면 과거 모델 기록이 바뀝니다. 현행 모델 필드만 대상으로 삼고 정본 경로와 이력 원문은 보존하십시오. [역할 정본](/C:/AbandonWare/demo-1/demo-1/src/docs/agents-rules/DEMO1-ROLE-DEVIN-API-LOCAL-HARNESS-SOL61.md:13) · [정본 참조](/C:/AbandonWare/demo-1/demo-1/src/AGENTS.md:46) · [승격 이력](/C:/AbandonWare/demo-1/demo-1/src/docs/agents-rules/DEMO1-RULE-SUPERSEDE-LEDGER.md:15) |

기존 프라이머·생성기 검사 **8개 통과**. 파일 변경 없이 확인했으며, 38배 수치의 원래 측정 조건은 확인되지 않았습니다.

LOOP_CHECKS: 6/7
