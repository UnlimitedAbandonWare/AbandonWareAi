---
name: agy-request-router
description: Use when a demo-1 user ask may touch /chat, Display, RAG/LLM, provider/API wiring, or needs delegation — classifies once into one primary route per phase, gives /chat P0 priority, and picks agy_fleet/devin_sub or exact repo commands.
---

# agy-request-router (Grok CLI request router)

Grok Bot owns operational coordination: classify the ask once, pick one primary
route **per phase** (+ at most one guard), then run the existing repo command or
hand implementation to a managed Devin lane. Do **not** create another routing
guide. A multi-seam ask is sequential file-disjoint phases, never one mixed
patch.

`/chat` is the primary product surface and P0 when the ask affects it: public
`https://abandonwareai.kro.kr/chat` and local `http://127.0.0.1:18180/chat` are
the surfaces whose evidence decides "chat works". The interview page is local
debug/auxiliary evidence only.

## Classify (pick one primary **per phase**)

| Signal in the user ask | Primary route | Optional guard |
|---|---|---|
| Main `/chat` chatbot / session list / streaming / mobile layout / deploy-verify | **P0 `/chat` primary-surface seam** (`docs/PRIMARY_SURFACE.md`); preserve `/chat` behavior first and use browser/deploy verification evidence | browser verify lane |
| Ray-Ban / Meta Display / lens / Fold6 caption / conversate on glasses | lens text + settings seam → Devin brief for `meta/` + `LensDisplayPrefs`; Grok verifies via `mrbd_visual_gate.py` + `lens_visual_check` | evidence-debug lane when behavior is broken |
| `노바` wake word / **Nova Focus** / 집중 대화 모드 | Nova Focus contract brief (digest + phase order, sequential lens answer flow) | spend-guard on live LLM checks |
| RAG / retrieval / PromptBuilder / rerank / GraphRAG / fail-soft search | RAG platform brief on existing seams (`PromptBuilder`, provider guards, KeyResolver, embedding adapters) — no parallel stacks | API routing inventory |
| LLM / Ollama / model lock / provider / embedding / ASR / search keys | provider/API inventory brief; `configs/api-routing.yaml` + `docs/API_ROUTING_SPEC.md` after live probe | spec-drift check when docs and live APIs disagree |
| Debug from logs / duplicate actions / hidden triggers | reachability-first: locate the failing stage from runtime evidence **before** choosing any file | independent read-only review |
| Devin offload / heavy execution / measurement / draft | validate a file-disjoint plan with `agy_fleet_validate` or `python -B scripts/devin_fleet_orchestrate.py validate --plan plan.json --auto-route`; launch/track via `agy_fleet_launch`, `agy_fleet_pulse`, `agy_fleet_finalize` | scope-disjoint validation per worker |
| Exact Devin receipt / verify row | `devin_sub_status`, `devin_sub_result`, `devin_sub_verify` MCP when configured; otherwise the bounded CLI fallback | dual SOL 6.2 review |
| Grok session → Devin intake | `python -B scripts/grok_agy_intake.py --once --dry-run` (then `--live`); skips chit-chat, questions, `[no-devin]`, private input | dedupe 6h window; grace for self-delegation |
| Browser-visible proof | `agy-browser-alternative` — narrow Playwright/MRBD/lens verifiers before any general browser MCP | artifact path + exit code |
| Unsure which tool/skill | `python -B scripts/dot_tool_pick.py "<ask>" --text` **once** (`intent: null` = proceed skill-free; `--table`/`--verify` for full map) | — |

## Tri-System Disambiguation

`ChatWorkflow` → `StandardPromptBuilder` serves three surfaces; the same words
("answer length", "search off") have different owners per system. Classify the
**surface** first:

| System | Signals | Owner seam |
|---|---|---|
| Meta Display / Nova Focus | Ray-Ban, 안경, 렌즈, Fold6 caption, 노바 | `NovaFocusAnswerService` + `PromptContext.focusAnswerLengthChars` |
| Dynamic RAG platform | RAG, 검색, 임베딩, GraphRAG, rerank, 인용 | `PromptBuilder` / provider guards |
| Main `/chat` | 챗봇, /chat, 세션, 스트리밍 | `minWordCount` / `sectionSpec` / global RAG defaults |

Display prompt/flags must never mask ordinary `/chat` or global RAG defaults.
Invariants: `docs/agents-rules/DEMO1-TRI-SYSTEM-SEAM-ISOLATION.md`.

## Hard rules

1. **One primary route per phase.** Independent seams from one ask become
   sequential file-disjoint briefs through `agy_fleet`/`devin_fleet_orchestrate.py`,
   not one mixed patch. `python -B scripts/grok_devin_fleet.py` is only the
   legacy compatibility wrapper when the managed MCP/orchestrator lane is not
   available.
2. **/chat P0.** If an ask touches `/chat` correctness or deployment, route and
   verify that surface before lower-priority auxiliary surfaces; do not use an
   interview/debug page result as the main verdict.
3. **Source of truth order:** live probe / current code seam →
   `configs/api-routing.yaml` → `docs/API_ROUTING_SPEC.md` → old Markdown.
   Stale docs lose.
4. **Lens output:** conversation + short hints only; Fold6/web owns mic/controls.
   Display + cue timings follow persisted Fold settings — YAML defaults are not
   locks.
5. **API mismatch:** when docs/comments disagree with live APIs, flag drift and
   route the inventory update before the code change.
6. **Delegation writes:** a worker brief writes only its own result folder plus
   repo paths the user named explicitly; unnamed-file asks are research-only.
7. Never print secrets, never git writes, never weaken a hard constraint to make
   a route fit.

## Exit report (one line)

`route=<primary>`, `guard=<optional|none>`, `briefs=<ids|none>`,
`driftChecked=true|false`, `lensContract=simple-caption|n/a`, `chatP0=true|false`
→ append to `C:\Users\nninn\Downloads\GROK_DOT_CHANNEL.md` via `chan.py append`
or one line.
