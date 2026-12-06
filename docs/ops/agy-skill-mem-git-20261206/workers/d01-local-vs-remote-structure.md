# D01 로컬-vs-원격 구조 비교

> 결론: 고정 SHA 비교에서는 4개 핵심 스크립트가 바이트 동일하고 `git_experience_recall.py`·`agy_fleet_hook.py`만 로컬 선행이며 `.agents` 커밋 트리는 완전히 동일하다.
> 두 커밋은 서로 조상이 아니고(로컬 고유 449, 원격 고유 316) live HEAD는 `877b779`로 이동했으므로 `5480d61`은 현재 HEAD가 아니라 비교용 고정 object다.
> always-on·프라이머·압축·지문 가설은 고정 커밋에서는 유효했지만 미커밋 작업트리 후보에서 상당수 superseded됐고, standalone 한국어 단일 총괄 hook gap은 여전히 valid다.

## 검증한 근거

### 커밋·구조 수치

| 항목 | 측정값 | 근거 |
|---|---:|---|
| 원격 고유 커밋(`5480d61..d9e2de2`) | 316 | `git rev-list --count` -> exit 0 |
| 로컬 고유 커밋(`d9e2de2..5480d61`) | 449 | `git rev-list --count` -> exit 0 |
| 양방향 ancestor 검사 | 둘 다 아님 | `git merge-base --is-ancestor` 두 방향 -> exit 1 |
| 전체 exact diff | 55 paths (A=28, M=27, D=0) | `git diff --name-status d9e2de2 5480d61` -> exit 0 |
| `.agents` exact diff | 0 paths; tree `4d875747b76ff3c3c10298f4b37c226f7dcbc5e5` 동일 | `git rev-parse <ref>:.agents` -> exit 0 |
| `scripts/` exact diff | 19 paths (A=7, M=12) | 같은 diff -> exit 0 |
| 대상 6개 스크립트 | 4개 byte-identical, 2개 modified | 아래 해시 표 |
| 현재 작업트리 `.agents` vs `5480d61` | tracked 294개(D=287, M=7), untracked 1개 | `git diff --name-status 5480d61 -- .agents` + `git ls-files --others` -> exit 0 |

### 대상 스크립트 해시(git object bytes)

| 파일 | 원격 `d9e2de2` | 로컬 `5480d61` | 판정 |
|---|---|---|---|
| `scripts/task_context.py` | `f960f0f7b204b24b…`, 48,874B, 929줄 | 동일 | byte-identical |
| `scripts/agent_git_vibe_commit.py` | `bd57608a1f2dcc71…`, 29,666B, 644줄 | 동일 | byte-identical |
| `scripts/grokbot_memory_primer.py` | `6f2a6028f902edca…`, 13,869B, 359줄 | 동일 | byte-identical |
| `scripts/grok_to_agy_memory_bridge.py` | `980af829a03246a0…`, 30,694B, 717줄 | 동일 | byte-identical |
| `scripts/git_experience_recall.py` | `b496564fa5614630…`, 16,175B, 385줄 | `21241183c4c4778f…`, 18,078B, 430줄 | 로컬 선행 |
| `scripts/agy_fleet_hook.py` | `a5ebbc53403446c9…`, 10,986B, 228줄 | `bc6af11537cef0ab…`, 24,116B, 486줄 | 로컬 선행 |

## 가설 분류

| ID | 분류 | 검증된 판단 |
|---|---|---|
| A0 HEAD 고정 | **superseded** | `5480d61` object는 존재하지만 현재 `git rev-parse HEAD`는 `877b779f93aa…`다. 따라서 이번 비교는 pinned object 대조이지 live HEAD 대조가 아니다. |
| A1 4개 스크립트 동일 | **valid** | 위 해시 표에서 4/6 파일이 SHA-256·바이트·줄 수까지 동일하다. 단, 작업트리 현재 상태와 혼동 금지. |
| A2 2개 로컬 선행 | **valid** | `git_experience_recall`은 dedupe/verified boost(`scripts/git_experience_recall.py:279,314,349` @`5480d61`), hook은 Ultra/main orchestration(`scripts/agy_fleet_hook.py:62,148,354,444` @`5480d61`)을 추가했다. 원격 덮어쓰기 금지. |
| A3 hooks 외래 미커밋 | **unconfirmed** | `.agents/hooks.json`이 pinned 커밋 대비 M이고 작업트리 SHA-256 접두 `696fea5d6520a854`인 것은 확인했지만, 보호 경계에 따라 내용·소유자·리스를 열지 않아 “외래” 여부는 미확인이다. |
| B1 always-on 사건 기억 | **superseded** | 고정 커밋에서는 `trigger: always_on`(`scripts/grok_to_agy_memory_bridge.py:431`), Jev/Clean 종료 토픽(`:447,:449`), 세션 6개 상한(`:465`)이 맞다. 그러나 현재 작업트리 rule은 사건 본문을 온디맨드 색인으로 분리한다고 명시(`.agents/rules/grokbot-session-memory.md:12`)하고 20줄/1,176B다. |
| B2 목표·범위 기반 선택 | **superseded** | 고정 커밋 `recent_briefs`/`recent_sessions`/`tier2_episodic`는 선택자가 없다(`scripts/grokbot_memory_primer.py:166,189,202` @both). 현재 작업트리는 네 선택자와 CLI(`:261,:311,:596,:864-868`)를 이미 가진다. |
| B3 압축 의미 손실 | **superseded** | 고정 커밋은 후미 절단(`scripts/grokbot_memory_primer.py:306` @both)이고 메모리 재현에서 `max_chars=0/8`이 1,003/1,011자를 반환, `450`에서는 secrets/no-push/other-agents가 모두 탈락했다. 현재 작업트리 후보는 같은 합성 입력에서 450자 안에 세 가드를 유지했다. |
| B4 커밋·경험→프라이머 | **superseded** | 커밋 도구는 `AUTO:committed`/`AUTO:experience`를 쓴다(`scripts/agent_git_vibe_commit.py:617,632` @both). 고정 primer 연결은 없지만, 로컬 recall은 이미 journal 직독(`scripts/git_experience_recall.py:136,150` @`5480d61`)이다. 현재 작업트리 primer는 `recent_commit_experiences`와 `0 subprocesses`를 가진다(`scripts/grokbot_memory_primer.py:430-431`). |
| B5a Self-Ask 단일 소유 | **valid** | 고정 커밋에도 단일 판정 루프가 있고, 현재 adapt 후보는 루프를 복제하지 않고 단일 소유로 위임한다(`.agents/skills/adapt-antigravity-development/SKILL.md:12`). |
| B5b 삭제 스킬 깨진 참조 | **scope-mismatch** | 고정 양 커밋에서는 legacy 대상 5개가 모두 존재해 broken가 아니다. 이 가설은 작업트리 대량 삭제(D=287)에 대한 것이며, 현재 Self-Ask는 실존 문서/스킬 링크로 이미 교체됐다(`.agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md:13,78`). |
| B5c adapt 얇은 연결 스킬 | **superseded** | 고정 양 커밋에는 `adapt-antigravity-development`가 없지만(`cat-file` exit 128), 현재 작업트리에는 untracked 후보가 존재한다(`.agents/skills/adapt-antigravity-development/SKILL.md:1-43`). |
| B6 standalone 한국어 총괄 hook | **valid** | exact/local 및 live regex 모두 `단일 총괄 지휘:`·`단일 총괄 오케스트레이터:` 선두 선언은 False, `Antigravity … 총괄 지휘`는 True, 일반 문장은 False였다. 즉 넓은 한국어 인식 부재가 아니라 anchored standalone 선언만의 좁은 gap이다. |
| C5 `.agents` checkout 지문 | **superseded** | 고정 커밋 허용 경로는 `scripts/main/java/src/test/docs`뿐(`scripts/task_context.py:29-31` @both)이지만 현재 작업트리는 `.agents/skills/*/SKILL.md`·`.agents/rules/*.md`를 허용한다(`scripts/task_context.py:29-34`). |
| S1 `.agents` 커밋 구조 | **scope-mismatch** | `.agents` pinned tree가 동일하므로 현재 커스터마이징 차이를 원격/로컬 커밋 차이로 설명할 수 없다. 현재 차이는 명시적으로 uncommitted customization이다. |

## 긍정 근거·한계·반례

- 긍정: 핵심 4파일 동일성은 원격/로컬 어느 쪽의 우위가 아니라 공통 baseline이다. 로컬 2개 선행 파일에는 원격에 없는 기능이 있으므로 보존이 우선이다.
- 반례: 파일 4개 동일성은 브랜치 정렬이 아니다. 두 커밋은 divergence(316/449)하고 live HEAD와 작업트리는 또 다르다.
- 반례: `.agents`는 커밋 트리에서 0 diff이지만 작업트리에서 D=287/M=7/untracked=1이다. 커밋 구조와 Desktop customization을 섞으면 잘못된 결론이 나온다.
- 한계: 토큰 예산 영향은 이번 run에서 Desktop tokenizer/UI로 측정하지 않았고, always-on은 바이트·줄·코드 구조만 검증했다.
- 한계: 현재 작업트리의 수정은 미커밋/미추적 포함이며 타 작업자 소유일 수 있다. 이 보고서는 소유권이나 커밋 준비 완료를 주장하지 않는다.

## 실행하지 않은 항목(NOT_RUN)

- Gradle, 전체/집중 테스트 스위트, 서버 재시작, live `/chat` 또는 Desktop 신규 세션 UI 확인.
- git add/commit/push/fetch/pull/checkout/reset 등 모든 git 쓰기.
- `.agents/hooks.json` 내용 열람, peer lease 소유권 판정, 유료 외부 API 호출.

## 다음 행동

1. 기존 미커밋 primer/bridge/task_context/Self-Ask 후보를 중복 구현하지 말고 owner/lease 확인 뒤 통합·검증한다.
2. `git_experience_recall.py`·`agy_fleet_hook.py`의 로컬 선행 hunk를 원격 기준으로 덮어쓰지 않는다.
3. 남은 유효 gap인 standalone 한국어 단일 총괄 선언만 anchored regex 최소 추가로 처리하고, positive/negative hook 표본을 다시 확인한다.

상세 JSON: `var/agy-skill-mem-git-20261206/workers/d01-local-vs-remote-structure/summary.json`
