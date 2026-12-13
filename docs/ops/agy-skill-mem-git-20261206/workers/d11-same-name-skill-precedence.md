# D11 동명 skill override 우선순위와 Desktop/CLI reload 검증

## 결론 (3줄)
1. 공식 문서 기준 동명 skill/custom agent는 repo-personal(설정 시) > workspace(`.agents`+manifest) > personal `~/.gemini/config` > built-in 순서이고, CLI에서는 `~/.gemini/antigravity-cli/skills`와 `~/.gemini/skills`가 이 전체보다 우선한다.
2. 현재 머신은 canonical global이 없고 workspace↔Desktop builtin 충돌도 0건이라 Desktop override는 문서+인벤토리 검증이며 live 충돌 실측은 아니다. 대신 legacy global↔workspace 동명 38개 중 14개가 바이트 드리프트다.
3. Desktop(App/IDE)에서도 rules/skills는 다음 turn 전에 다시 읽히고, App의 Settings/Customizations 목록은 열 때 refresh한다. `/skills reload`는 CLI reference에 확인되는 CLI 명령이므로 Desktop UI 명령처럼 주장하면 안 된다.

## 검증된 근거

### 1. 공식 문서 스냅샷(2026-12-07 저장)

- scope와 경로: workspace `.agents/`와 personal `~/.gemini/config/`를 읽고, skill 경로는 `skills/<name>/SKILL.md`다. CLI만 추가로 `~/.gemini/antigravity-cli/skills/`와 `~/.gemini/skills/`를 읽고 App은 읽지 않는다: `var/agy-skill-mem-git-20261206/workers/d11-same-name-skill-precedence/official-docs/customization-discovery.md:11-25`.
- workspace 탐색은 CWD/추가 폴더에서 repository root까지 위로 올라가며, scan depth는 한 단계다: 같은 파일 `:38-47`.
- manifest(`skills.json` 등)는 표준 폴더를 대체하지 않고 외부/중첩 customization을 추가한다: 같은 파일 `:79-83`.
- 동명 우선순위는 repo-personal > workspace > personal `~/.gemini/config` > built-in이고, CLI-only 두 폴더는 CLI에서 최우선이며 manifest `exclude`로 숨겨지지 않는다: 같은 파일 `:175-186`.
- plugin skill은 `<plugin>:<skill>` namespace라 일반 동명 충돌 규칙과 분리된다: 같은 파일 `:186-188`.
- reload/반영: Antigravity는 rules/skills를 각 turn 전에 다시 읽고, App은 Settings/Customizations를 열 때 목록을 refresh한다. CLI만 `/skills` 목록과 slash command 갱신을 위해 새 conversation 또는 `/skills reload`를 사용한다: 같은 파일 `:226-242`; CLI reference는 surface를 `Antigravity CLI`로 한정하고 `/skills reload`를 CLI 명령으로 문서화한다: `official-docs/cli-reference.md:3-5`, `:52`.
- App skill 위치와 수동 호출은 workspace/canonical global 및 `/<skill-name>`다: `official-docs/skills.md:151-168`. CLI 위치와 slash-command conversion은 `official-docs/skills.md:174-186`. IDE는 canonical global 외에 legacy `~/.gemini/antigravity/skills/`도 지원한다고 분리돼 있다: `official-docs/skills.md:209-216`.

### 2. 로컬 실측 인벤토리(읽기 전용)

명령: `python -B var/agy-skill-mem-git-20261206/workers/d11-same-name-skill-precedence/probe_skill_precedence.py -> exit 0`. 산출물은 `var/agy-skill-mem-git-20261206/workers/d11-same-name-skill-precedence/inventory.json`이다.

- 직접 `SKILL.md` 수: workspace 59, canonical global 0(경로 없음), legacy `~/.gemini/antigravity/skills` 69, CLI global 2, CLI shared 0(경로 없음), Desktop builtin 16, CLI builtin 16, workspace plugin skill 1, canonical global plugin skill 0: `inventory.json:8-14`, `:431-445`, `:933-970`, `:1241-1262`.
- workspace doctor는 59/59 PASS다: `antigravity-skill-doctor-workspace.json:1-13`. target adapt skill lint도 `files=1 violations=0`으로 exit 0이다.
- workspace↔legacy 동명은 38개, 그중 24개는 같은 바이트, 14개는 다른 바이트다: `inventory.json:1272-1275`. 다른 이름들은 `agy-light-work`, `awx-cooperative-verification`, `demo1-browser-quality`, `demo1-chat-deploy-verify`, `demo1-codex-oauth-route-assist`, `demo1-devin-offload-orchestrator`, `demo1-evidence-debugging`, `demo1-git-readonly-safe`, `demo1-safe-search-triage`, `demo1-session-preflight-cockpit`, `demo1-swe21-sol-orchestrator`, `demo1-symmetric-vision`, `demo1-vibe-selfask-judge-auto`, `session-evidence-analysis`다: `inventory.json:1278-1502`.
- 공식 Desktop 경로 기준 실제 충돌은 없다: workspace↔canonical global 0, workspace↔Desktop builtin 0, legacy↔Desktop builtin 0: `inventory.json:1266-1275`, `:1519-1540`.
- Desktop builtin↔CLI builtin은 16개 동명이고 12개는 동일, 4개(`automation`, `mcp-app-development`, `swarm_monitor`, `swarm_narrator`)는 다르다: `inventory.json:1567-1570`, `:1584-1655`.
- manifest/repo-personal 실측 상태: `.agents/skills.json` 없음, `~/.gemini/config/skills.json` 없음, repo `.gemini/config.json` 없음, 따라서 `personal_customization_dir`도 없음: `inventory.json:1677-1693`.

### 3. 현재 repo 문구/도구와의 차이

- 현재 bridge skill은 workspace가 legacy `~/.gemini/antigravity/skills`와 built-in을 override한다고만 말한다: `.agents/skills/adapt-antigravity-development/SKILL.md:18`. 최신 문서 기준으로는 canonical `~/.gemini/config/skills`, CLI-only 최상위 경로, IDE-only legacy 지원을 분리해야 한다.
- 같은 파일 `:20`은 이미 “CLI-only `/skills reload`를 Desktop UI 명령으로 주장하지 말라”고 명시하며, 이번 공식 문서 검증과 일치한다.
- repo doctor는 workspace, legacy Antigravity global, CLI global만 본다: `scripts/antigravity_skill_doctor.py:36-40`. sync 도구의 기본 Antigravity target도 legacy다: `scripts/codex_skills_sync.py:55-58`. canonical `~/.gemini/config/skills`가 빠져 있어 최신 문서와 어긋난다.
- binary fixed-string probe는 CLI exe에 `/skills reload` 3건과 `Reloaded ` 2건이 있지만 Desktop language_server에는 둘 다 0건이라는 구현 단서를 준다: `binary-string-probe.json:5-42`, `:44-80`. 이것은 live 실행 receipt가 아니라 보조 단서다.

## 긍정·제한·반례 정리

- 긍정: workspace는 59개 direct skill과 doctor 59/59 PASS로 정적 형식은 건강하다. 공식 우선순위와 reload 표면 차이는 문서 줄 번호가 확보됐다.
- 제한: 공식 Desktop/App 경로에 실제 same-name collision이 없어 live override 실측은 못 했다. manifest/repo-personal 우선순위도 파일 부재로 미실측이다.
- 반례 1: legacy global과 workspace의 동명 38개 중 14개가 바이트 다르므로 “같은 이름이면 같은 skill” 또는 “자동 sync됨”은 반증됐다.
- 반례 2: CLI-only 폴더는 CLI에서 workspace보다 우선하므로 Desktop/App 우선순위를 그대로 CLI에 적용하면 틀린다.
- 반례 3: Desktop/CLI builtin은 이름이 같아도 4개가 바이트 다르므로 CLI 동작이나 builtin 내용을 Desktop과 identical하다고 가정하면 안 된다.

## 실행 권고

1. 다음 편집 허용 창에서 `.agents/skills/adapt-antigravity-development/SKILL.md:18`을 surface별 표로 수정한다: repo-personal(설정 시) > workspace > `~/.gemini/config` > built-in을 기본으로 하고, CLI-only folders top priority in CLI, IDE additionally supports legacy `~/.gemini/antigravity/skills`를 분리한다.
2. 후속 코드 브리프에서 `scripts/antigravity_skill_doctor.py`와 `scripts/codex_skills_sync.py`의 root/target 모델을 canonical/legacy/cli로 분리한다. sync는 기존 explicit target guard(`scripts/codex_skills_sync.py:330-332`)를 유지한다.
3. Desktop 지시서에는 `/skills reload`를 쓰지 않는다. 대신 “파일은 다음 turn에 재읽힌다. 목록 확인은 Settings/Customizations를 연다”로 쓴다. CLI 지시서에만 `/skills reload` 또는 새 conversation을 쓴다.
4. live override가 필요하면 사용자 승인 하에 disposable fixture workspace와 canonical/global test skill을 만들어 Customizations badge/tooltip과 다음 turn 적용을 분리 기록한다. 이번 범위에서는 생성하지 않았다.
5. plugin skill은 `<plugin>:<skill>` namespace로 따로 집계해 direct skill collision과 섞지 않는다.

## NOT_RUN

- Antigravity Desktop/App/IDE UI automation, Customizations 화면 live observation: NOT_RUN — analysis-only brief, Desktop 입력 자동화 없음.
- interactive CLI `/skills` panel과 `/skills reload` 실행: NOT_RUN — TUI 자동화/실행 fixture 쓰기 없음.
- controlled same-name override fixture 생성: NOT_RUN — write boundary; 공식 Desktop 경로 현재 충돌 0.
- `.agents/skills/adapt-antigravity-development/SKILL.md`, `scripts/antigravity_skill_doctor.py`, `scripts/codex_skills_sync.py` 수정: NOT_RUN — 허용 경로 밖.
- Gradle, 서버 재시작, live `/chat` 쓰기, 유료/실제 provider 호출, git write: NOT_RUN — 브리프 금지.
- `.env*`, `.secrets`, `auth.json`, credential/token 파일 열람: NOT_RUN — 인벤토리는 SKILL.md 이름/크기/해시만 사용.

상세 JSON: `var/agy-skill-mem-git-20261206/workers/d11-same-name-skill-precedence/summary.json`.
