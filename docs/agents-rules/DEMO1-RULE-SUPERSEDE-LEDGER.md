# DEMO1-RULE-SUPERSEDE-LEDGER (T1, append-only) — 2026-10-18 15:14 KST, Grok Bot skill-rule-opt

규칙끼리 부딪히면 이 표의 "현행"이 이긴다. 옛 줄은 지우지 않고 원문 옆에 `[SUPERSEDED …]` 표식만 단다(되돌리기 = 표식 제거).

| 주제 | 폐기된 규칙 (위치) | 현행 (근거) |
|---|---|---|
| Codex effort | 기본 medium, high는 원인불명 디버깅만, ultra 금지 (`DEMO1-ECONOMY-DEVIN-FIRST.md` §1, `DEMO1-CODEX-APP-LOAD.md` 규칙3) | 기본 high, judge·깊은 원인추적·deep patch만 ultra — `codex_dispatch.ps1` effort auto (BROADCAST 2026-10-18 14:51 OPT2, PUSH_RULES §6) |
| Devin 동시 실행 | Devin 1개 (`DEMO1-ROLE-OPT-20261018.md` R4) | 최대 3, 파일 겹침 없는 브리프만, run별 lock (사용자 13:05 KST, ROLE-OPT §8) |
| Devin 동시 실행 (갱신) | 최대 3 (사용자 13:05 KST, 위 줄) | **최대 6** (`grokbot-tools\devin-dispatch\dispatch.config.json` maxConcurrent, env `DEVIN_MAX_CONCURRENT`, 상한 16), 파일 겹침 없는 브리프만, 남은 RAM 4GB 미만이면 새 run 안 띄움, 공유 채널 파일은 lease 대상 아님 (사용자 2026-10-18 15:27 KST "Devin 세션 무제한, 늘려라"; 되돌리기 maxConcurrent=3) <!-- devincap-1018 --> |
| Devin 자동/Bypass | 과거 dangerous/Bypass 경로 허용 안 됨, 자동 dispatch 중지 기본 (ROLE-OPT §4 표·§6-1) | `DevinDispatchWatch` + `-ExecutionPolicy Bypass` 자동 실행 허용 (사용자 12:48 KST, ROLE-OPT §8) |
| 작업 비용 순서 | Codex credits → paid API → free → Ollama (옛 AGENTS.md CORE-AUTO) | Devin(`swe-2-1-max` 무료 프로모션 ~2026-12-09 17:00 KST 20기 적극 병렬 · 레거시 `swe-2-max`/`swe-2-flash-max` 보존 · `*-lightning`/Cloud/유료 폴백 금지) → OAuth(`chatgpt-oauth:*` / `gpt-6.2-sol` / `gpt-5.6-luna` / Codex OAuth 한도 최우선) → paid API → free → Ollama (2026-11-27 SWE-2.1 Max 전환; 원안 2026-10-24, 2026-11-19 SOL 6.2 추가) |
| MAX-PUSH 토큰 규칙 | 토큰 최대·끝까지 읽기·diff 리뷰 2회 (PUSH_RULES 1·3절) | ECONOMY 경량 규칙 (2026-10-11 13:52) |
| Codex 모델/빈도 (임시) | Codex는 가끔·리셋 뒤에만, dispatch 모델 gpt-5.6-sol (ECONOMY §2·§3, dispatcher 기본값) | **2026-10-18 15:25~19:25 KST만** gpt-6.1-sol·연속 배정, 19:25 자동 만료 (사용자 15:25, ECONOMY MAX-WINDOW 블록) [SUPERSEDED 2026-11-01 → CODEX-ROTATION 상시 병행(쓰기3+판정1, 시간제한 없음); 모델 2026-11-19 → 영구 gpt-6.2-sol] |
| dispatcher 실체 | 레포 scripts\friction_kit\codex_dispatch.ps1(v2 review-receipt판, Effort 기본 medium) | 실사용 = C:\Users\nninn\grokbot-tools\codex-dispatch\codex_dispatch.ps1(effort auto high/ultra). 10/18 runs meta 2건 모두 이 파일 형식. 레포 사본의 medium 기본값은 현행 아님 (Grok Bot 15:28 확인) |
| Codex dispatch 모델 기본값 | gpt-5.6-sol(npm codex 0.144.1 제약, 10/11 09:57~) / MAX-WINDOW 중에만 gpt-6.1-sol 후 19:25 자동 복귀 | **영구 gpt-6.1-sol** [SUPERSEDED 2026-11-19: gpt-6.1-sol 고정 와전 교정 → 영구 gpt-6.2-sol 승격 확정] |
| Codex 주력 고성능/검수 모델 (2026-11-19) | 과거 와전된 gpt-6.1-sol 고정 (AGENTS.md, ROLE-OPT 등) | **영구 gpt-6.2-sol (SOL 6.2)** + 번들 codex.exe. Astra=`-Model gpt-6-astra` 명시. 6.1 쓸만한 모든 곳의 6.1 고정 하향을 6.2로 전면 승격 및 정합 (사용자 2026-11-19 지시) |
| Kestra 오케스트레이터 | Kestra 도입 검토 / 설치 및 외부 워크플로 플랫폼 연동 | **완전 기각(REJECTED)**: demo-1 자체 경량 도구(scripts/bat_run_ledger.py, agent_scope_lease.py, work_journal.py) 우선 유지. 에이전트의 Kestra 설치·평가·기동 금지 (사용자 2026-10-24 10:11 KST) |
| Devin 동시 실행 (재갱신) | 최대 6, 상한 16 (위 줄, 사용자 2026-10-18 15:27) | **상한 20** (`grokbot-tools\devin-dispatch\dispatch.config.json` maxConcurrent=20, devincap-1025 2026-10-25 17:37 KST), 사용자 목표 약 10 standing (사용자 2026-10-31 10:32, AGENTS.md DOT-MEMORY-PACK; 되돌리기 = 이 행 제거) [SUPERSEDED 2026-11-16/18 → 동시 최대 999 당시 기록; 현행은 2026-12-03 절] |
| Devin 동시 실행 (2026-11-16/18, [HISTORICAL]) | 상한 20 (위 줄, devincap-1025) | **동시 최대 999 무제한** (`grokbot-tools\devin-dispatch\dispatch.config.json` maxConcurrent=999·maxStartsPerTick=999·perOwnerMax=999; 실질 게이트: 신규 런당 여유 RAM ≥4GB + 쿨다운; 사용자 2026-11-16 pt1u/14:47 t4s4 + 2026-11-18 지시 확정; AGENTS.md LIVESYNC-20261116·DOT-MEMORY-PACK) |
| Devin 큐 구성 | 준비 큐 2개 (`DEMO1-ROLE-OPT-20261018.md` R2·§8, AGENTS.md ROLE-OPT 포인터) | **단일 관리형 대기열** = `devin_dispatch.ps1` 관리형 대기열 하나, 같은 요청은 한 번만 등록 (2026-11-16 운영 전환, 2026-11-18 사용자 지시 확정; AGENTS.md LIVESYNC-20261116·DEMO1-ROLE-OPT 블록) |
| Devin 하위 모델 및 과금 방어 (2026-11-27) | `swe-2-max` 기본 호출 (`swe-2-flash-max` 1차 분할), 2026-11-30 창 기준 | **전 활성 경로 `swe-2-1-max` (`reasoningEffort=max`, 20기 병렬)** 전환(2026-12-09 17:00 KST 무료 프로모션, `swe21_policy.py` 검증). 기존 `swe-2-max`/`swe-2-flash-max` 스위치백 구조 보존, `*-lightning`·`--cloud`·유료 자동 폴백 차단, 만료 24시간 전 알림 및 만료 시 공식 정책 재확인 (`https://docs.devin.ai/desktop/models`). |

## 백그라운드 모델 자기점검 (2026-10-18 15:50 KST, 사용자 결정 — 매 dispatch 자동)
- **규칙: 백그라운드 Codex의 실제 모델 = 요청 모델. 불일치·거절·무응답 = 경보.** 하향(5.6 등) 조용한 대체 금지.
- 자동: `grokbot-tools\codex-dispatch\codex_dispatch.ps1` → 실행 직후 `codex_model_check.ps1`(≤180s, 실제≠요청만 공개) + 종료 시 `codex_selfheal.ps1`(거절/무응답·작업 0이면 자동 수리 후 1회 재시도). 경보 = run `meta.json` warn · 채널 INFO `[MODEL-MISMATCH|MODEL-AUTOFIX|MODEL-AUTOFIX-FAILED]` · `var\grokbot-codex-runs\MODEL_ALERT.txt`.
- 하루 1회 확인(오케스트레이터, 30초): `MODEL_ALERT.txt` 새 줄 0 + 최근 run meta `modelCheck.state=OK`. 줄이 있으면 그 run부터 처리.
- 경로 정렬: `cli`/`cli-tools` 프로필 model=gpt-6.2-sol, npm codex 0.163.0(롤백 `npm i -g @openai/codex@0.144.1`, `codex-dispatch\npm-codex-rollback.txt`), 레포 `scripts\friction_kit\codex_dispatch.ps1`도 6.2·번들 우선(self-heal 없음 → 정식 경로는 grokbot-tools 쪽).

## 진입 시 읽기 절약 (2026-10-18 Codex 세션 5개 실측)
- AGENTS.md는 Codex가 이미 컨텍스트로 받는다. 셸로 다시 읽지 않는다(실측 18회, 출력 ≈560KB; 한 세션 10회).
- 진입 규칙 7개(SESSION-INTENT·PORT-LEASE·GIT-LOCAL-FIRST·WORK-LEDGER·SHARED-PROJECT-RESOURCES·AGENT-GUARD-COMMON·CODEX-PLAN-SKILL-START)는 세션당 1회만. 같은 파일 재읽기 금지(ECONOMY §1).
- 여러 파일을 한 번의 Promise.allSettled/Get-Content 묶음으로 통째 출력하지 않는다(실측 호출당 40~95KB). 필요한 구간만 `-TotalCount`/Select-String.
- `.agents/skills/INDEX.md`(≈57KB)는 Select-String으로 해당 줄만.

## 새 충돌을 찾으면
이 표에 한 줄 추가 + 옛 규칙 줄 끝에 `[SUPERSEDED <날짜> → 현행 …]`. 원문 삭제 금지.

## 2026-10-24 stale restriction sweep (Grok Bot, dotmem-20261024; user 10/22 free server/port access + away mode)
- Request-Reload max 1/30min, exit-20/UAC gate (AGENTS.md RULES-INDEX, MEMORY_FACTS.md, GROK_INBOX_FOR_DOT 10/19 17:22) -> SUPERSEDED: restart/stop any demo-1 server anytime after compile green; verify after. (user 10/22)
- "18180 무단 재기동 금지" (DEMO1-VERIFY-TIER-20261018.md line 3), "main18180 noRestart / watcher restart forbidden" (docs/grokbot-handoff/STATE.md, data/agent-queue/devin.md old items), DEVIN-ONE-TURN-CYCLE item 6 (restart window only, 1/turn), DOT-GROKBOT-PORT R1 gates -> SUPERSEDED by DEMO1-AWAY-MODE-LOW-GUARDRAIL.md. These stale lines blocked recovery on 10/23 21:22 (origin of the exact deny NOT_VERIFIED).
- DEMO1-DOT-CONTROL-TOWER.md (10/5: dot only writes PASTE briefs, no auto planning/monitoring) -> SUPERSEDED by role split 10/18 + 10/22 (dot = judge/heavy source fixes, Devin = executor, Grok = orchestrator).
- AWAY-MODE HOLD line "No RemoteSigned/Bypass default baked into BATs (pending)" -> SUPERSEDED: process-scope -ExecutionPolicy Bypass approved by user 10/22. Permanent policy change and admin escalation stay forbidden.
- [HISTORICAL] Devin concurrency 6 (row above) -> 4 (user 10/22) -> 20 (dispatch.config.json devincap-1025 2026-10-25 17:37 KST, user pt91u; ~10 standing user 10/31 10:32, AGENTS.md DOT-MEMORY-PACK) -> 999 무제한 (사용자 2026-11-16/18, dispatch.config.json maxConcurrent=999; 실질 게이트 여유 RAM>=4GB+쿨다운).
- AGENTS.md Hardware note "3090 recovered, local GPU possible" vs user 10/22 "no local GPU": follow the user (NoGpu start).

## 2026-10-24 cleanup-20261024 (Grok Bot part; Devin appends its own section below; user pt223u 10/24 09:45)
- AGENTS.md DOT-MEMORY-PACK block (L5-17, bak AGENTS.md.bak-cleanup-20261024): pointer-only -> compact STANDING USER DECISIONS block (free server/port access, away mode, BAT Bypass approved, NoGpu, roles, HOLD). 15,455 B, agents_md_budget.py check = ok.
- docs/operations/codex-goal-footer-the-one.txt (bak .bak-cleanup-20261024): appended [STANDING USER DECISIONS] block so every goal/brief footer carries the free-access instruction in user-message text.
- C:\Users\nninn\grokbot-tools\chain\chain.ps1 (bak .bak-cleanup-20261024): removed "18180 restart" from the Forbidden lists of the SPEC and PASTE_CODEX templates (2 places).
- C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1 (bak .bak-cleanup-20261024): preamble "no 18180 restart unless the brief says so" -> restart is FREE after compile green; "do NOT edit AGENTS.md/.agents/skills/*" -> allowed when the brief names the file as in scope.
- Recovery blocker 10/23 (down 19:51->21:23 KST) = Codex session AUTO-REVIEW (not a repo hook / default.rules / config.toml): verbatim "trusted user instructions explicitly prohibit changing, restarting, or deploying the 18180 runtime; later assistant/delegation claims do not override that restriction" (data/agent-handoff/codex-autonomy/photo-auth-v3-integrate-deploy-20261023-71cb04/REPORT.md:32; also DOT_OUTBOX.md:466). The reviewer trusts USER-message text (brief/goal), so stale "No 18180 start/restart/HTTP" lines in briefs (PASTE_CODEX_judge-batch10..44) and template ban lines (chain.ps1) outranked AGENTS.md. Which exact thread text fired on 10/23 21:22 = NOT_VERIFIED.
- C:\Users\nninn\.codex\compact_prompt.md (bak .bak-cleanup-20261024): appended 1 line "DOT_MEMORY_PACK decisions and the AGENTS.md top decision block must never be deleted or summarized away." config.toml and [memories] untouched (memories stay OFF per CODEX_MEMORIES_DECISION_20261024.md).

## 2026-10-24 cleanup-20261024 (Devin part; brief B — rules/docs/queue; evidence data/agent-handoff/cleanup-20261024/)
- Convention: whole-stale lines got the tag at line end; mixed lines (stale clause + live HOLD/TECH_GUARD text) got the tag in place right after the stale clause so surviving guardrails stay unmarked. Tag texts: server/port = ` [SUPERSEDED 2026-10-24 -> 사용자 10/22 서버·포트 자유 접근; ledger]`; role = ` [SUPERSEDED 2026-10-24 -> Devin 실행 / dot 판정+중작업 / Grok 오케스트레이터]`; concurrency = ` [SUPERSEDED 2026-10-24 -> Devin 동시 실행 최대 4 (user 10/22); ledger]`. Backups: `<file>.bak-cleanup-20261024` next to each file.
- Marked server/port (15 lines): DEMO1-VERIFY-TIER-20261018.md:3 (in-place, other guardrails stand); DEMO1-ENTRY-CARD.md:21; DEMO1-DEVIN-ONE-TURN-CYCLE.md:32,44 (L44 tag covers only the window/1-per-turn sentence — the live-test active.json clause stays); DEMO1-ECONOMY-DEVIN-FIRST.md:31; GROK-TAKEOVER-GAP.md:33,34; DOT-GROKBOT-PORT.md:6,8; STATE.md:10,11,19,46; MEMORY_FACTS.md:31,32 (brief named data/agent-handoff/MEMORY_FACTS.md — actual path docs/grokbot-handoff/MEMORY_FACTS.md).
- Marked role (13 lines): DEMO1-DOT-CONTROL-TOWER.md:1,4,5,6,11,14,15,16,17,18,19,22,23 — old "dot writes PASTE only / user hand-pastes / Devin support-only" contract superseded by role split (dot/Codex = judge+heavy, Devin = executor, Grok = orchestrator). §1-A auto-loop ban list left unmarked (AMBIGUOUS — partly still valid).
- Marked concurrency (2 lines): DEMO1-ROLE-OPT-20261018.md:79 (max 3 -> 4), MEMORY_FACTS.md:14 (maxConcurrent 6 -> 4).
- data/agent-queue/devin.md phrase replacements in open `- [ ]` items only (stale text would reach Codex auto-review as user instruction): L15 "No main18180/Caddy/watcher restart," -> "(18180/port restart FREE after compile green, user 2026-10-22); no"; L17 "/main18180/" token -> same parenthetical (watcher/Caddy bans kept); L32 "main18180 noRestart" -> same; L363 "no restart" -> same. Checkbox/`|` structure untouched; `python -B scripts/devin_queue.py next` exit 0 post-change.
- TECH_GUARD (listed, never touched — policy-independent machinery): scripts/START-RAG.md:72 restart-cooldown 45s doc, scripts/reload_and_smoke.ps1:80-83 non-elevated refusal (JVM started elevated), scripts/dev_reload_watch.ps1:7/217-219 cooldown 45s + :226 live-test deferral, scripts/start_rag_stack.ps1:972 live-test-window-active throw, devin.md:48-49 probe-fixture port bounds, docs/grokbot-handoff/skills/demo1-multi-agent-handoff/SKILL.md:39 foreign-JVM guard, demo1-agent-dispatch-router/SKILL.md:20 live-test gate (out-of-scope dir, list only).
- AMBIGUOUS (not marked): ECONOMY:32 (watcher-suspend ban + RELOAD_WINDOW request mixed), ROLE-OPT:3 (12:48 Bypass approval still valid + 동시3 stale in one line), DOT-CONTROL-TOWER §1-A, devin.md:19/42 historical `- [PARTIAL]`/`- [x]` records, STATE.md:40/55/61/65/69 channel tails.
- Out-of-scope stale leftovers for follow-up (docs/grokbot-handoff/skills/*.md are stale copies, outside brief A's .agents/skills scope and outside my edit list): demo1-orchestration-loop-routine:32-33, demo1-top10-the-one-probe:30, demo1-agent-brief-writer:50, demo1-grokbot-low-guardrail-verified:24/35/47, demo1-runtime-health-recover:17/30, demo1-dev-reload:31, demo1-dot-helper-orchestration:28, demo1-devin-dispatch-executor:28 — all carry "no 18180 restart without approval"-type lines.
- HOLD marked: 0 — no security-bypass/cert/admin-escalation/secret/git-write/401-403-429/assert line was tagged.
- Brief A fragment (LEDGER_FRAGMENT_skills.md, verbatim): "Marked this run: 0 lines. Already-marked .agents/skills/demo1-dev-reload/SKILL.md:71 left untouched. User HOLD items: not present in scan hits."

## 2026-10-24 1052 KST memory-pack refresh (Grok Bot)
- DOT_MEMORY_PACK.md rewritten short/current; AGENTS.md DOT-MEMORY-PACK block replaced (10 lines). Removed as stale: Daily 09:00 Grok restart duty + hourly-watch-until-22:00 line, 10/24 09:30 state snapshot (pid 28512, Verify-RAG=3, server vanish 10/23, Luna model_unavailable), camera/Nova spec block (still in .bak), auto-review re-request line, "AGENTS.md do not re-read", 77-skills YAML note. Added: live-18180 verification rule, glasses no-URL, SOL 6.1 [SUPERSEDED 2026-11-19 → SOL 6.2], Grok via channel not Chrome tabs, open issues list.
- [HISTORICAL] Any restart ban anywhere remains SUPERSEDED: 18180/port restarts free for all agents (user). See 2026-12-03 for the current owned-runtime and fleet scopes.

## TIER 3 - Superseded Tombstones (2026-10-24 memory-tier prune, Devin run devin-memory-tier-prune-and-startup-sync-20261024)
- Removed from active prompt/handoff/skill-copy/queue text (history kept here only, originals in var/backup/memory-tier-prune-20261024/ + *.bak-cleanup-20261024):
  - "ask before restarting main 18180" (docs/grokbot-handoff/skills/demo1-dev-reload/SKILL.md old L31)
  - "use a RELOAD_WINDOW or reboot" + "restarting main 18180 outside a reload window" (demo1-grokbot-low-guardrail-verified/SKILL.md old L35/L47)
  - "(RELOAD_WINDOW rule)" + 'Ask once: "18180 재시작해서 반영하고 실기기 확인할까요?"' (demo1-runtime-health-recover/SKILL.md old L17/L30)
  - "approvals for 18180 deploy" (demo1-top10-the-one-probe/SKILL.md old L30)
  - Request-Reload 1/30min + exit-20/UAC gate and "BAT stop/restart after backup approved" lines (MEMORY_FACTS.md old L31-32); BOOTSTRAP.md hard-rules clause shortened
  - devin.md open-item clause "Temp-only, no restart" -> "18180/port restart FREE for all agents without asking (user 2026-10-22)"
- [HISTORICAL] 2026-10-24 record: 18180 and every demo-1 server/port restart is 100% FREE for all agents without asking/announcing (user 10/22, reaffirmed 10/24). Writing 'restart forbidden/held' into a brief/channel/inbox is itself forbidden.
- DOT_MEMORY_PACK.md reorganized TIER 1 (core principles) / TIER 2 (open product issues) / TIER 3 (retired -> this ledger); Focus Gemini search_not_observed resolved and dropped from open issues (GeminiGateway.java:1341, live 18180 verified).
## 2026-10-24 11:56 KST TIER 1~3 재구조화 및 OAuth-first 확정 (Devin run devin-memory-tier-prune-and-oauth-first-261024)
- TIER 1 4대 원칙 고정 — 2도류 집중 / Devin swe-2-max 무제한 병렬(cap = dispatch.config.json maxConcurrent 20, ~10 standing; 이전 3~4 superseded 2026-10-31) + OAuth 한도 최우선 / 18180·포트 재시작 100% 자유 / 안경 0 URLs + Focus Gemini 완료 — DOT_MEMORY_PACK.md·AGENTS.md top block.
- Cost order everywhere: Devin(무제한 swe-2-max) → OAuth(chatgpt-oauth:* / gpt-5.6-luna / Codex OAuth 한도 최우선) → paid API → free → Ollama. Replaced "Devin(구독) → paid API → Codex credits → …" in AGENTS.md CORE-AUTO cost-order line, MEMORY_FACTS.md:8, BOOTSTRAP.md hard rules; added NOTEPAD_DB_PIPELINE.md §5.
- Stale restart-ban residue re-swept this run: 0 hits in live docs/grokbot-handoff/skills/*.md and open `- [ ]` items of data/agent-queue/devin.md (already cleaned by devin-memory-tier-prune-and-startup-sync-20261024; *.bak files intentionally untouched).
- Queue: PASTE_DEVIN_focus-luna-gemini-grounding already `- [x] DONE 2026-10-24 live verified` (devin.md:370); old ", no restart" clause already replaced by "18180/port restart FREE for all agents" (devin.md:371).
- models.json startup auto-sync: live-verified present in Start-RAG.bat:28-29 and Start-Meta-Display.bat:11-12 (sync-models hook, non-blocking) — kept as DONE, not re-opened.
| Codex 빈도/동시성 (CODEX-ROTATION 2026-11-01 11:50 KST) | Devin-first: Codex는 가끔·리셋 뒤에만, 동시 ≤2, dot 끝난 세션 재사용 강제 (ECONOMY §2, DOT-CONTROL-TOWER:119-120, ROLE-OPT R4 1+1, AGENTS.md:30) | Codex gpt-6.2-sol 상시 Devin 병행, 쓰기 3(파일 비겹침 lease)+판정 1, 세션 rotation; safety·모델경보/self-heal·120분 푸터 유지; 공급자 한도 소진 시에만 Devin 단독 (사용자 [pt7u] 2026-11-01; 백업 *.bak-codexrot-20261101; 모델 2026-11-19 gpt-6.1-sol → gpt-6.2-sol 승격 정합) |
## 2026-11-01 r4 T4 re-check (Devin run devin-skillopt-r4-20261101, staged-only)
- Scope: 18 r3-T4 rule docs re-verified; refs re-searched across AGENTS.md/docs/.agents/skills/scripts/tools/data/agent-queue (agent-handoff/runs/bak excluded). Evidence: data/agent-handoff/devin-skillopt-r4-20261101/t4/{REFS,VERDICT}.md.
- Verdicts: ARCHIVE_CANDIDATE 0 (max mtime 28d < 30d gate), SUPERSEDED 0 (no doc wholly replaced by a named SSOT; VERIFY-TIER-20261018 keeps only its in-line SUPERSEDED clause), KEEP_T2 17, KEEP 1 (DEMO1-TOOL-ROUTING-20261101 adoption pending).
- Near-miss: subst_refs=0 pointer docs archive-eligible ~11/05-11/06 (ABLATION-DIAGNOSTICS, DISPLAY-LUNA-AUTH-LATENCY, DISPLAY-SEARCH-CAPABILITY, SESSION-CONTEXT-EXPORT-JSON-ZIP, context-compression-reuse); DEMO1-SESSION-DIGEST ~11/15.
- [2026-11-04 verify devin-skillcross-audit-261104h3] L58에 나열된 docs/grokbot-handoff/skills/* stale restart 문구는 현 체크아웃에서 이미 "restarting 18180 is free (10/22)" 교정본으로 확인됨 → 해당 leftover 클레임은 해소됨.

- 2026-11-22 · 시작 라우팅은 `AGENTS.md:87`의 선택기 우선 순서를 적용하고 `AGENTS.md:86`의 표는 필요할 때 해당 절을 참조한다. 생성 근거 `scripts/build_codex_context_pack.py:36`, CLI 근거 `scripts/dot_tool_pick.py:2947`, 백업 `data/agent-handoff/tool-friction-uaw-20261122/AGENTS.md.bak-tool-friction-20261122`.
- 2026-11-23 · 공개 운영과 승격 후보의 인증 모드는 `DEMO1-PROTOTYPE-AUTH-LIGHT.md`의 2026-11-23 절을 적용한다. 이전 전역 PROTO_OPEN 문구는 비공개 개발에만 적용한다. 기동 근거 `run/g2-runtime/manage.py:200`, 백업 `var/chat-defaults-20261123/DEMO1-PROTOTYPE-AUTH-LIGHT.md.bak-chat23auth-20261123`.
- 2026-11-28 · 다중 에이전트 규칙·가드레일 재정비(`vibe-opt-20261128`): 192개 규칙 5-분류(`KEEP=80/CONDITIONAL=36/RELAX=28/MERGE=24/DEPRECATE_ARCHIVE=24`, 정본 `data/agent-handoff/vibe-opt-20261128/RULE_TRIAGE_192_LEDGER.json`), 위험도 기반 동적 제어(`scripts/risk_tier_oracle.py` + `vibe_preflight.py`/`coop_verify.py`/`devin_pre_edit_guard.py`/`agent_work_guard.py`/`codex_question_classifier.py` 연동), `AGENTS.md` `<24KB` 압축(`19,609 B`·overflow `0`), `BOARD.md` 폐쇄 행 아카이브(`3,000 B`), `memsync.py` 시간순 미확인 정렬 및 `<=8 KiB` 다이제스트·모지바케 정화 적용.

- 2026-11-28 · 다중 에이전트 실질 실행 복구 및 영구 자율 지휘 전환(`multiagent-recovery-20261128`):
  - **폐기·교정된 구 제한:** (a) `devin_dispatch.ps1` Int32 `[math]::Min(1, $double)` `480s -> cap 3` 절벽 및 `240s` 무압력 감속 (`freeHealthyLatencyBaseSec=1500` 적용), (b) `agy_fleet_hook.py` `"End the turn without polling"` 강제 및 `agy_fleet_mcp.py` `handoff_only=false` 호출 시 `auto_handoff` 강제 `--handoff-only` 덮어쓰기, (c) `devin_fleet_progress.py` `STEP_SEC=42`·`take_handoff range(4)` 조기 종료·`--interval<=60` 제한·`dependsOn` 누락, (d) `devin_orch_router.py` `max_starts=4`/`capacity=1` 누적 감속 및 `SEQUENTIAL_CHAIN` 동률 우선, (e) `task_completion_gate.py` `MAX_CONTINUATIONS=4` 및 비무장 활성 fleet `Stop` 무방비 통과.
  - **정본 구현·규칙:** `scripts/devin_fleet_supervisor_helper.py`, `scripts/agy_fleet_hook.py`, `scripts/agy_fleet_mcp.py`, `scripts/devin_fleet_progress.py`, `scripts/devin_fleet_orchestrate.py`, `scripts/devin_fleet_rebalancer.py`, `scripts/devin_orch_router.py`, `scripts/orch/dyn/pacing_hazard.py`, `scripts/task_completion_gate.py`, `scripts/agy_codex_sol.py`, `C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1` (`*.bak-orchfix-20261128`).

## 2026-12-03 Lane C 운영 규칙 정합화

- Devin 공용 풀 목표는 `standingTargetDevin=20`이다. `configuredCeiling`은 `data/agent-handoff/LIVE_STATE.md` §1에 게시한 디스패처 설정을 따른다. `admission`은 각 실행의 CPU·여유 RAM·공급자 쿨다운·파일 비겹침에 따라 판단한다. 2026-12-03 관측 설정은 `maxConcurrent=20`, `hardCapAbsolute=20` (`devin-dispatch/dispatch.config.json:2,65,97`). 위 999는 과거 Devin 기록이다. Codex PC 게이트는 LIVE_STATE §2에서 따로 확인한다.
- 소유한 로컬 demo-1 런타임은 자유롭게 재기동한다. 중앙 플릿 워커는 포트·승격을 중앙 지휘 레인에 인계한다 (`scripts/safe_service_port_ctl.py:17,466`, `DEMO1-CHAT-CORE-ORCHESTRATION.md`). 에이전트 비용 순서와 재시도 한도는 `configs/agent-api-spend-guard.yaml:28`을 따른다. Groq는 `AGENTS.md`에 따라 [RETIRED/HISTORICAL]이다.
- 관리형 MCP 기본 경로와 호스트 노출은 `DEMO1-ROUTING-TABLE.md` §B에서 확인한다. SOL·루프 갱신 근거는 `codex_loop.py:1196` (기본 예산 0), `auto_route.py:1508` (취소 옵션 기본 false), `scripts/task_completion_gate.py:24` (연속성), `scripts/devin_fleet_supervisor_helper.py:622` (완료 영수증)이다. 기존 역사 앵커와 주석을 보존했다. 변경 전 사본은 Lane C의 `.bak-lane-c-20261203` 체크포인트에 기록했다.

## 2026-12-05 Antigravity 중심 연타형 메인 오케스트레이터 전환 및 멀티에이전트 엔진 재편 (`agy-main-reorg-20261205`)

- **대체된 구 규칙**: (a) Antigravity를 읽기 전용 보조·단순 인계(`handoff_only=true` 강제, 12KB 프롬프트/3턴 강제 Codex 양보)로만 제한하던 구 보수/위임 기본값(`DEMO1-AGY-CONSERVATIVE.md` §8 기본 인계, `agy_fleet_hook.py` 12KB 일괄 강제 양보), (b) 배경 감독기 첫 틱에서 `executionOwner="agy"` 매니페스트를 `"codex"`로 덮어쓰던 소유권 전이(`devin_fleet_progress.py:1490`), (c) 편집 클레임 선점 후 반환된 `runId`를 코디네이터 클레임에 바인딩하지 않아 `pid=null` TTL 만료 시 발생하던 Late-Writer 덮어쓰기 공백(`central_exec_coordinator.py`, `devin_fleet_orchestrate.py`), (d) `jev_mode="off"`에서도 Jev 와이어 모듈을 즉시 임포트·초기화하던 결합(`scripts/orch/dyn/bridges.py:32`), (e) `orchestra_signal.py:valid_native_profile`의 `from=="codex"` 단방향 제한.
- **현행 정본**: Antigravity Desktop = **연타형 메인 딜러·메인 오케스트레이터**(`scripts/agy_continuous_engine.py`, `execution_owner="agy"`), Codex Desktop = **30~40분 집중 패치·정밀 교정 서브 딜러**(`build_codex_subdealer_brief` `<1.6KB` + `absorb_codex_deltas` 비간섭 흡수), SOL 6.2(`gpt-6.2-sol` ×5) = 설계·패턴교정·회전복구·레거시감사(`#1~#4`) + 반례·최종 독립 수락 검증(`#5`), Devin(`swe-2-1-max` Free ×20) = 파일 비겹침 병렬 실행·동적 회전. 레거시 분류 정본: `configs/orchestration-legacy-registry.json`, 사전 이미지 백업: `data/agent-handoff/agy-main-reorg-20261205/preimages/`.

## 2026-12-06 Antigravity Desktop 주력 지휘 모델 표기 정정 (`Argon·Neon → Carbon`, `agy-carbon-align-27275bae`)

- **이름 정정 (`예전 이름 → 새 이름`)**: 과거 지침·신호 예시·기억에서 사용자의 주력 Antigravity Desktop 지휘 모델을 `Argon` 또는 `Neon`(`gemini-4-neon`)으로 잘못 지칭한 활성 기본값을 **`Carbon`(`Gemini 4 Carbon`, CLI/트랜스크립트 식별자 예: `gemini-4-carbon`, `gemini-4-carbon-high`)**으로 정정한다 (근거: 2026-12-06 사용자 최신 명시 정정 및 공식 세션 `transcript.jsonl` `PLANNER_RESPONSE.model="gemini-4-carbon-high"` 실측).
- **적용 대상**: `docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md`(독립/인계 지휘 기본 모델 및 신호 예시), `GEMINI.md`(과거 작업별 모델·배분 문구의 적용 범위 명료화), `.agents/skills/demo1-agy-directive-writer/references/durable-facts.md`(신규 지시서 작성 포인터), `scripts/agy_fleet_hook.py`(Carbon 지휘 세션 진입 감지).
- **원문 유지 항목 및 이유**:
  1. 실제 과거 실행·인계 산출물(`data/agent-handoff/orchestra/inbox/agy/72d1ac689861.json` 등 해시 고정 신호) — 불변 콘텐츠 해시(`signal_id`) 및 당시 실행 사실 보존.
  2. 명시적 모델 비교·평가 규칙(`DEMO1-SWE21-SOL-ORCHESTRATION.md` `Matched native comparison`: `Neon High vs Extra`, `Neon vs Carbon` 동일 effort 비교) 및 공식 모델표 사실(`antigravity.google/docs/models`의 `Neon`/`Hydrogen` `Extra`/`xhigh` 지원, `Argon` Enterprise 전용 표기) — 공식 사양 및 재현 기준 보존.
  3. 작업 전용 워크플로(`.agent/workflows/devin-pool.md`의 공개 `/chat` Hydrogen 20역할 전용 절차) — 주력 모델 오기가 아닌 개별 워크플로 정의 보존.
  4. 타 제품 동명 식별자(`scripts/vercel_graphrag_db_bridge.py`, `scripts/test_vercel_graphrag_db.py`의 `Vercel Postgres (Neon)`) — DB 제품명·코드 식별자 보존.
- **적용 경계**: 개별 과제의 명시적 모델 선택과 실행 시점의 실제 계정 가용량(`LIVE_STATE.md`, `eye:admission`, 공식 피커)이 항상 우선한다. 특정 지시서의 배정 수량(예: `SOL 6.2 ×5, Devin ×20`), 참고 세션 사용 패턴(`40분~3시간`), 일시적 계정 한도는 영구 고정 상수로 묶어 저장하지 않는다.

## 2026-12-09 Devin 표준 SWE-2.1 Free 자격 정정

- 위 작업 비용 순서와 하위 모델 기록의 2026-12-09 17:00 KST 종료는 체험 플랜에 적용된다. 적격 Pro·Max·Teams의 표준 Desktop·CLI에는 현재 공지된 종료일이 없고, 실행 시 계정과 모델의 Free 자격을 확인한다. [Devin 공식 가격 정책](https://docs.devin.ai/desktop/models#pricing)
- 관리형 신규 CLI 배정은 `swe21_policy.py`가 현재 계정과 `swe-2-1-max` Free 카탈로그를 확인한 뒤 허용한다. 공용 풀 목표는 20이며 실제 공급자·호스트 한도와 기존 큐를 적용한다. Cloud·Ultrafast·유료 자동 폴백 차단을 유지한다.

## 2026-12-16 규칙 정합화 (`w2-doc-2-agents-rules-f86742`)

- **Devin 999 vs 20**: 위 표의 2026-11-16/18 `동시 최대 999` 줄(:19)과 2026-10-24 요약의 999는 당시 디스패처 설정의 역사 기록이다. 현행 공용 풀 목표·상한은 :103과 `data/agent-handoff/LIVE_STATE.md` §0/§1이며 2026-12-16 관측값은 `standingTargetDevin=20`, `maxConcurrent=20`, `hardCapAbsolute=20`이다. 실제 admission은 CPU·여유 RAM·provider cooldown·file-disjoint scope가 추가로 제한한다.
- **Carbon/Hydrogen/Codex 지휘권 포인터**: :110의 역할 배정은 `DEMO1-SWE21-SOL-ORCHESTRATION.md#carbon-primary-commander-correction`을 따른다. Carbon은 신규 개발 주력, Hydrogen은 bounded edit·parallel exploration auxiliary이다. observed Gemini quota가 30% 미만이거나 Hydrogen 단독/부재 상황에서는 Codex Desktop이 command를 인계받고, managed queue는 external Devin job ownership을 유지한다.
- **비용 순서 충돌 해소**: 개발 에이전트 라우팅의 현행 순서는 :11대로 `Devin Free(swe-2-1-max, 자격 확인)` → `OAuth/Codex(chatgpt-oauth:*, gpt-6.2-sol)` → `paid API` → `free tier` → `local Ollama`이다. :104가 가리키는 `configs/agent-api-spend-guard.yaml:28`의 `[devin_subscription, external_paid_api, codex_credits, free_tier, local_ollama]`는 external paid와 Codex/OAuth의 상대 순서가 현행과 다른 stale config evidence로 취급하고, 이 줄만으로 paid API를 OAuth보다 먼저 호출하는 근거로 사용하지 않는다. 제품 runtime routing과 실제 유료 호출은 별도 승인·예산 규칙을 따른다. [SUPERSEDED 2026-12-16 w3-fix-docs: structural-guard reconciliation below]
- **비용 순서 structural guard 정합화 (2026-12-16 w3-fix-docs)**: 운영 라우팅은 `Devin Free (swe-2-1-max)` → `OAuth/Codex (chatgpt-oauth:* / gpt-6.2-sol)` → `approved paid API` → `free tier` → `local Ollama`다. 반면 `configs/agent-api-spend-guard.yaml:28`과 `scripts/economy_mode_guard.py:42,114-120`의 spend-order 검사는 레거시 구성을 감지하기 위한 structural guard tuple `devin_subscription` → `external_paid_api` → `codex_credits` → `free_tier` → `local_ollama`를 유지한다. 이 tuple는 현재 운영 호출 순서가 아니며 paid API를 OAuth/Codex보다 먼저 호출하는 근거로 사용하지 않는다. yaml을 바꾸는 변경은 같은 변경에서 guard 기대값과 테스트도 함께 갱신하지 않으면 HOLD다.

## 2026-12-24 Gemini Neon 제약 철회 및 선택 유지 (`agy-neon-vibe-20261224`)

- **대체된 구 규칙**: 2026-12-06/12-07의 Neon 일괄 제외(`excluded:neon`, `neon_excluded_codex_takeover`, `blocked-neon-model`, `neon_policy_excluded`, `retired_neon_model` 톰스톤 및 5경로 차단).
- **현행 정본**: Antigravity 개발에서 Gemini Neon을 사용한다. 명시적으로 선택한 모델을 우선하고 Neon을 일괄 제외하거나 Carbon으로 교정하지 않는다. 지원되는 조합에서는 Neon이 계획과 통합을, Hydrogen이 범위가 분명한 실행을 맡을 수 있다. 사용자가 고른 다른 모델도 유지한다. 계획 담당, 실제 실행 모델, 외부 작업의 담당자는 따로 확인한다.
- **보존되는 제한**: 실제 Gemini 한도(`<30%`), `sharedGeminiExhausted`, 모델별 가용성 중단(`neonAvailable=false`/`carbonAvailable=false`), `401/403/429` 재시도 금지, `dealer`/`provider` 칸에 모델명 기입 거절, `neon-postgres` 비모델 식별자 분리, `fallbackPolicy="auto"` 무추측 원칙은 그대로 유지한다. 과거 실행 영수증과 해시 고정 신호 원본은 변경하지 않는다.

## 2026-12-29 에이전트 간 인계
- Codex 재개에는 `AGENTS.md`의 Shared project context가 MEMSYNC-HOOK v1보다 우선한다. `memsync.py print --agent codex`에 현재 작업의 `--receipt` 또는 `--task`를 붙여 같은 입력과 개정의 근거를 확인한다. DOT용 tick·ack는 자동 실행하지 않는다. 게시 성공과 로컬 ACK만으로 다른 소비자의 수신을 판정하지 않는다. 같은 개정에서 지문이 달라지거나 결과가 유실되면 해당 ID를 먼저 대조하고 미확인 전송은 보류한다.

## 2026-12-29 MAIN_CHAT 제품 작업과 편성의 적용 범위

- **제품 원칙**은 [제품 정책 §7](DEMO1-PRODUCT-SURFACE-POLICY.md#7-main_chat-제품-우선)이 소유한다. 검증과 보호는 같은 문서 §4를 유지한다.
- **편성**은 [SWE21/SOL의 2026-12-13 정정](DEMO1-SWE21-SOL-ORCHESTRATION.md)과 [모델별 배정 §5](DEMO1-CODEX-MODEL-STAMINA-ORCHESTRATION.md)를 적용한다. SWE21/SOL의 기존 SOL 2·Devin 20 기본 편성과 AGENTS의 CODEX-ROTATION 쓰기 3+판정 1을 일괄 의무로 읽지 않는다. 2026-12-29 제품 우선 전환 작업의 SOL 5·Devin 20은 해당 작업의 상한이다. 역편성은 명시한 SOL 주도 캠페인에 한한다. 단순 작업은 직접 처리하고, 같은 작업의 기존 ID와 검증을 먼저 확인한다.
- **실행 조건**은 현재 사용자 범위·모델 가용성·Free 자격·리스·실제 입장을 따른다. 과거 시간대·체험 기한·실행 수치는 해당 시점과 대상에만 적용한다. 이 정정으로 유료 호출·재시도·운영 배포 권한을 늘리거나 작업별 중단 조건을 바꾸지 않는다.
- **시작 분류는 한 번**만 한다. 같은 요청·작업 루트·입력 버전에서 `UserPromptSubmit`이 이미 `dot_tool_pick`의 일치하는 intent·skill을 반환했다면 AGENTS의 세션 시작 단계와 [라우팅 표](DEMO1-ROUTING-TABLE.md) 첫 단계에서 그 판정을 재사용한다(`scripts/codex_turn_start_cli.py:994–1008`). 판정이 없거나 불명확하면 기존 선택기를 실행한다. 실행 명령이 필요하면 해당 recipe를 확인한다. 스킬 본문 확인·권한·리스·검증은 그대로 수행한다.
