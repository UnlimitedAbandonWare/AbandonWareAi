# T2SU msw-ai-coding-plugins-official — 메커니즘별 강점/약점 맵 (demo-1/Codex 관점)

근거: 박스에서 hooks.json·핵심 .cjs 직접 읽음(201파일). Codex 지원은 PC 에서 `codex --version`=0.163.0, `codex features list`(hooks stable=true),
공식 문서 developers.openai.com/codex/hooks, PC 의 `src\.codex\hooks.json`(기존 훅 7종 이미 가동) 로 확인.

| 메커니즘(원본) | 강점 | 약점/주의 | Codex 표면 | 결정 |
|---|---|---|---|---|
| hooks.json 수명주기 (SessionStart/UserPromptSubmit/PreToolUse/PostToolUse/InstructionsLoaded/SessionEnd) | 이벤트×matcher×timeout×async 선언형, 훅 1개=스크립트 1개, 비동기 로깅 | `${CLAUDE_PLUGIN_ROOT}` 의존, `mcp_tool` 훅 타입은 MSW 서버 전용 | **hooks 지원(stable)**: ~/.codex/hooks.json · repo .codex/hooks.json · 플러그인 hooks/hooks.json. 신규/변경 훅은 `/hooks` 신뢰 전 스킵 | 채택(Python 포팅) |
| skill-read-guard (PreToolUse Bash, exit 2) | 부분 읽기(cat/head/tail/grep 조각) 기계적 차단 + 해결 행동(Read 전문) 안내, 메타 조회 화이트리스트, 우회 env | 토큰 기반이라 `python -c open()` 등 미탐; Read 툴 전제 | PreToolUse(Bash) exit 2 + stderr | **채택 1순위**: `hooks/skill_read_guard.py` (대상=SKILL/references/브리프/룰, 200KB 초과 면제) |
| structured-file-guard (.model/.ui builder-only) | raw Read/Edit/Write/shell 전부 차단, 삭제 예외 경로 안내, node -e 페이로드 제거 후 토큰 검사 | 정책 하드코딩, 확장자 2개 고정 | PreToolUse(Bash/apply_patch/Edit/Write) | **채택 2순위**: `structured_file_guard.py`+`policies.json`(데이터화)+`safe_edit.py` 빌더 CLI |
| mlua-diagnose-post-tool-use (+session-start/end 데몬) | 편집 직후 진단을 모델에 즉시 환류 | LSP 데몬·MSW 전용, 120s timeout | PostToolUse(apply_patch/Bash) `decision:block`/additionalContext | **채택 3순위**: `post_edit_lint.py` (json/toml/py/ps1/js/yaml + java 구문 진단). LSP 데몬은 DROPPED |
| ui_lint.cjs (월드 rect 수학) | 캔버스 이탈/겹침/예약영역 결정적 검사, 규칙 ID·severity·hint 구조 | MSW 컴포넌트 모델 결합 | CLI(훅 아님) | 부분 채택: `rect_lint.py` 범용. MRBD 포맷 연결은 NOT_VERIFIED |
| skill-log / mcp-log / lsp-log / log-root | 로그 루트 단일화, 한 줄 포맷, async | 인자 값 그대로 기록 → 비밀 위험, 회전 없음 | PostToolUse async | 채택(개선): `hook_log.py` (키 이름만, redact, 5MB 회전) |
| evals.json + results + non-negotiable gates | 증거 없는 통과 금지, 미실행=미완료 | 정적 일관성 감사일 뿐 런타임 벤치 아님 | CLI 게이트 | 채택: `eval_gate.py` (+ collect 가 레인 결과 검증에 사용) |
| SKILL.md + references/ 점진적 공개 | 엔트리 SKILL 은 라우팅/게이트만, 상세는 leaf reference, '문서 사전 ≠ 라우팅 테이블' | 거대한 레퍼런스(수백KB) | AGENTS.md/스킬 작성 규약 | 스타일 흡수(스킬 작성 가이드로) |
| skill-router-reminder / inject-agents-md | 설계 주석(행동만 상기, 매 턴 22KB 재주입 금지)은 교훈 | **T2SU 본인이 커밋 410d524(2026-06-26)에서 hooks.json 등록 제거(+0 -10) — 스크립트 파일은 남아있음** | UserPromptSubmit/SessionStart | **DROPPED (포팅 안 함)**. 기존 코드 `skill-router-reminder.py` 초안은 삭제 |
| core-version-check, mlua 데몬, msw_* 빌더, .model/.map 데이터 | — | 게임 도메인 | — | DROPPED |

Codex 강제 수단 판정: hooks 가능 → 래퍼/체크포인트 불필요. 단 (a) 훅은 가드레일이지 완전한 경계가 아님(문서 명시), (b) 신뢰 검토 필요, (c) `codex exec` 디스패치 런에서도 trust 가 없으면 스킵 — 필요시 디스패처가 `--dangerously-bypass-hook-trust` 를 줄 수 있으나 키트는 자동 적용하지 않는다.
