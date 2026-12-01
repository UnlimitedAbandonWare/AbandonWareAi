---
{
  "sources": [
    {"path": "main/java/com/example/lms/learning/gemini/GeminiGateway.java", "sha12": "e14ce088ab19"},
    {"path": "src/test/java/com/example/lms/learning/gemini/GeminiNativeMetadataBoundaryTest.java", "sha12": "63892564b5d4"},
    {"path": "src/test/java/com/example/lms/assist/NovaFocusProviderDeltaTest.java", "sha12": "74cabf9312d7"}
  ],
  "verified_at": "2026-10-25T04:22:00+00:00",
  "owner_session": "nova-provider-delta-20261025-5a5d4a4f",
  "facts": {}
}
---
# Nova provider delta and native completion metadata

The native Gemini adapter now preserves completion reason and provider input/output/total token counts in GroundedChatMetadata. STOP and MAX_TOKENS remain distinguishable, explicit safety/block signals map to CONTENT_FILTER, and absent completion or usage remains unknown. Canonical grounding and model identity are unchanged (`main/java/com/example/lms/learning/gemini/GeminiGateway.java:973`). This metadata correction does not independently prove public-output suppression.

The frozen completion-boundary cases include exact non-additive total counts, safety overriding STOP and missing metadata (`src/test/java/com/example/lms/learning/gemini/GeminiNativeMetadataBoundaryTest.java:22`). Combined focused evidence changes from32PASS/4FAIL to36PASS/0FAIL with identical test hashes.

An actual localhost SSE fixture exercises OAuth deltas through NovaFocusAnswerService and public View projection before provider completion; it covers complete, contaminated, failed, interrupted, revised and cancelled outcomes. Cancellation is required while the server remains open, and successful model provenance comes from the parsed provider response (`src/test/java/com/example/lms/assist/NovaFocusProviderDeltaTest.java:47`). ChatService dispatch/publication admission and View construction are explicitly synthetic. This is not a full workflow, browser or device verdict.

Native Gemini still uses buffered generateContent. Its transport alone cannot open Nova/ChatWorkflow's existing publication gates. Grounded early publication needs a separate integrity contract; splitting a completed answer is not provider streaming.

Verification uses the existing independent Java runner with seven freshly compiled product classes and source-origin checks. ChatWorkflow reuses an official build whose bound source SHA is unchanged. The attempted fresh Gradle run failed during native DLL initialization before tests. Deployment, live18180, real models and physical glasses remain NOT_RUN.

Evidence: [task report](../../data/agent-handoff/codex-autonomy/nova-provider-delta-20261025-5a5d4a4f/REPORT.md), [adapter feasibility](../../data/agent-handoff/codex-autonomy/nova-provider-delta-20261025-5a5d4a4f/NATIVE_ADAPTER_DECISION.md).
