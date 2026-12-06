# SOL-4 Report (`agy-skill-mem-git-20261206`)

- Thread ID: `01a24acc-b023-7fd0-9dd4-d7b9dfbdb630`
- Session Dir: `C:\AbandonWare\demo-1\demo-1\src\data\agent-handoff\agy-codex\20261206-190742-resume-hi5mysog`
- Requested / Observed Model: `gpt-6.2-sol` / `gpt-6.2-sol`
- Effort: `high`
- OK / Elapsed: `True` / `123.47s`

---

# MINIMAL INTEGRATION SPEC · SOL-D · `agy-skill-mem-git-20261206`

**판정 `adopt-minimal`.** 상시 규칙은 조회 안내로 줄이고, 프라이머는 작업 ID·경로·검색어에 맞는 기억을 먼저 선택합니다. 커밋 경험은 작업일지에서 직접 읽습니다. Desktop 연결은 얇은 스킬 하나와 한국어 지휘 문구 정규식 한 줄로 구성합니다. 아래는 적용용 명세입니다. [캠페인 기준](<C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy-skill-mem-git-20261206/CAMPAIGN.md:10>)

## 1. 시그니처와 최소 변경

### (a) 메모리 브리지

```python
def build_rule_content(sessions, topics, obs, prompts):
def run_sync(incremental=False, window_hours=24):
```

- `build_rule_content`에서 과거 토픽 목록과 `kept_sessions` 블록을 제거합니다. `trigger: always_on` 프런트매터, 생성 구간 마커, 프로젝트 루트, 회상 전용 경고와 `LIVE_STATE.md` 확인 안내, JSON·Markdown 색인 및 `search`·`show`·`prompts` 진입점을 유지합니다. 세션 제목·요약·프롬프트 본문은 기존 색인에서 조회합니다.
- `run_sync`는 같은 네 인자로 축소된 규칙을 생성하고 기존 `_write_text_atomic`으로 게시합니다. JSON·문서 생성 순서, 증분 재사용, `(sessions, topics, obs, stats)` 반환을 유지합니다. 원본이 없고 이전 색인이 유효한 경우 기존 세 산출물을 보존합니다. 배포된 규칙의 축소는 다음 정상 `sync`에서 반영됩니다. [규칙 생성기](<C:/AbandonWare/demo-1/demo-1/src/scripts/grok_to_agy_memory_bridge.py:427>) · [원본 부재 처리](<C:/AbandonWare/demo-1/demo-1/src/scripts/grok_to_agy_memory_bridge.py:490>) · [게시 경로](<C:/AbandonWare/demo-1/demo-1/src/scripts/grok_to_agy_memory_bridge.py:550>)

### (b) 프라이머

```python
def recent_briefs(limit=3, path=BRIEFS_JSONL, *, task_id=None, scope=None, paths=None, query=None):
def recent_sessions(limit=3, path=SESSIONS_INDEX, *, task_id=None, scope=None, paths=None, query=None):
def recent_commit_experiences(limit=3, root=ROOT, *, task_id=None, scope=None, paths=None, query=None):
def tier2_episodic(*, task_id=None, scope=None, paths=None, query=None):
def build_primer(fmt="markdown", max_chars=DEFAULT_MAX_CHARS, *,
                 task_id=None, scope=None, paths=None, query=None):
```

- **선택.** 기존 위치 인자와 브리프·세션 행의 키를 유지합니다. 선택 인자가 없으면 기존 최신순을 유지합니다. 선택 인자가 있으면 유효 후보를 **먼저 평가하고 마지막에 `limit`**을 적용합니다. 우선순위는 정확한 작업 ID → 경로 일치 → 검색어 일치 → 최신순입니다. `scope`와 `paths`는 저장소 상대경로 문자열 또는 그 목록으로 받아 합칩니다. 경로는 `/`로 정규화하고 디렉터리 경계를 비교합니다. 구조화된 ID·경로가 없는 레거시 행은 메타데이터 검색어로만 일치할 수 있습니다. 일치 항목이 없는 소스는 빈 목록을 반환합니다. CLI에는 반복 가능한 `--scope`, `--path`와 선택적 `--task-id`, `--query`만 추가합니다. [현재 선택·반환 형식](<C:/AbandonWare/demo-1/demo-1/src/scripts/grokbot_memory_primer.py:166>)
- **경험.** 정확한 `task_id`가 있으면 `work_journal.load(root, task_id, locked=False)`로 해당 저널을 우선 읽고, 유사 사례에는 `recent_journals(root, 16, recent_directory_limit=64)`를 재사용합니다. `AUTO:committed=<sha>`와 `AUTO:experience committed=<sha>`를 인식해 `(taskId, 소문자 SHA)`로 합칩니다. 경험 본문은 `Pattern`, `Failed-Approach`, `Follow-Up`, `Acceptance` 행만 마스킹 후 투영합니다. 잘못된 SHA·이벤트와 `AUTO:deferred`는 건너뜁니다. `tier2_episodic`은 기존 `briefs`, `sessions`에 `experience` 목록을 추가합니다. `Acceptance`는 저널에 기록된 주장으로 표시합니다. 경험 경로의 Git·서브프로세스 호출은 **0회**입니다. 기존 T1 `gitDirty` 조회는 현행 계약을 유지합니다. [커밋 이벤트 작성부](<C:/AbandonWare/demo-1/demo-1/src/scripts/agent_git_vibe_commit.py:613>) · [잠금 없는 저널 읽기](<C:/AbandonWare/demo-1/demo-1/src/scripts/work_journal.py:170>) · [제한 조회](<C:/AbandonWare/demo-1/demo-1/src/scripts/codex_parallel_lib.py:246>)
- **압축.** Markdown·text의 마지막 문자열 슬라이스를 제거합니다. T1의 활성 리스·진행 저널 수, 최신 작업 ID와 `gitDirty`, T3의 루트·주 표면·핵심 가드·조회 경로를 먼저 렌더링합니다. 정확한 작업에 연결된 목표·담당·범위와 저널에 기록된 반례·다음 행동은 값이 있을 때 우선 배치합니다. 이후 남는 예산에 T2를 완전한 행 단위로 넣고, 생략 시 종류별 건수와 `scripts/grok_memory_recall.py` 및 `scripts/work_journal.py status --task <taskId>` 조회 안내를 남깁니다. 필수 블록조차 들어가지 않으면 들어가는 완전한 조회 안내나 `…` 하나를 반환합니다. `max_chars <= 0`인 Markdown·text는 `""`입니다. JSON의 유효 객체·최소 2자 계약과 기존 구조적 축약을 유지하고 `experience`에도 같은 축약을 적용합니다. [현재 조립·절단 경로](<C:/AbandonWare/demo-1/demo-1/src/scripts/grokbot_memory_primer.py:229>)

### (c) 체크아웃 경로

`checkout_paths(names)`의 시그니처와 검사 순서를 유지합니다. `CHECKOUT_PATH_RE`만 교체합니다. 스킬은 표준 `SKILL.md`, 규칙은 `.agents/rules/` 바로 아래 Markdown을 허용합니다. 추적·스테이징·경로 이탈·재분석 지점 검사는 기존 경로를 그대로 통과합니다. [허용식](<C:/AbandonWare/demo-1/demo-1/src/scripts/task_context.py:29>) · [경로 검증](<C:/AbandonWare/demo-1/demo-1/src/scripts/task_context.py:171>) · [추적 및 스테이징 확인](<C:/AbandonWare/demo-1/demo-1/src/scripts/task_context.py:215>)

```python
CHECKOUT_PATH_RE = re.compile(
    r"(?:(?:scripts|main/java|src/test|docs)/(?:[A-Za-z0-9_-][A-Za-z0-9_.-]*/)*"
    r"[A-Za-z0-9_-][A-Za-z0-9_.-]*\.(?:py|java|js|mjs|cjs|ts|md)"
    r"|\.agents/(?:skills/[A-Za-z0-9_-][A-Za-z0-9_.-]*/SKILL\.md"
    r"|rules/[A-Za-z0-9_-][A-Za-z0-9_.-]*\.md))\Z"
)
```

### (d) 한국어 단일 총괄 지휘 문구

`ULTRA_TEXT_HINT`의 기존 대안 앞에 아래 한 줄을 추가합니다. 프롬프트 선두의 명시적 선언만 새로 인식합니다. 기존 매니페스트 소유권, 옵트아웃, 공급자 실패와 예산 처리를 유지합니다. [정규식](<C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_hook.py:62>) · [훅 분기 순서](<C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_hook.py:319>)

```python
r"\A[ \t]*단일[ \t]+총괄[ \t]+(?:지휘(?:관)?|오케스트레이터)(?=[ \t]*[:：]|\r?\n|\Z)|"
```

### (e) Desktop 스킬과 깨진 참조

- 새 `.agents/skills/adapt-antigravity-development/SKILL.md`에 `name: adapt-antigravity-development`와 인용된 `description`을 둡니다. 본문은 공식 Desktop에서 개발 시작·재개 시 같은 작업 ID·신호·대상 해시와 다음 검증을 확인하고, 필요할 때 범위 지정 프라이머를 읽도록 안내합니다. 공통 승인은 `../demo1-vibe-selfask-judge-auto/SKILL.md`, 마감·범위는 `../../../docs/agents-rules/DEMO1-DEADLINE-SCOPE-JUDGMENT.md`, 수동 인계는 `../demo1-swe21-sol-orchestrator/SKILL.md`로 연결합니다. Self-Ask 판정과 저널 기록의 소유자는 기존 스킬 하나입니다. [공통 판정](<C:/AbandonWare/demo-1/demo-1/src/.agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md:17>) · [마감·범위 정본](<C:/AbandonWare/demo-1/demo-1/src/docs/agents-rules/DEMO1-DEADLINE-SCOPE-JUDGMENT.md:13>)
- 기존 Self-Ask의 깨진 `$demo1-triad-deliberation`·`$positive-negative-neutral-judge` 참조는 `DEMO1-TRIAD-DELIBERATION.md` 링크로, `$demo1-stepwise-ask-report`는 마감·범위 정본 링크로 교체합니다. `$demo1-codex-auto-decide`는 `scripts/codex_question_classifier.py`와 기존 `AUTO_DECISION:` 계약을 가리킵니다. `$demo1-agent-api-spend-guard`는 승인된 비용 범위와 기존 `AWX_AGENT_ALLOW_PAID_MODELS=0` 보호 문구로 직접 표현합니다. [교체 위치](<C:/AbandonWare/demo-1/demo-1/src/.agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md:9>) · [비용 보호](<C:/AbandonWare/demo-1/demo-1/src/.agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md:54>) · [기본 판정 관련 항목](<C:/AbandonWare/demo-1/demo-1/src/.agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md:75>)

## 2. 외래 변경 보존

`.agents/hooks.json` SHA-256은 이번 읽기 전용 검토의 양쪽에서 `696FEA5D6520A854B27C96B321D065BCED6026AA3FF43C617E0BF060E94806C1`로 일치했습니다. 적용자는 쓰기 직전 허용 파일별 소유권·리스·SHA-256과 HEAD·스테이징을 기록하고 적용 직후 비교합니다. `.agents/hooks.json`은 바이트와 스테이징을 모두 대조합니다. 기존 외래 변경이 있으므로 비교 기준은 **패치 직전 상태**입니다. 겹치는 리스나 다른 작업자의 변경이 확인되면 해당 파일만 보류합니다. 이 세션에서는 Git 검사기가 `git-not-found`를 반환해 HEAD·스테이징의 실측 대조는 `evidence_needed`입니다. [캠페인 보호 경계](<C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy-skill-mem-git-20261206/CAMPAIGN.md:26>)

```powershell
python -B scripts/codex_git_inspect.py head-rev --json
python -B scripts/codex_git_inspect.py index-lock --json
python -B scripts/codex_git_inspect.py diff-names --cached --compact --json
python -B scripts/codex_git_inspect.py diff-names --cached --path .agents/hooks.json --json
Get-FileHash -LiteralPath '.agents/hooks.json' -Algorithm SHA256
```

## 3. RED → GREEN 및 집중 회귀

신규 `scripts/test_agy_skill_mem_git_integration.py` 한 파일에 합성 검사를 둡니다. 기존 소스에서 첫 명령이 **수집 성공 후 동작 assertion 실패**를 내고, 패치 후 같은 명령은 **실패 0건**이어야 합니다. 검사 항목은 규칙 본문 무삽입과 원본 부재 보존, 최근 무관 기록보다 오래된 범위 일치 우선, 두 커밋 이벤트 병합과 경험 조회 subprocess 0회, 1·400·900·2500자 및 JSON 경계, `.agents` 허용·거부, 훅 양성·음성 및 기존 소유권 우선, 두 스킬의 상대 링크 해석입니다.

```powershell
python -B -m pytest -q -p no:cacheprovider scripts/test_agy_skill_mem_git_integration.py
python -B -m pytest -q -p no:cacheprovider scripts/test_task_context.py scripts/test_task_context_handoff.py scripts/test_work_journal_experience.py scripts/test_agent_git_vibe_commit_experience.py scripts/test_agy_fleet_mcp_experience.py
python -B -m unittest scripts.test_grokbot_memory_kit scripts.test_skill_frontmatter_lint scripts.test_agy_fleet_mcp scripts.test_agy_context_sentinel scripts.test_deadline_scope_guard
python -B scripts/skill_frontmatter_lint.py --path .agents/skills/adapt-antigravity-development/SKILL.md --path .agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md
```

**이번 실측** 기존 프라이머·생성기 `unittest` **8개 통과**. 합성 입력에서 브리지의 사건 본문 삽입, 프라이머 1자 요청에 978자 반환과 900자에서 조회 안내 누락, 한국어 지휘 선언 미인식, 스킬 체크아웃 경로 거부를 재현했습니다. 후보 GREEN과 전체 집중 회귀는 `NOT_RUN`입니다. 이 읽기 전용 세션에서 `pytest` 실행은 사용 가능한 임시 디렉터리가 없어 테스트 수집 전에 중단됐습니다.

LOOP_CHECKS: 3/3
