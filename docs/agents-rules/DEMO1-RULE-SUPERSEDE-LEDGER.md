# DEMO1-RULE-SUPERSEDE-LEDGER (T1, append-only) — 2026-10-18 15:14 KST, Grok Bot skill-rule-opt

규칙끼리 부딪히면 이 표의 "현행"이 이긴다. 옛 줄은 지우지 않고 원문 옆에 `[SUPERSEDED …]` 표식만 단다(되돌리기 = 표식 제거).

| 주제 | 폐기된 규칙 (위치) | 현행 (근거) |
|---|---|---|
| Codex effort | 기본 medium, high는 원인불명 디버깅만, ultra 금지 (`DEMO1-ECONOMY-DEVIN-FIRST.md` §1, `DEMO1-CODEX-APP-LOAD.md` 규칙3) | 기본 high, judge·깊은 원인추적·deep patch만 ultra — `codex_dispatch.ps1` effort auto (BROADCAST 2026-10-18 14:51 OPT2, PUSH_RULES §6) |
| Devin 동시 실행 | Devin 1개 (`DEMO1-ROLE-OPT-20261018.md` R4) | 최대 3, 파일 겹침 없는 브리프만, run별 lock (사용자 13:05 KST, ROLE-OPT §8) |
| Devin 동시 실행 (갱신) | 최대 3 (사용자 13:05 KST, 위 줄) | **최대 6** (`grokbot-tools\devin-dispatch\dispatch.config.json` maxConcurrent, env `DEVIN_MAX_CONCURRENT`, 상한 16), 파일 겹침 없는 브리프만, 남은 RAM 4GB 미만이면 새 run 안 띄움, 공유 채널 파일은 lease 대상 아님 (사용자 2026-10-18 15:27 KST "Devin 세션 무제한, 늘려라"; 되돌리기 maxConcurrent=3) <!-- devincap-1018 --> |
| Devin 자동/Bypass | 과거 dangerous/Bypass 경로 허용 안 됨, 자동 dispatch 중지 기본 (ROLE-OPT §4 표·§6-1) | `DevinDispatchWatch` + `-ExecutionPolicy Bypass` 자동 실행 허용 (사용자 12:48 KST, ROLE-OPT §8) |
| 작업 비용 순서 | Codex credits → paid API → free → Ollama (옛 AGENTS.md CORE-AUTO) | Devin(무제한 swe-2-max 적극 병렬 활용) → OAuth(chatgpt-oauth:* / gpt-5.6-luna / Codex OAuth 한도 최우선) → paid API → free → Ollama (사용자 2026-10-24 11:56 KST) |
| MAX-PUSH 토큰 규칙 | 토큰 최대·끝까지 읽기·diff 리뷰 2회 (PUSH_RULES 1·3절) | ECONOMY 경량 규칙 (2026-10-11 13:52) |
| Codex 모델/빈도 (임시) | Codex는 가끔·리셋 뒤에만, dispatch 모델 gpt-5.6-sol (ECONOMY §2·§3, dispatcher 기본값) | **2026-10-18 15:25~19:25 KST만** gpt-6.1-sol·연속 배정, 19:25 자동 만료 (사용자 15:25, ECONOMY MAX-WINDOW 블록) |
| dispatcher 실체 | 레포 scripts\friction_kit\codex_dispatch.ps1(v2 review-receipt판, Effort 기본 medium) | 실사용 = C:\Users\nninn\grokbot-tools\codex-dispatch\codex_dispatch.ps1(effort auto high/ultra). 10/18 runs meta 2건 모두 이 파일 형식. 레포 사본의 medium 기본값은 현행 아님 (Grok Bot 15:28 확인) |
| Codex dispatch 모델 기본값 | gpt-5.6-sol(npm codex 0.144.1 제약, 10/11 09:57~) / MAX-WINDOW 중에만 gpt-6.1-sol 후 19:25 자동 복귀 | **영구 gpt-6.1-sol** + 번들 codex.exe. Astra=`-Model gpt-6-astra` 명시. 경보는 실제≠요청일 때만. [SUPERSEDED 15:50 → 하향 없음: 거절/무응답 시 self-heal(번들 exe·npm @latest) 후 같은 모델 1회 재시도, 결과만 경보. 차단형 preflight 없음(사용자 15:46)]. 19:25 만료는 사용량 규칙에만 적용 (사용자 15:37 KST, `codex_model_check.ps1`) |
| Kestra 오케스트레이터 | Kestra 도입 검토 / 설치 및 외부 워크플로 플랫폼 연동 | **완전 기각(REJECTED)**: demo-1 자체 경량 도구(scripts/bat_run_ledger.py, agent_scope_lease.py, work_journal.py) 우선 유지. 에이전트의 Kestra 설치·평가·기동 금지 (사용자 2026-10-24 10:11 KST) |
| Devin 동시 실행 (재갱신) | 최대 6, 상한 16 (위 줄, 사용자 2026-10-18 15:27) | **상한 20** (`grokbot-tools\devin-dispatch\dispatch.config.json` maxConcurrent=20, devincap-1025 2026-10-25 17:37 KST), 사용자 목표 약 10 standing (사용자 2026-10-31 10:32, AGENTS.md DOT-MEMORY-PACK; 되돌리기 = 이 행 제거) |

## 백그라운드 모델 자기점검 (2026-10-18 15:50 KST, 사용자 결정 — 매 dispatch 자동)
- **규칙: 백그라운드 Codex의 실제 모델 = 요청 모델. 불일치·거절·무응답 = 경보.** 하향(5.6 등) 조용한 대체 금지.
- 자동: `grokbot-tools\codex-dispatch\codex_dispatch.ps1` → 실행 직후 `codex_model_check.ps1`(≤180s, 실제≠요청만 공개) + 종료 시 `codex_selfheal.ps1`(거절/무응답·작업 0이면 자동 수리 후 1회 재시도). 경보 = run `meta.json` warn · 채널 INFO `[MODEL-MISMATCH|MODEL-AUTOFIX|MODEL-AUTOFIX-FAILED]` · `var\grokbot-codex-runs\MODEL_ALERT.txt`.
- 하루 1회 확인(오케스트레이터, 30초): `MODEL_ALERT.txt` 새 줄 0 + 최근 run meta `modelCheck.state=OK`. 줄이 있으면 그 run부터 처리.
- 경로 정렬: `cli`/`cli-tools` 프로필 model=gpt-6.1-sol, npm codex 0.163.0(롤백 `npm i -g @openai/codex@0.144.1`, `codex-dispatch\npm-codex-rollback.txt`), 레포 `scripts\friction_kit\codex_dispatch.ps1`도 6.1·번들 우선(self-heal 없음 → 정식 경로는 grokbot-tools 쪽).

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
- Devin concurrency 6 (row above) -> 4 (user 10/22) -> 20 (dispatch.config.json devincap-1025 2026-10-25 17:37 KST, user pt91u; ~10 standing user 10/31 10:32, AGENTS.md DOT-MEMORY-PACK).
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
- DOT_MEMORY_PACK.md rewritten short/current; AGENTS.md DOT-MEMORY-PACK block replaced (10 lines). Removed as stale: Daily 09:00 Grok restart duty + hourly-watch-until-22:00 line, 10/24 09:30 state snapshot (pid 28512, Verify-RAG=3, server vanish 10/23, Luna model_unavailable), camera/Nova spec block (still in .bak), auto-review re-request line, "AGENTS.md do not re-read", 77-skills YAML note. Added: live-18180 verification rule, glasses no-URL, SOL 6.1, Grok via channel not Chrome tabs, open issues list.
- Any restart ban anywhere remains SUPERSEDED: 18180/port restarts free for all agents (user).

## TIER 3 - Superseded Tombstones (2026-10-24 memory-tier prune, Devin run devin-memory-tier-prune-and-startup-sync-20261024)
- Removed from active prompt/handoff/skill-copy/queue text (history kept here only, originals in var/backup/memory-tier-prune-20261024/ + *.bak-cleanup-20261024):
  - "ask before restarting main 18180" (docs/grokbot-handoff/skills/demo1-dev-reload/SKILL.md old L31)
  - "use a RELOAD_WINDOW or reboot" + "restarting main 18180 outside a reload window" (demo1-grokbot-low-guardrail-verified/SKILL.md old L35/L47)
  - "(RELOAD_WINDOW rule)" + 'Ask once: "18180 재시작해서 반영하고 실기기 확인할까요?"' (demo1-runtime-health-recover/SKILL.md old L17/L30)
  - "approvals for 18180 deploy" (demo1-top10-the-one-probe/SKILL.md old L30)
  - Request-Reload 1/30min + exit-20/UAC gate and "BAT stop/restart after backup approved" lines (MEMORY_FACTS.md old L31-32); BOOTSTRAP.md hard-rules clause shortened
  - devin.md open-item clause "Temp-only, no restart" -> "18180/port restart FREE for all agents without asking (user 2026-10-22)"
- Current rule everywhere: 18180 and every demo-1 server/port restart is 100% FREE for all agents without asking/announcing (user 10/22, reaffirmed 10/24). Writing 'restart forbidden/held' into a brief/channel/inbox is itself forbidden.
- DOT_MEMORY_PACK.md reorganized TIER 1 (core principles) / TIER 2 (open product issues) / TIER 3 (retired -> this ledger); Focus Gemini search_not_observed resolved and dropped from open issues (GeminiGateway.java:1341, live 18180 verified).
## 2026-10-24 11:56 KST TIER 1~3 재구조화 및 OAuth-first 확정 (Devin run devin-memory-tier-prune-and-oauth-first-261024)
- TIER 1 4대 원칙 고정 — 2도류 집중 / Devin swe-2-max 무제한 병렬(cap = dispatch.config.json maxConcurrent 20, ~10 standing; 이전 3~4 superseded 2026-10-31) + OAuth 한도 최우선 / 18180·포트 재시작 100% 자유 / 안경 0 URLs + Focus Gemini 완료 — DOT_MEMORY_PACK.md·AGENTS.md top block.
- Cost order everywhere: Devin(무제한 swe-2-max) → OAuth(chatgpt-oauth:* / gpt-5.6-luna / Codex OAuth 한도 최우선) → paid API → free → Ollama. Replaced "Devin(구독) → paid API → Codex credits → …" in AGENTS.md CORE-AUTO cost-order line, MEMORY_FACTS.md:8, BOOTSTRAP.md hard rules; added NOTEPAD_DB_PIPELINE.md §5.
- Stale restart-ban residue re-swept this run: 0 hits in live docs/grokbot-handoff/skills/*.md and open `- [ ]` items of data/agent-queue/devin.md (already cleaned by devin-memory-tier-prune-and-startup-sync-20261024; *.bak files intentionally untouched).
- Queue: PASTE_DEVIN_focus-luna-gemini-grounding already `- [x] DONE 2026-10-24 live verified` (devin.md:370); old ", no restart" clause already replaced by "18180/port restart FREE for all agents" (devin.md:371).
- models.json startup auto-sync: live-verified present in Start-RAG.bat:28-29 and Start-Meta-Display.bat:11-12 (sync-models hook, non-blocking) — kept as DONE, not re-opened.
| Codex 빈도/동시성 (CODEX-ROTATION 2026-11-01 11:50 KST) | Devin-first: Codex는 가끔·리셋 뒤에만, 동시 ≤2, dot 끝난 세션 재사용 강제 (ECONOMY §2, DOT-CONTROL-TOWER:119-120, ROLE-OPT R4 1+1, AGENTS.md:30) | Codex gpt-6.1-sol 상시 Devin 병행, 쓰기 3(파일 비겹침 lease)+판정 1, 세션 rotation; safety·모델경보/self-heal·120분 푸터 유지; 공급자 한도 소진 시에만 Devin 단독 (사용자 [pt7u] 2026-11-01; 백업 *.bak-codexrot-20261101) |
## 2026-11-01 r4 T4 re-check (Devin run devin-skillopt-r4-20261101, staged-only)
- Scope: 18 r3-T4 rule docs re-verified; refs re-searched across AGENTS.md/docs/.agents/skills/scripts/tools/data/agent-queue (agent-handoff/runs/bak excluded). Evidence: data/agent-handoff/devin-skillopt-r4-20261101/t4/{REFS,VERDICT}.md.
- Verdicts: ARCHIVE_CANDIDATE 0 (max mtime 28d < 30d gate), SUPERSEDED 0 (no doc wholly replaced by a named SSOT; VERIFY-TIER-20261018 keeps only its in-line SUPERSEDED clause), KEEP_T2 17, KEEP 1 (DEMO1-TOOL-ROUTING-20261101 adoption pending).
- Near-miss: subst_refs=0 pointer docs archive-eligible ~11/05-11/06 (ABLATION-DIAGNOSTICS, DISPLAY-LUNA-AUTH-LATENCY, DISPLAY-SEARCH-CAPABILITY, SESSION-CONTEXT-EXPORT-JSON-ZIP, context-compression-reuse); DEMO1-SESSION-DIGEST ~11/15.
- [2026-11-04 verify devin-skillcross-audit-261104h3] L58에 나열된 docs/grokbot-handoff/skills/* stale restart 문구는 현 체크아웃에서 이미 "restarting 18180 is free (10/22)" 교정본으로 확인됨 → 해당 leftover 클레임은 해소됨.
