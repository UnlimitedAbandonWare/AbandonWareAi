---
name: demo1-core-request-router
description: "Route demo-1 Display, RAG retrieval, LLM and provider/API requests to the active owner. 검색 품질, 모델 라우팅, 안경 표시 요청을 단계별로 구분한다."
# Use when a request may touch Display, RAG/LLM, or provider/API wiring.
---

# Demo1 Core Request Router

Too many docs already exist. Do **not** create another long guide. Classify once. Load one primary skill per **phase** (+ at most one guard). A pasted brief with independent seams → `$demo1-devin-source-orchestrator` (`scripts/devin_task_orchestrate.py plan`) then edit source one phase at a time.

## Classify (pick one primary **per phase**)

| Signal in the user ask | Primary skill | Optional guard |
|---|---|---|
| Ray-Ban / Meta Display / Fold6 caption / 힌트 생성 주기 | [Display](../demo1-meta-display-webapp/SKILL.md#demo1-meta-display-simple-caption) | Use saved lens settings |
| Past-context input, late fallback, background listen | `$demo1-evidence-debugging` | Check capture ownership, visibility and user-stop separately |
| 노바 호출어 / 집중 대화 모드 | [Nova Focus](../demo1-work-ledger/references/procedures-detail.md#demo1-nova-focus) | Keep sequential display and room ownership |
| RAG / retrieval / PromptBuilder / rerank / hint evidence | [Retrieval](#demo1-rag-platform) | Use the first failed stage |
| LLM / Ollama / model lock / provider / embedding / ASR | [Provider routing](#demo1-api-routing-inventory) | Check effective settings |
| Duplicate actions, hidden triggers | `$demo1-evidence-debugging` | Reuse current evidence |

### demo1-rag-platform
Trace one request with [rag-evidence-tracer](../rag-evidence-tracer/SKILL.md). Separate zero attempts, no hits, filtered evidence and timeout. Keep `PromptBuilder.build(PromptContext)`, the active `main/java`, `main/resources`, `src/test/java` source sets and dev.langchain4j 1.0.1. Pass a reproduced failure with the same trace and build to [codex-defect-handoff](../codex-defect-handoff/SKILL.md) before a scoped Java fix and matched regression.

### demo1-api-routing-inventory
Check `docs/kb/api/API_ROUTING.md`, the active adapter, saved profile and actual model on the same request. Preserve property names. Missing or dummy credentials require `disabledReason` and zero outbound calls. Keep secrets out of evidence, retired providers disabled and 401/403/429 terminal. For /chat OAuth verification use [the approved route](../demo1-codex-oauth-route-assist/SKILL.md).

## Tri-System Disambiguation Matrix

Three systems share one pipeline (`ChatWorkflow` → `StandardPromptBuilder`). Classify the
**surface** first — same words ("answer length", "search off") mean different owners per
system. Invariants: `docs/agents-rules/DEMO1-TRI-SYSTEM-SEAM-ISOLATION.md` +
`docs/design/TRI_SYSTEM_ISOLATION_SPEC.md`.

| System | Signals | Primary | Optional guard |
|---|---|---|---|
| Meta Display / Nova Focus | 안경, 렌즈, Fold6 caption, 노바 | Display or Nova Focus above | Saved display settings |
| Dynamic RAG platform | 검색, 임베딩, 인용, rerank | [Retrieval](#demo1-rag-platform) | [Provider routing](#demo1-api-routing-inventory) |
| Main /chat | 세션 목록, 스트리밍, 모바일 레이아웃 | [virtual-chat-user](../virtual-chat-user/SKILL.md) | [conversation-regression](../conversation-regression/SKILL.md) |

- One primary skill per phase is binding here too — a brief touching two systems is two
  phases via `$demo1-devin-source-orchestrator`, never one mixed patch.
- Surface check before patching: Display prompt/flags live inside
  `NovaFocusAnswerService` + `PromptContext.focusAnswerLengthChars`; they must never
  mask ordinary `/chat` `minWordCount`/`sectionSpec` or global RAG defaults.
- `/interview` screen failures are auxiliary evidence, never a main-surface verdict.

## Hard rules

1. **One primary skill per phase.** Do not stack Display + DAT + custom relay + Web App fixes in one change. Independent seams from one pasted brief are sequential phases from `$demo1-devin-source-orchestrator`, not one mixed patch.
2. **Source of truth order:** live probe / current code seam → `configs/api-routing.yaml` → `docs/API_ROUTING_SPEC.md` → old Markdown/comments. Stale docs lose.
3. **Lens output:** conversation + short hints only ([Display](../demo1-meta-display-webapp/SKILL.md#demo1-meta-display-simple-caption)). Fold6/web owns mic/controls. Display **and** cue/generation timings follow persisted Fold settings; YAML 20 s / 2.5 s / 10 s / 180 s are defaults, not locks.
4. **RAG/LLM edits:** stay on existing seams (`PromptBuilder`, provider guards, KeyResolver, Conversate, embedding adapters). No parallel stacks.
5. **API mismatch:** verify the official contract and the active adapter before changing routing.
6. **After patch:** run focused checks for the affected boundary and reuse matching receipts.

## Exit report (short)

`route=<primary>`, `guard=<optional|none>`, `files=...`, `driftChecked=true|false`, `lensContract=simple-caption|n/a`.

## Reachability-first pointer (grokbot 2026-10-09)

- For repeated failures, confirm reachability from the runtime stage and effective saved profile before assigning a patch. Reuse the same failure evidence in the independent review.
