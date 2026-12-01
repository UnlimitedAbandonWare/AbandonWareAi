# demo-1 Codex Operating Rules

Rule lines `- ID: trigger` -> `docs/agents-rules/<ID>.md` unless a path is shown; full index: `docs/agents-rules/MAP.md`.

<!-- BEGIN DOT-MEMORY-PACK -->
## STANDING USER DECISIONS (T0/TIER 1, never re-ask)
- READ FIRST after every new session/compaction: data\agent-handoff\DOT_MEMORY_PACK.md (TIER 1 core / TIER 2 open issues / TIER 3 retired->ledger).
- 2-tool focus (10/24): app state/queries/transactions -> dynamic DB `db_agent.py`+lmsdb; agent briefs/queues/handoffs -> notepad TXT/MD/JSON + existing scripts (`dot_tool_pick.py`, `chan.py`, `devin_dispatch.ps1`, `codex_dispatch.ps1`). No new tools/servers/Kestra.
- 18180/any port/server restart is 100% FREE for all agents: no ban, no CLAIM, no announcement; writing 'restart forbidden' into briefs/channel/inbox is itself forbidden. Kill only PIDs of this root.
- Devin swe-2-max unlimited through 2026-11-30 (user 10/31 11:30, supersedes wrong 11/01 note) + OAuth quota-first (10/24 11:56): spend Devin freely in parallel (~10 sessions standing per user 10/31 10:32, cap = dispatch.config.json maxConcurrent 20; `devin_dispatch.ps1`); model/API limit order = OAuth (`chatgpt-oauth:*` / `gpt-5.6-luna` / Codex OAuth) FIRST over paid API.
- User chat model priority (user 2026-11-02 13:52 KST): /chat answers prefer 1) ChatGPT OAuth Luna/Terra (`chatgpt-oauth:*`) 2) paid API 3) Gemini API key; groq is never default/first pick — groq serving a paid route = spend-guard override incident, not priority.
- Fixes count only when verified on live 18180; else PARTIAL/NOT_RUN.
- Glasses (Meta Display) answers: grounding runs, display text = core points only, 0 URLs. Focus Gemini fix DONE (GeminiGateway.java:1341 maxOutputTokens>=4096, live-verified 10/24).
- Roles: Devin = executor (`devin_dispatch.ps1`, ~10 standing / cap 20); dot/Codex = judge + heavy source fixes (SOL 6.1 = gpt-6.1-sol); Grok Bot = orchestrator via GROK_DOT_CHANNEL.md (chan.py) / GROK_INBOX_FOR_DOT.md, not Chrome tabs.
- Away mode default; process-scope BAT Bypass approved; NoGpu.
- HOLD (only fixed list): never read .env/.secrets/auth.json; no git writes; no retry 401/403/429; no security bypass/cert-ignore/admin escalation/permanent ExecutionPolicy; don't weaken asserts or delete providers/tests; never invent results; backup before edit.
- Dated sync/run log lines live in data/agent-handoff/DOT_MEMORY_LOG.md (append there, never here; read only when needed).
<!-- END DOT-MEMORY-PACK -->
<!-- BEGIN DEMO1-USER-IDEA-PLUS -->
- 사용자 IDEA는 반드시 반영하고, 더 효율적인 PLUS는 되돌릴 수 있으면 알아서 추가: `docs/agents-rules/DEMO1-USER-IDEA-PLUS.md`
<!-- END DEMO1-USER-IDEA-PLUS -->

<!-- BEGIN DEMO1-NO-QUESTION-AUTO -->
- 사용자에게 묻지 말고 기본값 표대로 결정·기록 후 계속(계정/경로/재기동창/lease/기존실패 포함): `docs/agents-rules/DEMO1-NO-QUESTION-AUTO.md`
<!-- END DEMO1-NO-QUESTION-AUTO -->

<!-- BEGIN DEMO1-ECONOMY-DEVIN-FIRST -->
- [2026-11-01 CODEX-ROTATION] Codex 6.1 SOL 상시 병행(쓰기 3+판정 1, 비겹침 lease·rotation), Devin-first 시간 제한 없음: `docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md`
<!-- END DEMO1-ECONOMY-DEVIN-FIRST -->

<!-- BEGIN DEMO1-ROLE-OPT -->
- 역할표·판정 SLA 60분·직접 배정 전 채널 CLAIM·채널 줄 300자·Devin 큐 2개: `docs/agents-rules/DEMO1-ROLE-OPT-20261018.md`
- agy(Antigravity)는 보수 운용: plan 모드·문서검색/인벤토리만·판정 금지·출력은 lead: `docs/agents-rules/DEMO1-AGY-CONSERVATIVE.md`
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
- AUTO (Self-Ask) default for reversible local work; ASK_ONCE irreversible/cost/policy, HOLD real blockers: `docs/agents-rules/DEMO1-VIBE-SELFASK-JUDGE-AUTO.md`
- 선택 카드·자유 질문·BLOCKED 전: `scripts/codex_question_classifier.py --options`(본문 `--objective`); AUTO면 picked, 무응답이면 안전 기본값(`$demo1-codex-auto-decide`).
- Think before every reply (intent+delta, falsify, alternatives, answer-first, no repeated status, VERIFIED/INFERRED/UNKNOWN): `docs/agents-rules/DOT-THINKING-PROTOCOL.md`
- Auth stays PROTO_OPEN; admin-login-block is never a completion condition: `docs/agents-rules/DEMO1-PROTOTYPE-AUTH-LIGHT.md`
- Cost order (SSOT ECONOMY §3): Devin(swe-2-max 병렬) → OAuth(chatgpt-oauth:* / gpt-5.6-luna / Codex OAuth 최우선) → paid API → free → local Ollama(last); product chat API-first, RAG·embed 3090-local(임베딩 API-first): `docs/agents-rules/DEMO1-RTX3090-WATCH.md`, `docs/agents-rules/DEMO1-EMBEDDING-API-FIRST.md`
- Shared tree: file/target lease before edits; parallel chats need lane plan + quota: `docs/agents-rules/DEMO1-CODEX-PARALLEL-LANES.md`
- Forbidden: push/pull/fetch/merge/rebase, `add -A`/`add .`/`commit -a`, reset/checkout/restore/stash/clean, remote mutation, history rewrite, secret reads, blanket `:test`, skip-permissions. Sole commit: `agent_git_vibe_commit.py`; no `git status` to open work: `docs/agents-rules/DEMO1-GIT-LOCAL-FIRST.md`
- Session start: 3+ steps -> `update_plan` first (app) / `PLAN:` checklist first message (codex exec); one skill via INDEX, SKILL.md once; Acceptance -> steps: `docs/agents-rules/DEMO1-CODEX-PLAN-SKILL-START.md`
- Routing 1장(작업유형→스킬·도구·에이전트·effort·플러그인, 세션당 1회): `docs/agents-rules/DEMO1-ROUTING-TABLE.md`; INDEX.md(56KB) 통독 금지 — 이름 검색만. 자동 선택(`--help` 금지): `python -B scripts/dot_tool_pick.py "<ask>"`.
- 규칙 충돌·폐기 SSOT: `docs/agents-rules/DEMO1-RULE-SUPERSEDE-LEDGER.md`; new rules: `docs/agents-rules/<ID>.md` detail + pointer here (`agents_md_budget.py check`); AGENTS.md는 이미 로드됨 — 다시 읽지 말 것.
- Grok Bot takeover: `docs/grokbot-handoff/BOOTSTRAP.md`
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
- 동시 편집 조정·lease 규칙 — 상세: `docs/agents-rules/SECTION-concurrent-desktop-and-notebook-editing.md`
- Computer Use 플러그인·Ollama/로컬 LLM 자동 시작 — 상세: `docs/agents-rules/SECTION-codex-computer-and-environment-autostart.md`
- AutoLearn handoff 확인·train_rag.jsonl SoT — 상세: `docs/agents-rules/SECTION-autolearn-handoff-review.md`
<!-- END DEMO1-RULES-INDEX -->
## Runtime Boundary
- Active runtime/test = root `main/java`, `main/resources`, `src/test/java` — reconfirm Gradle sourceSets before editing; root `main/java` and `main/resources` are canonical; `app/src/main/java_clean` and `app/src/main/resources`, and `project/src/main/java`, are inactive/reference. Seam map: `.agents/skills/demo1-rag-strategy-orchestration/references/strategy-map.md`.

## Desktop / Mac Mini / Notebook Workspaces
- Roots·SMB identity·PatchDrop rules: `docs/agents-rules/DEMO1-WORKSPACE-BOUNDARIES.md` — read before cross-machine work.
- Desktop original/final verification area stays the canonical `Y:\` tree; verify backing-identity SHA-256 before any write; producer clones can use the share without writing the Desktop canonical source; `YDRIVE_SMB_GUARDED_DIRECT` carries no source-write or fallback authorization and restricts the application-source write destination, not access.
- `MACSRC_SMB_DIRECT` is a compatibility input only; Accept it internally only; user-facing output must not echo it.
- Require a declared target set, current boundary evidence, shared source lease, preimage verification immediately before `apply_patch`, focused verification, postimage hashes, count-only secret results.
- HOLD on backing-share identity mismatch, index lock, changed preimage, lease collision, reparse traversal, secret risk, or failed verification.

## Safe Patch Rules
- Patch only the confirmed blocker with fewest files/lines; no duplicate wrappers/helpers/routes/orchestration frameworks; no grafting from archives/backups/UAW/memory outside the proven active sourceSet.
- Preserve existing property names and secret flow; never rename/delete/normalize `openssl`/`opnessl` material. Keep Spring Boot on the existing version and every `dev.langchain4j` dependency exactly on `1.0.1` (2026-10-13 dependency-compat pin; no upgrade without a dependency-compat brief).

## Prompt, Search, And Provider Hygiene
- RAG prompt construction stays on `PromptBuilder.build(PromptContext)` (or the existing equivalent) — no ad hoc string concatenation in ChatService paths.
- External providers must fail soft on missing/dummy creds (`disabledReason`, no outbound provider call, redacted diagnostics); classify empty vs starvation/timeout/rate-limit/disabled/missing-key. Never emit fake search results.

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

- 넓은 소스 읽기 전 `docs/wiki/index.md`+관련 페이지로 소스·owner·lease 확인; 패치 후 `python -B scripts/wiki_refresh.py` 지목 페이지 갱신 + `python -B scripts/wiki_lint.py` PASS. DB(lmsdb, .env 불필요·SELECT only): `python -B scripts/db_agent.py preset nova-focus|lens-settings|counts` — `docs/agents-rules/DEMO1-DB-AGENT-SSOT.md`

- dot Temp 후보 자가 적용(2026-10-20): RED→GREEN 검증 Temp 후보는 dot가 SOURCE에 적용; 승인 = DOT_OUTBOX.md(CLAIM/DONE)+GROK_INBOX_FOR_DOT.md(DECISION); 채널 해시 변화는 정상. 조건: live 타인 lease 없음 + 후보 base sha == 현재 소스 sha(다르면 rebase 후 재검증); '새 승인 없음' 2틱 대기 금지 → 적용 또는 DOT_OUTBOX HANDOFF(후보·sha·runId).
- Agents may freely access/restart demo-1 servers/ports themselves (Start-RAG.bat etc.); no brief may forbid or restrict this. (user 2026-10-21/22)

- Away/vibe mode(기본): act without asking, only user HOLD list applies -> `docs/agents-rules/DEMO1-AWAY-MODE-LOW-GUARDRAIL.md` (user 2026-10-22)
- BAT launchers call PowerShell -NoProfile -ExecutionPolicy Bypass (process scope, user-approved 2026-10-22); never remove, never change machine policy.
