# Codex Desktop human-input routing

Use a trusted submission origin to establish authorship before classifying intent. A user-role response or completed `UserMessage` can be emitted by an automated `exec` run. Client identity identifies the session surface. The submission receipt identifies who initiated the input.

## Observed schema

| Record | Routing evidence |
| --- | --- |
| `session_meta` and `turn_context` | Session and turn scope. `source=exec` identifies an execution lane. Desktop origin on a `source.subagent` record identifies a child session. Establish direct submission separately. |
| `event_msg.payload.type=user_message` | Legacy candidate. `payload.message` is the text field the local inspector reads. |
| `event_msg.payload.type=item_completed` with `item.type=UserMessage`, or top-level `userMessage` | Desktop-compatible candidate projection. The checked-in synthetic ask-card fixture contains a `UserMessage` completion with an approval-card envelope. |
| `response_item.payload.type=message`, `role=user` | Candidate text projection in `content[]` with `type=input_text`. It can also carry generated context. |
| Developer/system messages, tools, compaction, turn metadata and non-request controls | Exclude from human intent routing. Preserve their existing instruction, telemetry or control handling. |

`classify_record` handles task lifecycle, token, tool and compaction events. `_observe_desktop_projection` recognizes `UserMessage` for projection coverage and increments tool or compaction counts where applicable. `_observe_bounded_records` deduplicates completed command and MCP records by turn, kind and item ID. These functions provide no human authorship, message deduplication or intent output. [Legacy inspector](../../../../scripts/inspect_codex_recent.py#L28) · [Synthetic ask-card envelopes](../../../../scripts/fixtures/codex_ask/ask_cards_sample.jsonl#L4) · [Friction projection](../../../../scripts/codex_session_friction.py#L1589)

## Deterministic rules

1. Reject malformed and unsupported envelopes from human routing. Exclude structured state, role, tool and compaction records. Bind approval-card replies to their matching question handler. Treat a verified automation, IDE or CLI context receipt as non-human input regardless of the text or role field.
2. Accept human authorship only from a trusted direct interactive submission receipt bound to this session and submission. Desktop, an interactive IDE and an interactive CLI can each supply one. Unverified input stays `unknown_origin`. Recognize generated blocks only as entire runtime-shaped components with the producer boundary corroborated. Supported shapes include whole `<environment_context>` and `<user_instructions>` blocks and an AGENTS scaffold with its runtime header and `<INSTRUCTIONS>` boundary. A matching prefix alone is insufficient. Mixed or malformed context with unverifiable boundaries stays `unknown_origin`. Preserve a confirmed user's quoted examples as user content and exclude them from lexical intent matching.
3. Count one accepted submission using a stable session-bound submission ID or a producer-verified identity mapping across projections. If IDs are absent, join only a unique one-to-one projection in a verified turn with exactly matching normalized content. A clipped, conflicting or ambiguous join stays unresolved. Repeated text sent as distinct submissions remains distinct. Code fences, quote lines and inline code can contain examples of directives, so omit them from lexical matching while retaining the surrounding request.
4. Apply the JSON rules in order. An explicit approved-form work request, including a politely phrased one, is `human_dev_directive` when it names supported work. A bare resume qualifies only with a verified active task for the same session. An explicit request for explanation, diagnosis, comparison or technical status is `human_tech_question`. An allowlisted standalone greeting, thanks or social check-in is `human_casual_chat`. Everything else is `human_intent_unknown`. The finite English and Korean patterns intentionally abstain on unrecognized phrasing, incomplete fragments and attachment-only turns. These labels describe intent. Existing authorization checks govern any action.

## Coverage

The bounded live probe decoded 70 plain JSONL headers across seven local dates, at most ten per date. It observed 57 `exec` headers, one Desktop-origin child, and 12 other child headers. No top-level Desktop input was observed in that selection. Two selected `exec` files fit within the 2 MiB per-file prefix cap. Their 199 objects included two completed `UserMessage` records, four user-role message records, two `<environment_context>` prefixes and two AGENTS scaffold prefixes in `input_text` components. The probe emitted only counts and allowlisted schema labels. These observations show why the role and completion envelopes alone cannot establish human authorship. The Desktop routing and intent edge cases in the JSON are synthetic, and a confirmed top-level Desktop receipt remains the missing live evidence.
