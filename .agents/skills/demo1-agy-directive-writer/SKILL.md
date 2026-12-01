---
name: demo1-agy-directive-writer
description: Use when drafting or reviewing a structured directive (PASTE brief) for Devin, Codex, or Grok on demo-1 — composes demo1-devin-directive-loop and validates against brief_lint/brief_save contracts.
---

# Demo1 Directive Writer

Draft bounded, verifiable execution briefs (`PASTE_<TARGET>_<TOPIC>_<YYYYMMDD>`) grounded in live file re-reads.

## 1. Boundaries and Role Ownership

- Artifact writes follow sender role: the directive writer **never edits product source** (`main/java`, `main/resources`, frontend app code) during brief authoring. Write only the directive artifact, brief registry entries, and explicitly requested documentation/evidence copies.
- Cost and provider guard: **no live paid calls beyond an approved budget**, **no paid/live API** probing inside offline or doc-only directives, and never expose `.env`, `auth.json`, tokens, or private credentials.
- Route with one primary skill plus at most one guard (`scripts/dot_tool_pick.py` and `docs/agents-rules/DEMO1-ROUTING-TABLE.md`).
- Ground model/limit claims in [durable-facts.md](references/durable-facts.md) and live `data/agent-handoff/LIVE_STATE.md` rather than memorized numbers.

## 2. Preflight Without Mandatory Git

- Git is conditional in this workflow: read-only docs and Devin directives stay outside Git (`agent_preflight.py`, SHA-256 preimages via `codex_batch_exec.py`, active leases via `agent_scope_lease.py`, and repo journals only when modifying repo files).
- Verify target existence and active `main/java` / `scripts/` ownership before finalizing WP scopes. Check `central_exec_coordinator.py` and `agent_scope_lease.py` for non-overlapping `allowed_paths`.

## 3. Drafting Structure (Template Compliance)

Follow [references/directive-template.md](references/directive-template.md) without dropping sections silently (mark unused sections `해당 없음`):
1. One-sentence objective (`0. 목표`) + timestamped live facts (`1. 라이브 사실`).
2. Preimage SHA-12 table (`2. 기준 해시 표`) with explicit `읽기/수정/생성/금지` permissions.
3. Input claim verdict table (`RIGHT` / `WRONG` / `STALE` / `UNVERIFIED`).
4. Up to 5 WPs with explicit owner, focused RED/GREEN checks, and `SKILL_PACK` row when creating/updating a skill.

## 4. Acceptance, Lease, and Continuation Rules

- Distinguish `read_only`, `artifact_only` (`docs/`, `.agents/skills/**.md`), and source/executable mutations (`scripts/*.py`, `main/java/**`) which require scope leases and checkpoints.
- Use exact-ID managed queues (`devin_fleet_orchestrate.py --auto-route`, `swe-2-1-max` Free promo window through `2026-12-09 17:00 KST` with `swe21_policy.py`), batch status/result tools (`agy_fleet` / `devin_sub`), and no 401/403/429 replay.

## 5. Validation Before Delivery

Run offline brief validators before saving or handing off:
- `python -B scripts/brief_lint.py --file <draft.txt>` (verify routing declaration, root string, forbidden patterns).
- Keep the primary skill concise (<8,192 bytes) and split large details into `references/`.

## 6. Saving and Delivery (`brief_save.py`)

Persist finalized directives with `python -B scripts/brief_save.py save --draft <path> --agent <DEVIN|CODEX|GROK> --topic <slug> --date <YYYYMMDD>`:
- For Desktop/Downloads standalone requests (Downloads **단독 산출**), omit `--repo-copy` so only the Downloads copy + registry row are emitted unless repository persistence was explicitly requested.
- Pass `--repo-copy` only when a repository copy under `agent-prompts/` is requested. Report artifact path, byte size, sha12, and lint findings cleanly.

## 7. Follow-Up Review

For verifying completed Devin/agent reports against acceptance evidence, compose `demo1-devin-directive-loop` or `demo1-agy-report-review`.
