# demo1-codex-plugin-roles — per-plugin-contract

> SKILL.md 본문에서 이동된 상세(삭제 없음). skillopt-r3 2026-11-01.

## Per-plugin contract

- **Superpowers** — supporting process only (`$demo1-superpowers-repo-evidence-guard`):
  find the existing seam → RED (reproducing failing test or structural probe)
  → minimal fix → GREEN; one root-cause candidate at a time; no duplicate
  services/layers bypassing existing implementations. After product-code
  edits rerun that regression + related focused tests + Verify-RAG (full
  suite / global clean only on explicit user request) and report per
  verification-before-completion. A Verify-RAG partial caused only by the
  known H2 DDL warnings is recorded `PARTIAL(H2 DDL baseline N)` — kept
  distinct from PASS/FAIL.
- **Browser** — required when a change affects UI / streaming / auth; use a
  fresh session. Default set: short greeting (`안녕?`) body render / HOLD /
  mid-stream cut + time-to-first-body, one general question for failure
  reasonCodes (e.g. `backend_unavailable`), and the 1–2 core paths this
  change touched. Judge main `/chat` with interview OFF; state-changing
  checks hit local `http://127.0.0.1:18180` first; public kro.kr sends ≤3 per
  task with `[codex-test]` prefix and synthetic text; afterwards restore
  18180 to profile `local,meta-display` with interview OFF. Record per run:
  HTTP status, server reasonCode, requestId, time-to-first-body. HTTP 200,
  SSE start, or a restored saved login are never success evidence. Admin /
  lock / logout-block results are observation-only (PROTO_OPEN).
  VIBE_OPEN이면 이 3항목은 HTTP status만 기록하고 `DEFERRED_SECURITY`로 표기
  (PASS/FAIL 제외) — 보호형 환경 URL·자격 증명을 사용자에게 묻지 않는다
  (`configs/vibe-open.yaml`, `docs/security/VIBE_OPEN.md`).
- **GitHub** — auxiliary evidence only: check local `status` / `HEAD` /
  `branch` first, then compare origin (AbandonWareAi) SHA. GitHub
  commit/diff/CI counts only for files clean locally and SHA-matched; a file
  with uncommitted local changes never borrows GitHub diff evidence. Review
  recent diffs of the task's own modules first (e.g. RagControl,
  ChatWorkflow, SecurityConfig, AdminTokenGuard, chat.js — whichever the task
  touches). No commit / push / merge / branch delete / PR without explicit
  user approval; local commits go through `agent_git_vibe_commit.py`
  (`$demo1-conditional-local-git`) — never ad-hoc.
- **Exa / web research** — official-spec confirmation only (framework
  behavior, tool usage, provider API/error specs); official vendor domains
  only; ≤5 searches per session; record check date + applied version in one
  line; never port blog code into Java 17 / Spring Boot 3.3.4 / LangChain4j
  1.0.1 paths.
- **AWX Control Tower** — one ordering: default AWX first; recovery AWX only
  when the default lane's health fails. Real compileJava/test/boot failures
  route sanitized log paths to `build_error_mine` for failure-type
  classification; AWX output only narrows root-cause candidates — re-confirm
  against the raw stack trace and current code path.
- **Computer** — last resort: localhost screens Browser can't open, Windows
  console, local-only UI. Never for source exploration, code edits, or test
  runs (Git / file / shell tools own those).
- **GLM assist** — follow `$demo1-glm-route-guard`; two uses only:
  ① read-heavy code/log exploration,
  ② post-patch rebuttal review (hidden-symptom patch? scope creep? skipped-vs-
  failed confusion? mock/HTTP-200 mistaken for success?). No code writes,
  config changes, secret values, or irreversible decisions are delegated;
  final judgement and all edits stay with Codex. Path order: `python -B
  scripts\glm_route_preflight.py` → `glm_agent` MCP `glm_delegate_task`
  (read-only) → neither = proceed without GLM and log
  `GLM=SESSION_UNAVAILABLE(이유)`. Native `glm_worker` spawn is forbidden
  under the ChatGPT login — it 400s (`zai/glm-*` not supported on
  `model_provider: openai`); never retry. Key check is
  boolean only (`glmKeyPresent=true|false`, per `external-skills.md`) — never
  read or print values. Every delegation embeds a random `deliveryMarker` and
  is valid only when the reply's first line echoes `task_received=<marker>`
  (same check as `scripts/selfask_triad.py` MARKER_RE); HTTP 200 or plausible
  text alone is invalid. ≤3 calls per session; HTTP 400/401/403/429 or credit
  errors = no retry that session — classify on the `외부 API:` line per
  `docs/API_ROUTING_SPEC.md` (a "zai/glm-5.2 미지원" 400 means the provider is
  stuck on `openai` — a config issue, retry is pointless). glm agreement is
  not verification success; adopt only what you re-verified in code/tests.
- **Vercel** — Jev / AI Gateway work only. Allowed: `AI_GATEWAY_API_KEY` and
  project env presence checks, `vercel env pull` / OIDC / login status,
  credit·quota·model availability (zai/glm-5.2, typesafe-ai/jev), official
  docs/dashboard (`/v1/evaluate` etc). Forbidden: key/token values in
  chat/logs/Git, deploys, project config changes, domain/DNS/build-pipeline
  edits, unrelated Vercel app touches, `npx vercel ai-gateway setup`-style
  config overwrites; env-pulled files are never committed. Smoke 401/403/429 →
  no retry that session; report `auth-blocked` + the auth path tried AND the
  API_ROUTING_SPEC detail class (401=`KEY_INVALID_OR_EXPIRED`; 403 body →
  `PLAN_GATE` vs `FORBIDDEN_REGION_OR_IP`; 429=`QUOTA_OR_RATE_LIMIT`) — don't
  wire live lanes until the user re-auths. AI Gateway ZDR stays off by
  default; never enable it without an explicit goal line.
- **Meta Wearables** — only for Display work. **Sites / Plugin Management /
  Data / Visualize / Supabase / Ads Manager** — off by default; only when the
  goal names them: one-line reason, read-mostly, and config/deploy/data
  changes wait for user approval. Supabase stays read-only under
  `$demo1-demand-driven-external-proof`.
