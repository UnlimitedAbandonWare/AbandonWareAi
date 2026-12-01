---
{
  "sources": [
    {
      "path": "main/java/com/example/lms/llm/OllamaNativeChatModel.java",
      "sha12": "f8334d9924fe"
    },
    {
      "path": "src/test/java/com/example/lms/llm/OllamaNativeChatModelTest.java",
      "sha12": "82b272cc22cd"
    },
    {
      "path": "main/java/com/example/lms/api/ChatHarmonyTracePostprocessor.java",
      "sha12": "e6e921fafe0e"
    },
    {
      "path": "src/test/java/com/example/lms/api/ChatHarmonyScopedSentenceInstructionTest.java",
      "sha12": "01fa34755aa3"
    }
  ],
  "verified_at": "2026-10-25T01:00:10.563734+00:00",
  "owner_session": "rag-llm-r3-harmony-20261025-cacb3fec",
  "facts": {}
}
---
# Native model response metadata

The active Ollama native adapter reads the wire `done_reason` and preserves known finish reasons on ChatResponse metadata: `length` becomes LENGTH; `stop` becomes STOP for a text answer or TOOL_EXECUTION when tool calls are present. Missing or unknown reasons remain unobserved. The response text and observed wire model are unchanged (main/java/com/example/lms/llm/OllamaNativeChatModel.java:901).

The loopback HTTP fixture covers normal stop, a nonempty truncated answer, missing reason, unknown reason, and tool-only completion (src/test/java/com/example/lms/llm/OllamaNativeChatModelTest.java:50; src/test/java/com/example/lms/llm/OllamaNativeChatModelTest.java:968). The same five tests changed from 2 passed / 3 failed to 5 passed; the existing native/context regression passed 45 tests with no failures or skips. These are isolated source and fixture results. Live 18180, browser behavior, real-provider quality and latency are NOT_RUN.

Evidence: data/agent-handoff/codex-autonomy/rag-llm-r3-model-20261025-d1b618ac/REPORT.md. Automatic continuation policy and provider ordering were not changed.


2026-10-25 general-chat sentence boundary follow-up: the shared response shaper now preserves periods inside ASCII domain/dotted tokens and recognized abbreviations while retaining genuine sentence endings, decimal protection and adjacent Korean sentence boundaries (main/java/com/example/lms/api/ChatHarmonyTracePostprocessor.java:1489). The source-backed two-sentence fixture previously ended inside `python.org` as `python.`; the identical fixture now retains its complete second sentence. Persistent domain, decimal, abbreviation and punctuation coverage is in src/test/java/com/example/lms/api/ChatHarmonyScopedSentenceInstructionTest.java:12. No URL visibility policy, output budget, provider, external API call or restart was changed. This is isolated JDK/JUnit proof; official Gradle and live18180 remain separate and unverified. See data/agent-handoff/codex-autonomy/rag-llm-r3-model-20261025-d1b618ac/harmony-fix/REPORT.md.
