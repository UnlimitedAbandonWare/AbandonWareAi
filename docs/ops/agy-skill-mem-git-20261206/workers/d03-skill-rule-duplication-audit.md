# D03 `.agents` 스킬·플러그인·규칙 중복 감사

## 결론 (3줄)
현재 체크인의 `always_on` 규칙은 `4,187` `o200k` 토큰으로 20,000 예산의 `20.9%`라 즉시 초과는 아니지만, 활성 플러그인 규칙 포함 시 `5,241`(`26.2%`)이고 거대한 `INDEX.md`가 규칙처럼 주입되면 예산을 넘는 구조적 위험이 있다.
가장 큰 결함은 링크/색인 드리프트다. Markdown 링크 38건(고유 25개)이 깨져 있고, `active` 색인 17개가 실제 파일 없음이며, 라이브 워크스페이스 스킬 59개 중 46개가 색인에 없다.
바이트 동일 중복 스킬은 없었지만 fleet/routing/patch 계열의 개념적 소유권 중첩이 있어 얇은 어댑터 경계로 정리해야 한다.

## 검증한 근거

### 1. 인벤토리와 긍정 확인
- 범위: `.agents/skills` 102파일 `477,912 B` / `.agents/plugins` 8파일 `18,576 B` / `.agents/rules` 5파일 `15,768 B`. 워크스페이스 스킬 59개, 플러그인 스킬 1개. [summary.json](../../../../var/agy-skill-mem-git-20261206/workers/d03-skill-rule-duplication-audit/summary.json#L49)
- `python -B scripts\skill_frontmatter_lint.py` → exit 0, `files=59 violations=0`; 플러그인 JSON 4개 파싱 성공; 대상 115파일 UTF-8 decode 오류 0. [summary.json](../../../../var/agy-skill-mem-git-20261206/workers/d03-skill-rule-duplication-audit/summary.json#L29)
- 중복 이름 0, Markdown 해시 동일 그룹 0. 즉 파일 복제형 중복은 발견되지 않았다. [summary.json](../../../../var/agy-skill-mem-git-20261206/workers/d03-skill-rule-duplication-audit/summary.json#L664)
- lease/verification/work-ledger는 “기존 machinery를 compose할 뿐 새 권한이 아니다”는 좋은 분리 패턴을 보여준다. [agent-scope-lease](../../../../.agents/skills/agent-scope-lease/SKILL.md#L11), [cooperative-verification](../../../../.agents/skills/awx-cooperative-verification/SKILL.md#L11), [work-ledger](../../../../.agents/skills/demo1-work-ledger/SKILL.md#L21)

### 2. 깨진 cross-skill/reference 링크
- Markdown 링크 스캔: 정상 64건, 깨진 38건. 깨진 고유 대상 25개 = 스킬 7개 + reference 18개. 영향 디렉터리 8개. [summary.json](../../../../var/agy-skill-mem-git-20261206/workers/d03-skill-rule-duplication-audit/summary.json#L198)
- 대표 예시: Meta Display 라우터가 없는 `demo1-meta-display-resume`, `demo1-meta-display-sync-client`, `demo1-meta-display-browser-repair`, `demo1-meta-display-simple-caption`을 가리킨다. [webapp](../../../../.agents/skills/demo1-meta-display-webapp/SKILL.md#L14), [browser-repair 링크](../../../../.agents/skills/demo1-meta-display-webapp/SKILL.md#L18)
- 필수 계약 파일도 빠져 있다: `scoped-blocker-recovery`의 `decision-table.md`, `lease-lifecycle.md`, `review-prompts.md` [링크](../../../../.agents/skills/scoped-blocker-recovery/SKILL.md#L12); `demo1-evidence-debugging`의 `case-contract.md`와 평가 파일 [링크](../../../../.agents/skills/demo1-evidence-debugging/SKILL.md#L38); `demo1-goal-asset-preservation`의 decision/research/evaluation 파일 [링크](../../../../.agents/skills/demo1-goal-asset-preservation/SKILL.md#L65).
- `demo1-core-request-router`는 렌즈·RAG/API·reachability 등 20개의 고신뢰 missing skill 이름으로 primary/guard를 보낸다. [summary.json](../../../../var/agy-skill-mem-git-20261206/workers/d03-skill-rule-duplication-audit/summary.json#L437), [라우터 표](../../../../.agents/skills/demo1-core-request-router/SKILL.md#L15), [RAG/API 행](../../../../.agents/skills/demo1-core-request-router/SKILL.md#L21), [reachability 행](../../../../.agents/skills/demo1-core-request-router/SKILL.md#L61)

### 3. 색인 불일치
- `.agents/skills/INDEX.md`에는 route 77개가 있고 status는 `active 25 / archived 8 / preserved 44`다. 그중 `active`인데 source가 없는 항목이 17개다. [summary.json](../../../../var/agy-skill-mem-git-20261206/workers/d03-skill-rule-duplication-audit/summary.json#L599)
- 반대로 현재 존재하는 워크스페이스 스킬 59개 중 46개가 색인에 없다. [summary.json](../../../../var/agy-skill-mem-git-20261206/workers/d03-skill-rule-duplication-audit/summary.json#L604)
- 대표적으로 `demo1-stepwise-ask-report`는 `active`/`on-demand`로 선언됐지만 source가 없다. [INDEX](../../../../.agents/skills/INDEX.md#L17), `demo1-triad-deliberation`도 `active`로 선언됐지만 없다. [INDEX](../../../../.agents/skills/INDEX.md#L47), `demo1-vibe-skill-router`도 같다. [INDEX](../../../../.agents/skills/INDEX.md#L96)
- 반례/한계: `scripts/demo1_vibe_skill_router.py`는 존재하므로 실행 스크립트 부재는 아니다. 깨진 것은 자연어 스킬 발견과 문서 링크다. [counterexample](../../../../var/agy-skill-mem-git-20261206/workers/d03-skill-rule-duplication-audit/summary.json#L769)

### 4. 중복 워크플로우 판정
- 정확한 파일/이름 복제는 없었다. 그러나 fleet orchestration은 `demo1-agy-fleet-commander`, `demo1-devin-offload-orchestrator`, `demo1-swe21-sol-orchestrator`, `demo1-shared-vision-orchestrator`, `demo1-symmetric-vision`, `demo1-orchestra-synergy` 6개 표면이 역할·상한·교체·인계를 겹쳐 설명한다. [commander](../../../../.agents/plugins/demo1-agy-fleet-orchestrator/skills/demo1-agy-fleet-commander/SKILL.md#L12), [offload](../../../../.agents/skills/demo1-devin-offload-orchestrator/SKILL.md#L12), [swe21](../../../../.agents/skills/demo1-swe21-sol-orchestrator/SKILL.md#L8), [shared-vision](../../../../.agents/skills/demo1-shared-vision-orchestrator/SKILL.md#L53), [symmetric](../../../../.agents/skills/demo1-symmetric-vision/SKILL.md#L15), [synergy](../../../../.agents/skills/demo1-orchestra-synergy/SKILL.md#L21)
- routing/discovery도 `INDEX.md`, `demo1-core-request-router`, `demo1-staged-method`의 resolver 호출, `demo1-session-preflight-cockpit`의 `dot_tool_pick`, `demo1-codex-plugin-roles`의 lane matrix로 나뉘어 있다. [INDEX](../../../../.agents/skills/INDEX.md#L10), [core-router](../../../../.agents/skills/demo1-core-request-router/SKILL.md#L9), [staged-method](../../../../.agents/skills/demo1-staged-method/SKILL.md#L20), [preflight](../../../../.agents/skills/demo1-session-preflight-cockpit/SKILL.md#L8), [plugin-roles](../../../../.agents/skills/demo1-codex-plugin-roles/SKILL.md#L13)
- PatchDrop 계열은 파일 복제가 아니라 선택 경계가 약하다. `patchdrop-safe-patch-orchestrator`는 bundle produce/apply/verify, `demo1-macsrc-smb-direct-patch`는 Notebook `Y:\` direct patch인데 둘 다 `패치드롭` 라벨과 lease/patch gate를 공유한다. [patchdrop](../../../../.agents/skills/patchdrop-safe-patch-orchestrator/SKILL.md#L3), [macsrc](../../../../.agents/skills/demo1-macsrc-smb-direct-patch/SKILL.md#L3)

### 5. 토큰 예산 압력
- 로컬 근거: `always_on` 규칙은 Antigravity의 `20,000`토큰 `defaultRulesBudget`을 공유하고 파일당 `24,000 bytes` 제한이 있다고 기술한다. [adapt-antigravity-development](../../../../.agents/skills/adapt-antigravity-development/SKILL.md#L19)
- JTokkit 1.1.0 `o200k_base` 실측: `.agents/rules` 합계 `4,187`토큰(`20.9%`), 활성 plugin rules `1,054`토큰, 합산 시 `5,241`토큰(`26.2%`). [summary.json](../../../../var/agy-skill-mem-git-20261206/workers/d03-skill-rule-duplication-audit/summary.json#L139)
- `.agents/skills/INDEX.md`는 `62,154 B / 1,310줄 / 16,849`토큰이다. 현재는 YAML에서 `loadPolicy: on-demand`지만, 규칙처럼 주입하면 `.agents/rules`와 합산 `21,036`토큰(`105.2%`)이 된다. [summary.json](../../../../var/agy-skill-mem-git-20261206/workers/d03-skill-rule-duplication-audit/summary.json#L145), [INDEX](../../../../.agents/skills/INDEX.md#L23)
- `agents-md-overflow-index.md`는 89토큰뿐이지만 내용이 비어 있고, 현재 루트 `AGENTS.md`는 `22,666 B`라 24,000 B 미만이므로 stale한 상시 규칙이다. [overflow-index](../../../../.agents/rules/agents-md-overflow-index.md#L5), [summary.json](../../../../var/agy-skill-mem-git-20261206/workers/d03-skill-rule-duplication-audit/summary.json#L162)
- plugin `AGENTS.md`가 실제 `defaultRulesBudget`에 합산되는지는 로컬 정적 감사로 확정하지 못했다. 따라서 규칙만/플러그인 포함 값을 분리했다. [limit](../../../../var/agy-skill-mem-git-20261206/workers/d03-skill-rule-duplication-audit/summary.json#L762)

## 실행 권고
1. `D03-F1` 깨진 링크 38건부터 수정하거나 missing reference/skill을 복원하고 `.agents/skills` 전용 link check를 추가한다.
2. `D03-F2` `INDEX.md`를 라이브 frontmatter에서 재생성하고, `active`인데 source가 없으면 실패하는 검사를 둔다.
3. `D03-F3` `demo1-core-request-router`의 missing primary/guard route를 현재 존재하는 owner로 바꾸거나 missing skill을 복원한다.
4. `D03-F4` fleet는 symmetric vision=admission/state SSOT, fleet commander=Antigravity 운영 어댑터, offload=Devin queue 실행, synergy=수동 신호 층으로 얇게 분리한다.
5. `D03-F5` `INDEX.md`를 `always_on`에 넣지 않고, stale overflow-index와 `.bak` plugin rule을 rules 로딩 경로 밖으로 정리하며 plugin rules의 예산 포함 여부를 실측한다.
6. `D03-F6` 두 PatchDrop 계열 스킬의 첫 description에 상호배타 선택 경계를 명시한다.

## NOT_RUN
- Antigravity Desktop 실제 rule-loader 주입 순서/합산 측정: NOT_RUN (정적 체크아웃 감사, Desktop 자동화 없음).
- 외부 공식 문서의 최신 `defaultRulesBudget` 확인: NOT_RUN (체크아웃 감사 범위, 로컬 anchor 사용).
- Gradle, 서버 재시작, 유료/실제 provider 호출: NOT_RUN (브리프 금지 및 감사 불필요).
- 사용자 레벨 `~/.codex`/`~/.agents` 중복 비교: NOT_RUN (이번 체크아웃 범위 밖).

증거 JSON: [summary.json](../../../../var/agy-skill-mem-git-20261206/workers/d03-skill-rule-duplication-audit/summary.json) (`sha256 b363bb87cec3d4674f6fbd9e9992a1dae80bab6ecef90059fe97cb1a33462a15`).
