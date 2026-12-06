# Durable facts (pointers only)

이 파일은 포인터다. 출처와 다르면 출처가 이긴다. 출처가 바뀌면 이 줄을 고친다.
확인일 2026-09-30 (Grok Bot 인계 팩 반영 2026-10-02). 형식: `- <사실 요약> → <path>#<heading>`
(AGENTS.md 헤딩 포인터는 백틱 없이 쓰고 `,` `)` 또는 줄 끝에서 끝낸다 — 포인터 검사가
그 문자까지를 헤딩으로 잡는다.)

## Project / Git

- Project Root = <repo> (sole remote: UnlimitedAbandonWare/AbandonWareAi) → AGENTS.md#Project Root, `.agents/skills/demo1-project-root/SKILL.md`
- Sole valid remote = https://github.com/UnlimitedAbandonWare/AbandonWareAi (origin only — no other remote); no remote mutation without explicit ask → AGENTS.md#Git remote
- Conditional local Git only (status/diff/selective add/one scanned commit via `scripts/agent_git_vibe_commit.py`); commit/push/add -A/commit -a stay forbidden in directive-writer mode → AGENTS.md#Local Source First

## Cost / providers

- Jev = Vercel AI Gateway evaluation (decision assist) only, never chat-LLM swap; ZDR default OFF (Hobby plan: enabling = 403 plan_gate); `demo.jev.free-only=true`/`allow-paid=false` skip unpriced calls; agent never buys credit or pushes Pro → `docs/API_ROUTING_SPEC.md` §6 "Vercel AI Gateway — Jev evaluation (ZDR rule SSOT)", AGENTS.md#Vercel AI Gateway
- Antigravity는 사용자가 연 공식 세션에서 직접 작업한다. 외부 에이전트는 CLI 하위 실행, 계정 전환, 인증 재사용 없이 Orchestra 산출물로 인계한다 → AGENTS.md#Antigravity 계정 보호 (2026-12-01)
- Provider/search failures classify per `docs/API_ROUTING_SPEC.md` §External API failure classification (401=auth_invalid, 403+plan/ZDR=plan_gate, 402=billing-blocked, 429=rate_limited); a mock pass is `NOT_RUN` for real-provider verification → `docs/API_ROUTING_SPEC.md`

## Display / Nova

- Meta lens = short caption/hint only; mic/controls/settings stay on Fold6/web; live `lensSettings` beat `application-meta-display.yml` factory defaults; last-page interval shrink forbidden → AGENTS.md#Meta Ray-Ban Display runtime, `.agents/skills/demo1-meta-display-simple-caption/SKILL.md`
- Nova Focus (노바 wake-word) answers go in the `focus` field, never `hint`; followup-idle starts at `presentation_done` → AGENTS.md#Nova Focus, `.agents/skills/demo1-nova-focus/SKILL.md`
- PCM/세션 hot-path writes 금지 + NO_CUE 부활 금지 → user standing rule (2026-09-30 대화; SSOT 미등재 — FOR_CLEAN 등재 제안 대상)

## Roles / orchestration

- Role split convention (user standing): Codex = product source · Grok = tools/scripts/mocks · Clean(킴미) = red-team/rule proposals · Devin = runtime evidence/Display/yml/smoke · agy = directive writing + GrokBot 한국어 플로우 계승 (agy executes PASTE_GROK_* targets by default; `~/.grok/**` read-only) · user = decisions → AGENTS.md#Devin / multi-seam source orchestration, AGENTS.md#Multiple Concurrent Devin Sessions, AGENTS.md#External-Agent Directive Loops, `.agents/skills/demo1-codex-plugin-roles/SKILL.md`, `.agents/rules/agy-korean-grokbot-role.md`
- 위 분업은 기본 관행일 뿐 — 실제 오너는 작업별 명시 권한과 대상 파일 종류가 정한다. agy/점은 어느 경우든 제품 소스를 직접 고치지 않는다 → `.agents/skills/demo1-agy-directive-writer/SKILL.md` §4
- Per-agent rule dirs (agy reads as reference only): `.grok/rules/` (Grok), `.clinerules/` (Cline) → those dirs
- Pasted multi-seam brief → `python -B scripts/devin_task_orchestrate.py plan --brief-file <path>` first; one primary skill per phase → AGENTS.md#Devin / multi-seam source orchestration, `.agents/skills/demo1-vibe-skill-router/SKILL.md`
- Skill routing SSOT = `.agents/skills-intent-index.yaml` via `scripts/demo1_vibe_skill_router.py resolve "<ask>"` → AGENTS.md#Skill And Prompt Routing

## Lease / journal / evidence

- Lease lifecycle = `agent_scope_lease.py` check → claim → verify → heartbeat → done|abort; live foreign lease = skip target, never steal; stale → `lease_conflict_autoflow.py reclaim` → `.agents/skills/agent-scope-lease/SKILL.md`, AGENTS.md#Source-edit lease lifecycle
- Work ledger = `work_journal.py` open/note/close + `codex_work_checkpoint.py` begin/seal/finish; new-file preimage = `sha256: null`; status rows only via `scripts/status_doc.py --expect-sha256` → `.agents/skills/demo1-work-ledger/SKILL.md`, AGENTS.md#Work Ledger
- Evidence tiers + test accounting (bind run → command/exit/XML path; never sum runs; `historical` marks pre-final-source runs) → `.agents/skills/demo1-devin-directive-loop/SKILL.md`, AGENTS.md#Evidence And Verification
- Deferred verify rail = `scripts/coop_verify.py` (writer-begin/heartbeat/end; `DEFERRED` is never `PASS`) → AGENTS.md#Cooperative verification rails, `.agents/skills/awx-cooperative-verification/SKILL.md`
- Redaction: env var NAMES only; no raw keys/tokens/headers/env dumps; masked tails/hashes → AGENTS.md#Redaction

## Modes / judges

- Prototype light: canonical root only, no admin/SMB/Docker/scheduled tasks, PROTO-LIGHT skills default-off → AGENTS.md#Prototype light mode, `docs/PROTOTYPE_LIGHT.md`
- Self-Ask judge before any approval quiz: POSITIVE → NEGATIVE → COUNTEREXAMPLE → NEUTRAL JUDGE emits exactly one of AUTO / ASK_ONCE / HOLD → AGENTS.md#Vibe Self-Ask judge, `.agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md`
- CLI mirrors: `scripts/agent_done_evidence_guard.py` (exit 2 = no evidence), `scripts/agent_vibe_auto_decision.py` (0=AUTO/3=ASK_ONCE/4=HOLD) → AGENTS.md#Clean-quarantine mining, `.agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md`  # (2026-11-02 audit: `self-ask-query-rewrite-safe-patch` 미존재 — judge-auto 스킬로 재지정)

## Build / multi-session

- Multi-session builds: `AWX_SPLIT_BUILD_OUTPUTS=1` + `AWX_BUILD_HOST_ID=<host>` → outputs under `build/<hostId>/`; focused tests only, no clean → `build.gradle.kts` :23-52, AGENTS.md#Evidence And Verification
- Safe patch floor: fewest files/lines, preserve property+secret names, LangChain4j stays `1.0.1`, no archive grafting → AGENTS.md#Safe Patch Rules

## agy mechanics

- agy rule loading: walks cwd→repo root reading `GEMINI.md`/`AGENTS.md`/`.agents/rules/*.md`; 24,000B per-file cap, 20k-token rule budget (overage → path pointer) → `GEMINI.md` (project pointers block)
- Antigravity Desktop user primary commander model (2026-12-06 user correction replacing earlier Argon/Neon misattributions; explicit per-task model & live account availability take precedence; preserve historical Argon/Neon runs and non-AGY identifiers) = Gemini 4 Carbon → `docs/agents-rules/DEMO1-RULE-SUPERSEDE-LEDGER.md`, `docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md#adaptive-routing-and-measurement`
- agy workspace skills auto-discovered at `.agents/skills/<name>/SKILL.md`; settings at `%USERPROFILE%\.gemini\antigravity-cli\settings.json` (`toolPermission`, `permissions{allow,deny,ask}`, `useG1Credits`) → `builtin:skills/agy-customizations`
- Directive output = Downloads 한 파일: `%USERPROFILE%\Downloads\PASTE_<AGENT>_<topic>_<yyyymmdd>.txt`, 덮어쓰기 금지(`_R2`,`_R3`), 크기·sha12 보고 — `agent-prompts\...\BRIEF.txt` 사본은 2026-10-03 폐기(R6); 저장·lint·기록부는 `scripts/brief_save.py` → `grokbot-current/HANDOVER.md` §3, `SKILL.md` §6
- 지시서 기록부 = `data/agent-handoff/brief-registry/briefs.jsonl` (`brief_save.py list|latest|search`) → `grokbot-current/HANDOVER.md` §10

## Live Runtime & Three-Zone Pointers (2026-11-28)

- Primary surface `/chat` (`https://abandonwareai.kro.kr/chat`, loopback `http://127.0.0.1:18180/chat`; `docs/PRIMARY_SURFACE.md`). Model/cap live authority = `data/agent-handoff/LIVE_STATE.md` (`gpt-6.2-sol` `ultra`, `swe-2-1-max` `max` Free promo through `2026-12-09 17:00 KST` enforced by `swe21_policy.py`, legacy `swe-2-max`/`swe-2-flash-max` switchbacks preserved).
- Three-zone orchestration SSOT: `configs/orchestration-zones.yaml` and `docs/agents-rules/DEMO1-THREE-ZONE-ORCHESTRATION.md`.
- Grok Bot 계보 (2026-10-02 인계 팩) → `references/durable-facts-grokbot.md`
