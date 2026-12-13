# d15 — 5개 상태 클래스의 기존 저장소 매핑

## 결론 (3줄 이내)

1. 현재 리포 구조는 **상시 원칙→AGENTS/얇은 always-on 포인터/T3 프라이머**, **프로젝트 기본값→LIVE_STATE+MEMORY_SUPERSEDE/TOMBSTONES**, **작업 변수→campaign/wave/fleet/journal**로 나누는 편이 가장 잘 맞다.
2. **타임스탬프 관측→sessions_index/briefs.jsonl/work_journal/campaign history**, **후보 실험→CROSSCHECK/worker summary/baseline·candidate measurements**에 두고 always-on에는 조회 입구만 남겨야 한다.
3. `SOL 6.2 x5`·`Devin x20`은 이 캠페인의 작업 변수이며, 과거 `SOL61` 파일명·`6.1` 인용은 현재 모델 필드와 분리해 보존해야 한다.

## 범위·방법

- 읽기 전용 분석이다. 제품/스크립트 수정, Gradle, 서버 재시작, 유료 API 호출, 비밀 파일 열람, git write는 실행하지 않았다.
- 허용된 산출물만 작성했다: 이 파일, `var/agy-skill-mem-git-20261206/workers/d15-constants-vs-variables-mapping/summary.json`, 지정된 `result.md/json`.
- 실측 표와 전체 앵커는 `var/agy-skill-mem-git-20261206/workers/d15-constants-vs-variables-mapping/summary.json`에 있다.

## 5개 상태 클래스 매핑

| 상태 클래스 | 기존 저장소 | 검증 근거 | 운영 규칙 |
|---|---|---|---|
| standing principles | `AGENTS.md` 상시 결정 블록, `.agents/rules/grokbot-session-memory.md`, `.agents/rules/grokbot-bot-memory.md`, `grokbot_memory_primer.py` Tier 3 | `AGENTS.md:14-23`; `.agents/rules/grokbot-session-memory.md:8-13`; `.agents/rules/grokbot-bot-memory.md:5-9`; `scripts/grokbot_memory_primer.py:608-624` | 상시 규칙은 짧은 정본/포인터로 유지한다. 에피소드와 실험 로그를 섞지 않는다. |
| project defaults | `data/agent-handoff/LIVE_STATE.md`, `MEMORY_SUPERSEDE.*`, `TOMBSTONES.*`, `DEMO1-RULE-SUPERSEDE-LEDGER.md` | `LIVE_STATE.md:3-15`, `:17-42`, `:54-69`; `MEMORY_SUPERSEDE.md:82-94`, `:124-136`; ledger `:15-21` | 현재값은 사용 시점 스냅샷과 타임스탬프를 함께 읽는다. 오래된 상한 숫자를 상수로 복사하지 않는다. |
| task variables | 캠페인 `campaign.json`, wave plan, fleet progress, per-task `journal.json`, 사람용 `CAMPAIGN.md` | `campaign.json:2-34`, `:35-50`, `:112-140`, `:750-760`; `CAMPAIGN.md:6-8`, `:30`; fleet `:2-5`, `:788-838`; `work_journal.py:255-270` | `SOL 6.2 x5`와 `Devin x20` 같은 배정은 캠페인/플릿/저널 변수로 기록한다. |
| timestamped observations | `sessions_index.json`, `docs/GROKBOT_MEMORY_INDEX.md`, `briefs.jsonl`, per-task `journal.json` | `sessions_index.json:2-9`, `:14-31`; `GROKBOT_MEMORY_INDEX.md:1-17`, `:41-70`; `briefs.jsonl:1`; `work_journal.py:307-315` | 관측값은 색인/저널에 남기고 primer/search로 온디맨드 회수한다. always-on에 본문을 넣지 않는다. |
| candidate experiments | `CROSSCHECK_VERDICT.md`, worker `summary.json`, `baseline_measurements.json`, `candidate_measurements.json`, 검증 후 `AUTO:experience` | `CROSSCHECK_VERDICT.md:13-22`, `:33-42`; baseline `:2-10`, `:57-63`; candidate `:2-10`, `:98-136`; `agent_git_vibe_commit.py:613-633` | 실험은 측정/심사 산출물에 먼저 둔다. 독립 검증 후에만 압축된 교훈을 저널 경험으로 승격한다. |

## 실측 요지

- standing/always-on: `.agents/rules` 아래 5개 규칙 파일 모두 `always_on`이며, 현재 `grokbot-session-memory.md`는 **1,176 bytes / 20 lines**다.
- project defaults: `MEMORY_SUPERSEDE` 규칙 **23/23 active**, tombstone 문서 **168건**(167 restored, 1 not_in_deleted_index)이다.
- task variables: 이 캠페인은 `solRoles` **5**, `tasks` **20**, wave taskIds **20**, fleet slots/jobs **20/20**이다. 스캔 시점 fleet stage는 PASS 10, ACTIVE 5, DEPENDENCY_HOLD 3, FAIL 1, REVIEW 1이다.
- timestamped observations: 세션 **164/164**가 `created_at`과 `updated_at`을 가진다. brief **27/27**가 `atKst`을 가지고 **15건**이 supersedes 링크를 가진다. 저널은 **4,463개**, 이벤트 **17,936개**다.
- candidate experiments: C1-C8 후보 **8개**, 최종 병목 **5개**, 기존 worker summary **15개**가 유효 JSON이다. baseline rule **3,077B**, candidate rule **1,176B**다.

## 긍정·한계·반례

**긍정**
1. 현재 always-on 세션 규칙은 스스로 `Recall-only snapshot`라고 표시하고 에피소드를 온디맨드 색인으로 보낸다: `.agents/rules/grokbot-session-memory.md:8-13`.
2. `campaign.json`은 directive timestamp/revision, 5개 SOL 역할, 20개 작업, baseCommit을 한 저장소에 연결한다: `campaign.json:21-34`, `:35-50`, `:112-140`.
3. 세션/brief/저널은 시간 필드를 실제로 가지므로 타임스탬프 관측 저장소로 사용 가능하다.

**한계**
1. `LIVE_STATE.md`는 생성 시각이 있는 스냅샷이다. 30분 이상 지났거나 사용자 결정 후에는 갱신 읽기가 필요하다: `LIVE_STATE.md:3-5`.
2. 스캔한 sessions/briefs에서 structured `taskId`/`scope`/`paths`는 **0건**이라 목표 기반 정확 선택은 아직 메타데이터 정규화가 필요하다.
3. 후보 실험은 docs/var/worker JSON에 분산되어 있고 단일 canonical experiment registry는 없다.

**반례**
1. `6.1 → 6.2` 일괄 치환은 `AGENTS.md:46`의 실존 `SOL61` 파일명 참조와 과거 원문을 깨뜨린다. `CAMPAIGN.md:30`도 이를 금지한다.
2. baseline always-on 규칙이 **3,077B**였고 candidate가 **1,176B**라는 차이는 타임스탬프 에피소드를 always-on에 넣지 말아야 하는 직접 반증이다.
3. `AUTO:experience` 생성 경로는 있지만 스캔상 live `AUTO:experience` 이벤트는 **0건**인 반면 `AUTO:committed`는 **24건**이다. 구현 존재와 실제 누적 커버리지를 구분해야 한다.

## 실행 권고

1. 상시 원칙은 정본+포인터로 유지하고, 세부 에피소드·실험 본문은 on-demand 저장소에 둔다.
2. 프로젝트 기본값은 `LIVE_STATE`/`MEMORY_SUPERSEDE`/`TOMBSTONES`의 타임스탬프와 함께 읽고, undated memory fact로 복사하지 않는다.
3. 모델·인원 배정은 campaign/fleet/journal 변수로 기록하되, `SOL61` 파일명과 역사적 `6.1` 인용은 변경하지 않는다.
4. scoped recall을 신뢰하려면 sessions/briefs producer에 structured `taskId`/`scope`/`paths`를 추가하는 후속 작업이 필요하다.
5. 후보 실험은 검증 전에는 측정 JSON/심사 문서에 두고, 검증 후에만 `AUTO:experience`로 승격한다.

## NOT_RUN / 경계

- Gradle, 전체 테스트, 서버 재시작, 브라우저 검증: **NOT_RUN** — 분석 brief 범위 밖.
- Desktop native tokenizer/rule-budget 실측: **NOT_RUN**.
- 전체 세션·brief·journal의 의미론적 relevance labeling: **NOT_RUN**.
- 유료/provider API, 비밀 파일 열람, git write: **0건**.
