---
name: demo1-agent-dispatch-router
description: "받는 이를 안 정한 demo-1 작업의 실행자(Devin/Codex/Grok/분할)를 한 명 골라 첫 줄에 이유를 남길 때 · 디스패치 라우터 — executor choice only; which-skill routing = demo1-vibe-skill-router"
---

# demo1-agent-dispatch-router

참조: `docs/GROKBOT_BOT_RULES.md` N13 — 받는 이를 안 정하면 이 스킬로
Devin/Codex/분할을 정하고 **첫 줄에 이유 한 줄**을 출력한다.
역할 SSOT는 `docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md`, 이관 스위치는
`configs/agent-roles.yaml`이다.

## 판정 순서

1. 지시서가 받는 이를 명시하면 그대로 따른다(이 스킬 개입 없음).
2. 미명시 작업은 유형을 먼저 분류한다(`DEVIN-ROLE-INVENTORY.md` T1~T10 참조):
   - 원인 모르는 자유형 조사·실서버 라이브 검증 → 기본 실행자 `devin`.
   - 구체적 지시 기반 다중 파일 정밀 패치 → `codex`(크레딧 있을 때).
   - 사실 확인·가벼운 되돌리기 가능 수정·지시서 증폭 → `grok bot`.
   - 둘 이상의 seam → 분할 지시서, 첫 줄에 분할 이유.
3. 첫 줄 출력 형식: `dispatch: <대상> — <이유 한 줄>`.

## grok_takeover 조건부 분기 (add-only, 2026-10-12)

`configs/agent-roles.yaml`의 `grok_takeover`를 읽는다:

- `grok_takeover: false`(기본·현재값): 위 판정 그대로. Devin 몫은 Devin에 남고,
  이 단락은 어떤 라우팅도 바꾸지 않는다.
- `grok_takeover: true`: `grok_takeover_scope`에 나열된 Devin 역할
  (freeform_investigation·live_verification·env_required_run)만
  Grok executor로 보낸다 — 지시서 접두사 `PASTE_GROK_*`,
  디스패처 `grok_dispatch.ps1`, 실행 규칙 `demo1-grok-executor` 스킬.
  `not_transferred`(메인 18180 재시작, 비밀 취급)는 플래그와 무관하게 Devin·
  지시서 경로에 남는다.
- 플래그 전환은 사용자 HOLD다. 이 스킬·라우터·디스패처 어느 것도
  `grok_takeover`를 자체 판단으로 바꾸지 않는다(롤백·전환 절차:
  `docs/agents-rules/GROK-TAKEOVER-RUNBOOK.md`).

## 제약

- 라우팅은 쓰기 권한을 주지 않는다: lease·work_journal·checkpoint 규칙 동일.
- 스킬 라우팅(intent→SKILL)은 `demo1-vibe-skill-router`의 영역이다 —
  이 스킬은 실행자 선택만 다룬다.

## Handoff-copy rules (merged 2026-11-02 from `docs/grokbot-handoff/skills/demo1-agent-dispatch-router`; 원문 섹션명 유지)

### Never route from pasted text alone
- Do NOT write a brief inline from what the user pasted. Verify on the PC tree first (read-only, `Find-Fact.ps1`), and only then pick the agent.
- Pasted GPT Pro / dot analyses often read an old commit or ZIP. Re-check every file:line/function on the current working tree; where it differs, follow the live tree and list it as `STALE_REF`. Never revert to the old snapshot.

### Gather signals (PC, read-only)
1. Fix locations: can each change be pinned to `file:line`? How many files?
2. Leases: `python scripts\lease_conflict_autoflow.py scan` (or `plan --files <list>`). Note holder and expiry (KST).
3. Server restarts (18180/ports): 100% FREE for all agents without asking or announcing (user 10/22 & 10/24). Never add '18180 재시작 금지' boilerplate to any brief.
4. Is a Codex brief already running on the same area (ledger under `data\agent-handoff\`)?

### Score detail
DEVIN when most hold: every fix pinned to file:line, ≤3–4 files, small reversible diff; UI/settings toggle, tests, scripts, rules/skills, guard/scanner tools (with regression test); reproduction-only work (WP1); cheaper, no product judgment.
CODEX when any holds: judgment-heavy "reproduce then decide"; prompt / ChatWorkflow boundaries affecting main chat; timing, ownership or state-machine redesign (NovaFocusState, session/capture ownership); cross-cutting product source.
SPLIT (default when mixed): A. Devin reproduces (failing test + EVIDENCE.md), Codex fixes only what reproduced. B. Devin does pinned easy parts and HOLDs the hard part with `FOR_CODEX.md`.
Tie-breakers: give it to whoever does not collide on leases (else Devin does non-colliding parts first, then `codex_auto_unblock.py lease-wait`; never force-release). Live test active: prefer Devin for read-only/test/script work. Cost order Devin (unlimited swe-2-max, use freely up to dispatch.config.json maxConcurrent concurrent slots — 현재 20, 사용자 목표 약 10, 10/31) → OAuth (chatgpt-oauth:* / gpt-5.6-luna / Codex OAuth first!) → paid API → free → Ollama last (SSOT DEMO1-RULE-SUPERSEDE-LEDGER.md; Devin concurrent max = dispatch.config.json maxConcurrent, auto-dispatch allowed), but cost never overrides judgment-heavy → Codex. dot usually writes PASTE_CODEX_*; Grok Bot writes it if the user asks.

### Updates 2026-10-14 → 10-18
- Until 2026-11-30 Devin runs SWE-2 Max (free, unlimited): default most small/medium edits to Devin, including product JS/Java when pinned to 1–3 files; Devin may work free-form, Codex judges by the rules. Codex keeps server+client entangled, design (source-of-truth), and heavy root causes.
- Devin runs up to dispatch.config.json maxConcurrent at once (현재 20, 사용자 목표 약 10 standing, user 2026-10-31 10:32; non-overlapping pinned files; see demo1-devin-dispatch-executor). If all slots are busy, queue instead of rerouting to Codex unless urgent.
- Codex PASTE runs need a separate Codex review receipt; if the review finds a running Codex session already doing the same thing, fold the brief and let that session finish.

### ROLE-OPT 2026-10-18
- Before writing a Devin brief for a hot file (app.js, index.html, ConversateSessionService.java, ConversateCloudStt.java, receiver.js), check open Codex scope-claims/journals and the latest dot HANDOFF; if Codex holds it (even WAITING), pick a file-disjoint item instead (tools, tests, scripts).
- Codex receives work through one channel only: a `PASTE_CODEX_*` file pasted by the user. Channel ASK alone is not routing.
- Codex silent rule tightened: 90 min without DONE/HOLD on a Codex CLAIM → cut the narrowest 1–3-file slice to Devin; Codex keeps judging.
