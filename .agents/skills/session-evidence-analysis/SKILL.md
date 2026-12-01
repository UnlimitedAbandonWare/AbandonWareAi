---
name: session-evidence-analysis
description: Quantify Codex session logs locally when asked to read, review, or analyze sessions. Use bounded aggregate counts and report missing coverage.
---

# Codex session evidence

For an explicit request to read or analyze Codex sessions, run the two commands in
`docs/kb/SESSION-CLI-QUICKSTART.md` first. Adjust the time range and session root
when the user supplies them. Use the aggregate outputs to choose at most one
follow-up inspection that can resolve the question.

- Report the window, eligible and selected files, files read, tail cuts, invalid
  records, unpaired calls/outputs, and token snapshot coverage.
- Report document mentions, paired UTF-8 output bytes, and cumulative tokens
  with their own units. A mention is a proxy for possible reads. Multiple
  document labels can share the bytes from one call.
- Report command failures as failed/completed command events for the sampled
  files. Treat repeated script mentions and matching failure signatures as
  leads. Verify the relevant command or contract before recommending a fix.
- For tool selection comparisons, join the exact task or request to its outcome
  receipt. Track executed calls, selected evidence, elapsed time and accepted
  results separately. Compare the same inputs, budget, cache condition and
  acceptance criteria. An unlinked call or queued run provides coverage only.
- For a tool handoff, preserve the original task or request identity, the
  last verified artifact and the outstanding check. Compare rework and
  evidence losses only when both sides of the handoff can be matched.
- Keep commands, prompt/response text, session IDs, and raw rollouts local.
  Use aggregate numbers, known repo paths, and structured failure classes.
- Honor a request to skip metrics or `AWX_SESSION_ANALYSIS_DISABLE=1`.
  The Windows prompt hook supplies the instruction and the receiving agent runs
  the commands. Help and example prompts do not require a scan.
