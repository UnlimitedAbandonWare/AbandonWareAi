# Devin rules SSOT
- Session intent: 먼저 `data/agent-intents/BOARD.md`를 읽고 `python -B scripts/orch/intent/intent.py declare --agent devin --brief <파일> --session-id <taskId>` 후 check; 30분마다 heartbeat, 끝나면 done.
- 클라우드는 보고서 첫 JSON 의도를 `declare --from-report`로 대리 등록: `docs/agents-rules/DEMO1-SESSION-INTENT.md`.

Workspace rules SSOT = root `AGENTS.md` + `docs/agents-rules/`.
Always-on project guidance also comes from root `AGENTS.md`.
- API key intake, rotation, and integration use the [shared credential rule](../docs/agents-rules/DEMO1-LOCAL-QUICK-TASKS.md). New and replacement workers receive only sanitized scope and receipts.
Do not mirror the same rule here — Devin Local prefers `.devin/rules` and would double-load duplicates.
Judgment procedures: `.agents/skills/positive-negative-neutral-judge`.
Paste prompts: `.devin/PROMPTS/`.
Vibe-Max-Agency: `Vibe-Max-Agency.bat -Check|-Apply` applies only the AGENTS.md `DEMO1-VIBE-MAX-AGENCY` read-path ignore exceptions + local `agent.db-context` enablement; forced lease release stays forbidden.
Mutable spec: before coding against API/model/Display/routing/port values, re-read the SSOT per `$demo1-mutable-spec-policy` (AGENTS.md `DEMO1-MUTABLE-SPEC-POLICY`, `docs/MUTABLE_SPEC_POLICY.md`); only hard constraints are constants.
Primary surface: main `/chat` chat-ui is the product surface; interview/display static assets are a local debug screen — SSOT `docs/PRIMARY_SURFACE.md`.
Session/run ownership (code SSOT; retired rule doc): `main/java/com/example/lms/api/ChatSessionAccessGuard.java` + `main/java/com/example/lms/web/OwnerKeyResolver.java`/`ClientOwnerKeyResolver.java`/`OwnerKeyBootstrapFilter.java` — anonymous = `ownerKey` cookie only (never IP); admin exception = main-mode + real-admin only (`isRealAdmin` in `ChatApiController.java` keeps `proto-open`/`prototype` ambient principals owner-scoped).
Settings-routing guard: Devin verifies Codex's `/settings` work via `scripts/settings_routing_guard.py` (G1–G8), `settings_test_matrix_check.py`, `settings_page_probe.py`; read-only, never edits `main/`.
- Embedding provider order SSOT: `docs/agents-rules/DEMO1-EMBEDDING-API-FIRST.md` — api-primary → api-secondary → ollama-local (분류된 API 실패 폴백), dimension_lock; guard `scripts/embed_provider_order_guard.py`.
