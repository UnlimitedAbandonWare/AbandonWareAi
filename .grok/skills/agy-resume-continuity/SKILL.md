---
name: agy-resume-continuity
description: Use when continuing work across Antigravity and Grok without re-analysis — export/read the sanitized context pack, resume the narrow task, and ingest the Grok return summary through scripts/agy_to_grok_bridge.py.
---

# AGY ↔ Grok resume continuity

This is the zero-reanalysis handoff lane. It replaces rereading whole chats or
rescanning the repository after a tool/session switch with a small file-backed
contract owned by `scripts/agy_to_grok_bridge.py`.

Canonical artifacts (bounded and sanitized):

- `data/agent-handoff/grok-agy-context/latest.md` — human-readable context pack
- `data/agent-handoff/grok-agy-context/latest.json` — machine-readable sidecar
- `data/agent-handoff/grok-agy-context/grok-summaries.jsonl` — Grok return
  summaries visible to the Antigravity side

## Commands

```powershell
python -B scripts/agy_to_grok_bridge.py export-context --json
python -B scripts/agy_to_grok_bridge.py status --json
python -B scripts/agy_to_grok_bridge.py ingest-summary --text "<sanitized result>" --kind SUMMARY --session <grok-session-id> --json
python -B scripts/agy_to_grok_bridge.py ingest-summary --file <summary.md> --kind HANDOFF --session <grok-session-id> --json
python -B scripts/agy_to_grok_bridge.py self-test --json
```

`ingest-summary` is the return-ingest half of the workflow: it records what
Grok did with the pack so AGY can continue without hidden shared memory. If a
`/agy-resume` command is present in Grok, it is only a thin entry point into
this same contract.

## Resume procedure

1. **Refresh or inspect the pack.** Run `status`; if the pack is absent or the
   live state changed materially, run `export-context`. Do not treat an old
   pack as current just because it exists.
2. **Read only the pack first.** Extract: active goal, exact allowed paths,
   latest verified evidence, live blockers/HOLDs, current model/fleet policy,
   and the next single proof. Anything absent is `확인 필요`, not a fact.
3. **Bind a narrow continuation.** Choose exactly one task and one primary
   route. Record the source pack timestamp/hash in the session ledger or result
   artifact. Do not reopen completed items unless new contradictory evidence
   exists.
4. **Use a stable Grok session for the lane.** For headless continuation use a
   bounded prompt and a stable session id, for example:
   `grok -p "<bounded continuation prompt>" --cwd C:\AbandonWare\demo-1\demo-1\src --output-format json -s <stable-session-id>`.
   Keep automation prompts self-contained; unattended runs never wait for a
   question answer.
5. **Return the result.** Before ending, write a concise sanitized summary with
   `ingest-summary`: status, files touched, commands/exit codes, evidence
   paths, remaining blocker, and next single proof. No secrets, raw tokens,
   cookies, `.env` material, or unredacted provider text.
6. **AGY side resumes from the JSONL summary plus current live evidence.** The
   summary is a pointer, not proof by itself; final acceptance still needs the
   cited command/artifact evidence.

## Continuity contract

| Field | Required content |
|---|---|
| `task` | one active task id or directive name |
| `basis` | pack path + generated time/hash used at session start |
| `scope` | exact allowed paths or `read-only` |
| `evidence` | command + exit code or artifact path for each claim |
| `handoff` | next single proof, owner lane, and blocker classification |
| `redactions` | count or explicit `0`; raw secret material is never valid |

## Do not

- Do not read or copy `.env*`, `auth.json`, credential/token/secret files, or
  provider keys into the pack or summary; the bridge denies and redacts these.
- Do not use hidden conversation memory as a substitute for file-backed
  handoff evidence.
- Do not restart analysis from scratch when a current pack already names the
  active goal and next proof — that is the failure mode this skill prevents.
- Do not retry 401/403/429. Record the boundary and preserve the receipt.
- Do not widen scope during resume. New goals need a new intake/goal contract.
