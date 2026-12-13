# DEMO1-GROK-CLI-AGY-MECHANISM — Grok CLI 1.0.92 Antigravity(agy) 포트 기구 규칙 (T2, 2026-11-29 KST)

근거: w18-port-docs-and-runbooks (2026-11-29 업그레이드) — Antigravity 운영 모델(코디네이터 + Devin `swe-2-1-max` 작업자 + 듀얼 SOL 6.2 `gpt-6.2-sol` 리드·검증 레인)을 **Grok CLI 1.0.92** 네이티브 기구(rules/config/MCP/hooks/agents/roles/personas/commands/skills + stdlib 브리지 + 양방향 컨텍스트 연속성 팩)로 최적화 이식한 자산의 경로·진입점·경계를 고정한다. 본 문서는 포인터다 — 규칙 본문은 `.grok/rules/` 원본에 두고 드리프트는 원본에서 고친다.

## 1. SSOT 원본 (읽는 순서)

- `.grok/rules/00-agy-mechanism-ssot.md` — 지시 우선순위·자율(Self-Ask) 기본·증거 우선·비호환 AGY 기능 대체 규칙.
- `.grok/rules/01-agy-devin20-orchestration.md` — `swe-2-1-max` 기반 fleet20 오케스트레이션, `agy_fleet`/`devin_sub` MCP 호출, 발사 가드, 감독 수명주기 및 듀얼 SOL 6.2 게이트.
- `.grok/rules/02-agy-role-routing-and-gates.md` — 3-레인 역할표, 인증→API→로컬 우선순위, Codex 비간섭 및 비용·보안 하드 게이트.
- 안내서·실행 런북: `docs/GROK_ANTIGRAVITY_PORT_GUIDE.md`, `data/agent-handoff/agy-to-grok-20261129/MIGRATION_RUNBOOK.md`.

## 2. 기구 인벤토리 (Grok CLI 1.0.92 기준)

- rules (경량화 유지): standing SSOT 3종(`00-agy-mechanism-ssot.md`, `01-agy-devin20-orchestration.md`, `02-agy-role-routing-and-gates.md`) + 호출부 참조 유지 3종(`demo1-conditional-local-git.md`, `demo1-retrieval-sparse-facts.md`, `session-context-assist-20261004.md`); 무참조 레거시 규칙 39종은 삭제 없이 `docs/archive/grok-rules/20261129/`로 아카이브.
- config & MCP: `.grok/config.toml`(`awx-control-tower`, `agy_fleet`, `devin_sub` stdio 서버 및 `agy_fleet_launch`/`agy_fleet_finalize` 210s 타임아웃) + `.grok/home-config-overlay.toml`. `~/.grok/config.toml`은 비권장 `[privacy]`/`privacy_banner_acked` 없이 `configWarnings: None` 유지.
- 격리 런처: `scripts/grok_agy_console.ps1` — 프로세스 범위 환경 변수(`GROK_CODEX_SESSIONS_ENABLED=false`, `GROK_CURSOR_MCPS_ENABLED=false`, `GROK_CLAUDE_MCPS_ENABLED=false`)로 Codex 세션·외부 MCP 간섭 차단 + `-RefreshContext`/`-Inspect`/`-HeadlessPrompt` 지원.
- hooks: `.grok/hooks/agy-workflow-hooks.json` → `python -B scripts/grok_agy_hook.py` — GHAH-01..04 코크핏(세션 시작 함대·연속성 팩 배너, 프롬프트/도구 실행 텔레메트리·클레임/시크릿 소프트 가드, PostToolUse 합성 알림, `GROK_AGY_STOP_GATE=1` Stop 게이트). 모두 fail-open(exit 0).
- agents: `.grok/agents/agy-{conductor,directive-writer,light-editor,report-reviewer,request-router}.md` (`model: inherit`, `agents_md: true`).
- roles: `agy-evidence-auditor.toml`(read-only), `agy-fleet-dispatcher.toml`(all).
- personas: `agy-{directive-architect,light-doc-writer,verdict-judge}.toml` — 파일 입출력 계약형 프롬프트.
- commands: `/devin20`, `/agy-brief`, `/agy-pulse`, `/agy-review`, `/agy-resume`, `/browser-verify` (`.grok/commands/*.md` 6종).
- skills: `.grok/skills/agy-*/SKILL.md` 24종 + `demo1-grokbot-continuation` (총 25종; `agy-browser-alternative`, `agy-resume-continuity`, `agy-sol-pair-verify`, `agy-workflow-runner` 포함).
- 양방향 브리지(stdlib only): `scripts/agy_to_grok_bridge.py` (`export-context` → `data/agent-handoff/grok-agy-context/latest.{md,json}` `awx.agy-grok-continuity-pack.v1`; `ingest-return` → `return-handoff.jsonl` + `RETURN_HANDOFF.md` `awx.grok-agy-return-handoff.v1`). SQLite `conversation_summaries.db`는 `mode=ro` 메타데이터만 조회한다.
- 설치·검증기: `scripts/grok_agy_port_install.py` (`--check|--dry-run|--apply|--uninstall|--sanitize-config`, `.bak`/`.tmp` 자동 제외) + `scripts/verify_grok_agy_port.ps1` (`-Quick` / `-StrictComplete -Audit`).

## 3. 운용·격리 규칙 (Codex 비영향 + 양방향 복귀)

- **Codex 완전 격리**: Grok CLI 측 모든 자동화·훅·브리지는 `~/.codex/`, `.codex/`, Codex 훅, `data/agent-handoff/DOT_OUTBOX.md`, `data/agent-handoff/codex-autonomy/*/state.md`를 절대 수정하지 않는다. `return-handoff.jsonl` 레코드에도 `codexBoundary.{dotOutboxMutated,codexFilesMutated,secretsRead}=false`가 필수다.
- **인증·원본 보존**: `~/.grok/auth.json`, `~/.gemini/antigravity/`, `.agents/`, `.env*`, `*secret*`은 읽기·복사·출력하지 않는다.
- **큐·락·발사 가드**: `DEVIN_SUB_DEPTH>=1`·`DEVIN_SUB_DISABLE=1`이면 launch/verify 거부; `grok-telegram\work` cwd는 `--allow-telegram-work` + WMI outside-job 경유(`agy_devin._run_outside_job`)만 허용. 모델은 `swe-2-1-max` 기본이며 `swe21_policy.py`로 현재 실행 계정의 적격 플랜·정확한 Free 티어를 확인, `*-lightning`·`--cloud`·유료 폴백·401/403/429 재시도는 금지한다.
- **비호환 기능 대체**: Antigravity `browser_subagent`는 `/browser-verify` + `agy-browser-alternative`(기존 Playwright/Chromium 및 디스플레이 검증 스크립트)로, `/swarm`·`run_workflow`는 `agy_fleet` MCP + `devin_fleet_orchestrate.py` DAG + 듀얼 `agy_codex_sol.py`로 대체한다.

## 4. 비활성화·롤백 기준

- 훅만 끄기: `~/.grok/hooks/agy-workflow.json` 또는 repo `.grok/hooks/agy-workflow-hooks.json` 제거(fail-open).
- 홈 미러 되돌리기: `python -B scripts/grok_agy_port_install.py --uninstall`.
- 레거시 규칙 복원: `data/agent-handoff/agy-to-grok-20261129/archived-rules/manifest.json` 해시 대조 후 `docs/archive/grok-rules/20261129/`에서 필요한 규칙만 `.grok/rules/`로 복구.

## 5. 검증 및 관련 문서

- 안내서: `docs/GROK_ANTIGRAVITY_PORT_GUIDE.md`
- 운영 런북: `data/agent-handoff/agy-to-grok-20261129/MIGRATION_RUNBOOK.md`
- 역할 SSOT(수정 금지): `docs/agents-rules/DEMO1-ROLE-DEVIN-API-LOCAL-HARNESS-SOL61.md`, `docs/agents-rules/DEMO1-ROLE-OPT-20261018.md`
- 통합 검증: `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/verify_grok_agy_port.ps1 -StrictComplete -Audit`
