# D10 Structured LLM intent contract

`routing_intent_v1` is a 14-field routing proposal. Its [canonical JSON Schema](../../../../var/constraint-routing-eval/d10-structured-llm-intent-contract/routing_intent_v1.schema.json) uses a closed, fully required root object, typed booleans, string enums, and arrays of enums. Use `[]` for an empty list. Enum values match the existing Java decision vocabulary. The schema name identifies the version on both transports and the caller selects that version before dispatch. [Decision vocabulary and current wire format](../../../../main/java/com/example/lms/gptsearch/decision/RoutingConstraintDecision.java#L105) · [OpenAI Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs)

| Fields | Meaning |
| --- | --- |
| `intent`, `complexity`, `freshness_scope`, `context_required` | Primary task, reasoning complexity, time scope of the facts, and need for earlier conversation. A short request can still concern an external current fact. Use `MULTI_INTENT` for materially different tasks in one turn. |
| `web_search_constraint`, `rag_constraint`, `graph_rag_constraint` | `REQUIRED` is an obligation, `FORBIDDEN` is a veto, `CONDITIONAL` requires a caller-verified trigger, and `OPTIONAL` allows consideration within existing policy and budget. The model proposes these states. |
| `evidence_required`, `verification_required` | Whether the response needs grounding and a verification step. The caller tracks fulfillment and the actual provenance. |
| `conditional_rules`, `forbidden_actions` | Bounded sets of conditional behaviors and operation vetoes. Resolve their triggers and apply vetoes before dispatch. |
| `verbosity`, `output_format`, `candidate_tier` | Requested answer length and structure, plus a `FAST`, `BALANCED`, or `STRONG` preference among eligible candidates. The routing envelope stays JSON even when the requested answer is prose. |

## Transport contract

| Model | Request wiring | Completion gate |
| --- | --- | --- |
| LangChain4j 1.0.1 `OpenAiChatModel` | Map the schema to `JsonObjectSchema`, `JsonEnumSchema`, `JsonBooleanSchema`, and `JsonArraySchema`. Set `required` and `additionalProperties(false)` explicitly. Pass `ResponseFormatType.JSON` with a named `JsonSchema` via `ChatRequest.builder().responseFormat(...)`. Configure the model with `.strictJsonSchema(true)` and advertise `RESPONSE_FORMAT_JSON_SCHEMA` when the endpoint/model is known to support it. The pinned converter writes `response_format = {type: "json_schema", json_schema: {name, strict: true, schema}}`. | Require a normal `STOP` and nonempty assistant text. Reject refusals, filtered/truncated output and tool-call responses. If the transport exposes an explicit refusal signal, it takes precedence over text. |
| Repository `OpenAiResponsesChatModel` | A future adapter must carry the request format through `doChat` and write `text.format = {type: "json_schema", name, strict: true, schema}` on the supported Responses endpoint. Merge it into the existing `text` object when present. The current adapter forwards messages and the token limit, dropping the response format before both REST and OAuth payload construction. Endpoint-specific capability evidence is required before enabling this route. Preserve strict format on every attempt, including any existing option recovery. | Require a verified `completed` Responses envelope with assistant output text and reject any refusal or incomplete status. Parse only after completion. |

Transport evidence checked 2026-12-06. [Pinned OpenAiChatModel](https://github.com/langchain4j/langchain4j/blob/1.0.1/langchain4j-open-ai/src/main/java/dev/langchain4j/model/openai/OpenAiChatModel.java#L123-L128) · [Pinned OpenAiUtils](https://github.com/langchain4j/langchain4j/blob/1.0.1/langchain4j-open-ai/src/main/java/dev/langchain4j/model/openai/internal/OpenAiUtils.java#L321-L343) · [OpenAI Responses request](https://developers.openai.com/api/reference/resources/beta/subresources/responses/methods/create/) · [Local request](../../../../main/java/ai/abandonware/nova/orch/llm/OpenAiResponsesChatModel.java#L203) · [Local completion](../../../../main/java/ai/abandonware/nova/orch/llm/OpenAiResponsesChatModel.java#L627)

## Validation and routing

1. Read one complete UTF-8 JSON object with duplicate-key detection and trailing-token rejection. Validate it against the exact request schema. Reject unknown keys, missing values, nulls, type coercions, and invalid enum values. Treat both enum arrays as sets after validation. Use an application-defined response-size limit and allowlisted reason codes in diagnostics.
2. Resolve conditional behavior from trusted observations. `SEARCH_IF_UNCERTAIN` requires uncertainty and an authorized web lane. `VERIFY_IF_CONFLICT` requires conflicting evidence. `CLARIFY_IF_UNSAFE_OR_AMBIGUOUS` applies when the unresolved ambiguity blocks safe execution. `DISCLOSE_UNCERTAINTY_WHEN_NO_SEARCH` applies when external current facts cannot be verified because search is barred. `PRESERVE_CONSTRAINTS_ON_FALLBACK` is always enforced by the caller. Adopt model-proposed `CONDITIONAL` only when a registered predicate exists for that lane. Otherwise retain the deterministic lane state.
3. Keep the deterministic resolver authoritative for permissions, explicit user prohibitions, explicit format and length, and mandatory evidence or tools. Reject model proposals that combine `REQUIRED` web/GraphRAG with their corresponding vetoes or conflict with a deterministic hard rule. An explicitly forbidden action stays barred on every fallback. If search is barred for a current fact request, answer only from permitted evidence and disclose what remains unverified. Derive tool requirements from the effective obligations. Source mutation needs independent authorization even when the intent is `CODE_MUTATION_REQUEST`.
4. Filter candidates by effective obligations, capability, and admission. Apply `candidate_tier` as a preference within that set. When required capabilities are unavailable, retain the obligation and return the corresponding unavailable outcome. On an unsupported structured route, refusal, truncation, malformed proposal, or semantic conflict, keep the deterministic decision. Authorization failures and rate limits retain the existing stop policy.

The current `routing_constraint_decision` schema requires 20 fields. Its parser rejects the v1 shape, and its merge takes `conditionalRules` from the deterministic base. Keep that contract versioned in place. A later v1 integration needs its own decoder at the existing `StructuredRoutingPort` boundary and a projection that retains server-owned fields from the baseline. Apply the semantic checks before and after merging. The public resolver currently supplies no structured port. [Existing parser](../../../../main/java/com/example/lms/gptsearch/decision/RoutingConstraintDecision.java#L290) · [Public resolver](../../../../main/java/com/example/lms/gptsearch/decision/ConstraintRoutingResolver.java#L392) · [Clamp and port](../../../../main/java/com/example/lms/gptsearch/decision/ConstraintRoutingResolver.java#L677) · [Semantic checks](../../../../main/java/com/example/lms/gptsearch/decision/ConstraintLifecycleTracker.java#L281)

## Synthetic proposals

An external-current fact request for brief bullets with web search prohibited.

```json
{
  "intent": "CURRENT_FACT_OR_NEWS",
  "complexity": "LOW",
  "freshness_scope": "EXTERNAL_CURRENT",
  "context_required": false,
  "web_search_constraint": "FORBIDDEN",
  "rag_constraint": "OPTIONAL",
  "graph_rag_constraint": "OPTIONAL",
  "evidence_required": true,
  "verification_required": true,
  "conditional_rules": ["DISCLOSE_UNCERTAINTY_WHEN_NO_SEARCH", "PRESERVE_CONSTRAINTS_ON_FALLBACK"],
  "forbidden_actions": ["WEB_SEARCH", "SOURCE_MUTATION"],
  "verbosity": "BRIEF",
  "output_format": "BULLETS",
  "candidate_tier": "FAST"
}
```

A follow-up comparison that requires internal grounding and requests a table.

```json
{
  "intent": "TECHNICAL_COMPARISON",
  "complexity": "HIGH",
  "freshness_scope": "HISTORICAL_STABLE",
  "context_required": true,
  "web_search_constraint": "OPTIONAL",
  "rag_constraint": "REQUIRED",
  "graph_rag_constraint": "OPTIONAL",
  "evidence_required": true,
  "verification_required": true,
  "conditional_rules": ["VERIFY_IF_CONFLICT", "PRESERVE_CONSTRAINTS_ON_FALLBACK"],
  "forbidden_actions": [],
  "verbosity": "DETAILED",
  "output_format": "TABLE",
  "candidate_tier": "STRONG"
}
```

## Verification

- Offline JSON Schema validation accepted both examples and rejected 37 malformed variants, covering missing and null fields, extra keys, unsupported enums, type mismatches, and a non-object root. All 11 enum fields matched the current Java decision vocabulary.
- The cached LangChain4j 1.0.1 Chat Completions converter and serializer emitted `response_format.json_schema.strict: true` and a schema tree equal to the canonical fixture. This Java check performed zero provider calls.
- Responses support is source-checked and requires adapter wiring before a transport test can exercise `text.format`. Provider acceptance and public `/chat` execution were outside this design check.
