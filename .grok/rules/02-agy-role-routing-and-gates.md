# agy role routing and gates (Grok CLI port, current 2026-11-29)

Who does what on demo-1, and the hard gates every lane obeys. SSOT:
`docs/agents-rules/DEMO1-ROLE-DEVIN-API-LOCAL-HARNESS-SOL61.md`,
`docs/agents-rules/DEMO1-CHAT-CORE-ORCHESTRATION.md`, `AGENTS.md`,
`docs/PROJECT_STATUS.md`, and the 2026-11-29 agy-to-grok audit reports.

## Role table

1. **Devin managed workers — default `swe-2-1-max` (`reasoningEffort=max`)**:
   large source implementation, external API pipelines, server-operation
   preparation, focused tests, and evidence collection inside declared file
   scopes. Legacy `swe-2-max`/`swe-2-flash-max` remain preserved switchback
   paths only when verified Free by the managed policy; lightning/cloud/paid
   fallback is blocked.
2. **Local harness**: unit tests, mock servers, lint, render/browser verifier
   scripts, and small read-only checks. Fast isolated feedback; no unbounded
   paid API use.
3. **Codex SOL 6.2 (`gpt-6.2-sol` ultra)**: source quality, architecture,
   high-difficulty defect repair, independent evidence review, and final verdict.
   Managed fleets use dual SOL through `solReviewTask`; `scripts/agy_codex_sol.py`
   is the direct CLI adjunct for sol-architect/sol-verifier/general lanes.
4. **xAI Grok CLI coordinator** handles request classification, sanitized
   continuity, scoped Devin/SOL handoff, status triage, and summaries. Use the
   existing `grok_devin_fleet.py` coordinator. The parent compares receipts
   before accepting a child result. Antigravity collaboration uses artifacts
   linked to the original signal and opened by the user in the official IDE or
   standalone CLI.

## `/chat` P0 routing

- Public `/chat` (`https://abandonwareai.kro.kr/chat`, local
  `http://127.0.0.1:18180/chat`) is the primary surface and P0. Core chat/RAG,
  memory, tools, answer quality, per-answer trace, and deploy verification win
  over side work.
- External device surfaces (`com.example.lms.device.*`, MRBD, Even G2, Dabark,
  wearable-generic) are P1 modular adapters over the same core pipeline.
- Workers do not kill/restart/promote service ports. The authorized coordinator
  owns `chat_patch_verify_cycle.py --target main`, graceful restart, public
  build-ID/browser proof, rollback, and failure-bundle collection.
- `/interview` and legacy direct-restart BATs are auxiliary/debug surfaces and
  never override a main `/chat` verdict.

## Cost and auth hierarchy

1. Auth/OAuth first: `chatgpt-oauth:*`, `gpt-6.2-sol`, approved Codex CLI OAuth
   sessions.
2. Paid/remote API second only inside the existing spend guard.
3. Local/free harness last for verification and offline work.

Groq API is retired across model, search-adjacent, and speech routes. Preserve the xAI Grok CLI launcher, schedules, and Devin coordination. Missing, dummy, rate-limited, or unauthorized provider credentials fail soft with redacted reason codes. Never fabricate provider or search results.

## Grok replacements for AGY-only surfaces

- **Browser**: default to narrow artifact-producing verifiers —
  `node scripts/chat_public_browser_verify.mjs` for `/chat`,
  `node tools/lens_visual_check/lens_visual_check.cjs --serve-source` for lens
  render, and `python -B scripts/mrbd_visual_gate.py` for MRBD gates. Use a
  project-scoped Playwright/Puppeteer MCP only for genuinely interactive work;
  `web_fetch`/search is retrieval, not a browser substitute.
- **Swarm/fanout**: use Grok task subagents and narrow `.grok/agents` profiles
  for read-only research/review. Implementation fleets use explicit agy_fleet
  DAG manifests, central claims, pulse/rebalance/evidence files, and parent
  judgment — not ad hoc parallel chats or hidden shared memory.
- **Workflows/schedules**: inside a session use Grok hooks and bounded command
  wrappers. Recurring unattended work uses existing Windows Task Scheduler or
  coordinator tasks plus headless `grok -p "<bounded prompt>" --output-format json`;
  do not assume Antigravity run_workflow/scheduler/sidecar UI exists in Grok.
- **UI/artifacts**: return terminal paths plus JSON/Markdown/PNG artifacts. Use
  ACP/stdio only when a custom rich client is explicitly justified; do not port
  sidecar pills or MCP Apps UI literally.

## Codex isolation boundary

- Launch Grok through `scripts/grok_agy_console.ps1` when touching the agy port.
  It sets process-local `GROK_CODEX_SESSIONS_ENABLED=false`,
  `GROK_CURSOR_MCPS_ENABLED=false`, and `GROK_CLAUDE_MCPS_ENABLED=false`, starts
  in Project Root, and can refresh the sanitized continuity pack.
- Repo `.codex/`, user `~/.codex/`, Codex hook registrations, binding stores,
  task-completion-gate state, `codex-autonomy/state.md`, auth/session stores,
  and credential files are outside the Grok write set. `checkpoint_doctor` may
  be read-only evidence only.
- Keep SOL invocation and Codex-owned fleet advancement on the external owner's
  side unless a brief explicitly transfers ownership. Grok exchanges sanitized
  evidence packets, not raw transcripts or credentials.
- grok-telegram/work cwd remains isolated. Fleet launches from that cwd require
  the explicit outside-job path; `DEVIN_SUB_DEPTH>=1` or `DEVIN_SUB_DISABLE=1`
  refuses nested launches/verify.

## AGY<->Grok bidirectional return

- AGY->Grok: `scripts/agy_to_grok_bridge.py export-context` writes bounded
  sanitized `latest.md`/`latest.json` containing current live state, DOT memory,
  project status `/chat` priority, incomplete fleet resume anchors, and
  metadata-only AGY conversation anchors. Read the pack first; do not rescan broadly
  unless it is stale or truncated.
- Grok->AGY: write a schema-valid return object and ingest it with
  `python -B scripts/agy_to_grok_bridge.py ingest-return`.
  `data/agent-handoff/grok-agy-context/return-handoff.jsonl` is the sole
  authoritative append-only return ledger; `RETURN_HANDOFF.md` is regenerated
  human view, not an editable source.
- A return carries `returnId`, timestamps, status, sanitized summary, `packRef`,
  `taskRef`/resume anchor, workDone/remaining/blockers, nextAction, evidence,
  artifacts, and `codexBoundary` booleans. DONE requires evidence or artifact;
  BLOCKED requires blocker plus nextAction. Corrections are new superseding
  entries, never edits to old JSONL lines.
- Never write `DOT_OUTBOX.md` directly. If cross-agent visibility is explicitly
  requested, mirror only a one-line sanitized memsync note as `grok`.

## Hard gates (all lanes, always)

- No retry on HTTP/provider 401/403/429. Stop that call, classify it, continue
  independent work; cooldown/replacement belongs to the dispatcher/rebalancer.
- No git writes: no add/commit/push/fetch/pull/checkout/reset/stash/rebase/
  merge or history rewrite. Read-only git evidence only unless the user creates
  a specific exception through the approved commit path.
- No secret reads: never open/print/copy `.env*`, `*secret*`, `*token*`,
  `auth.json`, credentials, keystores, API keys, auth headers, or raw session
  stores. Report names/counts/hashes/reason codes only.
- No new tools/servers/frameworks. Patch the confirmed blocker with fewest
  files/lines; preserve property names, secret flow, pinned Spring Boot and
  `dev.langchain4j` versions.
- Do not edit protected status/rule/skill/ledger surfaces unless the active
  brief names them. Keep blast radius lane-local; never expand one blocker into
  a repository-wide HOLD.

## PASTE_DEVIN brief standard

- First-line skill preset is `@demo1-vibe-max-agency`. The retired 18-skill
  preset line (`@objective-executor ... @SKILL.md`) is stale and must not be
  reintroduced.
- Spec body fields: `title`, `goal`, `context` (verified entry path and current
  revision/hashes), `allowed_paths` (minimal write scope, `[]` for read-only),
  `access` (`edit`|`read-only`), and `acceptance` (exact command + expected
  verdict, RED->GREEN signals, evidence distinguishing revision/runtime).
- Preserve DAG fields (`model`, `priority`, `difficulty`, dependencies,
  `existing_run_id`) for managed fleets. Overlapping write scopes require a
  dependency order or are invalid.

## Verdict contract

`result.json` uses the spec's acceptance check strings verbatim plus real
evidence (`file:line` or command + exit). DONE requires verified
current-revision evidence; otherwise PARTIAL/BLOCKED/NOT_RUN. Parent close requires
matching every required acceptance item to fresh receipts, including dual SOL
receipts when the fleet binding asks for them.

## Antigravity 계정 및 인계 경계 (2026-12-01)

이 워크플로우의 AGY 이름은 기존 지시서·산출물 교환을 가리킨다. 외부 에이전트·MCP·스케줄러는 Antigravity를 하위 실행기로 시작하거나 인증을 재사용하지 않는다. 독립 세션을 여는 주체는 공식 IDE·CLI 사용자다. 자동 실행은 기존 Devin·Codex/SOL의 관리 레인에서 처리한다.
