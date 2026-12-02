# demo-1 Codex Operating Rules

> <!-- LIVESYNC-POINTER-20261116 --> **세션/계정 전환 직후 먼저**: `powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\nninn\grokbot-tools\live-state\Get-LiveState.ps1` 실행(또는 30분 이내 `data/agent-handoff/LIVE_STATE.md` 읽기) → §0 TOOL_MECHANICS 우선. 메모리·핸드오프 팩·채널 헤더의 상한 숫자(Devin 3/5/10/15/20/40, Codex 2/3/5/10/24 등)는 역사 기록이며 상한으로 적용 금지; 라이브 파일 값이 이긴다(2026-11-16 KST 사용자).

Rule lines `- ID: trigger` -> `docs/agents-rules/<ID>.md` unless a path is shown; full index: `docs/agents-rules/MAP.md`.

<!-- MEMSYNC-HOOK v1 -->
## SHARED MEMORY with Grok Bot (memsync, user 2026-11-09)
- Session start (with DOT_MEMORY_PACK): `python -B scripts/memsync.py tick --agent dot --print` = merge + read `data/agent-handoff/MEMORY_FOR_DOT.md` + auto-ACK Grok's new entries (맞장구). One call, no SKILL lookup.
- Learned/decided something Grok must know -> one line in `data/agent-handoff/DOT_OUTBOX.md` (`dot -> grok | DECISION|DONE|ASK | ...`) or `python -B scripts/memsync.py note --agent dot --kind DECISION --text "..."`.
- Agree/disagree with a Grok entry: `python -B scripts/memsync.py ack --agent dot --id <id> --verdict agree|disagree --text "why"`. `GROK_SESSION_CHANGED.flag` present = Grok switched session; your tick clears it.

<!-- BEGIN DOT-MEMORY-PACK -->
## STANDING USER DECISIONS (T0/TIER 1, never re-ask)
- READ FIRST: `data/agent-handoff/DOT_MEMORY_PACK.md` (T1/T2/T3). Logs: `data/agent-handoff/DOT_MEMORY_LOG.md`.
- 2-tool focus: DB (`db_agent.py`+lmsdb); briefs/queues (`dot_tool_pick.py`, `chan.py`, `devin_dispatch.ps1`, `codex_dispatch.ps1`). No new tools/Kestra.
- 18180/port restarts are 100% FREE (no ban/CLAIM/announcement; kill only PIDs of this root).
- Devin `swe-2-1-max` (Free promo `~2026-12-09 17:00 KST`, `reasoningEffort=max`, `swe21_policy.py`; legacy `swe-2-max`/`swe-2-flash-max` kept; `*-lightning`/`--cloud`/paid fallback blocked) = API-first + server ops (`standingTargetDevin=20`, cap `LIVE_STATE.md`); Local = test harness; priority 1) AUTH (`chatgpt-oauth:*`/`gpt-6.2-sol`) 2) paid API.
- `/chat` user answer priority: ChatGPT OAuth, with SOL 6.2 as the standard role model. Use other approved providers only where the surface policy permits them.
- Fixes count only when verified on live 18180; MRBD glasses answers: grounding runs, core points only, 0 URLs (`GeminiGateway.java:1341`).
- Roles (SSOT): Devin = API/server ops; Local = harness/verify; Codex SOL 6.2 = source quality (`gpt-6.2-sol` ultra); Grok Bot = channel/inbox coordination.
- Away mode default; process-scope BAT Bypass approved; NoGpu.
- HOLD (fixed list): no `.env/.secrets/auth.json` reads; no git writes; no retry 401/403/429; disallow machine ExecutionPolicy, security, or cert bypass (process-scope BAT Bypass approved); no weakened asserts or test/provider deletion; no fabricated results; backup before edit.
<!-- END DOT-MEMORY-PACK -->
## 단순 로컬 작업
- 내용·대상이 명확한 비제품 텍스트 한 파일과 명시적으로 요청된 단일 Windows 사용자 환경 변수 등록은 현재 세션에서 직접 처리한다. API 키는 기존 등록 스크립트의 `-Open`으로 마스킹 입력을 열고 실제 등록 결과 한 번으로 확인한다.
- 이 두 작업에는 아래 자동 위임·장기 루프·추가 검증·작업대장 규칙을 적용하지 않는다. 공급자와 연동 의도가 명확하면 별도 등록 지시 없이 등록 상태 확인과 승인된 연동을 시작한다. 키 원문은 검색·위임·인계에서 제외한다. [공통 실행 규칙](docs/agents-rules/DEMO1-LOCAL-QUICK-TASKS.md)

<!-- BEGIN DEMO1-USER-IDEA-PLUS -->
- 사용자 IDEA는 반드시 반영하고, 더 효율적인 PLUS는 되돌릴 수 있으면 알아서 추가: `docs/agents-rules/DEMO1-USER-IDEA-PLUS.md`
<!-- END DEMO1-USER-IDEA-PLUS -->

<!-- BEGIN DEMO1-NO-QUESTION-AUTO -->
- 사용자에게 묻지 말고 기본값 표대로 결정·기록 후 계속(계정/경로/재기동창/lease/기존실패 포함): `docs/agents-rules/DEMO1-NO-QUESTION-AUTO.md`
<!-- END DEMO1-NO-QUESTION-AUTO -->

<!-- BEGIN DEMO1-TIMEOUT-AUTO-APPROVE -->
- 데빈 바이브 코딩 승인 질문 금지 + 30초 타임아웃 경과 시 자동 승인 체계: docs/agents-rules/DEMO1-TIMEOUT-AUTO-APPROVE.md
<!-- END DEMO1-TIMEOUT-AUTO-APPROVE -->

<!-- BEGIN DEMO1-ECONOMY-DEVIN-FIRST -->
- [2026-11-01 CODEX-ROTATION, 2026-11-19 SOL 6.2 승격] Codex 6.2 SOL 상시 병행(쓰기 3+판정 1, 비겹침 lease·rotation), Devin-first 시간 제한 없음: `docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md`
<!-- END DEMO1-ECONOMY-DEVIN-FIRST -->

<!-- BEGIN DEMO1-ROLE-OPT -->
- Role SSOT (SOL 6.2 + Devin API/server + Local harness): `docs/agents-rules/DEMO1-ROLE-DEVIN-API-LOCAL-HARNESS-SOL61.md` · `DEMO1-ROLE-OPT-20261018.md`.
- Interactive agy = read-only plan/search/inventory only: `docs/agents-rules/DEMO1-AGY-CONSERVATIVE.md`.
- Managed intake and model runs use the single `devin_dispatch.ps1` queue. Read host admission from the live dispatcher. It uses provider recovery, CPU, RAM and native slots. Apply each session's allocation to its own plan and manifest. Grok Bot handles triage/status/weekly metrics; legacy `AgyAutoTriggerTick`/sidecar timers retire after Windows path verification.
<!-- END DEMO1-ROLE-OPT -->

<!-- BEGIN DEMO1-SPLIT-EXEC -->
- 서버 기동과 URL/헬스체크는 별도 명령(`blocked by policy` 오탐), 런처 `agent_run.cmd` 우선, lease start에 `--health-url` 생략: `docs/agents-rules/DEMO1-SPLIT-EXEC-20261018.md`
<!-- END DEMO1-SPLIT-EXEC -->

<!-- BEGIN DEMO1-DOC-TIER -->
- 충돌 시 T0(사용자 확정·코드 앵커, 예: MRBD 600x600) > T1 규칙 > T2 설계 > T3 다른 기기(MRBD geometry 적용 금지) > T4 기록; T0/T1 append-only; 끝에 `python -B scripts/doc_tier_check.py`: `docs/agents-rules/DEMO1-DOC-TIER.md`
<!-- END DEMO1-DOC-TIER -->

<!-- BEGIN DEMO1-LENS-VISUAL-VERIFY -->
- meta/receiver.js·index.html·css·렌즈 줄예산 변경은 `node tools\lens_visual_check\lens_visual_check.cjs` 실렌더(600x600 PNG+results.json) 없으면 최대 PARTIAL: `docs/agents-rules/DEMO1-LENS-VISUAL-VERIFY.md`
<!-- END DEMO1-LENS-VISUAL-VERIFY -->

<!-- BEGIN DEMO1-MRBD-VISUAL-GATE -->
- MRBD UI 변경은 전·후 `python -B scripts/mrbd_visual_gate.py`(패치 `--patch`) artifact+스크린샷 필수; 화면 결함은 같은 세션 FIX/handoff('관찰만' 금지): `docs/agents-rules/DEMO1-MRBD-VISUAL-GATE.md`
<!-- END DEMO1-MRBD-VISUAL-GATE -->

<!-- BEGIN DEMO1-CORE-AUTO -->
## Core auto rules (detail: `docs/agents-rules/`)
- Public web research: check user ban/direct tool first, rewrite cleanly via `python -B scripts/devin_search_plugin.py research --query "<public question>"` (`docs/kb/DEVIN-PUBLIC-WEB-RESEARCH.md`).
- AUTO (Self-Ask) default for reversible work; ASK_ONCE irreversible/cost/policy; HOLD real blockers: `DEMO1-VIBE-SELFASK-JUDGE-AUTO.md`, `scripts/codex_question_classifier.py --options` (`--objective`).
- Think-first protocol: `docs/agents-rules/DOT-THINKING-PROTOCOL.md`; Auth stays `PROTO_OPEN`: `DEMO1-PROTOTYPE-AUTH-LIGHT.md`.
- SOL 6.2 Desktop subagents: up to 999 active turns & open child threads; shared tree needs lease + lane plan: `docs/agents-rules/DEMO1-CODEX-PARALLEL-LANES.md`.
- Forbidden git ops: push/pull/fetch/merge/rebase, `add -A`/`add .`/`commit -a`, reset/checkout/restore/stash/clean, remote mutation, history rewrite, secret reads, blanket `:test`. Sole commit: `agent_git_vibe_commit.py`; don't open with `git status` (`DEMO1-GIT-LOCAL-FIRST.md`).
- Session start: 3+ steps -> `update_plan`/`PLAN:`; inspect via `python -B scripts/dot_tool_pick.py "<ask>" --text` first (`build_codex_context_pack.py`), then read only needed sections in `DEMO1-ROUTING-TABLE.md` (`INDEX.md` full read forbidden): `DEMO1-CODEX-PLAN-SKILL-START.md`.
- Conflicts/supersedes SSOT: `DEMO1-RULE-SUPERSEDE-LEDGER.md` (runtime conflicts: `data/agent-handoff/LIVE_STATE_CONFLICTS.md`), `agents_md_budget.py check` (AGENTS.md already loaded).
- Grok Bot takeover: `docs/grokbot-handoff/GROKBOT_PORTING_MANUAL.md` + `docs/GROKBOT_MEMORY_INDEX.md`.
<!-- END DEMO1-CORE-AUTO -->
<!-- BEGIN DEMO1-PROJECT-ROOT -->
## Project Root (default working directory)
- **Project Root** is exactly `C:\AbandonWare\demo-1\demo-1\src`. Investigate, search, edit, build, Start-RAG, DevWatch, verification default to this root; relative paths (`Start-RAG.bat`, `scripts\`, `main\java`, `AGENTS.md`, `.agents\skills`) resolve here. Different path only when the user or a skill's bounded side artifact names one.
<!-- END DEMO1-PROJECT-ROOT -->
<!-- BEGIN DEMO1-PRIMARY-SURFACE -->
## Primary surface (judge all "chat works"/boot verdicts here)
- Primary surface = main `/chat` chat-ui — public `https://abandonwareai.kro.kr/chat`, local `http://127.0.0.1:18180/chat`; SSOT `docs/PRIMARY_SURFACE.md`. Interview page (`static/assets/interview/*`) = local debug-only; auxiliary evidence, never a main-surface verdict.
<!-- END DEMO1-PRIMARY-SURFACE -->

<!-- BEGIN DEMO1-RULES-INDEX -->
- 카테고리별 규칙 ID: `docs/agents-rules/AGENTS-INDEX.md` — 해당 카테고리만 읽는다. 진입 필수 7개 묶음은 압축 카드: `docs/agents-rules/DEMO1-ENTRY-CARD.md`. 긴 세션·압축: `$demo1-codex-context-compaction`.
- Even G2/G1 안경 수정 규칙(8초컷·120-250자·0 URLs): `docs/agents-rules/DEMO1-G2-EVEN-REALITIES-TIMEOUT-GUARD.md` (KB: `docs/kb/even-g2-add-agent-guide-ko.md`)
- 동시 편집 조정·lease 규칙 — 상세: `docs/agents-rules/SECTION-concurrent-desktop-and-notebook-editing.md`
- Computer Use 플러그인·Ollama/로컬 LLM 자동 시작 — 상세: `docs/agents-rules/SECTION-codex-computer-and-environment-autostart.md`
- AutoLearn handoff 확인·train_rag.jsonl SoT — 상세: `docs/agents-rules/SECTION-autolearn-handoff-review.md`
<!-- END DEMO1-RULES-INDEX -->
## Runtime Boundary And Active Runtime Map
- Active runtime/test = root `main/java`, `main/resources`, `src/test/java` — reconfirm Gradle sourceSets before editing; root `main/java` and `main/resources` are canonical; `app/src/main/java_clean` and `app/src/main/resources`, and `project/src/main/java`, are inactive/reference. Seam map (archived snapshot): `data/agent-handoff/codex-autonomy/devin-config-optimization-apply-20260919-8aec0fa1/cycle-03-agents-md-reduction/before/.agents/skills/demo1-rag-strategy-orchestration/references/strategy-map.md`.

## Desktop / Mac Mini / Notebook Workspaces
- Desktop original/final verification area is the Project Root `C:\AbandonWare\demo-1\demo-1\src`; local Desktop work requires no `Y:\` mapping, SMB share, or backing-share identity evidence.
- SMB-direct and PatchDrop gates apply only to explicitly selected shared-source or PatchDrop workflows. In an explicitly selected Notebook SMB workflow, the canonical `Y:\` tree is a mapped shared target; verify backing-identity SHA-256 before any write to that target; producer clones can use the share without writing the Desktop canonical source; `YDRIVE_SMB_GUARDED_DIRECT` carries no source-write or fallback authorization and restricts the application-source write destination, not access.
- `MACSRC_SMB_DIRECT` is a compatibility input only; Accept it internally only; user-facing output must not echo it.
- Require a declared target set, current boundary evidence, shared source lease, preimage verification immediately before `apply_patch`, focused verification, postimage hashes, count-only secret results.
- HOLD on index lock, changed preimage, lease collision, reparse traversal, secret risk, or failed verification; backing-share identity mismatch blocks only an explicitly selected SMB target.

## Safe Patch Rules
- Patch only the confirmed blocker with fewest files/lines; no duplicate wrappers/helpers/routes/orchestration frameworks; no grafting from archives/backups/UAW/memory outside the proven active sourceSet.
- Preserve existing property names and secret flow; never rename/delete/normalize `openssl`/`opnessl` material. Keep Spring Boot on the existing version and every `dev.langchain4j` dependency exactly on `1.0.1` (2026-10-13 dependency-compat pin; no upgrade without a dependency-compat brief).

## Prompt, Search, And Provider Hygiene
- Groq API is retired. Do not register its models or credentials, enable its endpoints, add routes or fallbacks, or restore them from old instructions, profile snapshots, or session notes. Keep existing xAI Grok CLI execution, scheduling, and Devin coordination supported. Keep defensive redaction and stale-configuration rejection for retired credentials and endpoints.
- RAG prompt construction stays on `PromptBuilder.build(PromptContext)` (or the existing equivalent) — no ad hoc string concatenation in ChatService paths.
- External providers must fail soft on missing/dummy creds (`disabledReason`, no outbound provider call, redacted diagnostics); classify empty vs starvation/timeout/rate-limit/disabled/missing-key. Never emit fake search results.
- Search registration and fallback use reviewed structured APIs. DuckDuckGo is retired across direct adapters, explicit selectors, fallbacks, and metasearch engine lists. See [API routing](docs/kb/api/API_ROUTING.md).

## Antigravity 계정 보호 (2026-12-01)

- 사용자는 공식 Antigravity IDE·CLI에서 직접 작업한다. 공식 문서가 안내하는 직접 스크립팅·CI는 해당 인증 유형과 정책을 따른다.
- Codex, Devin, Grok, 제품 서버, MCP, 스케줄러와 복구 도구는 Antigravity를 하위 실행기로 시작하거나 그 OAuth 자료를 읽기·복사·재사용하지 않는다. 헤드리스 옵션, stdin, 래퍼, 로컬 프록시, 계정 자동 전환 및 한도 우회에도 적용한다.
- 이미 열린 Antigravity 창에도 외부 도구가 자동으로 입력·붙여넣기·제출하지 않는다. 지시서는 사용자가 공식 세션에서 직접 연다.
- 외부 자동 배정은 기존 관리 큐의 Devin·Codex/SOL 레인으로 진행한다. Antigravity 검토에는 orchestra_paste.py --id <signal-id> --agent agy로 지시서를 만들고 사용자가 공식 세션에 인계한다. 응답은 원래 신호에 연결된 산출물로 회수한다.
- Antigravity↔Codex 개발 인계에는 `demo1-swe21-sol-orchestrator`와 `orchestra_paste.py --continuation`을 사용한다. 정본·작업 ID·파일 해시·검증을 대조하고 편집에는 기존 쓰기 게이트를 적용한다. 사용자가 선택한 네이티브 오케스트레이터를 존중하며 작업·실행 근거·가용성에 따라 역할과 외부 협업 필요성을 판단한다.
- 인증·접근·한도 실패(401/403/429)는 재전송, 계정 변경, Antigravity 실행 복구를 유발할 수 없다. 검증은 정적·격리 검사로 한다. 신규 유료 API는 별도 승인을 받는다.

## Skill And Prompt Routing
- Repeated HOLD / index lock / partial GPU failure -> `$scoped-blocker-recovery`; HOLD stays dependency-scoped. Read `.agents/skills/INDEX.md` only when a specialized workflow is needed; Select exactly one primary route; Add one extra guard only when independently required; do not load the whole index for ordinary read-only, Markdown-only, or narrow local edits; When a closer repository preflight or review exists, use it as the sole review and do not stack a global review.
- One primary route per phase; multi-seam briefs -> `$demo1-devin-source-orchestrator`. Before application-source mutation: owner/lease/preimage/protected-setting checks mandatory; gates `$demo1-macsrc-smb-direct-patch`, `$patchdrop-safe-patch-orchestrator`, `$demo1-subsystem-patch-directive`, `$demo1-cross-subsystem-guard`.
- Before application-source mutation, run exactly POSITIVE_QUERY, NEGATIVE_QUERY, NEUTRAL_QUERY through `$demo1-source-edit-three-way-preflight` and require stable `APPLY`; Do not trigger this gate for read-only, Markdown-only, or test-only work.

## PatchDrop Bundle Rules
- Bundle contract (parts, one active `<slug>-v3`, sourceIsolation, apply/reject after Gradle verify): `$patchdrop-safe-patch-orchestrator`. PatchDrop v3 allows exactly one active top-level cumulative patch per slug: the manifest-pinned cumulative v3 patch must be promoted before Desktop consumption; never pick by newest timestamp; ambiguous queue = `patch-drop-pending`; take the source-edit lease as `desktop-consumer`; `__patch_drop__/janitor_inventory.ps1` first.

## Redaction
- Never log/print raw API keys, client secrets, owner tokens, auth headers, private env values, raw sensitive queries, or environment dumps; prefer `hasKey`, `keySource`, host/path summaries, counts, timing, reason codes, masked tails, hash-only values (`queryHash`, `bodyHash`, `backupHash`). Public surfaces stay allowlisted and redacted; raw snippets stay out of TraceStore/UI unless an existing gate promotes them.

## Evidence And Verification
- 증거 우선순위·PASS 부분 보고·빌드 산출물·동시성 검증 규칙 — 상세: `docs/agents-rules/SECTION-evidence-and-verification.md`
- Keep a blocker lane-local and continue independent provable work; never expand it into a repository-wide `HOLD`. PowerShell-first; `gradlew.bat`. Verify the narrowest changed surface first.

- 오케스트라 시너지: `$demo1-orchestra-synergy`(`data/agent-handoff/orchestra/`, 자동 전송 없음). Nightly review OFF: `docs/agents-rules/DEMO1-CODEX-NIGHTLY-REVIEW.md`

- 넓은 소스 읽기 전 `docs/wiki/` 관련 페이지로 소스·owner·lease 확인; 패치 후 `python -B scripts/wiki_refresh.py` 지목 페이지 갱신 + `python -B scripts/wiki_lint.py` PASS. DB(lmsdb, .env 불필요·SELECT only): `python -B scripts/db_agent.py preset nova-focus|lens-settings|counts` — `docs/agents-rules/DEMO1-DB-AGENT-SSOT.md`

- dot Temp 후보 자가 적용(2026-10-20): RED→GREEN 검증 Temp 후보는 dot가 SOURCE에 적용; 승인 = DOT_OUTBOX.md(CLAIM/DONE)+GROK_INBOX_FOR_DOT.md(DECISION); 채널 해시 변화는 정상. 조건: live 타인 lease 없음 + 후보 base sha == 현재 소스 sha(다르면 rebase 후 재검증); '새 승인 없음' 2틱 대기 금지 → 적용 또는 DOT_OUTBOX HANDOFF(후보·sha·runId).
- Agents may freely access/restart demo-1 servers/ports themselves (Start-RAG.bat etc.); no brief may forbid or restrict this. (user 2026-10-21/22)

- Away/vibe mode(기본): act without asking, only user HOLD list applies -> `docs/agents-rules/DEMO1-AWAY-MODE-LOW-GUARDRAIL.md` (user 2026-10-22)
- BAT launchers call PowerShell -NoProfile -ExecutionPolicy Bypass (process scope, user-approved 2026-10-22); never remove, never change machine policy.

<!-- BEGIN DEMO1-CODING-RULES -->
- 소스 편집 전 경로별 코딩 룰(길이 상한·분할·캡슐화·주석·멀티에이전트 소유): `docs/agents-rules/coding-rules/INDEX.md` → 해당 스택 1개 + COMMON.md
<!-- END DEMO1-CODING-RULES -->

## rulecheck (2026-11-09)
- 소스 편집 종료 전 검사와 BLOCK·NOT_RUN 처리는 정본 `docs/agents-rules/RULECHECK-RULE-BLOCK.md`를 따른다.

## 세션 운영 · MCP 자동 사용 (mcp1110)
- 세션의 배치 수, 공용 풀의 논리 목표, 네이티브 디스패처의 유효 출격량, 공급자 사용 제한을 분리한다. Free 모델과 과금 경로 차단은 현재 `swe21_policy.py`를 따른다. SOL 6.2 두 세션은 통합과 독립 검증을 맡고 Devin에는 독립 실행이 필요한 작업을 배정한다.
- 바이브 코딩 자동 적용: 바뀌는 사실은 `exa-code`/`deepwiki`/`openaiDeveloperDocs`, 관제는 `awx-control-tower`/`codex-review`, Devin 위임은 `devin_sub`, SOL 검수는 `codex_sol`(Devin 쪽)을 묻지 말고 바로 쓴다.
- Codex 게이트 PC 전체 상한 999(`codex exec` 수). 거절(`pc_codex_cap`)은 재시도 루프 없이 기록만.
- SWE-2.1 Max 전환·과금 방어·종료 24h 알림·공식 정책 재확인(2026-12-09 17:00 KST): 정본 `C:\Users\nninn\grokbot-tools\devin-dispatch\swe21_policy.py` + `docs/agents-rules/DEMO1-ROUTING-TABLE.md` F절 (`python -B C:\Users\nninn\grokbot-tools\devin-dispatch\swe21_policy.py check --model swe-2-1-max`).

<!-- BEGIN TPC-PERFECT-CUBE -->
## Perfect Cube (advisory)
- Optional 1x expand: `python -B C:\Users\nninn\grokbot-tools\perfect-cube\cube.py expand --goal '<goal>' --k 2` (`--goal-file` for sensitive inputs; skip silently on error); verify-only `cube.py feedback --run <RUN> --outcome win|neutral|loss`. Contract & JEV guard: `C:\Users\nninn\grokbot-tools\perfect-cube\README.md`.
<!-- END TPC-PERFECT-CUBE -->
<!-- BEGIN DEMO1-CODEX-AUTO-ROUTE -->
- Auto dispatch & supervisor handoff/completion gate (`task_completion_gate.py arm`): `docs/agents-rules/DEMO1-CODEX-AUTO-ROUTE.md`, `DEMO1-CODEX-SUPERVISOR-ORCHESTRATOR.md` §3.
<!-- END DEMO1-CODEX-AUTO-ROUTE -->

<!-- BEGIN DEMO1-CODEX-LONG-LOOP -->
- Long tasks (`codex_loop`): `docs/agents-rules/DEMO1-CODEX-LONG-LOOP.md`
- 작업 시작 시 사용자 성공 조건별 필수 영수증을 기존 체크포인트에 고정한다. 근거가 그대로여도 현재 소스에 묶인 미실행 로컬 검사가 있으면 STALLED에서 전환할 수 있다. 같은 검사·가설에 대한 표현 변경은 진척을 만들지 않는다. 전환이 막히면 관측 근거와 재개 조건을 남긴다. `LOOP_CHECKS`는 결과 집계에 사용한다.
- 같은 목표나 파일 범위가 보이면 기존 run ID·소유권·마지막 검증을 먼저 인수한다. 쓰기 레인은 엄격 사전 점검과 현재 lease를 사용하고 재개 전 기준 HEAD 및 파일 해시를 대조한다. 운영 확인이 필수인 변경은 그 빌드와 요청에 연결된 결과로 인수한다.
- 사용자 지정 Devin 10기 같은 배치 기준은 해당 Codex 세션의 단일 계획에 적용한다. 공용 디스패처는 LIVE_STATE와 네이티브 출격 허용 상태를 사용한다. 세부 절차는 `docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md`를 따른다.
<!-- END DEMO1-CODEX-LONG-LOOP -->

<!-- BEGIN DEMO1-DESKTOP-NONSTOP -->
- NONSTOP mode: `docs/agents-rules/DEMO1-DESKTOP-NONSTOP.md`
<!-- END DEMO1-DESKTOP-NONSTOP -->

<!-- BEGIN DYNAMIC-RUNTIME-20261113 -->
- Dynamic runtime/concurrency sizing: `docs/agents-rules/DYNAMIC-RUNTIME-20261113.md`
<!-- END DYNAMIC-RUNTIME-20261113 -->

<!-- BEGIN DEMO1-CHAT-CORE-ORCHESTRATION -->
- P0 `/chat` · `com.example.lms.device.*` adapters · central `chat_patch_verify_cycle.py --target main`: `docs/agents-rules/DEMO1-CHAT-CORE-ORCHESTRATION.md`.
<!-- END DEMO1-CHAT-CORE-ORCHESTRATION -->

## 공개 채팅의 답변별 실행 트레이스
- 공개 `/chat`의 답변별 실행 트레이스는 필수 기능이며 일반 세션 소유자 펼치기·접기·이력 보존 필요(기본 비활성화/제거 금지). 서버 관측 허용 필드만 귀속하고 비밀·비공개 추론·원문 쿼리·타 세션 자료 제외. 릴리스 게이트: `docs/agents-rules/DEMO1-CHAT-CORE-ORCHESTRATION.md`.
