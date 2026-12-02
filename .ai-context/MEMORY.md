# Reviewed project memory

| Decision | Reason | Evidence | Status |
| --- | --- | --- | --- |
| Use the named work branch and commit as the source identity. Track the document revision separately. | Main is the default branch and may describe an older state of this work. | [Branch probe](../scripts/git_branch_context.py), [document anchor](https://github.com/UnlimitedAbandonWare/AbandonWareAi/commit/a3754a3f8faad760e90c2c23409a4064f3ae09da) | Branch identity is checked at lookup time. |
| Use Gradle's active source sets to locate source and tests. | Parallel reference trees and archives can have duplicate classes. | [Gradle source sets](../build.gradle.kts) | Confirm on the requested SHA. |
| Load the nearest operating rules and the selected task skill. | Safety and verification rules are maintained with their owning surfaces. | [Project rules](../AGENTS.md), [skill router](../scripts/dot_tool_pick.py) | Inspect the current skill before acting. |

Add reviewed records with a decision or outcome, one reason, exact source SHA and paths, and an observed check or NOT_RUN. Store hypotheses and follow-ups explicitly. Use a task identifier or role label for a checkpoint. Keep only the resulting fact, decision, failure class or evidence reference from a session. Keep prompts, transcripts, private identifiers, runtime captures, credentials and config values out of Git.
