# Constraint adapt

SSOT: `docs/agents-rules/DEMO1-CONSTRAINT-ADAPT.md`. Do not edit `AGENTS.md` for this rule.

1. Limit only the path that hit the constraint.
2. Find an officially allowed alternate. Do not bypass terms, auth, or certification.
3. Implement that alternate only. Do not add a client or delete a provider to get around the limit.
4. Verify the changed surface. Unrun checks stay `NOT_RUN`.
5. Do not turn a partial limit into "the whole task is impossible."
6. Do not re-verify a fact already confirmed. On the same failure again, compress progress and switch execution path. HOLD only for a real permission or safety block.

Search handoff: Gemini quota/rate may try one usable Grok adapter. Gemini auth and `gemini_grounding_missing` do not. Public `grok.search.handoff.enabled` stays false until the deployed 18180 process is shown to use a supported server adapter. A missing adapter takes zero calls.
